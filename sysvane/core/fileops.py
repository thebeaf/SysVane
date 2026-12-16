"""File operations for the dual-pane file manager: copy, move, delete, folder sizes.

All long operations run on worker threads, report progress through a callback, and can be
cancelled with a threading.Event. Nothing here imports Qt.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import stat
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .utils import IS_WINDOWS

CHUNK = 4 * 1024 * 1024


class Cancelled(Exception):
    pass


@dataclass
class OpResult:
    done: int = 0                     # top-level items completed
    bytes: int = 0
    files: int = 0
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False


# --------------------------------------------------------------------------- helpers
def is_link_or_junction(path: str) -> bool:
    if os.path.islink(path):
        return True
    isj = getattr(os.path, "isjunction", None)
    return bool(isj and isj(path))


def tree_size(path: str, cancel: threading.Event | None = None) -> tuple[int, int]:
    """(bytes, files) for a file or folder. Doesn't follow links/junctions."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size, 1
    total = files = 0
    stack = [path]
    while stack:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not is_link_or_junction(e.path):
                                stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


def unique_name(dest_dir: str, name: str) -> str:
    """'file.txt' -> 'file (2).txt' if taken."""
    base, ext = os.path.splitext(name)
    if os.path.isdir(os.path.join(dest_dir, name)):
        base, ext = name, ""
    n = 2
    while True:
        cand = f"{base} ({n}){ext}"
        if not os.path.exists(os.path.join(dest_dir, cand)):
            return cand
        n += 1


def conflicts(sources: list[str], dest_dir: str) -> list[str]:
    return [os.path.basename(s.rstrip("\\/")) for s in sources
            if os.path.exists(os.path.join(dest_dir, os.path.basename(s.rstrip("\\/"))))
            and os.path.normcase(os.path.dirname(os.path.abspath(s))) != os.path.normcase(os.path.abspath(dest_dir))]


def _inside(child: str, parent: str) -> bool:
    c = os.path.normcase(os.path.abspath(child))
    p = os.path.normcase(os.path.abspath(parent))
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def same_volume(a: str, b: str) -> bool:
    if IS_WINDOWS:
        return os.path.splitdrive(os.path.abspath(a))[0].lower() == os.path.splitdrive(os.path.abspath(b))[0].lower()
    try:
        return os.stat(a).st_dev == os.stat(os.path.dirname(os.path.abspath(b)) if not os.path.exists(b) else b).st_dev
    except OSError:
        return False


# --------------------------------------------------------------------------- copy / move
class _Progress:
    def __init__(self, total_bytes: int, total_files: int, report: Callable[[dict], None],
                 cancel: threading.Event) -> None:
        self.total_bytes, self.total_files = max(total_bytes, 1), max(total_files, 1)
        self.bytes = self.files = 0
        self.report, self.cancel = report, cancel
        self.current = ""
        self._last = 0.0
        self.t0 = time.monotonic()

    def tick(self, nbytes: int = 0, file_done: bool = False, force: bool = False) -> None:
        if self.cancel.is_set():
            raise Cancelled()
        self.bytes += nbytes
        if file_done:
            self.files += 1
        now = time.monotonic()
        if force or now - self._last > 0.1:
            self._last = now
            el = max(now - self.t0, 1e-6)
            self.report({"fraction": min(self.bytes / self.total_bytes, 1.0), "bytes": self.bytes,
                         "total": self.total_bytes, "files": self.files, "total_files": self.total_files,
                         "current": self.current, "rate": self.bytes / el})


def _copy_file(src: str, dst: str, prog: _Progress) -> None:
    prog.current = src
    tmp_ok = False
    try:
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            tmp_ok = True
            while True:
                buf = fi.read(CHUNK)
                if not buf:
                    break
                fo.write(buf)
                prog.tick(len(buf))
        shutil.copystat(src, dst, follow_symlinks=False)
    except Cancelled:
        if tmp_ok:
            try:
                os.remove(dst)            # don't leave a half-copied file behind
            except OSError:
                pass
        raise
    prog.tick(file_done=True)


def _copy_tree(src: str, dst: str, prog: _Progress, policy: str, res: OpResult) -> None:
    os.makedirs(dst, exist_ok=True)
    with os.scandir(src) as it:
        entries = list(it)
    for e in entries:
        s, d = e.path, os.path.join(dst, e.name)
        try:
            if e.is_dir(follow_symlinks=False) and not is_link_or_junction(s):
                _copy_tree(s, d, prog, policy, res)
            else:
                if os.path.exists(d) and policy == "skip":
                    res.skipped.append(d)
                    prog.tick(e.stat(follow_symlinks=False).st_size, file_done=True)
                    continue
                _copy_file(s, d, prog)
        except Cancelled:
            raise
        except OSError as exc:
            res.errors.append(f"{s}: {exc.strerror or exc}")
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def _remove(path: str) -> None:
    def onerror(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)    # clear read-only and retry
            func(p)
        except OSError:
            raise
    if os.path.isdir(path) and not is_link_or_junction(path):
        import sys
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=onerror)
        else:
            shutil.rmtree(path, onerror=onerror)
    else:
        try:
            os.remove(path)
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)


def transfer(sources: list[str], dest_dir: str, move: bool = False, policy: str = "replace",
             progress: Callable[[dict], None] | None = None,
             cancel: threading.Event | None = None) -> OpResult:
    """Copy or move sources into dest_dir.
    policy for existing names: 'replace' (folders merge) | 'skip' | 'rename' (keep both)."""
    report = progress or (lambda _d: None)
    cancel = cancel or threading.Event()
    res = OpResult()
    dest_dir = os.path.abspath(dest_dir)
    report({"fraction": 0.0, "current": "Counting files…", "bytes": 0, "total": 0, "files": 0,
            "total_files": 0, "rate": 0})

    plan: list[tuple[str, str]] = []
    for s in sources:
        s = os.path.abspath(s)
        name = os.path.basename(s.rstrip("\\/"))
        if os.path.isdir(s) and _inside(dest_dir, s):
            res.errors.append(f"Can't {'move' if move else 'copy'} “{name}” into itself.")
            continue
        if os.path.normcase(os.path.dirname(s)) == os.path.normcase(dest_dir):
            if move:
                res.skipped.append(s)        # moving onto itself: nothing to do
                continue
            plan.append((s, os.path.join(dest_dir, unique_name(dest_dir, name))))   # copy here = duplicate
            continue
        d = os.path.join(dest_dir, name)
        if os.path.exists(d):
            if policy == "skip":
                res.skipped.append(s)
                continue
            if policy == "rename":
                d = os.path.join(dest_dir, unique_name(dest_dir, name))
        plan.append((s, d))

    # fast path: moves within one drive are renames
    if move:
        remaining = []
        for s, d in plan:
            if same_volume(s, dest_dir) and not os.path.exists(d):
                try:
                    os.rename(s, d)
                    res.done += 1
                    continue
                except OSError:
                    pass
            remaining.append((s, d))
        plan = remaining

    try:
        total_b = total_f = 0
        for s, _d in plan:
            b, f = tree_size(s, cancel)
            total_b += b
            total_f += f
        prog = _Progress(total_b, total_f, report, cancel)
        for s, d in plan:
            errs_before = len(res.errors)
            try:
                if os.path.isdir(s) and not is_link_or_junction(s):
                    if os.path.isfile(d):
                        _remove(d)
                    _copy_tree(s, d, prog, policy, res)
                else:
                    if os.path.isdir(d) and not is_link_or_junction(d):
                        _remove(d)
                    _copy_file(s, d, prog)
                if move and len(res.errors) == errs_before:
                    _remove(s)             # only delete the source if every file copied
                res.done += 1
            except Cancelled:
                raise
            except OSError as exc:
                res.errors.append(f"{s}: {exc.strerror or exc}")
        prog.tick(force=True)
        res.bytes, res.files = prog.bytes, prog.files
    except Cancelled:
        res.cancelled = True
    return res


# --------------------------------------------------------------------------- delete
def recycle(paths: list[str]) -> tuple[bool, str]:
    """Send to the Recycle Bin (Windows). Returns (ok, message)."""
    if not IS_WINDOWS:
        return False, "Recycle Bin is only available on Windows"
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE = 3
    FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_NOERRORUI, FOF_SILENT = 0x40, 0x10, 0x400, 0x4
    buf = ctypes.create_unicode_buffer("\0".join(os.path.abspath(p) for p in paths) + "\0\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_void_p)
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        return False, f"Windows couldn't delete some items (code 0x{rc & 0xFFFFFFFF:X})."
    if op.fAnyOperationsAborted:
        return False, "Delete was cancelled."
    return True, ""


def delete_permanently(paths: list[str], progress: Callable[[dict], None] | None = None,
                       cancel: threading.Event | None = None) -> OpResult:
    report = progress or (lambda _d: None)
    res = OpResult()
    for i, p in enumerate(paths):
        if cancel is not None and cancel.is_set():
            res.cancelled = True
            break
        report({"fraction": i / max(len(paths), 1), "current": p})
        try:
            _remove(p)
            res.done += 1
        except OSError as exc:
            res.errors.append(f"{p}: {exc.strerror or exc}")
    return res


def delete(paths: list[str], permanent: bool = False, progress=None, cancel=None) -> OpResult:
    if not permanent and IS_WINDOWS:
        ok, msg = recycle(paths)
        res = OpResult(done=len(paths) if ok else 0)
        if not ok:
            res.errors.append(msg)
        return res
    return delete_permanently(paths, progress, cancel)


# --------------------------------------------------------------------------- misc
def folder_sizes(paths: list[str], progress: Callable[[dict], None] | None = None,
                 cancel: threading.Event | None = None) -> dict[str, int]:
    """Size every folder in paths; progress gets {'path', 'size'} as each one finishes."""
    report = progress or (lambda _d: None)
    out: dict[str, int] = {}
    for p in paths:
        try:
            size, _f = tree_size(p, cancel)
        except Cancelled:
            break
        out[p] = size
        report({"path": p, "size": size})
    return out


def free_space(path: str) -> tuple[int, int] | None:
    try:
        u = shutil.disk_usage(path)
        return u.free, u.total
    except OSError:
        return None


def drives() -> list[str]:
    if IS_WINDOWS:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]
    return ["/"]


def drive_label(root: str) -> str:
    if not IS_WINDOWS:
        return root
    buf = ctypes.create_unicode_buffer(261)
    if ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0):
        return buf.value
    return ""


def open_with_dialog(path: str) -> None:
    if IS_WINDOWS:
        import subprocess
        subprocess.Popen(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", path])


def show_properties(path: str) -> bool:
    """Windows' own Properties dialog for a file or folder."""
    if not IS_WINDOWS:
        return False
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x0000000C            # SEE_MASK_INVOKEIDLIST
    info.lpVerb = "properties"
    info.lpFile = path
    info.nShow = 1
    return bool(ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)))
