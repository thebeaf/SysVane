"""Background samplers shared by all pages (one poll loop each, many subscribers)."""
from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass

import psutil
from PySide6.QtCore import QObject, QTimer, Signal

from .sensors import Reading, SensorHub
from .tasks import run_async
from .utils import IS_WINDOWS


# --------------------------------------------------------------------------- system stats
@dataclass
class SystemSample:
    cpu: float
    per_cpu: list[float]
    freq_mhz: float | None
    mem_used: int
    mem_total: int
    mem_percent: float
    swap_used: int
    swap_total: int
    disk_read: float      # bytes/s
    disk_write: float
    net_recv: float
    net_sent: float
    uptime: float
    process_count: int


class _Busy:
    """Simple guard so a slow poll never overlaps with the next one."""

    def __init__(self) -> None:
        self.busy = False


class SystemMonitor(QObject):
    sample = Signal(object)

    def __init__(self, interval_ms: int = 1000, parent=None) -> None:
        super().__init__(parent)
        self._prev_disk = psutil.disk_io_counters()
        self._prev_net = psutil.net_io_counters()
        self._prev_t = time.monotonic()
        psutil.cpu_percent(percpu=True)
        self._guard = _Busy()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(interval_ms)

    def set_interval(self, ms: int) -> None:
        self.timer.setInterval(ms)

    def _collect(self) -> SystemSample:
        now = time.monotonic()
        dt = max(now - self._prev_t, 1e-3)
        per = psutil.cpu_percent(percpu=True)
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        d = psutil.disk_io_counters()
        n = psutil.net_io_counters()
        dr = dw = nr = ns = 0.0
        if d and self._prev_disk:
            dr = (d.read_bytes - self._prev_disk.read_bytes) / dt
            dw = (d.write_bytes - self._prev_disk.write_bytes) / dt
        if n and self._prev_net:
            nr = (n.bytes_recv - self._prev_net.bytes_recv) / dt
            ns = (n.bytes_sent - self._prev_net.bytes_sent) / dt
        self._prev_disk, self._prev_net, self._prev_t = d, n, now
        try:
            f = psutil.cpu_freq()
            freq = f.current if f else None
        except Exception:
            freq = None
        return SystemSample(
            cpu=sum(per) / max(len(per), 1), per_cpu=per, freq_mhz=freq,
            mem_used=vm.total - vm.available, mem_total=vm.total, mem_percent=vm.percent,
            swap_used=sw.used, swap_total=sw.total,
            disk_read=max(dr, 0), disk_write=max(dw, 0), net_recv=max(nr, 0), net_sent=max(ns, 0),
            uptime=time.time() - psutil.boot_time(), process_count=len(psutil.pids()),
        )

    def _tick(self) -> None:
        if self._guard.busy:
            return
        self._guard.busy = True

        def done(s):
            self._guard.busy = False
            self.sample.emit(s)

        def fail(_e):
            self._guard.busy = False

        run_async(self._collect, on_result=done, on_error=fail)


# --------------------------------------------------------------------------- processes
@dataclass
class ProcInfo:
    pid: int
    name: str
    cpu: float
    memory: int
    threads: int
    user: str
    status: str
    exe: str
    started: float
    window_title: str = ""
    ppid: int = 0


def visible_window_titles() -> dict[int, str]:
    """pid -> title of its first visible, titled top-level window (Windows only)."""
    if not IS_WINDOWS:
        return {}
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    titles: dict[int, str] = {}
    GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x00000080

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        titles.setdefault(pid.value, buf.value)
        return True

    user32.EnumWindows(cb, 0)
    return titles


def close_windows_of(pid: int) -> int:
    """Politely ask a process's top-level windows to close (like clicking X). Returns count."""
    if not IS_WINDOWS:
        return 0
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    WM_CLOSE = 0x0010
    hits = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lp):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            hits.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    for h in hits:
        user32.PostMessageW(h, WM_CLOSE, 0, 0)
    return len(hits)


class ProcessMonitor(QObject):
    snapshot = Signal(list)

    ATTRS = ["pid", "name", "username", "num_threads", "status", "exe", "create_time", "ppid"]

    def __init__(self, interval_ms: int = 2000, parent=None) -> None:
        super().__init__(parent)
        self._ncpu = psutil.cpu_count() or 1
        self._guard = _Busy()
        self.paused = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(interval_ms)
        QTimer.singleShot(200, self._tick)

    def set_interval(self, ms: int) -> None:
        self.timer.setInterval(ms)

    def _collect(self) -> list[ProcInfo]:
        titles = visible_window_titles()
        out: list[ProcInfo] = []
        for p in psutil.process_iter(self.ATTRS):
            info = p.info
            try:
                cpu = p.cpu_percent(None) / self._ncpu
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                cpu = 0.0
            try:
                mi = p.memory_info()
                mem = getattr(mi, "private", None) or mi.rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                mem = 0
            pid = info["pid"]
            user = info.get("username") or ""
            if "\\" in user:
                user = user.split("\\", 1)[1]
            out.append(ProcInfo(
                pid=pid, name=info.get("name") or f"pid {pid}", cpu=cpu, memory=mem,
                threads=info.get("num_threads") or 0, user=user,
                status=info.get("status") or "", exe=info.get("exe") or "",
                started=info.get("create_time") or 0.0, window_title=titles.get(pid, ""),
                ppid=info.get("ppid") or 0,
            ))
        return out

    def _tick(self) -> None:
        if self._guard.busy or self.paused:
            return
        self._guard.busy = True

        def done(rows):
            self._guard.busy = False
            self.snapshot.emit(rows)

        def fail(_e):
            self._guard.busy = False

        run_async(self._collect, on_result=done, on_error=fail)

    def refresh_now(self) -> None:
        self._tick()


def kill_process(pid: int, tree: bool = False) -> tuple[int, list[str]]:
    """Force-terminate a process (and optionally its children). Returns (killed, errors)."""
    errors: list[str] = []
    killed = 0
    try:
        root = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return 0, [f"PID {pid} already exited"]
    targets = []
    if tree:
        try:
            targets = root.children(recursive=True)
        except psutil.Error:
            targets = []
    targets.append(root)
    for p in targets:
        try:
            p.kill()
            killed += 1
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            errors.append(f"Access denied: {p.pid} — try running SysVane as administrator")
        except psutil.Error as exc:
            errors.append(f"{p.pid}: {exc}")
    return killed, errors


PRIORITIES = []
if IS_WINDOWS:
    PRIORITIES = [
        ("Realtime", psutil.REALTIME_PRIORITY_CLASS),
        ("High", psutil.HIGH_PRIORITY_CLASS),
        ("Above normal", psutil.ABOVE_NORMAL_PRIORITY_CLASS),
        ("Normal", psutil.NORMAL_PRIORITY_CLASS),
        ("Below normal", psutil.BELOW_NORMAL_PRIORITY_CLASS),
        ("Low", psutil.IDLE_PRIORITY_CLASS),
    ]
else:
    PRIORITIES = [("High", -10), ("Normal", 0), ("Low", 10)]


# --------------------------------------------------------------------------- sensors
class SensorMonitor(QObject):
    readings = Signal(list)

    def __init__(self, interval_ms: int = 2000, parent=None) -> None:
        super().__init__(parent)
        self.hub = SensorHub()
        self._guard = _Busy()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(interval_ms)
        QTimer.singleShot(300, self._tick)

    def set_interval(self, ms: int) -> None:
        self.timer.setInterval(max(ms, 1000))

    def _tick(self) -> None:
        if self._guard.busy:
            return
        self._guard.busy = True

        def done(rows: list[Reading]):
            self._guard.busy = False
            self.readings.emit(rows)

        def fail(_e):
            self._guard.busy = False

        run_async(self.hub.read, on_result=done, on_error=fail)

    def shutdown(self) -> None:
        self.timer.stop()
        self.hub.close()
