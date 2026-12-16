"""Main window, navigation, and shared app context."""
from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import QLocale, QSettings, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QPushButton, QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .core.m365_service import M365Service
from .core.monitor import ProcessMonitor, SensorMonitor, SystemMonitor
from .core.utils import (APP_NAME, APP_VERSION, IS_WINDOWS, OLD_APP_NAME, is_admin, migrate_from_old_name,
                         relaunch_as_admin, relaunch_as_user)
from .ui import theme
from .ui.widgets import button, label


def _default_unit() -> str:
    return "F" if QLocale.system().measurementSystem() == QLocale.ImperialUSSystem else "C"


class Settings:
    """Typed wrapper around QSettings (stored in the registry under HKCU\\Software\\SysVane)."""
    DEFAULTS = {"temp_unit": None, "refresh_ms": 1000, "start_as_admin": False, "theme": "system",
                "loc_mode": "auto", "loc_manual": "", "news_world": "AP News",
                "m365_mail": True, "m365_remind": 5, "m365_days": 7}

    def __init__(self) -> None:
        self._q = QSettings(APP_NAME, APP_NAME)
        if not self._q.allKeys():                   # first run after the rename from SysDeck
            old = QSettings(OLD_APP_NAME, OLD_APP_NAME)
            for k in old.allKeys():
                self._q.setValue(k, old.value(k))
            self._q.sync()

    def get(self, key):
        default = self.DEFAULTS[key]
        if key == "temp_unit" and default is None:
            default = _default_unit()
        val = self._q.value(key, default)
        if isinstance(default, bool):
            return val in (True, "true", "1", 1)
        if isinstance(default, int):
            try:
                return int(val)
            except (TypeError, ValueError):
                return default
        return val if val is not None else default

    def set(self, key, value) -> None:
        self._q.setValue(key, value)

    def raw(self, key: str, default: str = "") -> str:
        v = self._q.value(key, default)
        return v if isinstance(v, str) else default

    def set_raw(self, key: str, value: str) -> None:
        self._q.setValue(key, value)

    temp_unit = property(lambda self: self.get("temp_unit"))
    refresh_ms = property(lambda self: self.get("refresh_ms"))
    start_as_admin = property(lambda self: self.get("start_as_admin"))


class AppContext:
    def __init__(self, window: "MainWindow") -> None:
        self.window = window
        self.settings = Settings()
        self.cache: dict = {}          # cross-page facts (update counts etc.) for Suggestions
        ms = self.settings.refresh_ms
        self.system = SystemMonitor(ms)
        self.processes = ProcessMonitor(max(ms, 2000))
        self.sensors = SensorMonitor(max(ms, 2000))
        self.m365 = M365Service(self.settings)

    def navigate(self, key: str) -> None:
        self.window.go(key)

    def request_admin(self) -> None:
        if relaunch_as_admin():
            QApplication.quit()

    def request_user(self) -> None:
        if relaunch_as_user():
            QApplication.quit()

    def apply_refresh(self, ms: int) -> None:
        self.system.set_interval(ms)
        self.processes.set_interval(max(ms, 2000))
        self.sensors.set_interval(max(ms, 2000))

    def apply_theme(self, mode: str) -> None:
        self.settings.set("theme", mode)
        theme.apply(QApplication.instance(), mode)

    def set_badge(self, key: str, count: int) -> None:
        self.cache[f"badge_{key}"] = count
        self.window.set_badge(key, count)


# (section, [(key, label, Segoe Fluent Icons glyph)])
NAV = [
    ("Overview", [("dashboard", "Dashboard", "\uE80F"), ("calendar", "Calendar & mail", "\uE787"),
                  ("suggestions", "Suggestions", "\uE82F"),
                  ("news", "News & weather", "\uE909")]),
    ("Monitor", [("processes", "Processes", "\uE9D9"), ("sysinfo", "System info", "\uE7F8"),
                 ("storage", "Storage", "\uEDA2")]),
    ("Tools", [("files", "Files", "\uEC50"), ("diskusage", "Disk usage", "\uEB05"),
               ("partitions", "Partitions", "\uEDA2"), ("usb", "USB creator", "\uE88E"),
               ("benchmarks", "Benchmarks", "\uEC4A")]),
    ("Maintain", [("software", "Software", "\uE71D"), ("registry", "Registry cleaner", "\uE74D"),
                  ("updates", "Updates", "\uE895")]),
]


class NavButton(QPushButton):
    def __init__(self, text: str, glyph: str) -> None:
        super().__init__()
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.base_text = text
        self.glyph = glyph
        self.badge = 0
        self._refresh()

    def _refresh(self) -> None:
        txt = self.base_text.replace("&", "&&") + (f"   ({self.badge})" if self.badge else "")
        self.setText(("     " if theme.ICON_FONT else "") + txt)

    def set_badge(self, n: int) -> None:
        self.badge = n
        self._refresh()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor("ACCENT"))
            h = 16
            p.drawRoundedRect(2, (self.height() - h) // 2, 3, h, 1.5, 1.5)
        if theme.ICON_FONT:
            f = QFont(theme.ICON_FONT)
            f.setPointSizeF(11.5)
            p.setFont(f)
            p.setPen(theme.qcolor("TEXT" if self.isChecked() or self.underMouse() else "TEXT_2"))
            p.drawText(14, 0, 24, self.height(), Qt.AlignVCenter | Qt.AlignLeft, self.glyph)
        p.end()


def make_app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#1f2a30"))
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.setBrush(QColor("#60cdff"))
    for i, h in enumerate((18, 34, 26, 44)):
        p.drawRoundedRect(12 + i * 11, 52 - h, 7, h, 3, 3)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        admin = is_admin()
        self.setWindowTitle(APP_NAME + ("  ·  Administrator" if admin else ""))
        self.setWindowIcon(make_app_icon())
        self.resize(1360, 900)
        self.setMinimumSize(QSize(1080, 720))
        self.ctx = AppContext(self)

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(236)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(12, 18, 12, 14)
        sv.setSpacing(1)
        title_row = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(make_app_icon().pixmap(28, 28))
        title_row.addWidget(logo)
        title_row.addWidget(label(APP_NAME, "AppTitle"))
        title_row.addStretch(1)
        sv.addLayout(title_row)
        sv.addWidget(label("System toolkit", "AppSubtitle"))
        sv.addSpacing(6)

        self.stack = QStackedWidget()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.nav: dict[str, NavButton] = {}
        self.pages: dict[str, QWidget] = {}
        self.page_classes = self._page_classes()
        order = []
        nav_area = QScrollArea()
        nav_area.setWidgetResizable(True)
        nav_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_host = QWidget()
        nv = QVBoxLayout(nav_host)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(1)
        for section, items in NAV:
            nv.addWidget(label(section.upper(), "NavSection"))
            for key, text, glyph in items:
                self._add_nav(nv, key, text, glyph)
                order.append(key)
        nv.addStretch(1)
        nav_area.setWidget(nav_host)
        sv.addWidget(nav_area, 1)

        # mode switch
        mode = QFrame()
        mode.setObjectName("Card")
        mv = QVBoxLayout(mode)
        mv.setContentsMargins(10, 8, 10, 10)
        mv.setSpacing(6)
        chip = label("Administrator mode" if admin else "User mode", "ChipAdmin" if admin else "Chip")
        chip.setAlignment(Qt.AlignCenter)
        mv.addWidget(chip)
        self.mode_btn = button("Switch to User mode" if admin else "Switch to Administrator",
                               "ModeButton", on_click=self.ctx.request_user if admin else self.ctx.request_admin,
                               tooltip=("Restart SysVane without administrator rights" if admin else
                                        "Restart SysVane with administrator rights — needed for CPU temperatures, "
                                        "system-wide registry fixes and ending protected processes"))
        self.mode_btn.setEnabled(IS_WINDOWS)
        mv.addWidget(self.mode_btn)
        sv.addWidget(mode)
        sv.addSpacing(6)
        self._add_nav(sv, "settings", "Settings", "\uE713")
        self._add_nav(sv, "about", "About", "\uE946")
        order.append("settings")

        h.addWidget(side)
        h.addWidget(self.stack, 1)

        for i, key in enumerate(order[:9]):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=key: self.go(k))
        theme.signals.changed.connect(self._theme_changed)
        self.tray: QSystemTrayIcon | None = None
        self._reminded_event = None
        self.ctx.m365.reminder.connect(self._remind)
        self.go("dashboard")

    def _add_nav(self, layout, key: str, text: str, glyph: str) -> None:
        b = NavButton(text, glyph)
        b.clicked.connect(lambda _=False, k=key: self.go(k))
        self.group.addButton(b)
        layout.addWidget(b)
        self.nav[key] = b

    def _page_classes(self):
        from .pages.about import AboutPage
        from .pages.benchmarks import BenchmarksPage
        from .pages.calendar import CalendarPage
        from .pages.files import FilesPage
        from .pages.dashboard import DashboardPage
        from .pages.diskusage import DiskUsagePage
        from .pages.partitions import PartitionsPage
        from .pages.usbcreator import UsbCreatorPage
        from .pages.news import NewsPage
        from .pages.processes import ProcessesPage
        from .pages.registry import RegistryPage
        from .pages.settings import SettingsPage
        from .pages.software import SoftwarePage
        from .pages.storage import StoragePage
        from .pages.suggestions import SuggestionsPage
        from .pages.sysinfo import SysInfoPage
        from .pages.updates import UpdatesPage
        return {"dashboard": DashboardPage, "suggestions": SuggestionsPage, "news": NewsPage,
                "processes": ProcessesPage, "sysinfo": SysInfoPage, "storage": StoragePage,
                "benchmarks": BenchmarksPage, "software": SoftwarePage, "registry": RegistryPage,
                "updates": UpdatesPage, "settings": SettingsPage, "files": FilesPage, "about": AboutPage,
                "diskusage": DiskUsagePage, "partitions": PartitionsPage, "usb": UsbCreatorPage,
                "calendar": CalendarPage}

    def go(self, key: str) -> None:
        if key not in self.pages:   # build pages on first visit -> fast startup
            page = self.page_classes[key](self.ctx)
            self.pages[key] = page
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(self.pages[key])
        self.nav[key].setChecked(True)

    def _remind(self, ev) -> None:
        """Meeting reminder as a Windows notification (via a tray icon created on first use)."""
        from datetime import datetime
        if not QSystemTrayIcon.isSystemTrayAvailable():
            QApplication.alert(self, 10_000)
            return
        if self.tray is None:
            self.tray = QSystemTrayIcon(make_app_icon(), self)
            self.tray.setToolTip(APP_NAME)
            self.tray.messageClicked.connect(self._reminder_clicked)
            self.tray.activated.connect(lambda _r: (self.showNormal(), self.raise_(), self.activateWindow()))
            self.tray.show()
        self._reminded_event = ev
        secs = (ev.start - datetime.now().astimezone()).total_seconds()
        when = "now" if secs < 60 else f"in {int(secs // 60)} min"
        start = ev.start.strftime("%I:%M %p").lstrip("0")
        tail = "  ·  Click to join" if ev.join_url else ""
        self.tray.showMessage(f"{ev.subject}", f"Starts {when} ({start}){tail}",
                              QSystemTrayIcon.Information, 20_000)

    def _reminder_clicked(self) -> None:
        from .core.utils import open_url
        ev = self._reminded_event
        if ev is not None and ev.join_url:
            open_url(ev.join_url)
        else:
            self.showNormal()
            self.activateWindow()
            self.go("calendar")

    def set_badge(self, key: str, n: int) -> None:
        if key in self.nav:
            self.nav[key].set_badge(n)

    def _theme_changed(self, _name: str) -> None:
        if IS_WINDOWS and self.isVisible():
            _style_title_bar(int(self.winId()))
        self.update()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if IS_WINDOWS:
            _style_title_bar(int(self.winId()))

    def closeEvent(self, e) -> None:
        self.ctx.sensors.shutdown()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(e)


def _style_title_bar(hwnd: int) -> None:
    """Windows 11: title bar follows the theme (dark/light) and matches the sidebar colour."""
    try:
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(1 if theme.is_dark() else 0)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))   # immersive dark mode
        c = QColor(theme.SIDEBAR)
        colorref = ctypes.c_int(c.red() | (c.green() << 8) | (c.blue() << 16))
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref), ctypes.sizeof(colorref))  # caption colour
    except Exception:
        pass


def main() -> int:
    if IS_WINDOWS:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SysVane.App")
        except Exception:
            pass
    migrate_from_old_name()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    settings = Settings()
    theme.apply(app, settings.get("theme"))
    theme.follow_system(app)
    if IS_WINDOWS and not is_admin() and settings.start_as_admin and "--no-elevate" not in sys.argv:
        if relaunch_as_admin():
            return 0
    win = MainWindow()
    win.show()
    if os.environ.get("SYSVANE_SELFTEST"):          # developer smoke test of a build
        from .selftest import run as _selftest
        _selftest(app, win)
    return app.exec()
