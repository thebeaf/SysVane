"""Health checks for the Suggestions page, plus the one-click maintenance actions they offer."""
from __future__ import annotations

import ctypes
import os
import time
from dataclasses import dataclass, field

import psutil

from .utils import IS_WINDOWS, fmt_bytes, fmt_duration, powershell_json, run

GOOD, INFO, WARN, CRITICAL = "good", "info", "warn", "critical"
LEVEL_ORDER = {CRITICAL: 0, WARN: 1, INFO: 2, GOOD: 3}


@dataclass
class Check:
    id: str
    level: str
    title: str
    detail: str
    actions: list[tuple[str, str]] = field(default_factory=list)   # (button label, action id)


# --------------------------------------------------------------------------- measurements
def _folder_size(path: str, older_than: float | None = None, limit_s: float = 8.0) -> tuple[int, int]:
    """(bytes, files) under path, optionally only files older than `older_than` seconds."""
    total = count = 0
    cutoff = time.time() - older_than if older_than else None
    t0 = time.monotonic()
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for f in files:
            try:
                st = os.lstat(os.path.join(root, f))
            except OSError:
                continue
            if cutoff is None or st.st_mtime < cutoff:
                total += st.st_size
                count += 1
        if time.monotonic() - t0 > limit_s:
            break
    return total, count


def temp_folders() -> list[str]:
    out = []
    for p in (os.environ.get("TEMP"), os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Temp")
              if IS_WINDOWS else None):
        if p and os.path.isdir(p) and p not in out:
            out.append(p)
    if not IS_WINDOWS:
        import tempfile
        out = [tempfile.gettempdir()]
    return out


def clean_temp(progress=None, older_than_hours: float = 24) -> dict:
    """Delete temp files older than N hours. Skips anything in use or protected. Never follows links."""
    freed = removed = skipped = 0
    cutoff = time.time() - older_than_hours * 3600
    for base in temp_folders():
        for root, dirs, files in os.walk(base, topdown=False, onerror=lambda e: None):
            for f in files:
                p = os.path.join(root, f)
                try:
                    st = os.lstat(p)
                    if st.st_mtime >= cutoff or os.path.islink(p):
                        continue
                    os.remove(p)
                    freed += st.st_size
                    removed += 1
                except OSError:
                    skipped += 1
            if root != base:
                try:
                    if os.path.islink(root) or (hasattr(os.path, "isjunction") and os.path.isjunction(root)):
                        continue
                    if not os.listdir(root) and os.lstat(root).st_mtime < cutoff:
                        os.rmdir(root)
                except OSError:
                    pass
    return {"freed": freed, "removed": removed, "skipped": skipped}


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_bin_size() -> tuple[int, int]:
    if not IS_WINDOWS:
        return 0, 0
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
        return 0, 0
    return info.i64Size, info.i64NumItems


def empty_recycle_bin() -> bool:
    if not IS_WINDOWS:
        return False
    # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7) in (0, -2147418113)  # S_OK / E_UNEXPECTED(empty)


def startup_items() -> list[str]:
    """Enabled startup programs from Run keys and Startup folders (respects Task Manager's on/off)."""
    if not IS_WINDOWS:
        return []
    import winreg
    names: list[str] = []
    approved = {}
    for hive, base in ((winreg.HKEY_CURRENT_USER, "Run"), (winreg.HKEY_LOCAL_MACHINE, "Run"),
                       (winreg.HKEY_LOCAL_MACHINE, "Run32"), (winreg.HKEY_CURRENT_USER, "StartupFolder"),
                       (winreg.HKEY_LOCAL_MACHINE, "StartupFolder")):
        try:
            k = winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\{base}")
            i = 0
            while True:
                try:
                    n, data, _t = winreg.EnumValue(k, i)
                    approved[n.lower()] = bool(data) and data[0] % 2 == 0     # even first byte = enabled
                except OSError:
                    break
                i += 1
        except OSError:
            pass
    for hive, path in ((winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run")):
        try:
            k = winreg.OpenKey(hive, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
            i = 0
            while True:
                try:
                    n, _d, _t = winreg.EnumValue(k, i)
                    if approved.get(n.lower(), True):
                        names.append(n)
                except OSError:
                    break
                i += 1
        except OSError:
            pass
    for folder in (os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
                   os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")):
        try:
            for f in os.listdir(folder):
                if f.lower() != "desktop.ini" and approved.get(f.lower(), True):
                    names.append(os.path.splitext(f)[0])
        except OSError:
            pass
    return names


def _defender() -> dict | None:
    try:
        return powershell_json("Get-MpComputerStatus | Select-Object AMServiceEnabled, AntivirusEnabled, "
                               "RealTimeProtectionEnabled, AntivirusSignatureAge | ConvertTo-Json -Compress",
                               timeout=30)
    except Exception:
        return None


def _power_plan() -> str:
    try:
        out = run(["powercfg", "/getactivescheme"], timeout=10).stdout
        if "(" in out:
            return out[out.rfind("(") + 1: out.rfind(")")]
    except Exception:
        pass
    return ""


def _storage_sense_on() -> bool | None:
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy")
        return winreg.QueryValueEx(k, "01")[0] == 1
    except OSError:
        return None


# --------------------------------------------------------------------------- the checks
def run_checks(cache: dict) -> list[Check]:
    """cache: facts other pages discovered (update counts, registry issues, max CPU temp)."""
    checks: list[Check] = []

    # 1. free space on the system drive
    sysdrive = (os.environ.get("SystemDrive", "C:") + "\\") if IS_WINDOWS else "/"
    try:
        u = psutil.disk_usage(sysdrive)
        free_pct = 100 - u.percent
        name = sysdrive.rstrip("\\")
        if free_pct < 10:
            checks.append(Check("disk_space", CRITICAL, f"{name} is almost full",
                                f"Only {fmt_bytes(u.free)} ({free_pct:.0f}%) free. Windows needs free space for "
                                "updates, the page file and temporary files.",
                                [("Clean temp files", "clean_temp"), ("Storage settings", "uri:ms-settings:storagesense")]))
        elif free_pct < 20:
            checks.append(Check("disk_space", WARN, f"{name} is getting full",
                                f"{fmt_bytes(u.free)} ({free_pct:.0f}%) free. Aim for at least 20%.",
                                [("Clean temp files", "clean_temp"), ("Storage settings", "uri:ms-settings:storagesense")]))
        else:
            checks.append(Check("disk_space", GOOD, f"Plenty of space on {name}",
                                f"{fmt_bytes(u.free)} free of {fmt_bytes(u.total)}."))
    except OSError:
        pass

    # 2. temp files
    tsize = tcount = 0
    for f in temp_folders():
        s, c = _folder_size(f, older_than=24 * 3600)
        tsize += s
        tcount += c
    if tsize > 500 * 1024 ** 2:
        checks.append(Check("temp", WARN, f"{fmt_bytes(tsize)} of old temporary files",
                            f"{tcount:,} files older than a day in your temp folders. Safe to remove.",
                            [("Clean temp files", "clean_temp")]))
    elif tsize > 50 * 1024 ** 2:
        checks.append(Check("temp", INFO, f"{fmt_bytes(tsize)} of old temporary files",
                            f"{tcount:,} files older than a day. Cleaning is optional.",
                            [("Clean temp files", "clean_temp")]))
    else:
        checks.append(Check("temp", GOOD, "Temp folders are tidy", f"{fmt_bytes(tsize)} of old temp files."))

    # 3. recycle bin
    if IS_WINDOWS:
        rsize, ritems = recycle_bin_size()
        if rsize > 1024 ** 3:
            checks.append(Check("recycle", WARN, f"Recycle Bin holds {fmt_bytes(rsize)}",
                                f"{ritems:,} items. Emptying frees the space for good.",
                                [("Empty Recycle Bin", "empty_recycle")]))
        elif rsize > 0:
            checks.append(Check("recycle", INFO, f"Recycle Bin holds {fmt_bytes(rsize)}", f"{ritems:,} items.",
                                [("Empty Recycle Bin", "empty_recycle")]))
        else:
            checks.append(Check("recycle", GOOD, "Recycle Bin is empty", ""))

    # 4. uptime
    up = time.time() - psutil.boot_time()
    if up > 7 * 86400:
        checks.append(Check("uptime", WARN, f"Running for {fmt_duration(up)} without a restart",
                            "A restart finishes pending updates and clears out leaked memory and stuck processes.",
                            [("Restart…", "restart")]))
    else:
        checks.append(Check("uptime", GOOD, "Restarted recently", f"Up {fmt_duration(up)}."))

    # 5. memory pressure
    vm = psutil.virtual_memory()
    if vm.percent >= 85:
        checks.append(Check("memory", WARN, f"Memory is {vm.percent:.0f}% used",
                            f"{fmt_bytes(vm.available)} available of {fmt_bytes(vm.total)}. Closing heavy apps "
                            "or browser tabs will help.", [("Show processes", "nav:processes")]))
    else:
        checks.append(Check("memory", GOOD, "Memory use is healthy", f"{vm.percent:.0f}% used."))

    # 6. startup apps
    if IS_WINDOWS:
        items = startup_items()
        n = len(items)
        preview = ", ".join(items[:6]) + ("…" if n > 6 else "")
        if n > 10:
            checks.append(Check("startup", WARN, f"{n} apps start with Windows",
                                f"Each one slows sign-in. Turn off the ones you don't need right away: {preview}",
                                [("Startup apps", "uri:ms-settings:startupapps")]))
        elif n > 5:
            checks.append(Check("startup", INFO, f"{n} apps start with Windows", preview,
                                [("Startup apps", "uri:ms-settings:startupapps")]))
        else:
            checks.append(Check("startup", GOOD, f"{n} startup apps", preview or "None."))

    # 7. app updates
    apps = cache.get("badge_updates")
    if apps is None:
        checks.append(Check("app_updates", INFO, "App updates not checked yet",
                            "Out-of-date apps are a common security risk.", [("Check now", "nav:updates")]))
    elif apps:
        checks.append(Check("app_updates", WARN, f"{apps} app update{'s' if apps != 1 else ''} available",
                            "Keeping apps current closes security holes.", [("Review updates", "nav:updates")]))
    else:
        checks.append(Check("app_updates", GOOD, "Apps are up to date", ""))
    osu = cache.get("os_updates")
    if osu:
        checks.append(Check("os_updates", WARN, f"{osu} Windows update{'s' if osu != 1 else ''} pending", "",
                            [("Windows Update", "uri:ms-settings:windowsupdate")]))

    # 8. Microsoft Defender
    if IS_WINDOWS:
        d = _defender()
        if not d:
            checks.append(Check("defender", INFO, "Couldn't read Microsoft Defender status",
                                "Another antivirus may be managing protection.",
                                [("Windows Security", "uri:windowsdefender:")]))
        elif not d.get("RealTimeProtectionEnabled") or not d.get("AntivirusEnabled"):
            checks.append(Check("defender", CRITICAL, "Real-time virus protection is off",
                                "Turn it back on unless another antivirus is installed.",
                                [("Windows Security", "uri:windowsdefender:")]))
        elif (d.get("AntivirusSignatureAge") or 0) > 3:
            checks.append(Check("defender", WARN, "Virus definitions are out of date",
                                f"Last updated {d.get('AntivirusSignatureAge')} days ago.",
                                [("Windows Security", "uri:windowsdefender:")]))
        else:
            checks.append(Check("defender", GOOD, "Microsoft Defender is on and current", ""))

    # 9. power plan
    if IS_WINDOWS:
        plan = _power_plan()
        if plan and "saver" in plan.lower():
            checks.append(Check("power", WARN, f"Power plan is “{plan}”",
                                "This limits CPU speed. Choose Balanced or Best performance when plugged in.",
                                [("Power settings", "uri:ms-settings:powersleep")]))
        elif plan:
            checks.append(Check("power", GOOD, f"Power plan: {plan}", ""))

    # 10. Storage Sense
    if IS_WINDOWS:
        ss = _storage_sense_on()
        if ss is False:
            checks.append(Check("storage_sense", INFO, "Storage Sense is off",
                                "Windows can clear temp files and the Recycle Bin automatically.",
                                [("Turn on", "uri:ms-settings:storagesense")]))
        elif ss:
            checks.append(Check("storage_sense", GOOD, "Storage Sense is on", ""))

    # 11. disk health (from Storage page data if available)
    for disk in cache.get("physical_disks", []):
        if disk.health and disk.health != "Healthy":
            checks.append(Check(f"disk_{disk.name}", CRITICAL, f"{disk.name} reports “{disk.health}”",
                                "Back up important files now and consider replacing this drive.",
                                [("Storage", "nav:storage")]))
        elif disk.wear is not None and disk.wear >= 80:
            checks.append(Check(f"wear_{disk.name}", WARN, f"{disk.name} is {disk.wear:.0f}% worn",
                                "SSDs have a limited write life. Plan a replacement and keep backups current.",
                                [("Storage", "nav:storage")]))

    # 12. temperatures
    t = cache.get("max_cpu_temp")
    if t is not None:
        if t >= 90:
            checks.append(Check("temps", WARN, f"CPU reached {t:.0f} °C",
                                "Check that fans spin freely and heatsinks aren't clogged with dust.",
                                [("Dashboard", "nav:dashboard")]))
        else:
            checks.append(Check("temps", GOOD, "CPU temperature is normal", f"Peak seen: {t:.0f} °C."))

    # 13. registry leftovers
    reg = cache.get("registry_issues")
    if reg:
        checks.append(Check("registry", INFO, f"{reg} leftover registry entr{'y' if reg == 1 else 'ies'}",
                            "Tidying them is optional — it won't change performance much.",
                            [("Review", "nav:registry")]))

    # 14. Downloads folder
    dl = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.path.isdir(dl):
        size, count = _folder_size(dl, limit_s=4)
        if size > 10 * 1024 ** 3:
            checks.append(Check("downloads", INFO, f"Downloads folder is {fmt_bytes(size)}",
                                f"{count:,} files. Old installers and archives are usually safe to delete.",
                                [("Open Downloads", f"open:{dl}")]))

    checks.sort(key=lambda c: LEVEL_ORDER[c.level])
    return checks
