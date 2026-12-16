"""Disk usage scanning (WinDirStat-style): one tree of every folder and file under a root.

Two engines produce the same ScanResult:
  * NTFS MFT fast scan  (mft.py)  - whole drives in seconds, needs Administrator mode
  * folder walk                    - any drive or folder, any file system, slower
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict
from typing import Callable

import numpy as np

from .utils import IS_WINDOWS, is_admin


class ScanResult:
    def __init__(self, names: list, parent: np.ndarray, size: np.ndarray, alloc: np.ndarray,
                 mtime: np.ndarray, is_dir: np.ndarray, valid: np.ndarray, root: int, root_path: str,
                 method: str) -> None:
        self.names = names
        self.parent = parent
        self.own_size = size.copy()
        self.is_dir = is_dir
        self.mtime = mtime
        self.root = root
        self.root_path = root_path
        self.method = method
        self.elapsed = 0.0
        self.removed = np.zeros(len(names), bool)
        self._kids_cache: dict[int, np.ndarray] = {}
        self._build(valid, size, alloc)

    # ----------------------------------------------------------------- construction
    def _build(self, valid: np.ndarray, size: np.ndarray, alloc: np.ndarray) -> None:
        n = len(self.names)
        root = self.root
        par = self.parent.copy()
        valid = valid.copy()
        valid[root] = True
        par[root] = -1
        idx = np.nonzero(valid)[0]
        idx = idx[idx != root]
        pv = par[idx]
        ok = (pv >= 0) & (pv < n)
        idx, pv = idx[ok], pv[ok]
        ok = valid[pv] & self.is_dir[pv]
        idx, pv = idx[ok], pv[ok]
        order = np.argsort(pv, kind="stable")
        self._sorted_kids = idx[order]
        sp = pv[order]
        ar = np.arange(n)
        self._kstart = np.searchsorted(sp, ar, "left")
        self._kend = np.searchsorted(sp, ar, "right")

        # breadth-first from the root: reachable nodes + levels (also drops orphans and cycles)
        visited = np.zeros(n, bool)
        visited[root] = True
        levels = []
        frontier = np.array([root])
        while len(frontier):
            s, e = self._kstart[frontier], self._kend[frontier]
            lens = e - s
            if lens.sum() == 0:
                break
            offs = np.repeat(s - np.concatenate(([0], np.cumsum(lens)[:-1])), lens)
            kids = self._sorted_kids[np.arange(lens.sum()) + offs]
            kids = kids[~visited[kids]]
            visited[kids] = True
            levels.append(kids)
            frontier = kids[self.is_dir[kids]]
        self.valid = visited

        files = np.where(visited & ~self.is_dir, 1, 0).astype(np.int64)
        total = np.where(visited & ~self.is_dir, size, 0).astype(np.int64)
        on_disk = np.where(visited & ~self.is_dir, np.where(alloc > 0, alloc, size), 0).astype(np.int64)
        for lvl in reversed(levels):
            p = self.parent[lvl]
            np.add.at(total, p, total[lvl])
            np.add.at(files, p, files[lvl])
            np.add.at(on_disk, p, on_disk[lvl])
        self.size = total
        self.files = files
        self.on_disk = on_disk
        self.count_files = int(files[root])
        self.count_dirs = int((visited & self.is_dir).sum()) - 1

    # ----------------------------------------------------------------- queries
    def children(self, i: int) -> np.ndarray:
        """Children of folder i, largest first."""
        kids = self._kids_cache.get(i)
        if kids is None:
            k = self._sorted_kids[self._kstart[i]: self._kend[i]]
            k = k[self.valid[k] & ~self.removed[k]]
            kids = k[np.argsort(-self.size[k], kind="stable")]
            self._kids_cache[i] = kids
        return kids

    def name(self, i: int) -> str:
        if i == self.root:
            return self.root_path
        return self.names[i] or "?"

    def path(self, i: int) -> str:
        parts = []
        while i != self.root and i >= 0:
            parts.append(self.names[i] or "?")
            i = int(self.parent[i])
        return os.path.join(self.root_path, *reversed(parts))

    def ancestors(self, i: int) -> list[int]:
        out = []
        while i != self.root and i >= 0:
            out.append(i)
            i = int(self.parent[i])
        out.append(self.root)
        return list(reversed(out))

    def lookup(self, path: str) -> int | None:
        """Node for a path inside the scanned root (case-insensitive on Windows)."""
        norm = os.path.normcase if IS_WINDOWS else (lambda s: s)
        root = os.path.abspath(self.root_path)
        p = os.path.abspath(path)
        if norm(p) == norm(root) or norm(p.rstrip("\\/")) == norm(root.rstrip("\\/")):
            return self.root
        rel = os.path.relpath(p, root)
        if rel.startswith(".."):
            return None
        node = self.root
        for part in rel.split(os.sep):
            want = norm(part)
            for k in self._sorted_kids[self._kstart[node]: self._kend[node]]:
                if self.valid[k] and not self.removed[k] and norm(self.names[k] or "") == want:
                    node = int(k)
                    break
            else:
                return None
        return node

    def largest_files(self, limit: int = 500) -> np.ndarray:
        cand = np.nonzero(self.valid & ~self.is_dir & ~self.removed)[0]
        if len(cand) > limit:
            part = np.argpartition(-self.size[cand], limit)[:limit]
            cand = cand[part]
        return cand[np.argsort(-self.size[cand], kind="stable")]

    def extension_stats(self) -> list[tuple[str, int, int]]:
        """[(extension, bytes, files)] largest first. Computed once."""
        if hasattr(self, "_ext"):
            return self._ext
        sizes: dict[str, int] = defaultdict(int)
        counts: dict[str, int] = defaultdict(int)
        names = self.names
        sz = self.size
        for i in np.nonzero(self.valid & ~self.is_dir & ~self.removed)[0].tolist():
            nm = names[i] or ""
            dot = nm.rfind(".")
            ext = nm[dot:].lower() if 0 < dot < len(nm) - 1 and len(nm) - dot <= 12 else "(none)"
            sizes[ext] += int(sz[i])
            counts[ext] += 1
        self._ext = sorted(((e, sizes[e], counts[e]) for e in sizes), key=lambda t: -t[1])
        self._ext_index = {e: k for k, (e, _s, _c) in enumerate(self._ext)}
        return self._ext

    def ext_rank(self, i: int) -> int:
        """Rank of node i's extension (0 = biggest type), used for treemap colours."""
        if not hasattr(self, "_ext_index"):
            self.extension_stats()
        nm = self.names[i] or ""
        dot = nm.rfind(".")
        ext = nm[dot:].lower() if 0 < dot < len(nm) - 1 and len(nm) - dot <= 12 else "(none)"
        return self._ext_index.get(ext, 999)

    def remove(self, i: int) -> None:
        """Forget a deleted item and take its size off every folder above it."""
        if self.removed[i] or i == self.root:
            return
        s, f, d = int(self.size[i]), int(self.files[i]), int(self.on_disk[i])
        self.removed[i] = True
        p = int(self.parent[i])
        while p >= 0:
            self.size[p] -= s
            self.files[p] -= f
            self.on_disk[p] -= d
            self._kids_cache.pop(p, None)
            if p == self.root:
                break
            p = int(self.parent[p])
        if hasattr(self, "_ext"):
            del self._ext


# --------------------------------------------------------------------------- engines
def can_fast_scan(path: str) -> tuple[bool, str]:
    """(possible, reason if not)."""
    if not IS_WINDOWS:
        return False, "The fast scan is Windows-only."
    if not is_admin():
        return False, "The fast scan needs Administrator mode."
    import ctypes
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    buf = ctypes.create_unicode_buffer(32)
    if not ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, buf, 32):
        return False, "Couldn't read the drive's file system."
    if buf.value.upper() != "NTFS":
        return False, f"The fast scan works on NTFS drives; this one is {buf.value}."
    return True, ""


def scan_mft(path: str, source=None, progress=None, cancel=None) -> ScanResult:
    from . import mft
    t0 = time.monotonic()
    own = source is None
    if own:
        source = mft.VolumeSource(os.path.splitdrive(os.path.abspath(path))[0] or path)
    try:
        data = mft.read_mft(source, progress=progress, cancel=cancel)
    finally:
        if own:
            source.close()
    if progress:
        progress({"fraction": 1.0, "text": "Adding up folder sizes…"})
    valid = data.in_use & np.array([n is not None for n in data.names])
    drive_root = (os.path.splitdrive(os.path.abspath(path))[0] + "\\") if IS_WINDOWS else os.sep
    res = ScanResult(data.names, data.parent, data.size, data.alloc, data.mtime, data.is_dir, valid,
                     5, drive_root, "NTFS fast scan (MFT)")
    sub = res.lookup(path)
    if sub is not None and sub != res.root:          # a folder was asked for: re-root on it
        res = ScanResult(data.names, data.parent, data.size, data.alloc, data.mtime, data.is_dir, valid,
                         sub, os.path.abspath(path), "NTFS fast scan (MFT)")
    res.elapsed = time.monotonic() - t0
    return res


def scan_walk(path: str, progress: Callable[[dict], None] | None = None,
              cancel: threading.Event | None = None) -> ScanResult:
    report = progress or (lambda _d: None)
    t0 = time.monotonic()
    root_path = os.path.abspath(path)
    names: list = [root_path]
    parent: list[int] = [-1]
    size: list[int] = [0]
    mtime: list[float] = [0.0]
    is_dir: list[bool] = [True]
    stack = [(root_path, 0)]
    last = 0.0
    while stack:
        if cancel is not None and cancel.is_set():
            raise RuntimeError("Cancelled")
        d, di = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        isd = e.is_dir(follow_symlinks=False)
                        if isd and (e.is_symlink() or getattr(e, "is_junction", lambda: False)()):
                            continue                                  # don't follow links/junctions
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    i = len(names)
                    names.append(e.name)
                    parent.append(di)
                    size.append(0 if isd else st.st_size)
                    mtime.append(st.st_mtime)
                    is_dir.append(isd)
                    if isd:
                        stack.append((e.path, i))
        except OSError:
            continue
        now = time.monotonic()
        if now - last > 0.15:
            last = now
            report({"fraction": None, "text": f"Scanning folders: {len(names):,} items · {d}"})
    report({"fraction": 1.0, "text": "Adding up folder sizes…"})
    n = len(names)
    sz = np.array(size, np.int64)
    res = ScanResult(names, np.array(parent, np.int64), sz, sz.copy(), np.array(mtime, np.float64),
                     np.array(is_dir, bool), np.ones(n, bool), 0, root_path, "Folder scan")
    res.elapsed = time.monotonic() - t0
    return res


def scan(path: str, prefer_fast: bool = True, progress=None, cancel=None) -> ScanResult:
    """Scan a drive or folder, using the MFT fast scan when possible."""
    if prefer_fast:
        ok, _why = can_fast_scan(path)
        if ok:
            try:
                return scan_mft(path, progress=progress, cancel=cancel)
            except Exception as exc:  # noqa: BLE001
                if "Cancelled" in str(exc):
                    raise
                if progress:
                    progress({"fraction": None, "text": f"Fast scan unavailable ({exc}); scanning folders…"})
    return scan_walk(path, progress, cancel)
