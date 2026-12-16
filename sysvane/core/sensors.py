"""Hardware sensors (temperatures, fans, loads, power).

Providers, best first:
  1. LibreHardwareMonitor (vendor/lhm/LibreHardwareMonitorLib.dll via pythonnet).
     Full CPU core/package temps, GPU, motherboard, NVMe. CPU temps need administrator
     rights and the PawnIO driver (https://pawnio.eu) on current LHM versions.
  2. Windows ACPI thermal zones (WMI performance counters) - no driver needed, but coarse.
  3. nvidia-smi for NVIDIA GPU temperature if present.
On Linux (development) psutil's sensors are used so the UI can be exercised.
"""
from __future__ import annotations

import glob
import os
import shutil
import sys
import threading
from dataclasses import dataclass

from .utils import IS_WINDOWS, is_admin, run, vendor_dir


@dataclass
class Reading:
    hardware: str
    name: str
    kind: str          # temperature | load | fan | clock | power | voltage | data
    value: float
    unit: str


@dataclass
class SensorStatus:
    source: str
    lhm_loaded: bool
    pawnio_installed: bool
    admin: bool
    message: str = ""


def pawnio_installed() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import winreg
        winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\PawnIO").Close()
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- providers
class _LHMProvider:
    UNITS = {"Temperature": ("temperature", "°C"), "Load": ("load", "%"), "Fan": ("fan", "RPM"),
             "Clock": ("clock", "MHz"), "Power": ("power", "W"), "Voltage": ("voltage", "V")}

    def __init__(self) -> None:
        self.computer = None
        self.error = ""
        folder = vendor_dir("lhm")
        dll = os.path.join(folder, "LibreHardwareMonitorLib.dll")
        if not os.path.exists(dll):
            self.error = "LibreHardwareMonitor library not found (run setup_sensors.ps1)."
            return
        try:
            try:
                import pythonnet
                try:
                    pythonnet.load("netfx")
                except Exception:
                    pythonnet.load("coreclr")
            except Exception:
                pass  # runtime may already be loaded
            if folder not in sys.path:
                sys.path.append(folder)  # lets pythonnet resolve HidSharp etc.
            import clr  # type: ignore
            clr.AddReference(dll)
            from LibreHardwareMonitor.Hardware import Computer  # type: ignore

            c = Computer()
            c.IsCpuEnabled = True
            c.IsGpuEnabled = True
            c.IsMotherboardEnabled = True
            c.IsStorageEnabled = True
            c.IsMemoryEnabled = True
            c.IsControllerEnabled = True
            c.Open()
            self.computer = c
        except Exception as exc:  # noqa: BLE001
            self.error = f"Could not load LibreHardwareMonitor: {exc}"
            self.computer = None

    def read(self) -> list[Reading]:
        out: list[Reading] = []
        if self.computer is None:
            return out

        def visit(hw, prefix=""):
            hw.Update()
            name = prefix + str(hw.Name)
            for s in hw.Sensors:
                if s.Value is None:
                    continue
                st = str(s.SensorType)
                if st not in self.UNITS:
                    continue
                kind, unit = self.UNITS[st]
                out.append(Reading(name, str(s.Name), kind, float(s.Value), unit))
            for sub in hw.SubHardware:
                visit(sub, prefix=name + " › ")

        for hw in self.computer.Hardware:
            try:
                visit(hw)
            except Exception:
                continue
        return out

    def close(self) -> None:
        try:
            if self.computer is not None:
                self.computer.Close()
        except Exception:
            pass


class _ACPIProvider:
    """Thermal zones via WMI perf counters (no admin, no driver)."""

    def __init__(self) -> None:
        self.ok = IS_WINDOWS
        self._local = threading.local()

    def _wmi(self):
        svc = getattr(self._local, "svc", None)
        if svc is None:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore
            pythoncom.CoInitialize()
            svc = win32com.client.GetObject(r"winmgmts:\\.\root\cimv2")
            self._local.svc = svc
        return svc

    def read(self) -> list[Reading]:
        if not self.ok:
            return []
        try:
            rows = self._wmi().ExecQuery(
                "SELECT Name, HighPrecisionTemperature FROM "
                "Win32_PerfFormattedData_Counters_ThermalZoneInformation")
            out = []
            for r in rows:
                kelvin10 = float(r.HighPrecisionTemperature or 0)
                if kelvin10 <= 0:
                    continue
                c = kelvin10 / 10.0 - 273.15
                name = str(r.Name).split(".")[-1] or "Zone"
                out.append(Reading("ACPI thermal zones", name, "temperature", c, "°C"))
            return out
        except Exception:
            self.ok = False
            return []


class _NvidiaSmiProvider:
    def __init__(self) -> None:
        self.exe = shutil.which("nvidia-smi")

    def read(self) -> list[Reading]:
        if not self.exe:
            return []
        try:
            p = run([self.exe, "--query-gpu=name,temperature.gpu,utilization.gpu,power.draw",
                     "--format=csv,noheader,nounits"], timeout=5)
            out = []
            for line in p.stdout.strip().splitlines():
                parts = [x.strip() for x in line.split(",")]
                if len(parts) < 2:
                    continue
                name = parts[0]
                try:
                    out.append(Reading(name, "GPU Core", "temperature", float(parts[1]), "°C"))
                    out.append(Reading(name, "GPU Core", "load", float(parts[2]), "%"))
                    out.append(Reading(name, "GPU Package", "power", float(parts[3]), "W"))
                except (ValueError, IndexError):
                    pass
            return out
        except Exception:
            self.exe = None
            return []


class _PsutilProvider:
    """Linux/dev fallback so the UI has something to show."""

    def read(self) -> list[Reading]:
        try:
            import psutil
            temps = psutil.sensors_temperatures()  # type: ignore[attr-defined]
        except Exception:
            return []
        out = []
        for chip, entries in temps.items():
            for i, e in enumerate(entries):
                out.append(Reading(chip, e.label or f"Sensor {i}", "temperature", e.current, "°C"))
        return out


# --------------------------------------------------------------------------- hub
class SensorHub:
    """Owns the providers. read() is safe to call from a worker thread (one at a time)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lhm: _LHMProvider | None = None
        self._fallbacks: list = []
        self._initialised = False
        self.status = SensorStatus("none", False, pawnio_installed(), is_admin())

    def _init(self) -> None:
        self._initialised = True
        if IS_WINDOWS:
            self._lhm = _LHMProvider()
            if self._lhm.computer is not None:
                self.status.lhm_loaded = True
                self.status.source = "LibreHardwareMonitor"
            else:
                self.status.message = self._lhm.error
                self._fallbacks = [_ACPIProvider(), _NvidiaSmiProvider()]
                self.status.source = "Windows thermal zones"
        else:
            self._fallbacks = [_PsutilProvider()]
            self.status.source = "psutil"

    def read(self) -> list[Reading]:
        with self._lock:
            if not self._initialised:
                self._init()
            readings: list[Reading] = []
            if self._lhm is not None and self._lhm.computer is not None:
                readings = self._lhm.read()
                has_cpu_temp = any(
                    r.kind == "temperature" and (
                        r.name.lower().startswith(("cpu", "core"))
                        and "gpu" not in r.hardware.lower())
                    for r in readings)
                if not has_cpu_temp:
                    if not self.status.admin:
                        self.status.message = "CPU temperatures need administrator rights."
                    elif not self.status.pawnio_installed:
                        self.status.message = "CPU temperatures need the PawnIO driver (pawnio.eu)."
                    else:
                        self.status.message = "This CPU didn't report temperatures."
                else:
                    self.status.message = ""
            for p in self._fallbacks:
                readings.extend(p.read())
            return readings

    def close(self) -> None:
        if self._lhm:
            self._lhm.close()


def find_lhm_dlls() -> list[str]:
    return glob.glob(os.path.join(vendor_dir("lhm"), "*.dll"))
