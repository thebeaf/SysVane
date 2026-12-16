from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout

from ..core.utils import APP_NAME, APP_VERSION, app_root, open_url, reveal_in_explorer, vendor_dir
from ..ui.widgets import Card, button, label
from .base import Page

AUTHOR = "TheBeaf"
WEBSITE = "https://www.thebeaf.net"
WEBSITE_LABEL = "www.thebeaf.net"
COPYRIGHT = f"Copyright © 2026 {AUTHOR}"
# Tip jar. Normally read from .github/FUNDING.yml (the same file that turns on GitHub's Sponsor
# button), so it's set in one place. Put a full URL here only to override that.
DONATE_URL = ""
DONATE_LABEL = ""
REPO_URL = "https://github.com/Thebeaf/SysVane"   # "Source code" button. Empty = hidden.
OWN_LICENSE = "open source under the MIT License."    # keep in step with LICENSE.txt

# name, what SysVane uses it for, licence, pip distribution names (for version + licence text), info URL
COMPONENTS = [
    # --- runtime and user interface
    ("Python", "Programming language and runtime (its licence also covers the OpenSSL, libffi, zlib, bzip2, "
     "xz and SQLite code it includes)", "PSF-2.0", None, "https://docs.python.org/3/license.html"),
    ("Qt 6 / PySide6", "The user interface (used under the LGPL-3.0 option)",
     "LGPL-3.0 (or GPL-2.0 / GPL-3.0 / commercial)", ["PySide6_Essentials", "PySide6", "shiboken6"],
     "https://doc.qt.io/qtforpython-6/licenses.html"),
    ("psutil", "CPU, memory, disk, network and process data", "BSD-3-Clause", ["psutil"],
     "https://github.com/giampaolo/psutil"),
    ("NumPy", "Fast NTFS index decoding, treemap and benchmark maths",
     "BSD-3-Clause (bundled parts: 0BSD, MIT, Zlib, CC0-1.0; OpenBLAS: BSD-3-Clause)", ["numpy"],
     "https://numpy.org/"),
    # --- Windows integration
    ("pywin32", "Windows APIs (WMI sensors, shortcuts, DPAPI token encryption)", "PSF-2.0", ["pywin32"],
     "https://github.com/mhammond/pywin32"),
    ("pythonnet", "Loads the LibreHardwareMonitor .NET library", "MIT", ["pythonnet"],
     "https://github.com/pythonnet/pythonnet"),
    ("clr-loader", ".NET runtime loader used by pythonnet", "MIT", ["clr_loader", "clr-loader"],
     "https://github.com/pythonnet/clr-loader"),
    ("cffi", "C interface used by clr-loader and cryptography", "MIT-0", ["cffi"], "https://cffi.readthedocs.io/"),
    ("pycparser", "C parser used by cffi", "BSD-3-Clause", ["pycparser"], "https://github.com/eliben/pycparser"),
    ("PyWinRT", "Windows Location services", "MIT", ["winrt-runtime"], "https://github.com/pywinrt/pywinrt"),
    # --- hardware sensors (downloaded by setup_sensors.ps1 into vendor\lhm)
    ("LibreHardwareMonitor", "Temperatures, fans, clocks, power", "MPL-2.0", None,
     "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor"),
    ("HidSharp", "USB device access (ships with LibreHardwareMonitor)", "Apache-2.0", None,
     "https://www.zer7.com/software/hidsharp"),
    ("DiskInfoToolkit", "Drive sensors (ships with LibreHardwareMonitor)", "MPL-2.0", None,
     "https://github.com/Blacktempel/DiskInfoToolkit"),
    ("RAMSPDToolkit", "Memory module sensors (ships with LibreHardwareMonitor)", "MPL-2.0", None,
     "https://github.com/Blacktempel/RAMSPDToolkit"),
    ("PawnIO modules", "Sensor access modules loaded by LibreHardwareMonitor", "LGPL-2.1", None,
     "https://github.com/namazso/PawnIO.Modules"),
    (".NET libraries", "System.Management and other Microsoft .NET packages that ship with LibreHardwareMonitor",
     "MIT", None, "https://github.com/dotnet/runtime"),
    # --- Microsoft 365 sign-in
    ("MSAL for Python", "Microsoft 365 sign-in", "MIT", ["msal"],
     "https://github.com/AzureAD/microsoft-authentication-library-for-python"),
    ("pymsalruntime", "Windows single sign-on (Web Account Manager broker)", "MIT", ["pymsalruntime"],
     "https://pypi.org/project/pymsalruntime/"),
    ("Requests", "HTTP for the sign-in library", "Apache-2.0", ["requests"], "https://requests.readthedocs.io/"),
    ("urllib3", "HTTP connections (used by Requests)", "MIT", ["urllib3"], "https://github.com/urllib3/urllib3"),
    ("idna", "International domain names (used by Requests)", "BSD-3-Clause", ["idna"],
     "https://github.com/kjd/idna"),
    ("charset-normalizer", "Text encoding detection (used by Requests)", "MIT", ["charset_normalizer",
     "charset-normalizer"], "https://github.com/jawah/charset_normalizer"),
    ("certifi", "Trusted certificate list for secure connections (used by Requests)", "MPL-2.0", ["certifi"],
     "https://github.com/certifi/python-certifi"),
    ("PyJWT", "Reads sign-in tokens", "MIT", ["PyJWT"], "https://github.com/jpadilla/pyjwt"),
    ("cryptography", "Token signature checks (includes OpenSSL, Apache-2.0)", "Apache-2.0 or BSD-3-Clause",
     ["cryptography"], "https://github.com/pyca/cryptography"),
    # --- build tools (their runtime parts are inside the .exe / installer)
    ("PyInstaller", "Builds the stand-alone .exe (its bootloader is inside SysVane.exe)",
     "GPL-2.0+ with bootloader exception", ["pyinstaller"], "https://pyinstaller.org/en/stable/license.html"),
    ("Inno Setup", "Builds the installer (its setup engine is inside the installer)", "Inno Setup License", None,
     "https://jrsoftware.org/isinfo.php"),
]

SERVICES = [
    ("Open-Meteo", "Weather forecasts", "Data CC BY 4.0 · free API for non-commercial use", "https://open-meteo.com/"),
    ("Google News, AP, Reuters, BBC, NPR", "Headlines (RSS)", "Headlines © their publishers; links open the original",
     "https://news.google.com/"),
    ("ipapi.co · ipinfo.io · BigDataCloud", "Approximate location", "Free tiers; used only when Windows Location isn't",
     "https://ipapi.co/"),
    ("Microsoft Graph", "Outlook and Teams calendar, Outlook inbox", "Microsoft APIs Terms of Use · your own "
     "account and app registration", "https://learn.microsoft.com/graph/overview"),
    ("winget (Windows Package Manager)", "App updates", "MIT · part of Windows", "https://github.com/microsoft/winget-cli"),
    ("Segoe Fluent Icons", "Sidebar and toolbar icons", "Microsoft font that ships with Windows (not redistributed)",
     "https://learn.microsoft.com/windows/apps/design/style/segoe-fluent-icons-font"),
]


def tip_link() -> tuple[str, str]:
    """(url, button text) for the tip button, or ("", "") when none is set up."""
    if DONATE_URL:
        return DONATE_URL, DONATE_LABEL or "Support SysVane"
    import re
    for path in (os.path.join(app_root(), ".github", "FUNDING.yml"), os.path.join(app_root(), "FUNDING.yml")):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        found = {}
        for line in lines:
            m = re.match(r"^\s*(github|ko_fi|buy_me_a_coffee)\s*:\s*\[?\s*([A-Za-z0-9_.-]+)", line)
            if m and not line.lstrip().startswith("#"):
                found.setdefault(m[1], m[2])
        if "github" in found:
            return f"https://github.com/sponsors/{found['github']}", "Sponsor on GitHub"
        if "ko_fi" in found:
            return f"https://ko-fi.com/{found['ko_fi']}", "Buy me a coffee"
        if "buy_me_a_coffee" in found:
            return f"https://buymeacoffee.com/{found['buy_me_a_coffee']}", "Buy me a coffee"
        return "", ""
    return "", ""


def read_credits(path: str | None = None) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """CREDITS.md -> [(heading, [(name, url, note)])], empty headings left out.

    An entry is a line "- Name", "- Name: note" or "- [Name](https://...): note" under a "## Heading".
    Indented lines (the examples in the file's intro) are ignored.
    """
    import re
    path = path or os.path.join(app_root(), "CREDITS.md")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    groups: list[tuple[str, list[tuple[str, str, str]]]] = []
    link = re.compile(r"^\[(?P<name>[^\]]+)\]\((?P<url>https?://[^)\s]+)\)(?P<rest>.*)$")
    for line in lines:
        if line.startswith("## "):
            groups.append((line[3:].strip(), []))
        elif line.startswith("- ") and groups:
            entry = line[2:].strip()
            name, url, rest = entry, "", ""
            m = link.match(entry)
            if m:
                name, url, rest = m["name"].strip(), m["url"], m["rest"]
            else:
                for sep in (": ", " — ", " – ", " - "):
                    if sep in entry and "://" not in entry.split(sep, 1)[0]:
                        name, rest = entry.split(sep, 1)
                        break
            note = rest.strip().lstrip(":—-–").strip()
            if name.strip():
                groups[-1][1].append((name.strip(), url, note))
    return [(h, people) for h, people in groups if people]


def _dist_info(names: list[str] | None) -> tuple[str, str | None]:
    """(version, licence text) from installed package metadata, if available."""
    if not names:
        return "", None
    from importlib import metadata
    version, text = "", None
    for n in names:
        try:
            dist = metadata.distribution(n)
        except metadata.PackageNotFoundError:
            continue
        version = version or dist.version
        for f in dist.files or []:
            low = str(f).lower()
            if any(k in os.path.basename(low) for k in ("license", "licence", "copying")) and not low.endswith(".py"):
                try:
                    t = f.read_text(encoding="utf-8")
                except Exception:
                    continue
                if t and len(t) > 200:
                    text = (text + "\n\n" + "─" * 60 + "\n\n" if text else "") + f"[{f}]\n\n" + t
        if text:
            break
    return version, text


SPDX = {"NumPy": "BSD-3-Clause", "Python": "PSF-2.0", "Qt 6 / PySide6": "LGPL-3.0-only", "psutil": "BSD-3-Clause",
        "pywin32": "PSF-2.0", "pythonnet": "MIT", "clr-loader": "MIT", "cffi": "MIT-0", "pycparser": "BSD-3-Clause",
        "PyWinRT": "MIT", "LibreHardwareMonitor": "MPL-2.0", "HidSharp": "Apache-2.0", "DiskInfoToolkit": "MPL-2.0",
        "RAMSPDToolkit": "MPL-2.0", "PawnIO modules": "LGPL-2.1-only", ".NET libraries": "MIT",
        "MSAL for Python": "MIT", "pymsalruntime": "MIT", "Requests": "Apache-2.0", "urllib3": "MIT",
        "idna": "BSD-3-Clause", "charset-normalizer": "MIT", "certifi": "MPL-2.0", "PyJWT": "MIT",
        "cryptography": "Apache-2.0", "PyInstaller": "GPL-2.0-or-later", "Inno Setup": "InnoSetup"}


def _local_license(name: str) -> str | None:
    lic = os.path.join(app_root(), "licenses")
    paths = {"Python": [os.path.join(sys.base_prefix, "LICENSE.txt"), os.path.join(sys.base_prefix, "LICENSE")],
             "LibreHardwareMonitor": [os.path.join(vendor_dir("lhm"), "LICENSE"), os.path.join(vendor_dir("lhm"), "LICENSE.txt")],
             # same MPL-2.0 text as LibreHardwareMonitor's
             "DiskInfoToolkit": [os.path.join(vendor_dir("lhm"), "LICENSE"), os.path.join(lic, "mpl-2.0.txt")],
             "RAMSPDToolkit": [os.path.join(vendor_dir("lhm"), "LICENSE"), os.path.join(lic, "mpl-2.0.txt")],
             "PawnIO modules": [os.path.join(lic, "lgpl-2.1.txt")],
             "Qt 6 / PySide6": [os.path.join(lic, "lgpl-3.0.txt"), os.path.join(lic, "gpl-3.0.txt")],
             "HidSharp": [os.path.join(lic, "apache-2.0.txt")]}
    texts = []
    for p in paths.get(name, []):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                texts.append(f.read())
        except OSError:
            continue
        if name != "Qt 6 / PySide6":
            break
    return ("\n\n" + "─" * 60 + "\n\n").join(texts) if texts else None


class TextDialog(QDialog):
    def __init__(self, title: str, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 640)
        lay = QVBoxLayout(self)
        ed = QPlainTextEdit(text)
        ed.setReadOnly(True)
        lay.addWidget(ed, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Close", "Primary", on_click=self.accept))
        lay.addLayout(row)


class AboutPage(Page):
    title = "About"
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        from ..app import make_app_icon

        hero = Card(padding=22)
        row = QHBoxLayout()
        row.setSpacing(20)
        icon = QLabel()
        icon.setPixmap(make_app_icon().pixmap(84, 84))
        row.addWidget(icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        name = label(f"{APP_NAME}", "HugeValue")
        col.addWidget(name)
        col.addWidget(label(f"Version {APP_VERSION}  ·  System toolkit for Windows 11", "Muted"))
        col.addSpacing(8)
        col.addWidget(label(COPYRIGHT, "MidValue"))
        link = QLabel(f'<a href="{WEBSITE}" style="color:{_accent()}; text-decoration:none;">{WEBSITE_LABEL}</a>')
        link.setObjectName("SectionTitle")
        link.setOpenExternalLinks(True)
        link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        link.setCursor(Qt.PointingHandCursor)
        col.addWidget(link)
        col.addSpacing(6)
        col.addWidget(label(f"{APP_NAME} itself is {OWN_LICENSE}  It is built on the open-source components listed "
                            "below, each under its own licence.", "Faint", wrap=True))
        row.addLayout(col, 1)
        btns = QVBoxLayout()
        btns.addWidget(button("Visit website", "Primary", on_click=lambda: open_url(WEBSITE)))
        tip_url, tip_text = tip_link()
        if tip_url:
            btns.addWidget(button(tip_text, on_click=lambda: open_url(tip_url),
                                  tooltip="SysVane is free for everyone, every feature. Tips go back into "
                                          "its development."))
        if REPO_URL:
            btns.addWidget(button("Source code", on_click=lambda: open_url(REPO_URL)))
        btns.addWidget(button("Licence files", on_click=self._open_license_folder))
        btns.addStretch(1)
        row.addLayout(btns)
        hero.body.addLayout(row)
        self.content.addWidget(hero)

        note = Card("About the licences")
        note.body.addWidget(label(
            "SysVane's own code is MIT-licensed: anyone may use, change and share it, including commercially, as "
            "long as the copyright notice and licence text stay with it. Its main open-source foundation, Qt for Python "
            "(PySide6), uses the GNU Lesser GPL v3 — the “library” version of the GPL. The LGPL lets an app keep its own "
            "code under any licence (MIT here), as long as Qt stays a separate library that can be swapped for another version, "
            "its licence text is included, and its source code remains available (it is, from qt.io). The other "
            "components use permissive licences (MIT, BSD, PSF, Apache) or file-level copyleft (MPL-2.0, LGPL-2.1) "
            "that mainly ask for credit, their licence text and — for MPL/LGPL code — that its source stays available, "
            "which the project links below cover. PyInstaller is GPL, but only as a build tool, and its licence "
            "explicitly exempts the programs it packages. The PawnIO driver (GPL-2.0) is not included: you install "
            "it yourself from pawnio.eu.", "Muted", wrap=True))
        self.content.addWidget(note)

        comp = Card("Built with")
        g = QGridLayout()
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(8)
        g.setColumnStretch(1, 3)
        g.setColumnStretch(2, 2)
        for c, h in enumerate(["Component", "Used for", "Licence", "Version", ""]):
            g.addWidget(label(h, "Faint"), 0, c)
        for r, (nm, use, lic, dists, url) in enumerate(COMPONENTS, start=1):
            version, text = _dist_info(dists)
            if nm == "Python":
                version = sys.version.split()[0]
            text = text or _local_license(nm)
            g.addWidget(label(nm, "SectionTitle"), r, 0)
            g.addWidget(label(use, "Muted", wrap=True), r, 1)
            lic_label = label(lic, wrap=True)
            lic_label.setMaximumWidth(260)
            g.addWidget(lic_label, r, 2)
            g.addWidget(label(version or ("—" if dists else ""), "Faint"), r, 3)
            actions = QHBoxLayout()
            actions.setSpacing(2)
            if text:
                actions.addWidget(button("Licence", "Link",
                                         on_click=lambda _=False, t=text, n=nm: TextDialog(f"{n} — licence", t, self).exec()))
            else:   # no local copy: open the licence's official SPDX page
                actions.addWidget(button("Licence", "Link", on_click=lambda _=False, n=nm: open_url(
                    f"https://spdx.org/licenses/{SPDX.get(n, 'MIT')}.html")))
            actions.addWidget(button("Website", "Link", on_click=lambda _=False, u=url: open_url(u)))
            g.addLayout(actions, r, 4)
        comp.body.addLayout(g)
        self.content.addWidget(comp)

        svc = Card("Data and services")
        sg = QGridLayout()
        sg.setHorizontalSpacing(18)
        sg.setVerticalSpacing(8)
        sg.setColumnStretch(2, 1)
        for r, (nm, use, terms, url) in enumerate(SERVICES):
            sg.addWidget(label(nm, "SectionTitle"), r, 0)
            sg.addWidget(label(use, "Muted"), r, 1)
            sg.addWidget(label(terms, wrap=True), r, 2)
            sg.addWidget(button("Website", "Link", on_click=lambda _=False, u=url: open_url(u)), r, 3)
        svc.body.addLayout(sg)
        svc.body.addWidget(label("Weather data by Open-Meteo.com, licensed under CC BY 4.0. Its free API is for "
                                 "non-commercial use; a commercial release of SysVane would need an Open-Meteo "
                                 "API subscription.", "Faint", wrap=True))
        self.content.addWidget(svc)

        thanks = Card("Thanks")
        thanks.body.addWidget(label("Files page inspired by Directory Opus by Jonathan Potter, the Amiga file manager "
                                    "that set the standard for two-pane file management. Disk usage page inspired by "
                                    "WinDirStat; its cushion treemap follows the technique published by Jarke van Wijk "
                                    "and Huub van de Wetering, with squarified layout by Bruls, Huizing and van Wijk. The Partitions and USB creator pages "
                                    "take their workflow from AOMEI Partition Assistant and Rufus by Pete Batard; no code "
                                    "from either is used.",
                                    "Muted", wrap=True))
        self._add_credits(thanks)
        self.content.addWidget(thanks)
        self.content.addStretch(1)

    def _add_credits(self, card: Card) -> None:
        """Testers and contributors from CREDITS.md (edit that file to add people)."""
        import html
        groups = read_credits()
        if not groups:
            return
        accent = _accent()
        for heading, people in groups:
            card.body.addSpacing(6)
            card.body.addWidget(label(heading, "SectionTitle"))
            parts = []
            for name, url, note in people:
                who = (f'<a href="{html.escape(url, quote=True)}" style="color:{accent}; text-decoration:none;">'
                       f'{html.escape(name)}</a>' if url else f"<b>{html.escape(name)}</b>")
                parts.append(who + (f" — {html.escape(note)}" if note else ""))
            lab = QLabel("<br>".join(parts))
            lab.setTextFormat(Qt.RichText)
            lab.setWordWrap(True)
            lab.setOpenExternalLinks(True)
            lab.setTextInteractionFlags(Qt.TextBrowserInteraction)
            card.body.addWidget(lab)

    def _open_license_folder(self) -> None:
        root = app_root()
        target = os.path.join(root, "THIRD_PARTY_NOTICES.md")
        reveal_in_explorer(target if os.path.exists(target) else root)


def _accent() -> str:
    from ..ui import theme
    return theme.ACCENT
