"""Disk and partition inventory (Windows Storage cmdlets) plus an AOMEI-style queue of
pending operations that are previewed on a virtual copy of the layout before anything is applied.

Safety rules enforced here (not just in the UI):
  * Windows' boot/system disk partitions marked boot, system (EFI), MSR or Recovery can't be
    deleted, formatted or resized; the Windows partition can only be shrunk.
  * Disk-wide operations (wipe, initialise, convert) are refused on the boot/system disk.
  * Every queued operation re-finds its partition by disk + offset at apply time, because
    partition numbers can change after deletes/creates.
"""
from __future__ import annotations

import copy

import string
from dataclasses import dataclass, field


from .utils import IS_WINDOWS, as_list, powershell, powershell_json

MiB = 1024 * 1024
GiB = 1024 * MiB
FAT32_MAX_FORMAT = 32 * GiB          # Windows' own formatter won't make FAT32 volumes larger than this
FILE_SYSTEMS = ["NTFS", "exFAT", "FAT32", "ReFS"]


# --------------------------------------------------------------------------- model
@dataclass
class Part:
    disk: int
    number: int
    offset: int
    size: int
    fs: str = ""
    label: str = ""
    letter: str = ""
    ptype: str = ""                 # Basic, System (EFI), Reserved (MSR), Recovery, IFS, FAT32, Unknown…
    used: int | None = None
    is_boot: bool = False
    is_system: bool = False
    is_active: bool = False
    hidden: bool = False
    pending: str = ""               # what a queued operation will do to it
    new: bool = False

    @property
    def end(self) -> int:
        return self.offset + self.size

    @property
    def special(self) -> bool:
        return self.ptype in ("System", "Reserved", "Recovery") or self.is_system

    @property
    def protected(self) -> bool:
        """Partitions Windows needs to boot."""
        return self.is_boot or self.special

    @property
    def display_type(self) -> str:
        return {"System": "EFI system", "Reserved": "Microsoft reserved", "Recovery": "Recovery",
                "IFS": "Primary", "Basic": "Primary"}.get(self.ptype, self.ptype or "Primary")

    @property
    def name(self) -> str:
        if self.letter:
            return f"{self.letter}:" + (f" {self.label}" if self.label else "")
        return self.label or self.display_type


@dataclass
class Gap:
    disk: int
    offset: int
    size: int

    @property
    def end(self) -> int:
        return self.offset + self.size


@dataclass
class Disk:
    number: int
    name: str
    size: int
    style: str                      # GPT | MBR | RAW
    bus: str = ""
    is_boot: bool = False
    is_system: bool = False
    offline: bool = False
    readonly: bool = False
    health: str = ""
    parts: list[Part] = field(default_factory=list)

    @property
    def protected(self) -> bool:
        return self.is_boot or self.is_system

    @property
    def removable(self) -> bool:
        return self.bus.upper() in ("USB", "SD", "MMC")

    @property
    def first_usable(self) -> int:
        return MiB

    @property
    def last_usable(self) -> int:
        end = self.size - (MiB if self.style == "GPT" else 0)
        return end - end % MiB

    def gaps(self, min_size: int = MiB) -> list[Gap]:
        if self.style == "RAW" or self.offline:
            return []
        out, pos = [], self.first_usable
        for p in sorted(self.parts, key=lambda p: p.offset):
            if p.offset - pos >= min_size:
                out.append(Gap(self.number, _align_up(pos), _align_down(p.offset) - _align_up(pos)))
            pos = max(pos, p.end)
        if self.last_usable - pos >= min_size:
            out.append(Gap(self.number, _align_up(pos), self.last_usable - _align_up(pos)))
        return [g for g in out if g.size >= min_size]

    def part_at(self, offset: int) -> Part | None:
        for p in self.parts:
            if p.offset == offset:
                return p
        return None

    def gap_after(self, part: Part) -> Gap | None:
        for g in self.gaps():
            if g.offset - part.end < MiB and g.offset >= part.end:
                return g
        return None


def _align_up(x: int) -> int:
    return (x + MiB - 1) // MiB * MiB


def _align_down(x: int) -> int:
    return x // MiB * MiB


# --------------------------------------------------------------------------- inventory
INVENTORY_SCRIPT = r"""
$disks = @(Get-Disk | Sort-Object Number | ForEach-Object {
  [pscustomobject]@{ Number=$_.Number; Name=$_.FriendlyName; Size=$_.Size; Style=[string]$_.PartitionStyle;
    Bus=[string]$_.BusType; IsBoot=[bool]$_.IsBoot; IsSystem=[bool]$_.IsSystem; IsOffline=[bool]$_.IsOffline;
    IsReadOnly=[bool]$_.IsReadOnly; Health=[string]$_.HealthStatus } })
$parts = @(Get-Partition -ErrorAction SilentlyContinue | ForEach-Object {
  $v = $null; try { $v = $_ | Get-Volume -ErrorAction Stop } catch {}
  $l = [string]$_.DriveLetter; if ($l -notmatch '^[A-Za-z]$') { $l = '' }
  [pscustomobject]@{ Disk=$_.DiskNumber; Number=$_.PartitionNumber; Offset=$_.Offset; Size=$_.Size;
    Type=[string]$_.Type; Letter=$l; IsActive=[bool]$_.IsActive; IsBoot=[bool]$_.IsBoot; IsSystem=[bool]$_.IsSystem;
    IsHidden=[bool]$_.IsHidden; FS=[string]$v.FileSystem; Label=[string]$v.FileSystemLabel;
    Free=$v.SizeRemaining; VSize=$v.Size } })
[pscustomobject]@{ disks=$disks; parts=$parts } | ConvertTo-Json -Depth 4 -Compress
"""


def load_disks() -> list[Disk]:
    if not IS_WINDOWS:
        return demo_disks()
    data = powershell_json(INVENTORY_SCRIPT, timeout=90) or {}
    disks = {}
    for d in as_list(data.get("disks")):
        disks[int(d["Number"])] = Disk(int(d["Number"]), d.get("Name") or f"Disk {d['Number']}", int(d.get("Size") or 0),
                                       (d.get("Style") or "RAW").upper(), d.get("Bus") or "", bool(d.get("IsBoot")),
                                       bool(d.get("IsSystem")), bool(d.get("IsOffline")), bool(d.get("IsReadOnly")),
                                       d.get("Health") or "")
    for p in as_list(data.get("parts")):
        dk = disks.get(int(p["Disk"]))
        if dk is None:
            continue
        free, vsize = p.get("Free"), p.get("VSize")
        used = int(vsize) - int(free) if free is not None and vsize else None
        dk.parts.append(Part(dk.number, int(p["Number"]), int(p["Offset"]), int(p["Size"]), p.get("FS") or "",
                             p.get("Label") or "", (p.get("Letter") or "").upper(), p.get("Type") or "", used,
                             bool(p.get("IsBoot")), bool(p.get("IsSystem")), bool(p.get("IsActive")),
                             bool(p.get("IsHidden"))))
    for dk in disks.values():
        dk.parts.sort(key=lambda x: x.offset)
    return list(disks.values())


def used_letters(disks: list[Disk]) -> set[str]:
    letters = {p.letter for d in disks for p in d.parts if p.letter}
    if IS_WINDOWS:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        letters |= {chr(65 + i) for i in range(26) if mask & (1 << i)}
    return letters


def free_letters(disks: list[Disk]) -> list[str]:
    used = used_letters(disks)
    return [c for c in string.ascii_uppercase[3:] if c not in used]       # D..Z


# --------------------------------------------------------------------------- operations
def _q(s: str) -> str:
    """PowerShell single-quoted string."""
    return "'" + str(s).replace("'", "''") + "'"


def _part_ref(disk: int) -> str:
    # $n is resolved at apply time by offset, see run_op
    return f"-DiskNumber {disk} -PartitionNumber $n"


@dataclass
class Op:
    kind: str                      # create delete format resize letter label active wipe init convert
    disk: int
    offset: int = -1               # identifies the partition (or the free space for create)
    params: dict = field(default_factory=dict)
    desc: str = ""
    status: dict = field(default_factory=lambda: {"state": "queued", "fraction": None, "text": "Pending"})

    # ------------------------------------------------------------------ preview
    def apply_virtual(self, disks: dict[int, Disk]) -> None:
        dk = disks.get(self.disk)
        if dk is None:
            raise ValueError(f"Disk {self.disk} not found")
        if dk.readonly or dk.offline:
            raise ValueError(f"Disk {self.disk} is offline or read-only")
        k, p = self.kind, self.params
        if k in ("wipe", "init", "convert"):
            if dk.protected:
                raise ValueError("Not allowed on the disk Windows boots from")
            if k == "wipe":
                dk.parts = []
                dk.style = p.get("style", "GPT")
            elif k == "init":
                if dk.style != "RAW":
                    raise ValueError("Disk is already initialised")
                dk.style = p["style"]
            else:
                if dk.parts:
                    raise ValueError("Delete all partitions first (or use Wipe disk)")
                dk.style = p["style"]
            return
        if k == "create":
            gap = next((g for g in dk.gaps() if g.offset <= self.offset < g.end), None)
            if gap is None:
                raise ValueError("That free space no longer exists")
            size = min(int(p["size"]), gap.end - self.offset)
            if size < MiB:
                raise ValueError("Partition too small")
            if dk.style == "MBR" and len(dk.parts) >= 4:
                raise ValueError("MBR disks hold at most 4 primary partitions — convert to GPT for more")
            if dk.style == "GPT" and len(dk.parts) >= 128:
                raise ValueError("GPT disks hold at most 128 partitions")
            if p.get("fs") == "FAT32" and size > FAT32_MAX_FORMAT:
                raise ValueError("Windows can only format FAT32 up to 32 GB — choose exFAT or NTFS, or a smaller size")
            np_ = Part(dk.number, -1, self.offset, size, p.get("fs", ""), p.get("label", ""),
                       p.get("letter_resolved", ""), "Basic", 0 if p.get("fs") else None, new=True,
                       pending="New")
            dk.parts.append(np_)
            dk.parts.sort(key=lambda x: x.offset)
            return
        part = dk.part_at(self.offset)
        if part is None:
            raise ValueError("That partition no longer exists")
        if k == "delete":
            if part.protected:
                raise ValueError("Windows needs this partition to start")
            dk.parts.remove(part)
        elif k == "format":
            if part.protected:
                raise ValueError("Windows needs this partition to start")
            if p["fs"] == "FAT32" and part.size > FAT32_MAX_FORMAT:
                raise ValueError("Windows can only format FAT32 up to 32 GB")
            part.fs, part.label, part.used = p["fs"], p.get("label", ""), 0
            part.pending = f"Format {p['fs']}"
        elif k == "resize":
            new = int(p["size"])
            if part.special:
                raise ValueError("System partitions can't be resized")
            if part.fs.upper() not in ("NTFS", "REFS"):
                raise ValueError("Windows can only resize NTFS and ReFS partitions")
            if new > part.size:
                gap = dk.gap_after(part)
                room = (gap.end - part.end) if gap else 0
                if new - part.size > room:
                    raise ValueError("Not enough free space directly after this partition")
            elif part.is_boot and new < part.size and part.used is not None and new < part.used + 2 * GiB:
                raise ValueError("Leave at least 2 GB free on the Windows partition")
            if part.used is not None and new < part.used:
                raise ValueError("New size is smaller than the data on it")
            part.size = _align_down(new)
            part.pending = "Resize"
        elif k == "letter":
            part.letter = p.get("letter", "")
            part.pending = "Letter"
        elif k == "label":
            if not part.fs:
                raise ValueError("Format the partition first")
            part.label = p["label"]
            part.pending = "Label"
        elif k == "active":
            if dk.style != "MBR":
                raise ValueError("Only MBR disks have an active partition")
            for q in dk.parts:
                q.is_active = q is part
            part.pending = "Active"
        else:
            raise ValueError(f"Unknown operation {k}")

    # ------------------------------------------------------------------ PowerShell
    def script(self) -> str:
        k, p, d = self.kind, self.params, self.disk
        if k == "wipe":
            return (f"$dk = Get-Disk -Number {d}; if ($dk.PartitionStyle -ne 'RAW') "
                    f"{{ Clear-Disk -Number {d} -RemoveData -RemoveOEM -Confirm:$false }}; "
                    f"Initialize-Disk -Number {d} -PartitionStyle {p.get('style', 'GPT')}")
        if k == "init":
            return f"Initialize-Disk -Number {d} -PartitionStyle {p['style']}"
        if k == "convert":
            return f"Set-Disk -Number {d} -PartitionStyle {p['style']}"
        if k == "create":
            letter = p.get("letter", "auto")
            la = "-AssignDriveLetter" if letter == "auto" else (f"-DriveLetter {letter}" if letter else "")
            mbr = ""
            if p.get("style") == "MBR":
                mbr = "-MbrType FAT32" if p.get("fs") == "FAT32" else "-MbrType IFS"
            s = (f"$p = New-Partition -DiskNumber {d} -Offset {self.offset} -Size {int(p['size']) // MiB * MiB} "
                 f"{la} {mbr}".rstrip())
            if p.get("fs"):
                s += (f"; Format-Volume -Partition $p -FileSystem {p['fs']} -NewFileSystemLabel {_q(p.get('label', ''))} "
                      f"-Confirm:$false -Force | Out-Null")
            return s
        ref = _part_ref(d)
        if k == "delete":
            return f"Remove-Partition {ref} -Confirm:$false"
        if k == "format":
            au = f" -AllocationUnitSize {int(p['cluster'])}" if p.get("cluster") else ""
            return (f"Format-Volume -Partition (Get-Partition {ref}) -FileSystem {p['fs']} "
                    f"-NewFileSystemLabel {_q(p.get('label', ''))}{au} -Confirm:$false -Force | Out-Null")
        if k == "resize":
            return f"Resize-Partition {ref} -Size {int(p['size']) // MiB * MiB} -Confirm:$false"
        if k == "letter":
            new, old = p.get("letter", ""), p.get("old", "")
            if new:
                return f"Set-Partition {ref} -NewDriveLetter {new}"
            return f"Remove-PartitionAccessPath {ref} -AccessPath {_q(old + ':' + chr(92))}"
        if k == "label":
            return f"Get-Partition {ref} | Get-Volume | Set-Volume -NewFileSystemLabel {_q(p['label'])}"
        if k == "active":
            return f"Set-Partition {ref} -IsActive $true"
        raise ValueError(k)


class OpQueue:
    """Pending operations + the virtual layout they produce."""

    def __init__(self) -> None:
        self.real: list[Disk] = []
        self.ops: list[Op] = []

    def set_real(self, disks: list[Disk]) -> None:
        self.real = disks

    def virtual(self) -> list[Disk]:
        disks = {d.number: copy.deepcopy(d) for d in self.real}
        for op in self.ops:
            op.apply_virtual(disks)
        return [disks[k] for k in sorted(disks)]

    def add(self, op: Op) -> None:
        """Validate against the current preview, then queue. Raises ValueError if not allowed."""
        disks = {d.number: d for d in self.virtual()}
        op.apply_virtual(disks)
        self.ops.append(op)

    def undo(self) -> Op | None:
        return self.ops.pop() if self.ops else None

    def clear(self) -> None:
        self.ops.clear()


def run_op(op: Op) -> None:
    """Execute one operation on the real system (Windows, admin). Raises on failure."""
    if not IS_WINDOWS:
        import time
        time.sleep(0.4)
        return
    body = op.script()
    if "$n" in body:
        pre = (f"$n = (Get-Partition -DiskNumber {op.disk} | Where-Object {{ $_.Offset -eq {op.offset} }} | "
               f"Select-Object -First 1).PartitionNumber; if (-not $n) {{ throw 'Partition not found at offset "
               f"{op.offset}' }}; ")
        body = pre + body
    script = "$ErrorActionPreference='Stop'; " + body + "; 'OK'"
    out = powershell(script, timeout=3600)
    if not out.strip().endswith("OK"):
        raise RuntimeError(out.strip()[-400:] or "The operation failed.")


def supported_size(disk: int, offset: int) -> tuple[int, int] | None:
    """(min, max) size Windows says this partition can be resized to."""
    if not IS_WINDOWS:
        return None
    try:
        d = powershell_json(
            f"$n = (Get-Partition -DiskNumber {disk} | Where-Object {{ $_.Offset -eq {offset} }}).PartitionNumber; "
            f"Get-PartitionSupportedSize -DiskNumber {disk} -PartitionNumber $n | ConvertTo-Json -Compress", timeout=120)
        return int(d["SizeMin"]), int(d["SizeMax"])
    except Exception:
        return None


def check_volume(letter: str) -> str:
    out = powershell(f"Repair-Volume -DriveLetter {letter} -Scan", timeout=3600).strip()
    return {"NoErrorsFound": "No errors found.",
            "ScanNeeded": "Problems found — run a full check (chkdsk) to fix them.",
            "SpotFixNeeded": "Problems found — a quick fix (spot fix) is needed."}.get(out, out or "Done.")


def set_offline(disk: int, offline: bool) -> None:
    powershell(f"$ErrorActionPreference='Stop'; Set-Disk -Number {disk} -IsOffline ${str(offline).lower()}")


def describe(op: Op, disks: list[Disk]) -> str:
    return op.desc


def demo_disks() -> list[Disk]:
    """Sample layout for development on non-Windows systems."""
    d0 = Disk(0, "Samsung SSD 980 PRO 1TB", 1000204886016, "GPT", "NVMe", True, True, health="Healthy")
    off = MiB
    for num, size, fs, lab, let, t, boot, system in [
        (1, 100 * MiB, "FAT32", "", "", "System", False, True),
        (2, 16 * MiB, "", "", "", "Reserved", False, False),
        (3, 930 * GiB, "NTFS", "Windows", "C", "Basic", True, False),
        (4, 750 * MiB, "NTFS", "", "", "Recovery", False, False),
    ]:
        d0.parts.append(Part(0, num, off, size, fs, lab, let, t, int(size * 0.41) if fs else None, boot, system))
        off += size
    d1 = Disk(1, "WDC WD40EZAX 4TB", 4000787030016, "GPT", "SATA", health="Healthy")
    d1.parts.append(Part(1, 1, 17 * MiB, 2000 * GiB, "NTFS", "Media", "D", "Basic", 1400 * GiB))
    d1.parts.append(Part(1, 2, 17 * MiB + 2000 * GiB + 600 * GiB, 700 * GiB, "NTFS", "Backup", "E", "Basic", 210 * GiB))
    d2 = Disk(2, "SanDisk Ultra USB 3.0", 61530439680, "MBR", "USB", health="Healthy")
    d2.parts.append(Part(2, 1, MiB, 61530439680 - MiB, "exFAT", "SANDISK", "F", "IFS", 4 * GiB, is_active=True))
    d3 = Disk(3, "Crucial MX500 500GB", 500107862016, "RAW", "SATA", health="Healthy")
    return [d0, d1, d2, d3]
