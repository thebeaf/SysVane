"""Software updates: winget for applications, the Windows Update Agent for OS updates."""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable

from .utils import CREATE_NO_WINDOW, IS_WINDOWS, as_list, powershell_json


@dataclass
class AppUpdate:
    name: str
    id: str
    version: str
    available: str
    source: str
    explicit: bool = False   # winget lists these separately ("require explicit targeting")
    status: dict = field(default_factory=lambda: {"state": "idle", "fraction": None, "text": ""})


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_DASHES = re.compile(r"^-{10,}\s*$")


def winget_path() -> str | None:
    return shutil.which("winget")


def _clean_lines(text: str) -> list[str]:
    text = _ANSI.sub("", text)
    lines = []
    for raw in text.split("\n"):
        line = raw.rstrip("\r").split("\r")[-1].rstrip()   # keep only what's left after spinners/progress
        lines.append(line)
    return lines


def parse_winget_upgrade(text: str) -> list[AppUpdate]:
    """Parse the table(s) printed by `winget upgrade`. Column positions come from the header."""
    lines = _clean_lines(text)
    results: list[AppUpdate] = []
    explicit = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if "explicit targeting" in line.lower():
            explicit = True
        if i + 1 < len(lines) and _DASHES.match(lines[i + 1]) and line.strip():
            header = line
            starts = [m.start() for m in re.finditer(r"\S+", header)]
            has_source = len(starts) >= 5
            i += 2
            while i < len(lines):
                row = lines[i]
                if not row.strip():
                    break
                if len(starts) < 4 or len(row) <= starts[1]:
                    break
                cols = []
                for c, s in enumerate(starts):
                    e = starts[c + 1] if c + 1 < len(starts) else None
                    cols.append(row[s:e].strip() if e else row[s:].strip())
                name, pid, ver, avail = cols[0], cols[1], cols[2], cols[3]
                src = cols[4] if has_source and len(cols) > 4 else ""
                if not pid or " " in pid or not avail:
                    # misaligned row (wide characters) - fall back to splitting from the right
                    tok = row.split()
                    n = 4 if has_source else 3
                    if len(tok) < n + 1:
                        i += 1
                        continue
                    src = tok[-1] if has_source else ""
                    off = 1 if has_source else 0
                    avail, ver, pid = tok[-1 - off], tok[-2 - off], tok[-3 - off]
                    name = " ".join(tok[: len(tok) - 3 - off])
                results.append(AppUpdate(name.rstrip("…"), pid, ver, avail, src, explicit))
                i += 1
            continue
        i += 1
    return results


def check_app_updates() -> list[AppUpdate]:
    exe = winget_path()
    if not exe:
        if not IS_WINDOWS:
            return _demo_updates()
        raise RuntimeError("winget was not found. Install 'App Installer' from the Microsoft Store.")
    proc = subprocess.run(
        [exe, "upgrade", "--include-unknown", "--accept-source-agreements", "--disable-interactivity"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, creationflags=CREATE_NO_WINDOW,
    )
    return parse_winget_upgrade(proc.stdout)


_PROGRESS = re.compile(r"[█▒■▓░]")
_SPINNER = re.compile(r"^[\s\\|/\-]*$")
_SIZE = re.compile(r"([\d.,]+)\s*(B|KB|MB|GB)\s*/\s*([\d.,]+)\s*(B|KB|MB|GB)", re.IGNORECASE)
_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_UNIT = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}

# winget exit codes that aren't really failures
OK_CODES = {0: "Updated", 0x8A15002B: "Already up to date", 0x8A150101: "Updated (restart needed)",
            0x8A150109: "Updated (restart needed)"}


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def stream_winget_output(stream, log: Callable[[str], None],
                         status: Callable[[dict], None] | None = None) -> None:
    """Read winget's raw output (bytes stream), splitting on CR as well as LF so progress bars
    that redraw in place are seen live. Calls status({'phase', 'fraction', 'text'})."""
    report = status or (lambda _d: None)
    seen_lines: set[str] = set()

    def handle(text: str) -> None:
        line = _ANSI.sub("", text).strip()
        if not line or _SPINNER.match(line):
            return
        m = _SIZE.search(line)
        if m:
            done = _num(m.group(1)) * _UNIT[m.group(2).upper()]
            total = _num(m.group(3)) * _UNIT[m.group(4).upper()]
            if total > 0:
                report({"phase": "downloading", "fraction": min(done / total, 1.0),
                        "text": f"Downloading {m.group(1)} {m.group(2)} / {m.group(3)} {m.group(4)}"})
            return
        if _PROGRESS.search(line):
            p = _PCT.search(line)
            if p:
                report({"phase": "working", "fraction": min(float(p.group(1)) / 100, 1.0),
                        "text": f"{float(p.group(1)):.0f}%"})
            return
        if line in seen_lines:      # winget repeats some lines while redrawing
            return
        seen_lines.add(line)
        log(line)
        low = line.lower()
        if low.startswith("downloading"):
            report({"phase": "downloading", "fraction": 0.0, "text": "Downloading…"})
        elif "verified installer hash" in low:
            report({"phase": "verifying", "fraction": None, "text": "Verifying…"})
        elif "starting package install" in low or low.startswith("installing"):
            report({"phase": "installing", "fraction": None, "text": "Installing…"})
        elif "successfully installed" in low:
            report({"phase": "installed", "fraction": 1.0, "text": "Finishing…"})

    buf = b""
    read = getattr(stream, "read1", None) or stream.read
    while True:
        chunk = read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for raw in parts:
            handle(raw.decode("utf-8", "replace"))
    if buf:
        handle(buf.decode("utf-8", "replace"))


def upgrade_app(pkg_id: str, log: Callable[[str], None],
                status: Callable[[dict], None] | None = None) -> tuple[bool, str]:
    """Run `winget upgrade` for one package. Returns (success, result text)."""
    exe = winget_path()
    if not exe:
        if not IS_WINDOWS:
            return _simulate_upgrade(pkg_id, log, status)
        raise RuntimeError("winget not found")
    cmd = [exe, "upgrade", "--id", pkg_id, "--exact", "--silent", "--include-unknown",
           "--accept-source-agreements", "--accept-package-agreements", "--disable-interactivity"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                            creationflags=CREATE_NO_WINDOW)
    assert proc.stdout is not None
    stream_winget_output(proc.stdout, log, status)
    code = proc.wait() & 0xFFFFFFFF
    if code in OK_CODES:
        return True, OK_CODES[code]
    return False, f"Failed (code 0x{code:08X})"


# --------------------------------------------------------------------------- Windows Update
@dataclass
class OSUpdate:
    title: str
    kb: str
    size_mb: float
    severity: str
    categories: str
    downloaded: bool
    reboot: bool


WU_SCRIPT = r"""
$s = New-Object -ComObject Microsoft.Update.Session
$r = $s.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0")
@($r.Updates | ForEach-Object {
  [pscustomobject]@{
    Title = $_.Title
    KB = (($_.KBArticleIDs | ForEach-Object { "KB$_" }) -join ', ')
    SizeMB = [math]::Round($_.MaxDownloadSize / 1MB, 1)
    Severity = [string]$_.MsrcSeverity
    Categories = (($_.Categories | ForEach-Object { $_.Name }) -join ', ')
    Downloaded = [bool]$_.IsDownloaded
    Reboot = [bool]$_.RebootRequired
  }
}) | ConvertTo-Json -Depth 3 -Compress
"""


def check_os_updates() -> list[OSUpdate]:
    if not IS_WINDOWS:
        return []
    data = as_list(powershell_json(WU_SCRIPT, timeout=600))
    return [OSUpdate(d.get("Title", ""), d.get("KB", ""), float(d.get("SizeMB") or 0),
                     d.get("Severity") or "", d.get("Categories", ""),
                     bool(d.get("Downloaded")), bool(d.get("Reboot"))) for d in data]


def _simulate_upgrade(pkg_id, log, status):
    """Development stand-in for winget on non-Windows systems (exercises the progress UI)."""
    import io
    import time
    total = 48.0
    out = [f"Found {pkg_id} [{pkg_id}] Version 1.0", "Downloading https://example.invalid/setup.exe"]
    for i in range(0, 49, 4):
        out.append(f"  {'█' * (i // 4)}{'▒' * (12 - i // 4)}  {i:.1f} MB / {total:.1f} MB\r")
    out += ["Successfully verified installer hash", "Starting package install...", "Successfully installed"]
    for line in out:
        stream_winget_output(io.BytesIO((line + "\n").encode()), log, status)
        time.sleep(0.12)
    return True, "Updated"


def _demo_updates() -> list[AppUpdate]:
    return [
        AppUpdate("Google Chrome", "Google.Chrome", "131.0.6778.86", "131.0.6778.140", "winget"),
        AppUpdate("Notepad++", "Notepad++.Notepad++", "8.7.1", "8.7.4", "winget"),
        AppUpdate("VLC media player", "VideoLAN.VLC", "3.0.20", "3.0.21", "winget"),
    ]
