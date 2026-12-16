"""Fast NTFS scanner: reads the Master File Table (MFT) directly, like WizTree / WinDirStat 2.5+.

Instead of asking Windows for every folder, it reads the drive's file index in large sequential
chunks and decodes all records with numpy. Requires administrator rights (raw volume access).

The reader works on anything with read(offset, length): a raw Windows volume (\\\\.\\C:) or an
NTFS image file (used by the tests).
"""
from __future__ import annotations

import ctypes
import struct
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

FILETIME_EPOCH = 116444736000000000        # 1601 -> 1970, in 100 ns units
ATTR_STD_INFO, ATTR_FILE_NAME, ATTR_DATA, ATTR_END = 0x10, 0x30, 0x80, 0xFFFFFFFF


class MftError(Exception):
    pass


# --------------------------------------------------------------------------- sources
class ImageSource:
    """An NTFS image file (tests / forensics)."""

    def __init__(self, path: str, offset: int = 0) -> None:
        self.f = open(path, "rb")
        self.base = offset

    def read(self, offset: int, length: int) -> bytes:
        self.f.seek(self.base + offset)
        return self.f.read(length)

    def close(self) -> None:
        self.f.close()


class VolumeSource:
    """Raw read access to a Windows volume, e.g. 'C:'. Needs administrator rights."""

    def __init__(self, drive: str) -> None:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32 = k32
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class OVERLAPPED(ctypes.Structure):
            _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                        ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]
        self.OVERLAPPED = OVERLAPPED
        letter = drive.strip().rstrip("\\/")[:2]
        GENERIC_READ, SHARE_RW, OPEN_EXISTING = 0x80000000, 0x1 | 0x2, 3
        h = k32.CreateFileW(f"\\\\.\\{letter}", GENERIC_READ, SHARE_RW, None, OPEN_EXISTING, 0, None)
        if h in (None, ctypes.c_void_p(-1).value):
            err = ctypes.get_last_error()
            if err == 5:
                raise MftError("Access denied — the fast scan needs Administrator mode.")
            raise MftError(f"Couldn't open {letter} for reading (error {err}).")
        self.h = h
        self.sector = 512
        self.buf = None
        self.buf_size = 0

    def volume_data(self) -> bytes:
        from ctypes import wintypes
        out = ctypes.create_string_buffer(128)
        got = wintypes.DWORD()
        FSCTL_GET_NTFS_VOLUME_DATA = 0x00090064
        if not self.k32.DeviceIoControl(self.h, FSCTL_GET_NTFS_VOLUME_DATA, None, 0, out, 128,
                                        ctypes.byref(got), None):
            raise MftError("This drive isn't NTFS (or its NTFS data couldn't be read).")
        return out.raw[: got.value]

    def read(self, offset: int, length: int) -> bytes:
        from ctypes import wintypes
        # raw volume reads must be sector-aligned
        start = offset - offset % self.sector
        end = offset + length
        end += (-end) % self.sector
        n = end - start
        if n > self.buf_size:
            self.buf = ctypes.create_string_buffer(n)
            self.buf_size = n
        ov = self.OVERLAPPED()
        ov.Offset, ov.OffsetHigh = start & 0xFFFFFFFF, start >> 32
        got = wintypes.DWORD()
        if not self.k32.ReadFile(self.h, self.buf, n, ctypes.byref(got), ctypes.byref(ov)):
            raise MftError(f"Read failed at offset {start} (error {ctypes.get_last_error()}).")
        skip = offset - start
        return self.buf.raw[skip: skip + min(length, got.value - skip)]

    def close(self) -> None:
        self.k32.CloseHandle(self.h)


# --------------------------------------------------------------------------- volume layout
@dataclass
class Layout:
    bytes_per_sector: int
    bytes_per_cluster: int
    record_size: int
    mft_lcn: int
    mft_valid: int          # bytes of the MFT in use (0 = unknown)


def layout_from_boot(source) -> Layout:
    boot = source.read(0, 512)
    if boot[3:11] != b"NTFS    ":
        raise MftError("Not an NTFS volume.")
    bps = struct.unpack_from("<H", boot, 0x0B)[0]
    spc = boot[0x0D]
    spc = spc if spc <= 0x80 else 1 << (256 - spc)
    bpc = bps * spc
    mft_lcn = struct.unpack_from("<q", boot, 0x30)[0]
    c = struct.unpack_from("<b", boot, 0x40)[0]
    rec = c * bpc if c > 0 else 1 << (-c)
    return Layout(bps, bpc, rec, mft_lcn, 0)


def layout_from_volume_data(raw: bytes) -> Layout:
    (_serial, _sectors, _clusters, _free, _reserved, bps, bpc, rec, _cprs, valid,
     mft_lcn) = struct.unpack_from("<qqqqqIIIIqq", raw, 0)
    return Layout(bps, bpc, rec, mft_lcn, valid)


def apply_fixups_one(rec: bytearray, stride: int = 512) -> bool:
    if rec[:4] != b"FILE":
        return False
    usa_off, usa_cnt = struct.unpack_from("<HH", rec, 4)
    for i in range(1, usa_cnt):
        end = i * stride - 2
        if end + 2 > len(rec):
            break
        rec[end: end + 2] = rec[usa_off + 2 * i: usa_off + 2 * i + 2]
    return True


def parse_runs(rec: bytes, run_off: int) -> list[tuple[int, int]]:
    """NTFS data runs -> [(lcn, clusters)]. Sparse runs are returned with lcn = -1."""
    runs, pos, lcn = [], run_off, 0
    while pos < len(rec) and rec[pos] != 0:
        hdr = rec[pos]
        ln_sz, off_sz = hdr & 0x0F, hdr >> 4
        pos += 1
        length = int.from_bytes(rec[pos: pos + ln_sz], "little")
        pos += ln_sz
        if off_sz:
            delta = int.from_bytes(rec[pos: pos + off_sz], "little", signed=True)
            lcn += delta
            runs.append((lcn, length))
        else:
            runs.append((-1, length))
        pos += off_sz
    return runs


def mft_extents(source, lay: Layout) -> tuple[list[tuple[int, int]], int]:
    """Where the $MFT's own data lives on disk: [(byte offset, byte length)], total size."""
    rec = bytearray(source.read(lay.mft_lcn * lay.bytes_per_cluster, lay.record_size))
    if not apply_fixups_one(rec):
        raise MftError("The MFT's first record is damaged.")
    pos = struct.unpack_from("<H", rec, 0x14)[0]
    while pos + 8 <= len(rec):
        atype, alen = struct.unpack_from("<II", rec, pos)
        if atype == ATTR_END or alen == 0:
            break
        if atype == ATTR_DATA and rec[pos + 8] == 1 and rec[pos + 9] == 0:
            real = struct.unpack_from("<q", rec, pos + 0x30)[0]
            run_off = struct.unpack_from("<H", rec, pos + 0x20)[0]
            runs = parse_runs(rec, pos + run_off)
            ext = [(l * lay.bytes_per_cluster, n * lay.bytes_per_cluster) for l, n in runs if l >= 0]
            have = sum(n for _o, n in ext)
            if have < real:
                raise MftError("The MFT is too fragmented for the fast scan (it has an attribute list).")
            return ext, real
        pos += alen
    raise MftError("Couldn't find the MFT's data attribute.")


# --------------------------------------------------------------------------- bulk decoding
@dataclass
class MftData:
    count: int
    parent: np.ndarray       # int64, record number of parent folder (-1 = none)
    size: np.ndarray         # int64 logical size (files)
    alloc: np.ndarray        # int64 allocated size on disk
    mtime: np.ndarray        # float64 unix seconds
    is_dir: np.ndarray       # bool
    in_use: np.ndarray       # bool (base records only)
    names: list              # str | None per record


def _u16(a, rows, cols):
    return a[rows, cols].astype(np.uint32) | (a[rows, cols + 1].astype(np.uint32) << 8)


def _u32(a, rows, cols):
    return (a[rows, cols].astype(np.uint64) | (a[rows, cols + 1].astype(np.uint64) << 8) |
            (a[rows, cols + 2].astype(np.uint64) << 16) | (a[rows, cols + 3].astype(np.uint64) << 24))


def _u64(a, rows, cols, nbytes=8):
    v = np.zeros(len(rows), dtype=np.uint64)
    for k in range(nbytes):
        v |= a[rows, cols + k].astype(np.uint64) << np.uint64(8 * k)
    return v


def _decode_chunk(buf: np.ndarray, first_rec: int, out: MftData, rs: int) -> None:
    n = buf.shape[0]
    rows_all = np.arange(n)
    ok = (buf[:, 0] == 0x46) & (buf[:, 1] == 0x49) & (buf[:, 2] == 0x4C) & (buf[:, 3] == 0x45)   # "FILE"
    flags = _u16(buf, rows_all, np.full(n, 0x16))
    ok &= (flags & 1) == 1                                   # in use
    if not ok.any():
        return
    # fixups (update sequence array): restore the last 2 bytes of each 512-byte stride
    usa_off = _u16(buf, rows_all, np.full(n, 4)).astype(np.int64)
    usa_cnt = _u16(buf, rows_all, np.full(n, 6)).astype(np.int64)
    good_usa = ok & (usa_off >= 0x28) & (usa_off + 2 * usa_cnt <= rs)
    ok &= good_usa
    for i in range(1, rs // 512 + 1):
        r = rows_all[ok & (usa_cnt > i)]
        if len(r) == 0:
            continue
        end = i * 512 - 2
        buf[r, end] = buf[r, usa_off[r] + 2 * i]
        buf[r, end + 1] = buf[r, usa_off[r] + 2 * i + 1]

    rec_no = first_rec + rows_all
    base_ref = (_u64(buf, rows_all, np.full(n, 0x20), 6)).astype(np.int64)     # extension -> base record
    target = np.where(base_ref != 0, base_ref, rec_no)
    is_base = ok & (base_ref == 0)
    out.in_use[rec_no[is_base]] = True
    out.is_dir[rec_no[is_base]] = (flags[is_base] & 2) != 0

    used = _u32(buf, rows_all, np.full(n, 0x18)).astype(np.int64)
    cur = _u16(buf, rows_all, np.full(n, 0x14)).astype(np.int64)
    active = ok & (cur >= 0x30) & (cur < rs - 8)
    flat = buf.reshape(-1)
    for _step in range(32):                                  # walk attributes for all records in parallel
        r = rows_all[active]
        if len(r) == 0:
            break
        c = cur[r]
        inb = c + 0x18 <= np.minimum(used[r], rs)               # header must fit in the record
        active[r[~inb]] = False
        r, c = r[inb], c[inb]
        if len(r) == 0:
            break
        atype = _u32(buf, r, c)
        alen = _u32(buf, r, c + 4).astype(np.int64)
        stop = (atype == ATTR_END) | (alen < 0x18) | (c + alen > np.minimum(used[r], rs))
        live = ~stop
        nonres = buf[r, c + 8] == 1
        name_len = buf[r, c + 9]

        # $STANDARD_INFORMATION: modification time
        m = live & (atype == ATTR_STD_INFO) & ~nonres
        if m.any():
            rr, cc = r[m], c[m]
            co = _u16(buf, rr, cc + 0x14).astype(np.int64)
            fit = cc + co + 0x10 <= rs
            rr, cc, co = rr[fit], cc[fit], co[fit]
            ft = _u64(buf, rr, cc + co + 0x08).astype(np.int64)
            out.mtime[target[rr]] = (ft - FILETIME_EPOCH) / 1e7

        # unnamed $DATA: file size
        m = live & (atype == ATTR_DATA) & (name_len == 0)
        if m.any():
            rr, cc, nr = r[m], c[m], nonres[m]
            if (~nr).any():                                   # resident: content length
                r1, c1 = rr[~nr], cc[~nr]
                ln = _u32(buf, r1, c1 + 0x10).astype(np.int64)
                out.size[target[r1]] = ln
                out.alloc[target[r1]] = 0
            if nr.any():                                      # non-resident: sizes in first extent
                r2, c2 = rr[nr], cc[nr]
                fit = c2 + 0x38 <= rs
                r2, c2 = r2[fit], c2[fit]
                lowvcn = _u64(buf, r2, c2 + 0x10).astype(np.int64)
                first = lowvcn == 0
                r2, c2 = r2[first], c2[first]
                out.alloc[target[r2]] = _u64(buf, r2, c2 + 0x28).astype(np.int64)
                out.size[target[r2]] = _u64(buf, r2, c2 + 0x30).astype(np.int64)

        # $FILE_NAME: parent folder + name (skip DOS 8.3 names when a long name exists)
        m = live & (atype == ATTR_FILE_NAME) & ~nonres
        if m.any():
            rr, cc = r[m], c[m]
            co = cc + _u16(buf, rr, cc + 0x14).astype(np.int64)
            fit = co + 0x42 <= rs
            rr, cc, co = rr[fit], cc[fit], co[fit]
            nlen = buf[rr, co + 0x40].astype(np.int64)
            fit = co + 0x42 + 2 * nlen <= rs
            rr, cc, co, nlen = rr[fit], cc[fit], co[fit], nlen[fit]
            par = _u64(buf, rr, co, 6).astype(np.int64)
            ns = buf[rr, co + 0x41]
            tg = target[rr]
            for k in range(len(rr)):
                t = int(tg[k])
                prev = out.names[t]
                if prev is not None and (ns[k] == 2 or out._ns[t] != 2):
                    continue                                   # keep the long (Win32/POSIX) name
                start = int(rr[k]) * rs + int(co[k]) + 0x42
                out.names[t] = flat[start: start + 2 * int(nlen[k])].tobytes().decode("utf-16-le", "replace")
                out._ns[t] = int(ns[k])
                out.parent[t] = int(par[k])
        cur[r] = c + alen
        active[r] = live


def read_mft(source, lay: Layout | None = None,
             progress: Callable[[dict], None] | None = None, cancel=None) -> MftData:
    report = progress or (lambda _d: None)
    if lay is None:
        lay = layout_from_volume_data(source.volume_data()) if hasattr(source, "volume_data") else layout_from_boot(source)
    rs = lay.record_size
    if rs not in (1024, 2048, 4096):
        raise MftError(f"Unsupported MFT record size {rs}.")
    extents, total = mft_extents(source, lay)
    if lay.mft_valid:
        total = min(total, lay.mft_valid)
    count = total // rs
    out = MftData(count, np.full(count, -1, np.int64), np.zeros(count, np.int64), np.zeros(count, np.int64),
                  np.zeros(count, np.float64), np.zeros(count, bool), np.zeros(count, bool), [None] * count)
    out._ns = np.full(count, -1, np.int8)                    # type: ignore[attr-defined]
    chunk = max(rs, (8 << 20) // rs * rs)                    # ~8 MB reads
    rec_index = 0
    done_bytes = 0
    carry = b""                                              # a record split across two extents
    t0 = time.monotonic()
    for off, length in extents:
        pos = 0
        while pos < length and rec_index < count:
            if cancel is not None and cancel.is_set():
                raise MftError("Cancelled")
            n = min(chunk, length - pos)
            raw = source.read(off + pos, n)
            if not raw:
                break
            pos += len(raw)
            done_bytes += len(raw)
            data = carry + raw if carry else raw
            usable = len(data) - len(data) % rs
            usable = min(usable, (count - rec_index) * rs)
            carry = data[usable:] if usable < len(data) else b""
            if usable <= 0:
                continue
            buf = np.frombuffer(data[:usable], dtype=np.uint8).reshape(-1, rs).copy()
            _decode_chunk(buf, rec_index, out, rs)
            rec_index += usable // rs
            report({"fraction": min(rec_index / max(count, 1), 1.0),
                    "text": f"Reading file index: {rec_index:,} of {count:,} records",
                    "rate": done_bytes / max(time.monotonic() - t0, 1e-6)})
    return out
