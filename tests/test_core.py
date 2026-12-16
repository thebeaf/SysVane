import sys, os, time, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sysvane.core.updates import parse_winget_upgrade
from sysvane.core.utils import split_command
from sysvane.core.software import build_uninstall_command, Program
from sysvane.core import storage

sample = ("   - \r   \\ \r   | \r\x1b[2K"
"Name                                 Id                              Version          Available        Source\r\n"
"--------------------------------------------------------------------------------------------------------------\r\n"
"Microsoft Edge                       Microsoft.Edge                  131.0.2903.86    131.0.2903.99    winget\r\n"
"7-Zip 24.08 (x64)                    7zip.7zip                       24.08            24.09            winget\r\n"
"Mozilla Firefox (x64 en-US)          Mozilla.Firefox                 133.0            133.0.3          winget\r\n"
"Visual Studio Code                   Microsoft.VisualStudioCode      Unknown          1.96.0           winget\r\n"
"4 upgrades available.\r\n\r\n"
"The following packages have an upgrade available, but require explicit targeting for upgrade:\r\n"
"Name    Id              Version Available Source\r\n"
"------------------------------------------------\r\n"
"Discord Discord.Discord 1.0.9   1.0.9175  winget\r\n")
rows = parse_winget_upgrade(sample)
for r in rows: print(r)
assert [r.id for r in rows] == ["Microsoft.Edge","7zip.7zip","Mozilla.Firefox","Microsoft.VisualStudioCode","Discord.Discord"]
assert rows[1].available == "24.09" and rows[1].name == "7-Zip 24.08 (x64)"
assert rows[-1].explicit and not rows[0].explicit
assert parse_winget_upgrade("No installed package found matching input criteria.\r\n") == []

# misaligned (wide chars) row falls back to right-split
wide = ("Name           Id              Version   Available Source\n"
        "---------------------------------------------------------\n"
        "微信 WeChat      Tencent.WeChat 3.9.10    3.9.12    winget\n")
r = parse_winget_upgrade(wide)[0]; print(r)
assert r.id == "Tencent.WeChat" and r.available == "3.9.12"

assert split_command('"C:\\Program Files\\App\\unins000.exe" /SILENT') == ("C:\\Program Files\\App\\unins000.exe", "/SILENT")
assert split_command('C:\\Program Files\\Foo\\uninstall.exe --remove') == ("C:\\Program Files\\Foo\\uninstall.exe", "--remove")
p = Program("x","1","","",0,"MsiExec.exe /I{12345678-1234-1234-1234-123456789ABC}","","","","","")
assert build_uninstall_command(p) == ("msiexec.exe", "/x {12345678-1234-1234-1234-123456789ABC}")
assert build_uninstall_command(p, quiet=True)[1].endswith("/qb")
print("parsers OK")

events = []
res = storage.run_benchmark(storage.BenchConfig(folder=tempfile.gettempdir(), size_mb=128, random_seconds=1.0), progress=events.append)
for r in res: print(f"{storage.TEST_NAMES[r.test]:<28} {r.mb_s:8.1f} MB/s  {r.iops:8.0f} IOPS")
assert len(res) == 4 and all(r.mb_s > 0 for r in res)
assert not [f for f in os.listdir(tempfile.gettempdir()) if f.startswith("sysvane_bench")]
print("benchmark OK,", len(events), "progress events")

import subprocess
from sysvane.core.monitor import kill_process
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
k, errs = kill_process(child.pid); child.wait(timeout=5)
assert k == 1 and child.returncode is not None
print("kill OK")

# ---- v0.2: winget live progress
import io
from sysvane.core.updates import stream_winget_output
raw = (b"Found Google Chrome [Google.Chrome] Version 131.0\r\n"
       b"Downloading https://dl.google.com/chrome.msi\r\n"
       b"  \xe2\x96\x88\xe2\x96\x88\xe2\x96\x92\xe2\x96\x92  12.0 MB / 120 MB\r"
       b"  \xe2\x96\x88\xe2\x96\x88\xe2\x96\x88\xe2\x96\x88  60.0 MB / 120 MB\r"
       b"  \xe2\x96\x88\xe2\x96\x88\xe2\x96\x88\xe2\x96\x88  120 MB / 120 MB\r\n"
       b"Successfully verified installer hash\r\nStarting package install...\r\n"
       b"  \xe2\x96\x88\xe2\x96\x88\xe2\x96\x92  45%\r\nSuccessfully installed\r\n")
logs, events = [], []
stream_winget_output(io.BytesIO(raw), logs.append, events.append)
fr = [round(e["fraction"], 2) for e in events if e["phase"] == "downloading" and e["fraction"]]
assert fr == [0.1, 0.5, 1.0], fr
assert [e["phase"] for e in events][-3:] == ["installing", "working", "installed"], events
assert not any("MB /" in l for l in logs) and "Successfully installed" in logs
print("winget progress OK")

# ---- RSS parsing (Google News style)
from sysvane.core.feeds import parse_rss
rss = b"""<?xml version="1.0"?><rss><channel>
<item><title>Snow expected in Boise - Idaho Statesman</title><link>https://n.example/1</link>
<pubDate>Tue, 15 Dec 2026 18:00:00 GMT</pubDate><source url="https://idahostatesman.com">Idaho Statesman</source></item>
<item><title>Older &amp; wiser</title><link>https://n.example/2</link><pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""
items = parse_rss(rss)
assert items[0].title == "Snow expected in Boise" and items[0].source == "Idaho Statesman"
assert items[1].title == "Older & wiser"
print("rss OK")

# ---- registry path rules
from sysvane.core.regclean import target_path
assert target_path('"C:\\Program Files\\App\\unins000.exe" /S') == "C:\\Program Files\\App\\unins000.exe"
assert target_path("C:\\Program Files\\Common Files\\x y.dll", plain=True) == "C:\\Program Files\\Common Files\\x y.dll"
assert target_path("MsiExec.exe /X{1234}") is None and target_path("app.exe") is None
assert target_path("C:\\Program Files\\WindowsApps\\a\\b.exe") is None
print("regclean rules OK")

# ---- health checks run (platform-appropriate subset)
from sysvane.core.health import run_checks
cs = run_checks({"badge_updates": 2, "registry_issues": 3})
assert any(c.id == "app_updates" and c.level == "warn" for c in cs)
print("health OK:", len(cs), "checks")

# ---- v0.3: file operations
import threading

from sysvane.core import fileops as F
root = tempfile.mkdtemp(); A = os.path.join(root, "A"); B = os.path.join(root, "B")
os.makedirs(os.path.join(A, "proj", "sub")); os.makedirs(B)
for p, n in [("proj/a.txt", 1000), ("proj/sub/b.bin", 9_000_000), ("top.txt", 10)]:
    with open(os.path.join(A, p), "wb") as f: f.write(os.urandom(n))
ev = []
r = F.transfer([os.path.join(A, "proj"), os.path.join(A, "top.txt")], B, progress=ev.append)
assert r.done == 2 and not r.errors and r.files == 3 and os.path.getsize(os.path.join(B, "proj/sub/b.bin")) == 9_000_000, r
print("copy ok", r.bytes, "bytes,", len(ev), "progress events")
print("conflicts:", F.conflicts([os.path.join(A, "top.txt")], B))
r = F.transfer([os.path.join(A, "top.txt")], B, policy="rename"); assert os.path.exists(os.path.join(B, "top (2).txt"))
r = F.transfer([os.path.join(A, "top.txt")], B, policy="skip"); assert r.skipped
r = F.transfer([os.path.join(A, "top.txt")], A); assert os.path.exists(os.path.join(A, "top (2).txt"))  # duplicate in place
r = F.transfer([os.path.join(A, "proj")], os.path.join(A, "proj", "sub")); assert r.errors and "into itself" in r.errors[0]
r = F.transfer([os.path.join(A, "proj")], B, move=True, policy="replace")       # merge-move onto existing
assert not os.path.exists(os.path.join(A, "proj")) and os.path.exists(os.path.join(B, "proj/sub/b.bin")), r
r = F.transfer([os.path.join(B, "proj")], A, move=True)                          # same-volume rename
assert os.path.exists(os.path.join(A, "proj/a.txt")) and not os.path.exists(os.path.join(B, "proj"))
print("move/rename/skip/self-copy ok")
c = threading.Event(); c.set()
r = F.transfer([os.path.join(A, "proj")], B, cancel=c); assert r.cancelled
sizes = F.folder_sizes([os.path.join(A, "proj")]); print("folder size", sizes)
r = F.delete([os.path.join(B, "top.txt"), os.path.join(A, "proj")], permanent=True)
assert r.done == 2 and not os.path.exists(os.path.join(A, "proj")); print("delete ok")
from sysvane.pages.files import hexdump
assert hexdump(b"Amiga!\x00\x01").startswith("00000000  41 6D 69 67 61 21 00 01")
print("hexdump ok")

# ---- v0.4: disk usage model + NTFS MFT reader
import numpy as np
from sysvane.core.diskscan import ScanResult, scan_walk
N = 7
par = np.array([-1, 0, 0, 1, 1, 2, 2]); isd = np.array([1, 1, 1, 0, 0, 0, 0], bool)
sz = np.array([0, 0, 0, 100, 50, 30, 20])
r = ScanResult(["root", "a", "b", "x.jpg", "y.txt", "z.jpg", "w"], par, sz, sz, np.zeros(N), isd, np.ones(N, bool), 0, "/R", "t")
assert r.size[0] == 200 and r.size[1] == 150 and list(r.children(0)) == [1, 2] and r.files[0] == 4
assert r.extension_stats()[0] == (".jpg", 130, 2)
r.remove(3); assert r.size[0] == 100 and r.size[1] == 50
w = scan_walk(os.path.dirname(os.path.abspath(__file__)))
assert w.count_files > 0 and w.size[w.root] > 0
print("scan model ok")
img = os.environ.get("SYSVANE_NTFS_IMAGE", "/tmp/ntfs.img")      # optional: an NTFS image to verify against
if os.path.exists(img):
    from sysvane.core import mft
    from sysvane.core.diskscan import scan_mft
    m = scan_mft("/", source=mft.ImageSource(img))
    assert m.count_files > 0 and m.lookup("/$MFT") is not None
    print(f"MFT image ok: {m.count_files:,} files, {m.count_dirs:,} folders in {m.elapsed:.2f}s")

# ---- v0.5: partition queue safety + USB writer
from sysvane.core.disks import OpQueue, Op, demo_disks, MiB as _MiB, GiB as _GiB
q = OpQueue(); q.set_real(demo_disks()); c = q.real[0].parts[2]
for bad in (Op("delete", 0, c.offset), Op("format", 0, q.real[0].parts[0].offset, {"fs": "NTFS"}), Op("wipe", 0, -1, {"style": "GPT"})):
    try:
        q.add(bad); raise AssertionError("unsafe op allowed: " + bad.kind)
    except ValueError:
        pass
q.add(Op("resize", 0, c.offset, {"size": 800 * _GiB}))
gap = [g for g in {d.number: d for d in q.virtual()}[0].gaps() if g.size > _GiB][0]
q.add(Op("create", 0, gap.offset, {"size": 10 * _GiB, "fs": "NTFS", "style": "GPT"}))
assert "New-Partition -DiskNumber 0 -Offset" in q.ops[1].script()
print("partition queue ok")
import tempfile, gzip as _gz
from sysvane.core import usbwrite as U
td = tempfile.mkdtemp()
img = bytearray(os.urandom(3 * _MiB + 1234)); img[510:512] = b"\x55\xaa"; img[446 + 4] = 0x0C
open(f"{td}/t.img", "wb").write(img); open(f"{td}/t.img.gz", "wb").write(_gz.compress(bytes(img)))
for src in ("t.img", "t.img.gz"):
    info = U.analyze(f"{td}/{src}"); s, cnt = U.open_stream(f"{td}/{src}")
    tgt = U.FileTarget(f"{td}/usb.bin", 8 * _MiB); r = U.write_raw(s, tgt, cnt, info.data_size, verify=True); tgt.close(); s.close()
    assert open(f"{td}/usb.bin", "rb").read(len(img)) == bytes(img) and r["verified"]
class _Fake(U.FileTarget):
    def write(self, o, d): super().write(o % (4 * _MiB), d)
    def read(self, o, n): return super().read(o % (4 * _MiB), n)
assert U.check_bad_blocks(_Fake(f"{td}/fake.bin", 32 * _MiB))["fake_suspected"]
from sysvane.core.unattend import WinOptions, build
import xml.etree.ElementTree as _ET
_ET.fromstring(build(WinOptions(True, True, "Test", True, True, "en-US")))
print("usb writer ok")
for name in ("linux_hybrid.iso", "win_like.iso"):                       # optional real ISOs
    p = "/tmp/isotest/" + name
    if os.path.exists(p):
        i = U.analyze(p); print(f"  {name}: {i.summary}")

# ---- v0.7: CREDITS.md parsing for the About page
import tempfile as _tf
from sysvane.pages.about import read_credits
_c = os.path.join(_tf.mkdtemp(), "CREDITS.md")
open(_c, "w", encoding="utf-8").write(
    "# Thank you\n\nIntro text.\n\n    - Example Person (ignored: indented)\n\n## Testers\n- Andy\n"
    "- [Jane Doe](https://github.com/janedoe): found the USB bug\n- Sam — tested on Windows 10\n\n## Contributors\n\n## Special thanks\n- Pat: ideas\n")
_g = read_credits(_c)
assert [h for h, _ in _g] == ["Testers", "Special thanks"], _g
assert _g[0][1] == [("Andy", "", ""), ("Jane Doe", "https://github.com/janedoe", "found the USB bug"),
                    ("Sam", "", "tested on Windows 10")], _g
assert _g[1][1] == [("Pat", "", "ideas")]
assert read_credits(os.path.join(_tf.mkdtemp(), "missing.md")) == []
assert read_credits("CREDITS.md") == []      # the shipped file has headings but nobody listed yet
print("credits parsing ok")

# ---- v0.7: tip button link comes from FUNDING.yml
import sysvane.pages.about as _about
_d = _tf.mkdtemp(); os.makedirs(os.path.join(_d, ".github"))
_orig_root = _about.app_root
_about.app_root = lambda: _d
open(os.path.join(_d, ".github", "FUNDING.yml"), "w").write("# github: [someone]\n")
assert _about.tip_link() == ("", "")
open(os.path.join(_d, ".github", "FUNDING.yml"), "w").write("# note\ngithub: [thebeaf]\nko_fi: x\n")
assert _about.tip_link() == ("https://github.com/sponsors/thebeaf", "Sponsor on GitHub")
open(os.path.join(_d, ".github", "FUNDING.yml"), "w").write("ko_fi: thebeaf\n")
assert _about.tip_link()[0] == "https://ko-fi.com/thebeaf"
_about.app_root = _orig_root
assert _about.tip_link() == ("https://github.com/sponsors/Thebeaf", "Sponsor on GitHub")   # shipped file
print("tip link ok")
