"""Drives, physical disk health, and an unbuffered disk benchmark."""
from __future__ import annotations

import mmap
import os
import random
import time
from dataclasses import dataclass, field
from typing import Callable

import psutil

from .utils import IS_WINDOWS, as_list, powershell_json


# --------------------------------------------------------------------------- volumes
@dataclass
class Volume:
    mount: str
    label: str
    fstype: str
    total: int
    used: int
    free: int
    percent: float


def list_volumes() -> list[Volume]:
    vols = []
    for p in psutil.disk_partitions(all=False):
        if IS_WINDOWS and ("cdrom" in p.opts or not p.fstype):
            continue
        if not IS_WINDOWS and (p.mountpoint.startswith(("/snap", "/boot/efi")) or p.fstype in ("squashfs", "overlay")):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except (PermissionError, OSError):
            continue
        vols.append(Volume(p.mountpoint, _volume_label(p.mountpoint), p.fstype, u.total, u.used, u.free, u.percent))
    if not vols and not IS_WINDOWS:   # containers: fall back to /
        u = psutil.disk_usage("/")
        vols.append(Volume("/", "root", "", u.total, u.used, u.free, u.percent))
    return vols


def _volume_label(mount: str) -> str:
    if not IS_WINDOWS:
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(mount, buf, 261, None, None, None, None, 0)
    return buf.value if ok else ""


# --------------------------------------------------------------------------- physical disks
@dataclass
class PhysicalDisk:
    name: str
    media: str
    bus: str
    size: int
    health: str
    temperature: float | None
    wear: float | None
    power_on_hours: int | None


DISK_SCRIPT = r"""
@(Get-PhysicalDisk | Sort-Object DeviceId | ForEach-Object {
  $r = $null; try { $r = $_ | Get-StorageReliabilityCounter -ErrorAction Stop } catch {}
  [pscustomobject]@{
    Name = $_.FriendlyName; Media = [string]$_.MediaType; Bus = [string]$_.BusType; Size = $_.Size
    Health = [string]$_.HealthStatus; Temp = $r.Temperature; Wear = $r.Wear; Hours = $r.PowerOnHours
  }
}) | ConvertTo-Json -Depth 3 -Compress
"""


def list_physical_disks() -> list[PhysicalDisk]:
    if not IS_WINDOWS:
        return []
    out = []
    for d in as_list(powershell_json(DISK_SCRIPT, timeout=60)):
        temp = d.get("Temp")
        out.append(PhysicalDisk(
            d.get("Name") or "Disk", d.get("Media") or "", d.get("Bus") or "", int(d.get("Size") or 0),
            d.get("Health") or "", float(temp) if temp else None,
            float(d["Wear"]) if d.get("Wear") is not None else None,
            int(d["Hours"]) if d.get("Hours") is not None else None))
    return out


# --------------------------------------------------------------------------- benchmark
@dataclass
class BenchResult:
    test: str
    mb_s: float
    iops: float = 0.0


@dataclass
class BenchConfig:
    folder: str
    size_mb: int = 1024
    random_seconds: float = 5.0
    tests: list[str] = field(default_factory=lambda: ["seq_write", "seq_read", "rnd_read", "rnd_write"])


TEST_NAMES = {
    "seq_write": "Sequential write (1 MiB)",
    "seq_read": "Sequential read (1 MiB)",
    "rnd_read": "Random read (4 KiB, QD1)",
    "rnd_write": "Random write (4 KiB, QD1)",
}

SEQ_BLOCK = 1024 * 1024
RND_BLOCK = 4096


class _WinRawFile:
    """CreateFile with FILE_FLAG_NO_BUFFERING | WRITE_THROUGH, positioned sync I/O."""

    def __init__(self, path: str, size: int) -> None:
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes
        k32 = ctypes.windll.kernel32
        self.k32 = k32
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.VirtualAlloc.restype = ctypes.c_void_p
        k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
        k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
        k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.WriteFile.argtypes = k32.ReadFile.argtypes
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class OVERLAPPED(ctypes.Structure):
            _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                        ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                        ("hEvent", wintypes.HANDLE)]
        self.OVERLAPPED = OVERLAPPED
        GENERIC_RW = 0x80000000 | 0x40000000
        CREATE_ALWAYS = 2
        FLAGS = 0x20000000 | 0x80000000 | 0x04000000   # NO_BUFFERING | WRITE_THROUGH | DELETE_ON_CLOSE
        h = k32.CreateFileW(path, GENERIC_RW, 0, None, CREATE_ALWAYS, FLAGS, None)
        if h in (None, wintypes.HANDLE(-1).value):
            raise OSError(ctypes.get_last_error() or ctypes.GetLastError(), f"Cannot create {path}")
        self.h = h
        self.buf = k32.VirtualAlloc(None, SEQ_BLOCK, 0x3000, 0x04)   # MEM_COMMIT|RESERVE, RW
        ctypes.memmove(self.buf, os.urandom(SEQ_BLOCK), SEQ_BLOCK)
        self.done = wintypes.DWORD()

    def _ov(self, offset: int):
        ov = self.OVERLAPPED()
        ov.Offset = offset & 0xFFFFFFFF
        ov.OffsetHigh = offset >> 32
        return ov

    def write(self, offset: int, n: int) -> None:
        ov = self._ov(offset)
        if not self.k32.WriteFile(self.h, self.buf, n, self.ct.byref(self.done), self.ct.byref(ov)):
            raise OSError(self.ct.GetLastError(), "WriteFile failed")

    def read(self, offset: int, n: int) -> None:
        ov = self._ov(offset)
        if not self.k32.ReadFile(self.h, self.buf, n, self.ct.byref(self.done), self.ct.byref(ov)):
            raise OSError(self.ct.GetLastError(), "ReadFile failed")

    def close(self) -> None:
        self.k32.CloseHandle(self.h)
        self.k32.VirtualFree(self.buf, 0, 0x8000)


class _PosixRawFile:
    """O_DIRECT where the filesystem supports it (dev/testing on Linux)."""

    def __init__(self, path: str, size: int) -> None:
        self.path = path
        flags = os.O_RDWR | os.O_CREAT | os.O_TRUNC
        self.direct = False
        try:
            self.fd = os.open(path, flags | getattr(os, "O_DIRECT", 0))
            self.direct = hasattr(os, "O_DIRECT")
        except OSError:
            self.fd = os.open(path, flags)
        self.buf = mmap.mmap(-1, SEQ_BLOCK)   # page aligned
        self.buf.write(os.urandom(SEQ_BLOCK))
        self.view = memoryview(self.buf)

    def write(self, offset: int, n: int) -> None:
        try:
            os.pwrite(self.fd, self.view[:n], offset)
        except OSError:
            if not self.direct:
                raise
            self._drop_direct()
            os.pwrite(self.fd, self.view[:n], offset)
        if not self.direct:
            os.fsync(self.fd)

    def read(self, offset: int, n: int) -> None:
        os.preadv(self.fd, [self.view[:n]], offset)

    def _drop_direct(self) -> None:
        os.close(self.fd)
        self.fd = os.open(self.path, os.O_RDWR)
        self.direct = False

    def close(self) -> None:
        os.close(self.fd)
        self.view.release()
        self.buf.close()
        try:
            os.remove(self.path)
        except OSError:
            pass


def run_benchmark(cfg: BenchConfig, progress: Callable[[dict], None] | None = None) -> list[BenchResult]:
    """Runs the selected tests. progress() receives dicts: {'test', 'fraction', 'mb_s'} and
    {'result': BenchResult}. Runs on a worker thread."""
    size = max(cfg.size_mb, 64) * 1024 * 1024
    free = psutil.disk_usage(cfg.folder).free
    if free < size + 256 * 1024 * 1024:
        raise RuntimeError(f"Not enough free space on this drive for a {cfg.size_mb} MB test file.")
    path = os.path.join(cfg.folder, f"sysvane_bench_{os.getpid()}.tmp")
    f = _WinRawFile(path, size) if IS_WINDOWS else _PosixRawFile(path, size)
    report = progress or (lambda _d: None)
    results: list[BenchResult] = []
    blocks = size // SEQ_BLOCK
    rnd_slots = size // RND_BLOCK
    try:
        # the file must exist with data before reads/random tests: seq write always runs first
        order = ["seq_write"] + [t for t in cfg.tests if t != "seq_write"]
        for test in order:
            t0 = time.perf_counter()
            last = t0
            done_bytes = 0
            ops = 0
            if test in ("seq_write", "seq_read"):
                op = f.write if test == "seq_write" else f.read
                for b in range(blocks):
                    op(b * SEQ_BLOCK, SEQ_BLOCK)
                    done_bytes += SEQ_BLOCK
                    now = time.perf_counter()
                    if now - last > 0.15:
                        last = now
                        report({"test": test, "fraction": (b + 1) / blocks,
                                "mb_s": done_bytes / (now - t0) / 1e6})
            else:
                op = f.read if test == "rnd_read" else f.write
                rng = random.Random(42)
                deadline = t0 + cfg.random_seconds
                while True:
                    op(rng.randrange(rnd_slots) * RND_BLOCK, RND_BLOCK)
                    ops += 1
                    if ops % 64 == 0:
                        now = time.perf_counter()
                        if now >= deadline:
                            break
                        if now - last > 0.15:
                            last = now
                            report({"test": test, "fraction": (now - t0) / cfg.random_seconds,
                                    "mb_s": ops * RND_BLOCK / (now - t0) / 1e6})
                done_bytes = ops * RND_BLOCK
            elapsed = max(time.perf_counter() - t0, 1e-6)
            if test in cfg.tests:
                r = BenchResult(test, done_bytes / elapsed / 1e6, ops / elapsed if ops else 0.0)
                results.append(r)
                report({"result": r})
    finally:
        f.close()
    return results


def default_bench_folder(mount: str) -> str:
    """Where to put the test file for a given volume (system drive root needs admin, so use TEMP)."""
    if IS_WINDOWS:
        temp = os.environ.get("TEMP", "")
        if temp and os.path.splitdrive(temp)[0].upper() == os.path.splitdrive(mount)[0].upper():
            return temp
        return mount
    import tempfile
    t = tempfile.gettempdir()
    return t if mount == "/" else mount
