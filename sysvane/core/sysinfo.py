"""Static system information, gathered once via CIM/WMI (PowerShell) plus psutil."""
from __future__ import annotations

import platform
import socket
import time

import psutil

from .utils import IS_WINDOWS, as_list, fmt_bytes, fmt_duration, powershell_json

SYSINFO_SCRIPT = r"""
$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$vram = @(Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DriverDesc } | ForEach-Object { [pscustomobject]@{ Name = $_.DriverDesc; Bytes = $_.'HardwareInformation.qwMemorySize' } })
$sb = $null; try { $sb = Confirm-SecureBootUEFI -ErrorAction Stop } catch {}
[pscustomobject]@{
  os = [pscustomobject]@{
    Caption = $os.Caption; DisplayVersion = $cv.DisplayVersion; Build = "$($cv.CurrentBuild).$($cv.UBR)"
    Arch = $os.OSArchitecture; Installed = $os.InstallDate.ToString('yyyy-MM-dd')
    LastBoot = $os.LastBootUpTime.ToString('yyyy-MM-dd HH:mm'); User = $os.RegisteredUser
    SecureBoot = $sb
  }
  cs = $cs | Select-Object Manufacturer, Model, SystemType, TotalPhysicalMemory, Domain, PartOfDomain
  cpu = @(Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors,
          MaxClockSpeed, L2CacheSize, L3CacheSize, SocketDesignation, VirtualizationFirmwareEnabled)
  board = Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer, Product, Version
  bios = Get-CimInstance Win32_BIOS | Select-Object Manufacturer, SMBIOSBIOSVersion,
          @{n='ReleaseDate';e={ if ($_.ReleaseDate) { $_.ReleaseDate.ToString('yyyy-MM-dd') } }}
  mem = @(Get-CimInstance Win32_PhysicalMemory | Select-Object BankLabel, DeviceLocator, Capacity, Speed,
          ConfiguredClockSpeed, Manufacturer, PartNumber)
  gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion,
          @{n='DriverDate';e={ if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } }},
          AdapterRAM, CurrentHorizontalResolution, CurrentVerticalResolution, CurrentRefreshRate)
  vram = $vram
  disk = @(Get-CimInstance Win32_DiskDrive | Select-Object Model, Size, InterfaceType, MediaType)
  net = @(Get-CimInstance Win32_NetworkAdapter -Filter 'PhysicalAdapter=True' |
          Select-Object Name, MACAddress, Speed, NetConnectionID, NetEnabled)
} | ConvertTo-Json -Depth 4 -Compress
"""


Section = tuple[str, list[tuple[str, str]]]   # (title, [(label, value), ...])


def _clean(s) -> str:
    return " ".join(str(s or "").split())


def collect() -> list[Section]:
    if IS_WINDOWS:
        try:
            return _collect_windows()
        except Exception as exc:  # noqa: BLE001
            sections = _collect_generic()
            sections.insert(0, ("Notice", [("Detailed info unavailable", str(exc))]))
            return sections
    return _collect_generic()


def _collect_windows() -> list[Section]:
    d = powershell_json(SYSINFO_SCRIPT, timeout=90) or {}
    os_ = d.get("os") or {}
    cs = d.get("cs") or {}
    sections: list[Section] = []

    boot = time.time() - psutil.boot_time()
    sb = os_.get("SecureBoot")
    sections.append(("Operating system", [
        ("Edition", _clean(os_.get("Caption"))),
        ("Version", f"{os_.get('DisplayVersion', '')}  (build {os_.get('Build', '')})"),
        ("Architecture", _clean(os_.get("Arch"))),
        ("Computer name", socket.gethostname()),
        ("Installed", _clean(os_.get("Installed"))),
        ("Last boot", f"{_clean(os_.get('LastBoot'))}  (up {fmt_duration(boot)})"),
        ("Secure Boot", "On" if sb is True else "Off" if sb is False else "Unknown (needs admin)"),
        ("Domain / workgroup", _clean(cs.get("Domain"))),
    ]))

    sections.append(("System", [
        ("Manufacturer", _clean(cs.get("Manufacturer"))),
        ("Model", _clean(cs.get("Model"))),
        ("Motherboard", _clean(f"{(d.get('board') or {}).get('Manufacturer', '')} {(d.get('board') or {}).get('Product', '')}")),
        ("BIOS", _clean(f"{(d.get('bios') or {}).get('Manufacturer', '')} {(d.get('bios') or {}).get('SMBIOSBIOSVersion', '')}  ({(d.get('bios') or {}).get('ReleaseDate', '')})")),
    ]))

    for cpu in as_list(d.get("cpu")):
        sections.append(("Processor", [
            ("Model", _clean(cpu.get("Name"))),
            ("Cores / threads", f"{cpu.get('NumberOfCores')} cores, {cpu.get('NumberOfLogicalProcessors')} threads"),
            ("Max clock (rated)", f"{cpu.get('MaxClockSpeed')} MHz"),
            ("L2 / L3 cache", f"{fmt_bytes((cpu.get('L2CacheSize') or 0) * 1024, 0)} / {fmt_bytes((cpu.get('L3CacheSize') or 0) * 1024, 0)}"),
            ("Socket", _clean(cpu.get("SocketDesignation"))),
            ("Virtualization in firmware", "Enabled" if cpu.get("VirtualizationFirmwareEnabled") else "Disabled / unknown"),
        ]))

    mem_rows = [("Installed", fmt_bytes(cs.get("TotalPhysicalMemory") or psutil.virtual_memory().total))]
    for m in as_list(d.get("mem")):
        speed = m.get("ConfiguredClockSpeed") or m.get("Speed")
        label = _clean(m.get("DeviceLocator") or m.get("BankLabel") or "Slot")
        mem_rows.append((label, _clean(f"{fmt_bytes(m.get('Capacity'), 0)}  {speed} MT/s  {m.get('Manufacturer') or ''} {m.get('PartNumber') or ''}")))
    sections.append(("Memory", mem_rows))

    vram = {v.get("Name"): v.get("Bytes") for v in as_list(d.get("vram")) if isinstance(v.get("Bytes"), int)}
    gpu_rows = []
    for g in as_list(d.get("gpu")):
        name = _clean(g.get("Name"))
        mem = vram.get(g.get("Name")) or g.get("AdapterRAM")
        mem = mem if isinstance(mem, (int, float)) else None
        res = ""
        if g.get("CurrentHorizontalResolution"):
            res = f"{g['CurrentHorizontalResolution']}×{g['CurrentVerticalResolution']} @ {g.get('CurrentRefreshRate')} Hz"
        gpu_rows.append((name, _clean(f"{fmt_bytes(mem, 0) if mem else ''}  driver {g.get('DriverVersion', '')} ({g.get('DriverDate', '')})  {res}")))
    if gpu_rows:
        sections.append(("Graphics", gpu_rows))

    disk_rows = [(_clean(x.get("Model")), f"{fmt_bytes(x.get('Size'), 0)}  {x.get('InterfaceType') or ''}")
                 for x in as_list(d.get("disk"))]
    if disk_rows:
        sections.append(("Storage devices", disk_rows))

    net_rows = []
    addrs = psutil.net_if_addrs()
    for n in as_list(d.get("net")):
        conn = n.get("NetConnectionID") or ""
        ips = [a.address for a in addrs.get(conn, []) if a.family == socket.AF_INET]
        speed = n.get("Speed")
        sp = f"{int(speed) // 1_000_000} Mbps" if speed and str(speed).isdigit() and int(speed) < 10**12 else ""
        state = "connected" if n.get("NetEnabled") else "disconnected"
        net_rows.append((_clean(n.get("Name")), _clean(f"{conn}  {', '.join(ips)}  {sp}  {state}  MAC {n.get('MACAddress') or '—'}")))
    if net_rows:
        sections.append(("Network adapters", net_rows))
    return sections


def _collect_generic() -> list[Section]:
    vm = psutil.virtual_memory()
    uname = platform.uname()
    sections: list[Section] = [
        ("Operating system", [
            ("System", f"{uname.system} {uname.release}"),
            ("Version", uname.version),
            ("Architecture", uname.machine),
            ("Computer name", socket.gethostname()),
            ("Uptime", fmt_duration(time.time() - psutil.boot_time())),
        ]),
        ("Processor", [
            ("Model", platform.processor() or _linux_cpu_name()),
            ("Cores / threads", f"{psutil.cpu_count(False)} cores, {psutil.cpu_count()} threads"),
        ]),
        ("Memory", [("Installed", fmt_bytes(vm.total))]),
    ]
    disks = [(p.device, f"{p.mountpoint}  {p.fstype}") for p in psutil.disk_partitions(all=False)]
    if disks:
        sections.append(("Volumes", disks))
    return sections


def _linux_cpu_name() -> str:
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "Unknown"


def as_text(sections: list[Section]) -> str:
    out = []
    for title, rows in sections:
        out.append(title.upper())
        for k, v in rows:
            out.append(f"  {k:<28} {v}")
        out.append("")
    return "\n".join(out)
