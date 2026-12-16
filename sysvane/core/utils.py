"""Shared helpers: platform checks, elevation, PowerShell, formatting, shell execution."""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from typing import Any

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

APP_NAME = "SysVane"
APP_VERSION = "0.7.0"
OLD_APP_NAME = "SysDeck"     # the name before v0.7 — settings and data are carried over once


def migrate_from_old_name() -> None:
    """First run after the rename: move %LOCALAPPDATA%\\SysDeck (tokens, registry backups...) over."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return
    old, new = os.path.join(base, OLD_APP_NAME), os.path.join(base, APP_NAME)
    if os.path.isdir(old) and not os.path.exists(new):
        try:
            os.rename(old, new)
        except OSError:
            import shutil
            try:
                shutil.copytree(old, new)
            except OSError:
                pass


# --------------------------------------------------------------------------- paths
def app_root() -> str:
    """Folder that holds the app (works both from source and from a PyInstaller build)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def vendor_dir(*parts: str) -> str:
    candidates = [os.path.join(app_root(), "vendor", *parts)]
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), "vendor", *parts))
    for c in candidates:
        if os.path.exists(c):
            return c
    return candidates[0]


# --------------------------------------------------------------------------- elevation
def is_admin() -> bool:
    try:
        if IS_WINDOWS:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except Exception:
        return False


def _launch_command(extra: list[str] | None = None) -> tuple[str, str]:
    """(executable, parameters) that start this app again."""
    args = [a for a in sys.argv[1:] if a not in ("--no-elevate",)] + (extra or [])
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(args)
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")   # no console window
    if os.path.exists(pyw):
        exe = pyw
    return exe, subprocess.list2cmdline([os.path.join(app_root(), "main.py"), *args])


def relaunch_as_admin() -> bool:
    """Start a new elevated copy of the app. Returns True if the UAC prompt was accepted."""
    if not IS_WINDOWS:
        return False
    exe, params = _launch_command()
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, app_root(), 1)
    return rc > 32


def relaunch_as_user() -> bool:
    """From an elevated copy, start a normal (non-admin) copy of the app.

    An elevated process can't simply drop its rights, so we ask Explorer - which runs as the
    signed-in user without elevation - to open a shortcut to SysVane. Falls back to
    `runas /trustlevel:0x20000` (basic user token)."""
    if not IS_WINDOWS:
        return False
    import tempfile
    exe, params = _launch_command(["--no-elevate"])
    try:
        import pythoncom  # type: ignore
        from win32com.shell import shell  # type: ignore
        pythoncom.CoInitialize()
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                          shell.IID_IShellLink)
        link.SetPath(exe)
        link.SetArguments(params)
        link.SetWorkingDirectory(app_root())
        path = os.path.join(tempfile.gettempdir(), "SysVane (user mode).lnk")
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(path, 0)
        subprocess.Popen(["explorer.exe", path], creationflags=CREATE_NO_WINDOW)
        return True
    except Exception:
        try:
            subprocess.Popen(["runas", "/trustlevel:0x20000", f'"{exe}" {params}'],
                             creationflags=CREATE_NO_WINDOW)
            return True
        except Exception:
            return False


# --------------------------------------------------------------------------- processes
def run(cmd: list[str], timeout: float | None = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def powershell(script: str, timeout: float | None = 180) -> str:
    if not IS_WINDOWS:
        raise RuntimeError("PowerShell features are only available on Windows.")
    prefix = (
        "$ProgressPreference='SilentlyContinue';"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
    )
    proc = run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", prefix + script],
        timeout=timeout,
    )
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or f"PowerShell exited with code {proc.returncode}")
    return proc.stdout


def powershell_json(script: str, timeout: float | None = 180) -> Any:
    out = powershell(script, timeout=timeout).strip()
    if not out:
        return None
    return json.loads(out)


def as_list(value: Any) -> list:
    """PowerShell's ConvertTo-Json turns 1-item arrays into a bare object; undo that."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


# --------------------------------------------------------------------------- shell
def split_command(cmd: str) -> tuple[str, str]:
    """Split a Windows command line (e.g. an UninstallString) into (executable, arguments)."""
    cmd = cmd.strip()
    if not cmd:
        return "", ""
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        if end > 0:
            return cmd[1:end], cmd[end + 1:].strip()
    m = re.search(r"\.(exe|cmd|bat|com)\b", cmd, re.IGNORECASE)
    if m:
        return cmd[: m.end()].strip(), cmd[m.end():].strip()
    parts = cmd.split(" ", 1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def shell_execute(file: str, params: str = "", verb: str = "open", wait: bool = False,
                  directory: str | None = None) -> bool:
    """ShellExecuteEx wrapper. Handles UAC prompts. Optionally waits for the process to exit.
    Returns False if launch failed or the user cancelled the UAC prompt."""
    if not IS_WINDOWS:
        return False
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
        ]

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SEE_MASK_NOASYNC = 0x00000100
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb = verb
    info.lpFile = file
    info.lpParameters = params or None
    info.lpDirectory = directory
    info.nShow = 1
    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return False
    if info.hProcess:
        if wait:
            ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        ctypes.windll.kernel32.CloseHandle(info.hProcess)
    return True


def reveal_in_explorer(path: str) -> None:
    if not path:
        return
    if IS_WINDOWS:
        if os.path.isfile(path):
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
        elif os.path.isdir(path):
            os.startfile(path)  # type: ignore[attr-defined]
    else:
        target = path if os.path.isdir(path) else os.path.dirname(path)
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", target])


def open_url(url: str) -> None:
    if IS_WINDOWS and url.startswith("ms-settings:"):
        os.startfile(url)  # type: ignore[attr-defined]
    else:
        webbrowser.open(url)


# --------------------------------------------------------------------------- formatting
def fmt_bytes(n: float | int | None, precision: int = 1) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1024 or unit == "PB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.{precision}f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def fmt_rate(n: float | None) -> str:
    return "—" if n is None else fmt_bytes(n) + "/s"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def fmt_temp(celsius: float | None, unit: str = "C") -> str:
    if celsius is None:
        return "—"
    if unit == "F":
        return f"{celsius * 9 / 5 + 32:.0f} °F"
    return f"{celsius:.0f} °C"
