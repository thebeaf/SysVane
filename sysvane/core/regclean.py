"""Conservative registry cleaner.

Only flags entries that point at a file or folder that no longer exists on a fixed, present
drive. Never touches COM/CLSID registrations, services, drivers, file-type ProgIDs or anything
under Windows Installer's own product database. Every fix is preceded by a .reg backup that can
be restored from the app (or by double-clicking the file).

Honest note shown in the UI: registry cleaning doesn't make Windows meaningfully faster; it tidies
leftovers (dead startup entries, broken uninstall entries, stale "Open with" items).
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Callable

from .utils import CREATE_NO_WINDOW, IS_WINDOWS, is_admin, shell_execute, split_command


@dataclass
class Issue:
    category: str
    root: str            # "HKLM" | "HKCU"
    key: str             # sub-key path (literal, 64-bit view; 32-bit keys include WOW6432Node)
    value: str | None    # None -> the whole key is removed
    name: str            # friendly label (program name / value name)
    missing: str         # the path that no longer exists
    checked: bool = True
    result: str = ""

    @property
    def location(self) -> str:
        return f"{self.root}\\{self.key}" + (f"  [{self.value}]" if self.value is not None else "")

    @property
    def needs_admin(self) -> bool:
        return self.root == "HKLM"


CATEGORIES = {
    "startup": "Startup entries for missing programs",
    "uninstall": "Uninstall entries for removed programs",
    "apppaths": "App Paths to missing programs",
    "openwith": "“Open with” entries for missing programs",
    "muicache": "Program name cache (MuiCache)",
    "shareddll": "Shared DLL references to missing files",
    "folders": "Installer folder references (advanced)",
}

SHORT = {"startup": "startup", "uninstall": "uninstall", "apppaths": "app path", "openwith": "open-with",
         "muicache": "name cache", "shareddll": "shared DLL", "folders": "installer folder"}

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL32 = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
RUN_KEYS = [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
            ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"),
            ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run")]
APP_PATHS = [("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
             ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\App Paths")]
MUICACHE = r"Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache"
SHARED_DLLS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\SharedDLLs"
INSTALLER_FOLDERS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\Folders"

_DRIVE = re.compile(r"^[A-Za-z]:\\")
_SKIP_PARTS = ("\\windowsapps\\", "\\system32\\config\\")


# --------------------------------------------------------------------------- path helpers
def _exists(path: str) -> bool:
    """True if the path exists *or we can't tell* (access denied etc.) - errs on the safe side."""
    try:
        os.stat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


_fixed_drive_cache: dict[str, bool] = {}


def _on_fixed_present_drive(path: str) -> bool:
    drive = path[:3].upper()
    if drive not in _fixed_drive_cache:
        ok = os.path.exists(drive)
        if ok and IS_WINDOWS:
            import ctypes
            ok = ctypes.windll.kernel32.GetDriveTypeW(drive) == 3      # DRIVE_FIXED
        _fixed_drive_cache[drive] = ok
    return _fixed_drive_cache[drive]


def target_path(command: str, plain: bool = False) -> str | None:
    """Extract the file a command/value points to, or None if it can't be judged safely.
    plain=True: the string is a bare path (may contain spaces), not a command line."""
    if not command:
        return None
    cmd = os.path.expandvars(str(command).strip())
    exe, args = (cmd.strip('"'), "") if plain else split_command(cmd)
    if not exe:
        return None
    low = os.path.basename(exe).lower()
    if low in ("rundll32.exe", "rundll32"):               # check the DLL instead
        dll = args.split(",")[0].strip().strip('"')
        exe = dll
    elif low in ("msiexec.exe", "msiexec", "cmd.exe", "powershell.exe", "wscript.exe", "cscript.exe",
                 "explorer.exe", "regsvr32.exe"):
        return None                                      # system tools; target unclear
    exe = exe.strip().strip('"')
    if "," in exe and exe.lower().split(",")[0].endswith((".exe", ".dll", ".ico")):
        exe = exe.split(",")[0]                           # "file.exe,0" icon refs
    if not _DRIVE.match(exe):
        return None                                      # relative / UNC / bare name -> skip
    if any(p in exe.lower() for p in _SKIP_PARTS):
        return None
    return exe


def _is_missing(path: str | None) -> bool:
    return bool(path) and _on_fixed_present_drive(path) and not _exists(path)


# --------------------------------------------------------------------------- registry access
def _hive(root: str):
    import winreg
    return winreg.HKEY_LOCAL_MACHINE if root == "HKLM" else winreg.HKEY_CURRENT_USER


def _open(root: str, key: str, write: bool = False):
    import winreg
    access = (winreg.KEY_ALL_ACCESS if write else winreg.KEY_READ) | winreg.KEY_WOW64_64KEY
    return winreg.OpenKey(_hive(root), key, 0, access)


def _subkeys(root: str, key: str) -> list[str]:
    import winreg
    out = []
    try:
        with _open(root, key) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return out


def _values(root: str, key: str) -> list[tuple[str, object]]:
    import winreg
    out = []
    try:
        with _open(root, key) as k:
            i = 0
            while True:
                try:
                    name, data, _t = winreg.EnumValue(k, i)
                    out.append((name, data))
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return out


def _get(root: str, key: str, name: str):
    import winreg
    try:
        with _open(root, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


# --------------------------------------------------------------------------- scanners
def _scan_startup() -> list[Issue]:
    out = []
    for root, key in RUN_KEYS:
        for name, data in _values(root, key):
            p = target_path(str(data))
            if _is_missing(p):
                out.append(Issue("startup", root, key, name, name or "(default)", p))
    return out


def _scan_uninstall() -> list[Issue]:
    out = []
    for root, base in (("HKLM", UNINSTALL), ("HKLM", UNINSTALL32), ("HKCU", UNINSTALL)):
        for sub in _subkeys(root, base):
            key = f"{base}\\{sub}"
            name = _get(root, key, "DisplayName")
            unin = _get(root, key, "UninstallString")
            if not name or not unin or _get(root, key, "SystemComponent") == 1:
                continue
            if _get(root, key, "WindowsInstaller") == 1 or "msiexec" in str(unin).lower():
                continue                                  # MSI products are managed by Windows Installer
            p = target_path(str(unin))
            if not _is_missing(p):
                continue
            loc = str(_get(root, key, "InstallLocation") or "").strip().strip('"')
            if loc and _DRIVE.match(loc) and _exists(loc):
                continue                                  # program folder still there - leave it
            out.append(Issue("uninstall", root, key, None, str(name), p))
    return out


def _scan_apppaths() -> list[Issue]:
    out = []
    for root, base in APP_PATHS:
        for sub in _subkeys(root, base):
            key = f"{base}\\{sub}"
            p = target_path(str(_get(root, key, "") or ""))
            if _is_missing(p):
                out.append(Issue("apppaths", root, key, None, sub, p))
    return out


def _scan_openwith() -> list[Issue]:
    out = []
    base = r"Software\Classes\Applications"
    for sub in _subkeys("HKCU", base):
        cmd = _get("HKCU", f"{base}\\{sub}\\shell\\open\\command", "")
        p = target_path(str(cmd or ""))
        if _is_missing(p):
            out.append(Issue("openwith", "HKCU", f"{base}\\{sub}", None, sub, p))
    return out


def _scan_muicache() -> list[Issue]:
    out = []
    for name, _data in _values("HKCU", MUICACHE):
        if not name or name.startswith("@") or "." not in name:
            continue
        path = name.rsplit(".", 1)[0]          # "C:\x\app.exe.FriendlyAppName" -> "C:\x\app.exe"
        p = target_path(path, plain=True)
        if _is_missing(p):
            out.append(Issue("muicache", "HKCU", MUICACHE, name, os.path.basename(p), p))
    return out


def _scan_shareddlls() -> list[Issue]:
    out = []
    for name, _data in _values("HKLM", SHARED_DLLS):
        p = target_path(name, plain=True)
        if _is_missing(p):
            out.append(Issue("shareddll", "HKLM", SHARED_DLLS, name, os.path.basename(p), p))
    return out


def _scan_folders() -> list[Issue]:
    out = []
    for name, _data in _values("HKLM", INSTALLER_FOLDERS):
        path = name.rstrip("\\")
        if _DRIVE.match(path) and _on_fixed_present_drive(path) and not _exists(path):
            out.append(Issue("folders", "HKLM", INSTALLER_FOLDERS, name, os.path.basename(path) or path,
                             path, checked=False))
    return out


SCANNERS: list[tuple[str, Callable[[], list[Issue]]]] = [
    ("startup", _scan_startup), ("uninstall", _scan_uninstall), ("apppaths", _scan_apppaths),
    ("openwith", _scan_openwith), ("muicache", _scan_muicache), ("shareddll", _scan_shareddlls),
    ("folders", _scan_folders),
]


def scan(progress: Callable[[dict], None] | None = None) -> list[Issue]:
    if not IS_WINDOWS:
        return _demo_issues()
    report = progress or (lambda _d: None)
    _fixed_drive_cache.clear()
    issues: list[Issue] = []
    for i, (cat, fn) in enumerate(SCANNERS):
        report({"fraction": i / len(SCANNERS), "text": f"Scanning {CATEGORIES[cat].lower()}…"})
        try:
            issues.extend(fn())
        except Exception as exc:  # noqa: BLE001
            report({"text": f"Skipped {cat}: {exc}"})
    report({"fraction": 1.0, "text": "Scan complete"})
    return issues


# --------------------------------------------------------------------------- backup / fix / restore
def backup_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "SysVane", "RegistryBackups")
    os.makedirs(d, exist_ok=True)
    return d


def list_backups() -> list[tuple[str, float, int]]:
    d = backup_dir()
    out = []
    for f in os.listdir(d):
        if f.lower().endswith(".reg"):
            p = os.path.join(d, f)
            out.append((p, os.path.getmtime(p), os.path.getsize(p)))
    return sorted(out, key=lambda x: x[1], reverse=True)


def backup(issues: list[Issue]) -> str:
    """Export every key that will be touched into one .reg file. Raises if any export fails."""
    keys = []
    for it in issues:
        full = f"{it.root}\\{it.key}"
        if full not in keys:
            keys.append(full)
    path = os.path.join(backup_dir(), time.strftime("registry-backup-%Y%m%d-%H%M%S.reg"))
    parts: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, k in enumerate(keys):
            out = os.path.join(tmp, f"{i}.reg")
            proc = subprocess.run(["reg", "export", k, out, "/y", "/reg:64"], capture_output=True,
                                  text=True, creationflags=CREATE_NO_WINDOW)
            if proc.returncode != 0 or not os.path.exists(out):
                raise RuntimeError(f"Backup of {k} failed: {proc.stderr.strip() or proc.stdout.strip()}")
            with open(out, encoding="utf-16") as f:
                text = f.read()
            if parts:
                text = text.split("\n", 1)[1] if "\n" in text else ""   # drop repeated header
            parts.append(text.rstrip() + "\r\n\r\n")
    with open(path, "w", encoding="utf-16") as f:
        f.write("".join(parts))
    return path


def _delete_tree(root: str, key: str) -> None:
    import winreg
    for sub in _subkeys(root, key):
        _delete_tree(root, f"{key}\\{sub}")
    winreg.DeleteKeyEx(_hive(root), key, winreg.KEY_WOW64_64KEY, 0)


def fix(issues: list[Issue], progress: Callable[[dict], None] | None = None) -> dict:
    """Back up, then remove. Returns {'backup', 'fixed', 'failed', 'skipped_admin'}."""
    import winreg
    report = progress or (lambda _d: None)
    admin = is_admin()
    todo = [i for i in issues if admin or not i.needs_admin]
    skipped = [i for i in issues if i not in todo]
    for it in skipped:
        it.result = "Needs administrator"
    if not todo:
        return {"backup": "", "fixed": 0, "failed": 0, "skipped_admin": len(skipped)}
    report({"fraction": 0.0, "text": "Creating backup…"})
    path = backup(todo)
    fixed = failed = 0
    for n, it in enumerate(todo, 1):
        try:
            if it.value is None:
                _delete_tree(it.root, it.key)
            else:
                with _open(it.root, it.key, write=True) as k:
                    winreg.DeleteValue(k, it.value)
            it.result = "Fixed"
            fixed += 1
        except FileNotFoundError:
            it.result = "Already gone"
            fixed += 1
        except OSError as exc:
            it.result = f"Failed: {exc.strerror or exc}"
            failed += 1
        report({"fraction": n / len(todo), "text": f"Fixed {n} of {len(todo)}"})
    return {"backup": path, "fixed": fixed, "failed": failed, "skipped_admin": len(skipped)}


def restore(path: str) -> bool:
    """Import a backup. HKLM content needs elevation, so reg.exe is launched elevated if needed."""
    if not IS_WINDOWS:
        return False
    if is_admin():
        proc = subprocess.run(["reg", "import", path], capture_output=True, creationflags=CREATE_NO_WINDOW)
        return proc.returncode == 0
    return shell_execute("reg.exe", f'import "{path}"', verb="runas", wait=True)


def _demo_issues() -> list[Issue]:
    return [
        Issue("startup", "HKCU", RUN_KEYS[0][1], "OldUpdater", "OldUpdater", r"C:\Program Files\OldApp\updater.exe"),
        Issue("uninstall", "HKLM", UNINSTALL + r"\{FAKE-1234}", None, "Trial Photo Editor 2019",
              r"C:\Program Files (x86)\PhotoTrial\uninst.exe"),
        Issue("apppaths", "HKLM", APP_PATHS[0][1] + r"\oldtool.exe", None, "oldtool.exe", r"D:\Tools\oldtool.exe"),
        Issue("openwith", "HKCU", r"Software\Classes\Applications\viewer.exe", None, "viewer.exe",
              r"C:\Users\eric\AppData\Local\Viewer\viewer.exe"),
        Issue("muicache", "HKCU", MUICACHE, r"C:\Games\Setup\setup.exe.FriendlyAppName", "setup.exe",
              r"C:\Games\Setup\setup.exe"),
        Issue("shareddll", "HKLM", SHARED_DLLS, r"C:\Program Files\Common Files\Old\old.dll", "old.dll",
              r"C:\Program Files\Common Files\Old\old.dll"),
        Issue("folders", "HKLM", INSTALLER_FOLDERS, "C:\\Program Files\\Removed App\\", "Removed App",
              r"C:\Program Files\Removed App", checked=False),
    ]
