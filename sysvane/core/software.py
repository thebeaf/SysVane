"""Installed programs (from the registry's Uninstall keys) and uninstalling them."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .utils import IS_WINDOWS, shell_execute, split_command

UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"


@dataclass
class Program:
    name: str
    version: str
    publisher: str
    install_date: str         # YYYY-MM-DD or ""
    size: int                 # bytes (0 if unknown)
    uninstall: str
    quiet_uninstall: str
    location: str
    icon: str
    scope: str                # "All users (64-bit)" etc.
    key: str                  # registry path, for reference

    @property
    def can_uninstall(self) -> bool:
        return bool(self.uninstall or self.quiet_uninstall)


def _val(key, name, default=None):
    import winreg
    try:
        return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return default


def _fmt_date(raw) -> str:
    raw = str(raw or "").strip()
    for fmt in ("%Y%m%d", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def list_programs() -> list[Program]:
    if not IS_WINDOWS:
        return _demo_programs()
    import winreg
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, "All users (64-bit)", "HKLM"),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, "All users (32-bit)", "HKLM\\WOW6432Node"),
        (winreg.HKEY_CURRENT_USER, 0, "Current user", "HKCU"),
    ]
    seen: set[tuple[str, str]] = set()
    programs: list[Program] = []
    for hive, view, scope, label in roots:
        try:
            root = winreg.OpenKey(hive, UNINSTALL_KEY, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    k = winreg.OpenKey(root, sub, 0, winreg.KEY_READ | view)
                except OSError:
                    continue
                with k:
                    name = _val(k, "DisplayName")
                    if not name:
                        continue
                    if _val(k, "SystemComponent", 0) == 1:
                        continue
                    if _val(k, "ParentKeyName") or str(_val(k, "ReleaseType", "")).lower() in (
                            "update", "hotfix", "security update", "service pack"):
                        continue
                    version = str(_val(k, "DisplayVersion", "") or "")
                    dedupe = (str(name).lower(), version)
                    if dedupe in seen:
                        continue
                    seen.add(dedupe)
                    size_kb = _val(k, "EstimatedSize", 0) or 0
                    programs.append(Program(
                        name=str(name), version=version,
                        publisher=str(_val(k, "Publisher", "") or ""),
                        install_date=_fmt_date(_val(k, "InstallDate")),
                        size=int(size_kb) * 1024 if isinstance(size_kb, int) else 0,
                        uninstall=str(_val(k, "UninstallString", "") or ""),
                        quiet_uninstall=str(_val(k, "QuietUninstallString", "") or ""),
                        location=str(_val(k, "InstallLocation", "") or ""),
                        icon=str(_val(k, "DisplayIcon", "") or ""),
                        scope=scope, key=f"{label}\\{UNINSTALL_KEY}\\{sub}",
                    ))
    programs.sort(key=lambda p: p.name.lower())
    return programs


_MSI_GUID = re.compile(r"msiexec(\.exe)?.*?(\{[0-9A-F-]{36}\})", re.IGNORECASE)


def build_uninstall_command(p: Program, quiet: bool = False) -> tuple[str, str]:
    """Return (executable, arguments) for uninstalling a program."""
    cmd = p.quiet_uninstall if (quiet and p.quiet_uninstall) else p.uninstall
    m = _MSI_GUID.search(cmd or "")
    if m:
        args = f"/x {m.group(2)}"
        if quiet:
            args += " /qb"   # basic UI with progress, no prompts
        return "msiexec.exe", args
    return split_command(cmd)


def uninstall(p: Program, quiet: bool = False) -> bool:
    """Launch the program's uninstaller and wait for it. False if it couldn't start or UAC was declined."""
    exe, args = build_uninstall_command(p, quiet)
    if not exe:
        raise RuntimeError("This program has no uninstall command registered.")
    return shell_execute(exe, args, wait=True)


def _demo_programs() -> list[Program]:
    """Sample data so the page renders when developing on non-Windows systems."""
    demo = [
        ("7-Zip 24.08 (x64)", "24.08", "Igor Pavlov", "2026-03-02", 5_800_000),
        ("Google Chrome", "131.0.6778.86", "Google LLC", "2026-11-28", 0),
        ("Microsoft Visual C++ 2015-2022 Redistributable (x64)", "14.42.34433", "Microsoft Corporation", "2026-10-05", 20_500_000),
        ("Notepad++ (64-bit x64)", "8.7.1", "Notepad++ Team", "2026-09-14", 15_100_000),
        ("Steam", "2.10.91.91", "Valve Corporation", "2025-12-20", 0),
        ("VLC media player", "3.0.21", "VideoLAN", "2026-06-11", 170_000_000),
        ("Python 3.13.1 (64-bit)", "3.13.1150.0", "Python Software Foundation", "2026-12-01", 110_000_000),
    ]
    return [Program(n, v, pub, d, s, "uninst.exe", "", "C:\\Program Files\\" + n.split()[0], "",
                    "All users (64-bit)", "") for n, v, pub, d, s in demo]
