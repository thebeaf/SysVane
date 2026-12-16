"""Bootable USB creation (Rufus-style): image analysis, raw (DD) writing, ISO-mode file copy,
bad-block / fake-capacity check, verification and checksums.

Supported sources
  ISO      Windows installers (FAT32 + automatic install.wim split, BIOS + UEFI), Linux and other
           hybrid ISOs (DD), UEFI-bootable ISOs (file copy)
  Raw      .img .bin .raw .dd .iso (any disk image written byte-for-byte)
  Packed   .gz .xz .bz2 .zip .zst (decompressed on the fly)
  Virtual  .vhd (fixed: direct; dynamic) and .vhdx (attached read-only by Windows, then copied)
"""
from __future__ import annotations

import bz2
import gzip
import hashlib
import io
import lzma
import os
import re
import struct
import subprocess
import time
import zipfile
from dataclasses import dataclass, field
from typing import Callable

from .utils import CREATE_NO_WINDOW, IS_WINDOWS, as_list, fmt_bytes, powershell, powershell_json

MiB = 1024 * 1024
GiB = 1024 * MiB
CHUNK = 4 * MiB
HEAD = MiB                      # first MiB (partition tables) is written last
FAT32_MAX_FILE = 4 * GiB - 1
FAT32_MAX_FORMAT = 32 * GiB

IMAGE_FILTER = ("Disk images (*.iso *.img *.bin *.raw *.dd *.vhd *.vhdx *.gz *.xz *.bz2 *.zip *.zst *.wic);;"
                "All files (*.*)")


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- ISO 9660 + El Torito
class Iso9660:
    """Just enough ISO 9660 to list folders and read the boot catalog."""

    def __init__(self, f) -> None:
        self.f = f
        f.seek(16 * 2048)
        pvd = f.read(2048)
        if pvd[1:6] != b"CD001":
            raise ValueError("not ISO 9660")
        self.label = pvd[40:72].decode("ascii", "replace").strip()
        self.block = struct.unpack_from("<H", pvd, 128)[0] or 2048
        self.root = (struct.unpack_from("<I", pvd, 156 + 2)[0], struct.unpack_from("<I", pvd, 156 + 10)[0])
        self.bios_boot = self.efi_boot = False
        self.has_udf = False
        for sec in range(17, 40):
            f.seek(sec * 2048)
            vd = f.read(2048)
            ident = vd[1:6]
            if ident in (b"NSR02", b"NSR03"):
                self.has_udf = True
            if vd[0] == 0 and ident == b"CD001" and vd[7:30] == b"EL TORITO SPECIFICATION":
                self._boot_catalog(struct.unpack_from("<I", vd, 0x47)[0])
            if vd[0] == 255 and ident == b"CD001":
                # keep scanning: UDF descriptors follow the ISO terminator
                continue
            if ident not in (b"CD001", b"BEA01", b"NSR02", b"NSR03", b"TEA01") and sec > 17:
                break

    def _boot_catalog(self, lba: int) -> None:
        self.f.seek(lba * 2048)
        cat = self.f.read(2048)
        if len(cat) < 64 or cat[0] != 1:
            return
        platform = cat[1]
        if cat[32] == 0x88:                       # default entry is bootable
            if platform == 0:
                self.bios_boot = True
            elif platform == 0xEF:
                self.efi_boot = True
        pos = 64
        while pos + 32 <= len(cat):
            hdr = cat[pos]
            if hdr not in (0x90, 0x91):
                break
            plat, count = cat[pos + 1], struct.unpack_from("<H", cat, pos + 2)[0]
            pos += 32
            for _ in range(count):
                if pos + 32 <= len(cat) and cat[pos] == 0x88:
                    if plat == 0xEF:
                        self.efi_boot = True
                    elif plat == 0:
                        self.bios_boot = True
                pos += 32
            if hdr == 0x91:
                break

    def _records(self, lba: int, size: int):
        self.f.seek(lba * self.block)
        data = self.f.read(size)
        pos = 0
        while pos < len(data):
            ln = data[pos]
            if ln == 0:
                pos = (pos // self.block + 1) * self.block
                continue
            rec = data[pos: pos + ln]
            pos += ln
            nlen = rec[32]
            raw = rec[33: 33 + nlen]
            if raw in (b"\x00", b"\x01"):
                continue
            name = raw.decode("ascii", "replace").split(";")[0].rstrip(".")
            yield name, struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0], rec[25]

    def listdir(self, path: str = "") -> dict[str, tuple[bool, int, int]]:
        """{lowercase name: (is_dir, lba, total size)}; multi-extent files are summed."""
        lba, size = self.root
        for part in [p for p in path.replace("\\", "/").split("/") if p]:
            ent = self.listdir_at(lba, size).get(part.lower())
            if not ent or not ent[0]:
                return {}
            _d, lba, size = ent
        return self.listdir_at(lba, size)

    def listdir_at(self, lba: int, size: int) -> dict[str, tuple[bool, int, int]]:
        out: dict[str, tuple[bool, int, int]] = {}
        for name, elba, esize, flags in self._records(lba, size):
            key = name.lower()
            if key in out and not out[key][0]:
                out[key] = (False, out[key][1], out[key][2] + esize)
            else:
                out[key] = (bool(flags & 2), elba, esize)
        return out

    def exists(self, path: str) -> bool:
        parent, _, name = path.replace("\\", "/").rpartition("/")
        return name.lower() in self.listdir(parent)

    def size_of(self, path: str) -> int:
        parent, _, name = path.replace("\\", "/").rpartition("/")
        e = self.listdir(parent).get(name.lower())
        return e[2] if e else 0


# --------------------------------------------------------------------------- analysis
@dataclass
class ImageInfo:
    path: str
    size: int                         # file size on disk
    kind: str = "raw"                 # iso | raw | vhd | vhdx
    compression: str = ""             # gz xz bz2 zip zst
    data_size: int | None = None      # bytes that will be written (if known)
    label: str = ""
    hybrid: bool = False              # has a partition table, so it can be DD-written
    bios_boot: bool = False
    efi_boot: bool = False
    os: str = ""                      # windows | linux | other
    arch: str = ""
    windows_wim: str = ""             # path of install.wim / .esd inside the ISO
    wim_size: int = 0
    has_bootsect: bool = False
    udf_only: bool = False
    vhd_type: str = ""                # fixed | dynamic | differencing
    notes: list[str] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)      # iso, dd
    recommended: str = "dd"

    @property
    def summary(self) -> str:
        parts = []
        if self.os == "windows":
            parts.append(f"Windows installer ({self.arch or 'x64'})")
        elif self.os == "linux":
            parts.append("Linux")
        parts.append({"iso": "ISO image", "raw": "disk image", "vhd": f"VHD ({self.vhd_type})", "vhdx": "VHDX"}[self.kind])
        if self.compression:
            parts.append(f"{self.compression}-compressed")
        boots = [b for b, on in (("BIOS", self.bios_boot), ("UEFI", self.efi_boot)) if on]
        if boots:
            parts.append("boots on " + " + ".join(boots))
        if self.hybrid and self.kind == "iso":
            parts.append("hybrid (DD-capable)")
        return " · ".join(parts)


MAGIC = [(b"\x1f\x8b", "gz"), (b"\xfd7zXZ\x00", "xz"), (b"BZh", "bz2"), (b"PK\x03\x04", "zip"),
         (b"\x28\xb5\x2f\xfd", "zst")]


def _has_partition_table(sector0: bytes) -> bool:
    if len(sector0) < 512 or sector0[510:512] != b"\x55\xaa":
        return False
    return any(sector0[446 + 16 * i + 4] != 0 for i in range(4))


def analyze(path: str) -> ImageInfo:
    size = os.path.getsize(path)
    info = ImageInfo(path, size)
    with open(path, "rb") as f:
        head = f.read(64)
        for magic, name in MAGIC:
            if head.startswith(magic):
                info.compression = name
        if info.compression:
            info.data_size = _packed_size(path, info.compression)
            with open_stream(path)[0] as s:
                first = s.read(0x9000)
            info.hybrid = _has_partition_table(first[:512])
            if first[0x8001:0x8006] == b"CD001":
                info.kind = "iso"
                info.label = first[0x8028:0x8048].decode("ascii", "replace").strip()
            info.modes, info.recommended = ["dd"], "dd"
            info.notes.append("Compressed images are written byte-for-byte (DD mode).")
            return info
        if head.startswith(b"vhdxfile"):
            info.kind, info.vhd_type = "vhdx", "dynamic"
            info.modes, info.recommended = ["dd"], "dd"
            info.notes.append("VHDX files are attached read-only by Windows and copied sector by sector.")
            return info
        if size >= 512:
            f.seek(size - 512)
            foot = f.read(512)
            if foot[:8] == b"conectix":
                dtype = struct.unpack_from(">I", foot, 60)[0]
                info.kind = "vhd"
                info.vhd_type = {2: "fixed", 3: "dynamic", 4: "differencing"}.get(dtype, "unknown")
                info.data_size = size - 512 if dtype == 2 else struct.unpack_from(">Q", foot, 48)[0]
                info.modes, info.recommended = ["dd"], "dd"
                if dtype == 4:
                    info.notes.append("Differencing VHDs need their parent disk; this may not work.")
                return info
        f.seek(0)
        sector0 = f.read(512)
        info.hybrid = _has_partition_table(sector0)
        info.data_size = size
    with open(path, "rb") as f:
        try:
            iso = Iso9660(f)
        except ValueError:
            iso = None
        if iso is not None:
            _analyze_iso(info, iso, path)
    if iso is None:
        info.kind = "raw"
        info.modes, info.recommended = ["dd"], "dd"
        if not info.hybrid:
            info.notes.append("No partition table found — this may not be a bootable disk image.")
    return info


def _analyze_iso(info: ImageInfo, iso: "Iso9660", path: str) -> None:
    info.kind = "iso"
    info.label = iso.label
    info.bios_boot, info.efi_boot = iso.bios_boot, iso.efi_boot
    root = iso.listdir()
    info.udf_only = iso.has_udf and set(root) <= {"readme.txt"}
    files = _inspect_tree(iso)
    _classify(info, files)
    if info.udf_only and info.os != "windows" and IS_WINDOWS:
        mounted = _inspect_mounted(path)          # Windows ISOs keep their files in UDF only
        if mounted:
            _classify(info, mounted)
    if info.udf_only and not info.os:
        info.notes.append("This ISO stores its files in UDF; run SysVane as administrator to inspect it fully.")
        if re.search(r"win|server", os.path.basename(path), re.I):
            info.os = "windows"
    # modes
    info.modes = []
    if info.os == "windows" or info.efi_boot or not info.hybrid:
        info.modes.append("iso")
    if info.hybrid:
        info.modes.append("dd")
    if not info.modes:
        info.modes = ["dd"]
    if info.os == "windows":
        info.recommended = "iso"
        if info.hybrid:
            info.modes = ["iso"]          # Windows ISOs are never DD images
    else:
        info.recommended = "dd" if info.hybrid else "iso"
    if info.os == "linux" and "iso" in info.modes and not info.hybrid:
        info.notes.append("ISO mode makes a UEFI-bootable stick. Older BIOS-only PCs may not boot it.")
    if info.wim_size > FAT32_MAX_FILE:
        info.notes.append(f"{os.path.basename(info.windows_wim)} is {fmt_bytes(info.wim_size)} — bigger than FAT32 "
                          "allows, so it will be split into parts automatically (Windows Setup reads them fine).")


def _inspect_tree(iso: Iso9660) -> dict[str, int]:
    """Selected paths -> size, from the ISO 9660 tree."""
    want = ["sources/install.wim", "sources/install.esd", "sources/install.swm", "bootmgr", "bootmgr.efi",
            "boot/bootsect.exe", "efi/boot/bootx64.efi", "efi/boot/bootaa64.efi", "efi/boot/bootia32.efi",
            "isolinux", "syslinux", "casper", "live", "boot/grub", "arch", "images/pxeboot", ".disk", "LiveOS"]
    out = {}
    for w in want:
        try:
            if iso.exists(w):
                out[w.lower()] = iso.size_of(w)
        except Exception:
            continue
    return out


def _inspect_mounted(path: str) -> dict[str, int] | None:
    try:
        letter = mount_iso(path)
    except Exception:
        return None
    try:
        root = f"{letter}:\\"
        out = {}
        for rel in ["sources/install.wim", "sources/install.esd", "sources/install.swm", "bootmgr", "bootmgr.efi",
                    "boot/bootsect.exe", "efi/boot/bootx64.efi", "efi/boot/bootaa64.efi"]:
            p = os.path.join(root, *rel.split("/"))
            if os.path.exists(p):
                out[rel] = os.path.getsize(p) if os.path.isfile(p) else 0
        return out
    finally:
        try:
            unmount_image(path)
        except Exception:
            pass


def _classify(info: ImageInfo, files: dict[str, int]) -> None:
    for wim in ("sources/install.wim", "sources/install.esd", "sources/install.swm"):
        if wim in files:
            info.os = "windows"
            info.windows_wim = wim
            info.wim_size = files[wim]
            break
    if info.os != "windows" and ("bootmgr" in files and "sources" in "".join(files)):
        info.os = "windows"
    if info.os != "windows" and any(k in files for k in ("isolinux", "syslinux", "casper", "live", "boot/grub",
                                                          "arch", "images/pxeboot", ".disk", "liveos")):
        info.os = "linux"
    if "efi/boot/bootaa64.efi" in files and "efi/boot/bootx64.efi" not in files:
        info.arch = "arm64"
    elif "efi/boot/bootx64.efi" in files:
        info.arch = "x64"
    if any(k.startswith("efi/boot/boot") for k in files):
        info.efi_boot = True
    info.has_bootsect = "boot/bootsect.exe" in files
    if info.os == "windows" and "bootmgr" in files:
        info.bios_boot = True


def _packed_size(path: str, comp: str) -> int | None:
    try:
        if comp == "zip":
            with zipfile.ZipFile(path) as z:
                return _zip_member(z).file_size
        if comp == "gz":
            with open(path, "rb") as f:
                f.seek(-4, 2)
                n = struct.unpack("<I", f.read(4))[0]
            return n if os.path.getsize(path) < 4 * GiB else None     # ISIZE is modulo 4 GB
    except Exception:
        return None
    return None


def _zip_member(z: zipfile.ZipFile) -> zipfile.ZipInfo:
    members = [m for m in z.infolist() if not m.is_dir()]
    imgs = [m for m in members if re.search(r"\.(img|iso|bin|raw|dd|wic)$", m.filename, re.I)]
    pool = imgs or members
    if not pool:
        raise ValueError("The zip file is empty.")
    return max(pool, key=lambda m: m.file_size)


# --------------------------------------------------------------------------- reading sources
class CountingFile(io.RawIOBase):
    """Wraps a file and counts bytes read, to show progress for compressed sources."""

    def __init__(self, path: str) -> None:
        self.f = open(path, "rb")
        self.total = os.path.getsize(path)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        return self.f.readinto(b)

    def read(self, n=-1):
        return self.f.read(n)

    def seek(self, pos, whence=0):
        return self.f.seek(pos, whence)

    def tell(self):
        return self.f.tell()

    def close(self) -> None:
        self.f.close()
        super().close()

    @property
    def fraction(self) -> float:
        return min(self.f.tell() / max(self.total, 1), 1.0)


class _Limited(io.RawIOBase):
    def __init__(self, raw: CountingFile, limit: int) -> None:
        self.raw, self.left = raw, limit

    def readable(self) -> bool:
        return True

    def read(self, n=-1):
        if self.left <= 0:
            return b""
        n = self.left if n < 0 else min(n, self.left)
        data = self.raw.read(n)
        self.left -= len(data)
        return data

    def close(self) -> None:
        self.raw.close()
        super().close()


def open_stream(path: str) -> tuple[io.IOBase, CountingFile]:
    """A readable stream of the bytes to write, plus the underlying counted file for progress."""
    raw = CountingFile(path)
    head = raw.read(8)
    raw.seek(0)
    if head.startswith(b"\x1f\x8b"):
        return gzip.GzipFile(fileobj=raw), raw
    if head.startswith(b"\xfd7zXZ\x00"):
        return lzma.LZMAFile(raw), raw
    if head.startswith(b"BZh"):
        return bz2.BZ2File(raw), raw
    if head.startswith(b"PK\x03\x04"):
        z = zipfile.ZipFile(raw)
        return z.open(_zip_member(z)), raw
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        try:
            from compression import zstd           # Python 3.14+
            return zstd.ZstdFile(raw), raw
        except ImportError:
            try:
                import zstandard                    # optional package
                return zstandard.ZstdDecompressor().stream_reader(raw), raw
            except ImportError:
                raw.close()
                raise RuntimeError("Zstandard images need Python 3.14+ or the 'zstandard' package.")
    size = raw.total
    if size >= 512:
        raw.seek(size - 512)
        if raw.read(8) == b"conectix":
            raw.seek(size - 512 + 60)
            if struct.unpack(">I", raw.read(4))[0] == 2:          # fixed VHD: raw data + 512-byte footer
                raw.seek(0)
                return _Limited(raw, size - 512), raw
        raw.seek(0)
    return raw, raw


# --------------------------------------------------------------------------- targets
class FileTarget:
    """A file standing in for a disk (tests)."""

    def __init__(self, path: str, size: int, sector: int = 512) -> None:
        self.size, self.sector = size, sector
        mode = "r+b" if os.path.exists(path) else "w+b"
        self.f = open(path, mode)
        self.f.truncate(size)

    def write(self, offset: int, data: bytes) -> None:
        if offset + len(data) > self.size:
            raise OSError(28, "Write past the end of the device")
        self.f.seek(offset)
        self.f.write(data)

    def read(self, offset: int, n: int) -> bytes:
        self.f.seek(offset)
        return self.f.read(n)

    def flush(self) -> None:
        self.f.flush()

    def close(self) -> None:
        self.f.close()


class PhysicalDrive:
    """Raw sector access to \\\\.\\PhysicalDriveN (Windows, administrator)."""

    IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0
    IOCTL_DISK_UPDATE_PROPERTIES = 0x00070140

    def __init__(self, number: int, writable: bool = True) -> None:
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32 = k32
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.ReadFile.argtypes = k32.WriteFile.argtypes
        k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class OVERLAPPED(ctypes.Structure):
            _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                        ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]
        self.OVERLAPPED = OVERLAPPED
        access = 0x80000000 | (0x40000000 if writable else 0)
        FILE_FLAG_WRITE_THROUGH = 0x80000000
        h = k32.CreateFileW(f"\\\\.\\PhysicalDrive{number}", access, 0x1 | 0x2, None, 3,
                            FILE_FLAG_WRITE_THROUGH if writable else 0, None)
        if h in (None, ctypes.c_void_p(-1).value):
            raise OSError(ctypes.get_last_error(), f"Couldn't open disk {number} (run as administrator)")
        self.h = h
        out = ctypes.create_string_buffer(256)
        got = wintypes.DWORD()
        if not k32.DeviceIoControl(h, self.IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, None, 0, out, 256, ctypes.byref(got), None):
            raise OSError(ctypes.get_last_error(), "Couldn't read the disk's size")
        self.sector = struct.unpack_from("<I", out.raw, 20)[0] or 512
        self.size = struct.unpack_from("<q", out.raw, 24)[0]

    def _io(self, fn, offset: int, buf, n: int) -> int:
        from ctypes import wintypes
        ov = self.OVERLAPPED()
        ov.Offset, ov.OffsetHigh = offset & 0xFFFFFFFF, offset >> 32
        done = wintypes.DWORD()
        if not fn(self.h, buf, n, self.ct.byref(done), self.ct.byref(ov)):
            raise OSError(self.ct.get_last_error(), f"Disk I/O failed at {fmt_bytes(offset)}")
        return done.value

    def write(self, offset: int, data: bytes) -> None:
        buf = self.ct.create_string_buffer(bytes(data), len(data))
        self._io(self.k32.WriteFile, offset, buf, len(data))

    def read(self, offset: int, n: int) -> bytes:
        buf = self.ct.create_string_buffer(n)
        got = self._io(self.k32.ReadFile, offset, buf, n)
        return buf.raw[:got]

    def flush(self) -> None:
        self.k32.FlushFileBuffers(self.h)

    def close(self) -> None:
        from ctypes import wintypes
        got = wintypes.DWORD()
        self.k32.DeviceIoControl(self.h, self.IOCTL_DISK_UPDATE_PROPERTIES, None, 0, None, 0, self.ct.byref(got), None)
        self.k32.CloseHandle(self.h)


# --------------------------------------------------------------------------- raw writing
def write_raw(stream, target, counter: CountingFile | None = None, data_size: int | None = None,
              verify: bool = False, progress: Callable[[dict], None] | None = None, cancel=None) -> dict:
    """Write a stream to the target byte-for-byte. The first MiB (partition table) is written last so
    Windows doesn't try to mount half-written partitions. Returns {'bytes', 'verified'}."""
    report = progress or (lambda _d: None)
    sector = getattr(target, "sector", 512) or 512
    if data_size is not None and data_size > target.size:
        raise RuntimeError(f"The image ({fmt_bytes(data_size)}) is bigger than the drive ({fmt_bytes(target.size)}).")
    head = bytearray()
    pending = bytearray()
    written = 0                  # bytes of the image consumed
    pos = 0                      # device offset for the next write (after HEAD)
    digests: dict[int, tuple[int, bytes]] = {}       # offset -> (length, sha1) of every block written
    t0 = time.monotonic()
    last = 0.0

    def emit(force=False):
        nonlocal last
        now = time.monotonic()
        if force or now - last > 0.2:
            last = now
            frac = (written / data_size) if data_size else (counter.fraction if counter else None)
            report({"phase": "write", "fraction": frac, "bytes": written,
                    "rate": written / max(now - t0, 1e-6)})

    def flush_block(block: bytes, offset: int) -> None:
        if offset + len(block) > target.size:
            raise RuntimeError("The image is bigger than the drive.")
        target.write(offset, block)
        if verify:
            digests[offset] = (len(block), hashlib.sha1(block).digest())

    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        chunk = stream.read(CHUNK)
        if not chunk:
            break
        written += len(chunk)
        if len(head) < HEAD:
            take = min(HEAD - len(head), len(chunk))
            head += chunk[:take]
            chunk = chunk[take:]
            pos = HEAD
        pending += chunk
        while len(pending) >= CHUNK:
            flush_block(bytes(pending[:CHUNK]), pos)
            pos += CHUNK
            del pending[:CHUNK]
        emit()
    if pending:
        pad = (-len(pending)) % sector
        flush_block(bytes(pending) + b"\0" * pad, pos)
        pos += len(pending) + pad
    if head:
        pad = (-len(head)) % sector
        flush_block(bytes(head) + b"\0" * pad, 0)
    target.flush()
    emit(True)
    result = {"bytes": written, "verified": None}
    if verify and digests:
        items = sorted(digests.items())
        for i, (off, (ln, dg)) in enumerate(items):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if hashlib.sha1(target.read(off, ln)).digest() != dg:
                raise RuntimeError(f"Verification failed at {fmt_bytes(off)} — the drive may be faulty or fake.")
            if i % 4 == 0 or i == len(items) - 1:
                report({"phase": "verify", "fraction": (i + 1) / len(items), "bytes": written})
        result["verified"] = True
    return result


def check_bad_blocks(target, progress=None, cancel=None, limit: int | None = None) -> dict:
    """Write a unique pattern to every block, then read it back. Finds bad sectors and fake-capacity
    drives (which silently wrap writes past their real size). Destroys all data on the target."""
    import numpy as np
    report = progress or (lambda _d: None)
    size = limit or target.size
    size -= size % target.sector
    blocks = (size + CHUNK - 1) // CHUNK
    bad: list[int] = []

    def pattern(i: int, n: int) -> bytes:
        return np.random.default_rng(i * 2654435761 % (2 ** 32)).integers(0, 256, n, dtype=np.uint8).tobytes()

    for phase in ("write", "read"):
        for i in range(blocks):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            off = i * CHUNK
            n = min(CHUNK, size - off)
            if phase == "write":
                try:
                    target.write(off, pattern(i, n))
                except OSError:
                    bad.append(off)
            else:
                try:
                    if target.read(off, n) != pattern(i, n):
                        bad.append(off)
                except OSError:
                    bad.append(off)
            if i % 8 == 0:
                report({"phase": f"badblocks-{phase}", "fraction": (i + 1) / blocks, "bad": len(set(bad))})
        if phase == "write":
            target.flush()
    bad_set = sorted(set(bad))
    first = bad_set[0] if bad_set else None
    # Fake drives wrap writes around their real capacity, so a big share of blocks reads back wrong.
    fake = len(bad_set) > blocks * 0.2
    good = (blocks - len(bad_set)) * CHUNK
    return {"bad_blocks": len(bad_set), "bad_bytes": len(bad_set) * CHUNK, "first_bad": first,
            "fake_suspected": fake, "real_capacity": min(good, size) if fake else size}


def checksums(path: str, progress=None, cancel=None) -> dict[str, str]:
    report = progress or (lambda _d: None)
    hs = {"MD5": hashlib.md5(), "SHA-1": hashlib.sha1(), "SHA-256": hashlib.sha256()}
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            b = f.read(CHUNK)
            if not b:
                break
            for h in hs.values():
                h.update(b)
            done += len(b)
            report({"fraction": done / max(total, 1)})
    return {k: h.hexdigest() for k, h in hs.items()}


# --------------------------------------------------------------------------- Windows plumbing
@dataclass
class UsbDrive:
    number: int
    name: str
    size: int
    bus: str
    style: str
    letters: str

    @property
    def title(self) -> str:
        let = f" ({self.letters})" if self.letters else ""
        return f"{self.name}{let}  —  {fmt_bytes(self.size, 1)}"


def list_drives(include_fixed_external: bool = False) -> list[UsbDrive]:
    """Removable/USB drives only. The disk Windows runs from is never listed."""
    if not IS_WINDOWS:
        return [UsbDrive(9, "Demo USB Flash Drive", 31 * GiB, "USB", "MBR", "F:")]
    extra = "$true" if include_fixed_external else "$false"
    script = f"""
$all = {extra}
@(Get-Disk | Where-Object {{ -not $_.IsBoot -and -not $_.IsSystem -and
    ($_.BusType -in 'USB','SD','MMC' -or ($all -and $_.BusType -in 'SATA','SAS','NVMe','SCSI','ATA') ) }} |
  Sort-Object Number | ForEach-Object {{
    $l = @(Get-Partition -DiskNumber $_.Number -ErrorAction SilentlyContinue | Where-Object {{ [string]$_.DriveLetter -match '^[A-Z]$' }} |
          ForEach-Object {{ "$($_.DriveLetter):" }}) -join ', '
    [pscustomobject]@{{ Number=$_.Number; Name=$_.FriendlyName; Size=$_.Size; Bus=[string]$_.BusType;
      Style=[string]$_.PartitionStyle; Letters=$l }} }}) | ConvertTo-Json -Compress
"""
    out = []
    for d in as_list(powershell_json(script, timeout=60)):
        out.append(UsbDrive(int(d["Number"]), d.get("Name") or "USB drive", int(d.get("Size") or 0),
                            d.get("Bus") or "", d.get("Style") or "", d.get("Letters") or ""))
    return out


def ps(script: str, timeout: float = 600) -> str:
    out = powershell("$ErrorActionPreference='Stop'; " + script, timeout=timeout)
    return out.strip()


def clear_disk(number: int) -> None:
    ps(f"$d = Get-Disk -Number {number}; if ($d.IsBoot -or $d.IsSystem) {{ throw 'Refusing to touch the Windows disk' }}; "
       f"if ($d.IsOffline) {{ Set-Disk -Number {number} -IsOffline $false }}; "
       f"if ($d.IsReadOnly) {{ Set-Disk -Number {number} -IsReadOnly $false }}; "
       f"if ($d.PartitionStyle -ne 'RAW') {{ Clear-Disk -Number {number} -RemoveData -RemoveOEM -Confirm:$false }}")


def update_disk(number: int) -> None:
    try:
        ps(f"Update-Disk -Number {number}")
    except Exception:
        pass


def sanitize_label(label: str, fs: str) -> str:
    if fs.upper() == "FAT32":
        s = re.sub(r"[^A-Z0-9 _\-]", "", label.upper().replace(".", "_"))
        return (s or "USB")[:11].strip() or "USB"
    s = re.sub(r'[\\/:*?"<>|]', "", label)
    return s[:32] or "USB"


def prepare_disk(number: int, scheme: str, fs: str, label: str, boot_size: int | None = None,
                 data_partition: str = "", active: bool = False) -> str:
    """Wipe, initialise and create the boot partition (+ optional data partition). Returns its drive letter."""
    clear_disk(number)
    lab = sanitize_label(label, fs).replace("'", "''")
    size = f"-Size {boot_size // MiB * MiB}" if boot_size else "-UseMaximumSize"
    mbr = ("-MbrType FAT32" if fs.upper() == "FAT32" else "-MbrType IFS") if scheme == "MBR" else ""
    act = "-IsActive" if (active and scheme == "MBR") else ""
    script = f"""
try {{ Initialize-Disk -Number {number} -PartitionStyle {scheme} }} catch {{ if ((Get-Disk -Number {number}).PartitionStyle -eq 'RAW') {{ throw }} }}
$p = New-Partition -DiskNumber {number} {size} {act} {mbr}
Format-Volume -Partition $p -FileSystem {fs} -NewFileSystemLabel '{lab}' -Confirm:$false -Force | Out-Null
$p = Get-Partition -DiskNumber {number} -PartitionNumber $p.PartitionNumber
if (-not ([string]$p.DriveLetter -match '^[A-Z]$')) {{ $p | Add-PartitionAccessPath -AssignDriveLetter; Start-Sleep -Milliseconds 800;
  $p = Get-Partition -DiskNumber {number} -PartitionNumber $p.PartitionNumber }}
"""
    if data_partition:
        dmbr = "-MbrType IFS" if scheme == "MBR" else ""
        script += f"""
$q = New-Partition -DiskNumber {number} -UseMaximumSize -AssignDriveLetter {dmbr}
Format-Volume -Partition $q -FileSystem {data_partition} -NewFileSystemLabel 'DATA' -Confirm:$false -Force | Out-Null
"""
    script += "[string]$p.DriveLetter"
    letter = ps(script, timeout=900).splitlines()[-1].strip()
    if not re.match(r"^[A-Z]$", letter):
        raise RuntimeError("The new partition didn't get a drive letter.")
    return letter


def mount_iso(path: str) -> str:
    p = path.replace("'", "''")
    out = ps(f"$i = Get-DiskImage -ImagePath '{p}'; if (-not $i.Attached) {{ $i = Mount-DiskImage -ImagePath '{p}' "
             f"-StorageType ISO -PassThru }}; Start-Sleep -Milliseconds 700; [string](($i | Get-Volume).DriveLetter)",
             timeout=120)
    letter = out.splitlines()[-1].strip() if out else ""
    if not re.match(r"^[A-Z]$", letter):
        raise RuntimeError("Windows mounted the ISO but didn't give it a drive letter.")
    return letter


def attach_vhd(path: str) -> int:
    p = path.replace("'", "''")
    out = ps(f"$i = Mount-DiskImage -ImagePath '{p}' -Access ReadOnly -NoDriveLetter -PassThru; "
             f"Start-Sleep -Milliseconds 700; [string](($i | Get-DiskImage | Get-Disk).Number)", timeout=120)
    return int(out.splitlines()[-1].strip())


def unmount_image(path: str) -> None:
    p = path.replace("'", "''")
    ps(f"Dismount-DiskImage -ImagePath '{p}' | Out-Null", timeout=120)


def split_wim(src: str, dest_swm: str, log: Callable[[str], None], progress: Callable[[float], None]) -> None:
    """DISM: split install.wim into <4 GB .swm parts that FAT32 can hold."""
    cmd = ["dism.exe", "/Split-Image", f"/ImageFile:{src}", f"/SWMFile:{dest_swm}", "/FileSize:3800"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
    assert proc.stdout is not None
    buf = b""
    while True:
        ch = proc.stdout.read(256)
        if not ch:
            break
        buf += ch
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for line in parts:
            t = line.decode("utf-8", "replace").strip()
            m = re.search(r"(\d+(?:\.\d+)?)%", t)
            if m:
                progress(float(m.group(1)) / 100)
            elif t:
                log(t)
    if proc.wait() != 0:
        raise RuntimeError("DISM couldn't split the Windows image.")


def copy_tree(src_root: str, dst_root: str, skip: set[str], progress, cancel) -> int:
    """Copy all files (without read-only flags) except the relative paths in skip. Returns bytes."""
    files = []
    total = 0
    for root, _dirs, names in os.walk(src_root):
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, src_root).replace("\\", "/").lower()
            if rel in skip:
                continue
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            files.append((p, rel, sz))
            total += sz
    done = 0
    t0 = time.monotonic()
    last = 0.0
    for p, _rel, sz in files:
        dst = os.path.join(dst_root, os.path.relpath(p, src_root))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(p, "rb") as fi, open(dst, "wb") as fo:
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                b = fi.read(CHUNK)
                if not b:
                    break
                fo.write(b)
                done += len(b)
                now = time.monotonic()
                if now - last > 0.2:
                    last = now
                    progress({"phase": "copy", "fraction": done / max(total, 1), "bytes": done,
                              "rate": done / max(now - t0, 1e-6), "current": os.path.basename(p)})
    progress({"phase": "copy", "fraction": 1.0, "bytes": done})
    return done


# --------------------------------------------------------------------------- jobs
@dataclass
class Job:
    image: ImageInfo | None
    drive: UsbDrive
    mode: str                         # iso | dd | format
    scheme: str = "MBR"               # MBR | GPT
    fs: str = "FAT32"
    label: str = ""
    data_partition: str = ""          # "" | exFAT | NTFS
    verify: bool = True
    bad_blocks: bool = False
    unattend_xml: str = ""


def run_job(job: Job, log: Callable[[str], None], progress: Callable[[dict], None], cancel) -> str:
    """Do the whole thing. Returns a short success message. Windows + administrator only."""
    if not IS_WINDOWS:
        raise RuntimeError("Writing USB drives is only possible on Windows.")
    d = job.drive
    if job.bad_blocks:
        log(f"Checking {d.name} for bad blocks — this writes the whole drive twice…")
        clear_disk(d.number)
        tgt = PhysicalDrive(d.number)
        try:
            r = check_bad_blocks(tgt, progress, cancel)
        finally:
            tgt.close()
        if r["bad_blocks"]:
            msg = (f"{r['bad_blocks']} bad block(s) ({fmt_bytes(r['bad_bytes'])}).")
            if r["fake_suspected"]:
                msg += (f" This drive is probably counterfeit: it claims {fmt_bytes(d.size)} but only about "
                        f"{fmt_bytes(r['real_capacity'])} actually keeps data.")
            raise RuntimeError(msg)
        log("No bad blocks found.")

    if job.mode == "dd":
        img = job.image
        assert img is not None
        log(f"Erasing {d.name}…")
        clear_disk(d.number)
        if img.kind == "vhdx" or (img.kind == "vhd" and img.vhd_type != "fixed"):
            log("Attaching the virtual disk read-only…")
            src_num = attach_vhd(img.path)
            try:
                src = PhysicalDrive(src_num, writable=False)

                class _Reader(io.RawIOBase):
                    pos = 0

                    def readable(self):
                        return True

                    def read(self, n=-1):
                        n = min(n if n > 0 else CHUNK, src.size - self.pos)
                        if n <= 0:
                            return b""
                        data = src.read(self.pos, n)
                        self.pos += len(data)
                        return data

                tgt = PhysicalDrive(d.number)
                try:
                    r = write_raw(_Reader(), tgt, None, src.size, job.verify, progress, cancel)
                finally:
                    tgt.close()
                    src.close()
            finally:
                unmount_image(img.path)
        else:
            stream, counter = open_stream(img.path)
            tgt = PhysicalDrive(d.number)
            try:
                log(f"Writing {os.path.basename(img.path)} to {d.name} ({'verifying after' if job.verify else 'no verify'})…")
                r = write_raw(stream, tgt, counter, img.data_size, job.verify, progress, cancel)
            finally:
                tgt.close()
                stream.close()
        update_disk(d.number)
        return f"Wrote {fmt_bytes(r['bytes'])}" + (" and verified it" if r.get("verified") else "") + "."

    # ISO / file-copy mode and plain formatting
    fs = job.fs
    boot_size = None
    if fs.upper() == "FAT32" and d.size > FAT32_MAX_FORMAT + 64 * MiB:
        boot_size = FAT32_MAX_FORMAT
        log("FAT32 partition limited to 32 GB (Windows' formatter limit)"
            + (f"; the rest becomes a {job.data_partition} data partition." if job.data_partition
               else "; the rest is left unallocated."))
    label = job.label or (job.image.label if job.image else "USB")
    log(f"Partitioning {d.name} ({job.scheme}, {fs})…")
    letter = prepare_disk(d.number, job.scheme, fs, label, boot_size,
                          job.data_partition if boot_size else "",
                          active=(job.mode == "iso" and job.scheme == "MBR"))
    dest = f"{letter}:\\"
    log(f"Created {dest}")
    if job.mode == "format":
        return f"Formatted {d.name} as {fs} ({dest})."

    img = job.image
    assert img is not None
    log("Mounting the ISO…")
    src_letter = mount_iso(img.path)
    src = f"{src_letter}:\\"
    try:
        skip: set[str] = set()
        wim = os.path.join(src, "sources", "install.wim")
        esd = os.path.join(src, "sources", "install.esd")
        big_wim = fs.upper() == "FAT32" and os.path.exists(wim) and os.path.getsize(wim) > FAT32_MAX_FILE
        if fs.upper() == "FAT32" and os.path.exists(esd) and os.path.getsize(esd) > FAT32_MAX_FILE:
            raise RuntimeError("install.esd is larger than 4 GB and can't be split. Choose NTFS instead.")
        if fs.upper() == "FAT32":
            for root, _d, names in os.walk(src):
                for n in names:
                    p = os.path.join(root, n)
                    if os.path.getsize(p) > FAT32_MAX_FILE and os.path.normcase(p) != os.path.normcase(wim):
                        raise RuntimeError(f"{n} is larger than 4 GB, which FAT32 can't store. Choose NTFS instead.")
        if big_wim:
            skip.add("sources/install.wim")
        log("Copying files…")
        copy_tree(src, dest, skip, progress, cancel)
        if big_wim:
            log("Splitting install.wim into FAT32-sized parts (DISM)…")
            split_wim(wim, os.path.join(dest, "sources", "install.swm"), log,
                      lambda f: progress({"phase": "split", "fraction": f}))
        if img.os == "windows" and job.scheme == "MBR":
            bs = os.path.join(src, "boot", "bootsect.exe")
            if os.path.exists(bs):
                log("Adding BIOS boot code (bootsect)…")
                r = subprocess.run([bs, "/nt60", f"{letter}:", "/mbr", "/force"], capture_output=True, text=True,
                                   creationflags=CREATE_NO_WINDOW)
                if r.returncode != 0:
                    log("bootsect failed — the stick will still boot on UEFI PCs.")
        if job.unattend_xml:
            with open(os.path.join(dest, "autounattend.xml"), "w", encoding="utf-8") as f:
                f.write(job.unattend_xml)
            log("Added autounattend.xml with your Windows options.")
    finally:
        try:
            unmount_image(img.path)
        except Exception:
            pass
    return f"Done — {dest} is ready to boot."
