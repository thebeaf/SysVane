"""Colours and the Qt stylesheet. Dark and light palettes, live switching, follows Windows.

Code should read colours at paint/update time as `theme.ACCENT`, `theme.color("CPU")` etc.
so they change when the theme switches.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

DARK = dict(
    NAME="dark",
    BG="#202020", SIDEBAR="#1a1a1a", SIDEBAR_BORDER="#262626", CARD="#2b2b2b", CARD_ALT="#2e2e2e",
    BORDER="#363636", TEXT="#f0f0f0", TEXT_2="#a8a8a8", TEXT_3="#7a7a7a",
    ACCENT="#60cdff", ACCENT_HOVER="#7fd7ff", ACCENT_TEXT="#000000", ACCENT_DISABLED="#3a4a52",
    INPUT="#1d1d1d", INPUT_BORDER="#3a3a3a", INPUT_LINE="#5a5a5a",
    BUTTON="#2f2f2f", BUTTON_BORDER="#3c3c3c", BUTTON_HOVER="#383838", BUTTON_PRESSED="#2a2a2a",
    DISABLED_TEXT="#6a6a6a", NAV_HOVER="#262626", NAV_CHECKED="#2c2c2c",
    SELECTION="#34444e", TRACK="#3a3a3a", MENU="#2b2b2b", SCROLL="#4a4a4a", SCROLL_HOVER="#5e5e5e",
    BANNER="#2d2a1f", BANNER_BORDER="#4a4223", BANNER_INFO="#1f2a30", BANNER_INFO_BORDER="#23414f",
    CHIP="#2c2c2c", CHIP_ADMIN="#1f3326", CHIP_ADMIN_BORDER="#2e5a3b", CODE_BG="#1b1b1b", CODE_TEXT="#d0d0d0",
    GRID="rgba(255,255,255,18)",
    CPU="#60cdff", MEM="#b794f6", DISK="#f6ad55", DISK_2="#fbd38d", NET="#4fd1a5", NET_2="#9ae6b4",
    GPU="#f687b3",
    GOOD="#6ccb5f", WARN="#fce100", HOT="#ff99a4", DANGER="#c42b1c", DANGER_HOVER="#d83b2b",
    DANGER_DISABLED="#4a2a27", INFO="#60cdff",
)

LIGHT = dict(
    NAME="light",
    BG="#f3f3f3", SIDEBAR="#ebebeb", SIDEBAR_BORDER="#dedede", CARD="#ffffff", CARD_ALT="#f8f8f8",
    BORDER="#e3e3e3", TEXT="#1b1b1b", TEXT_2="#5d5d5d", TEXT_3="#8a8a8a",
    ACCENT="#005fb8", ACCENT_HOVER="#1a6fc2", ACCENT_TEXT="#ffffff", ACCENT_DISABLED="#a9c4de",
    INPUT="#ffffff", INPUT_BORDER="#d6d6d6", INPUT_LINE="#8a8a8a",
    BUTTON="#fbfbfb", BUTTON_BORDER="#d6d6d6", BUTTON_HOVER="#f2f2f2", BUTTON_PRESSED="#e9e9e9",
    DISABLED_TEXT="#a0a0a0", NAV_HOVER="#e2e2e2", NAV_CHECKED="#dcdcdc",
    SELECTION="#cfe4f7", TRACK="#e1e1e1", MENU="#fbfbfb", SCROLL="#c2c2c2", SCROLL_HOVER="#a8a8a8",
    BANNER="#fff4ce", BANNER_BORDER="#f1dc8f", BANNER_INFO="#e5f1fb", BANNER_INFO_BORDER="#b9d8f2",
    CHIP="#ffffff", CHIP_ADMIN="#dff6dd", CHIP_ADMIN_BORDER="#a8dba3", CODE_BG="#fafafa", CODE_TEXT="#262626",
    GRID="rgba(0,0,0,20)",
    CPU="#0078d4", MEM="#8764b8", DISK="#ca5010", DISK_2="#e8a33d", NET="#0b8a5f", NET_2="#57b98c",
    GPU="#c239b3",
    GOOD="#0f7b0f", WARN="#9d5d00", HOT="#c42b1c", DANGER="#c42b1c", DANGER_HOVER="#b02a1c",
    DANGER_DISABLED="#efc5c0", INFO="#005fb8",
)

# module-level colour names, replaced by apply()
globals().update({k: v for k, v in DARK.items()})
ICON_FONT = ""
MODE = "system"          # user's choice: system | light | dark


class _Signals(QObject):
    changed = Signal(str)   # emits "dark" or "light"


signals = _Signals()


def color(key_or_hex: str) -> str:
    """Resolve a palette key ('CPU') or pass through a literal colour ('#ff0000')."""
    return globals().get(key_or_hex, key_or_hex)


def qcolor(key_or_hex: str) -> QColor:
    c = color(key_or_hex)
    if c.startswith("rgba"):
        r, g, b, a = (int(x) for x in c[5:-1].split(","))
        return QColor(r, g, b, a)
    return QColor(c)


def is_dark() -> bool:
    return globals()["NAME"] == "dark"


def temp_color(c: float) -> str:
    if c < 60:
        return globals()["GOOD"]
    if c < 80:
        return globals()["WARN"]
    return globals()["HOT"]


def system_prefers_dark() -> bool:
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    return True


def ui_font_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"):
        if f in fams:
            return f
    return QApplication.font().family()


def icon_font_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if f in fams:
            return f
    return ""


def build_stylesheet(p: dict) -> str:
    return f"""
* {{ color: {p['TEXT']}; }}
QMainWindow, #Root {{ background: {p['BG']}; }}
QToolTip {{ background: {p['MENU']}; color: {p['TEXT']}; border: 1px solid {p['BORDER']}; padding: 6px; border-radius: 4px; }}

#Sidebar {{ background: {p['SIDEBAR']}; border-right: 1px solid {p['SIDEBAR_BORDER']}; }}
#AppTitle {{ font-size: 15pt; font-weight: 600; padding: 4px 6px; }}
#AppSubtitle {{ color: {p['TEXT_3']}; padding: 0 6px; }}
#NavSection {{ color: {p['TEXT_3']}; font-size: 8pt; font-weight: 600; padding: 10px 12px 3px 12px; }}
QPushButton#NavButton {{
    text-align: left; padding: 8px 12px; border: none; border-radius: 6px;
    background: transparent; color: {p['TEXT_2']}; font-size: 10.5pt;
}}
QPushButton#NavButton:hover {{ background: {p['NAV_HOVER']}; color: {p['TEXT']}; }}
QPushButton#NavButton:checked {{ background: {p['NAV_CHECKED']}; color: {p['TEXT']}; font-weight: 600; }}

#PageTitle {{ font-size: 20pt; font-weight: 600; }}
#PageSubtitle {{ color: {p['TEXT_2']}; }}
#SectionTitle {{ font-size: 11.5pt; font-weight: 600; }}
#Muted {{ color: {p['TEXT_2']}; }}
#Faint {{ color: {p['TEXT_3']}; }}
#BigValue {{ font-size: 22pt; font-weight: 600; }}
#HugeValue {{ font-size: 34pt; font-weight: 600; }}
#MidValue {{ font-size: 14pt; font-weight: 600; }}
#Good {{ color: {p['GOOD']}; font-weight: 600; }}
#Warn {{ color: {p['WARN']}; font-weight: 600; }}
#Hot {{ color: {p['HOT']}; font-weight: 600; }}

#Card {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: 10px; }}
#Pane {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: 10px; }}
#PaneActive {{ background: {p['CARD']}; border: 2px solid {p['ACCENT']}; border-radius: 10px; }}
QTreeView {{ background: {p['CARD']}; alternate-background-color: {p['CARD_ALT']}; outline: none;
    selection-background-color: {p['SELECTION']}; selection-color: {p['TEXT']}; }}
QTreeView::item {{ padding: 3px 4px; border: none; }}
QTreeView::item:selected {{ background: {p['SELECTION']}; color: {p['TEXT']}; }}
QSplitter::handle {{ background: transparent; }}
#Tile {{ background: {p['CARD_ALT']}; border: 1px solid {p['BORDER']}; border-radius: 8px; }}
#NewsItem {{ border-radius: 6px; background: transparent; }}
#EventRow {{ background: {p['CARD_ALT']}; border: 1px solid {p['BORDER']}; border-radius: 8px; }}
#EventRow:hover {{ border-color: {p['ACCENT']}; }}
#EventRowNow {{ background: {p['CARD_ALT']}; border: 2px solid {p['ACCENT']}; border-radius: 8px; }}
#DayHeader {{ color: {p['TEXT_2']}; font-weight: 600; padding: 10px 2px 0 2px; }}
#MailRow {{ border-radius: 6px; background: transparent; }}
#MailRow:hover {{ background: {p['NAV_HOVER']}; }}
#ChipWarn {{ background: {p['BANNER']}; border: 1px solid {p['BANNER_BORDER']}; border-radius: 9px; padding: 1px 8px; color: {p['WARN']}; font-weight: 600; }}
#ChipTeams {{ background: {p['BANNER_INFO']}; border: 1px solid {p['BANNER_INFO_BORDER']}; border-radius: 9px; padding: 1px 8px; color: {p['ACCENT']}; }}
#NewsItem:hover {{ background: {p['NAV_HOVER']}; }}
#Banner {{ background: {p['BANNER']}; border: 1px solid {p['BANNER_BORDER']}; border-radius: 8px; }}
#BannerInfo {{ background: {p['BANNER_INFO']}; border: 1px solid {p['BANNER_INFO_BORDER']}; border-radius: 8px; }}
#Chip {{ background: {p['CHIP']}; border: 1px solid {p['BORDER']}; border-radius: 10px; padding: 2px 10px; color: {p['TEXT_2']}; }}
#ChipAdmin {{ background: {p['CHIP_ADMIN']}; border: 1px solid {p['CHIP_ADMIN_BORDER']}; border-radius: 10px; padding: 2px 10px; color: {p['GOOD']}; font-weight: 600; }}

QPushButton {{
    background: {p['BUTTON']}; border: 1px solid {p['BUTTON_BORDER']};
    border-radius: 6px; padding: 6px 14px; min-height: 20px;
}}
QPushButton:hover {{ background: {p['BUTTON_HOVER']}; }}
QPushButton:pressed {{ background: {p['BUTTON_PRESSED']}; color: {p['TEXT_2']}; }}
QPushButton:disabled {{ color: {p['DISABLED_TEXT']}; background: {p['BUTTON_PRESSED']}; }}
QPushButton#Primary {{ background: {p['ACCENT']}; color: {p['ACCENT_TEXT']}; border: 1px solid {p['ACCENT']}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {p['ACCENT_HOVER']}; }}
QPushButton#Primary:disabled {{ background: {p['ACCENT_DISABLED']}; color: {p['ACCENT_TEXT']}; border-color: {p['ACCENT_DISABLED']}; }}
QPushButton#Danger {{ background: {p['DANGER']}; color: white; border: 1px solid {p['DANGER']}; font-weight: 600; }}
QPushButton#Danger:hover {{ background: {p['DANGER_HOVER']}; }}
QPushButton#Danger:disabled {{ background: {p['DANGER_DISABLED']}; color: {p['BUTTON']}; border-color: {p['DANGER_DISABLED']}; }}
QPushButton#Link {{ background: transparent; border: none; color: {p['ACCENT']}; padding: 2px 4px; }}
QPushButton#Link:hover {{ text-decoration: underline; }}
QPushButton#Segment {{ border-radius: 0; padding: 6px 16px; background: {p['BUTTON']}; }}
QPushButton#Segment:checked {{ background: {p['NAV_CHECKED']}; color: {p['TEXT']}; font-weight: 600; border-bottom: 2px solid {p['ACCENT']}; }}
QPushButton#ModeButton {{ text-align: center; }}
QPushButton#IconButton {{ padding: 4px 0; min-width: 0; }}

QLineEdit, QComboBox, QSpinBox {{
    background: {p['INPUT']}; border: 1px solid {p['INPUT_BORDER']}; border-bottom: 1px solid {p['INPUT_LINE']};
    border-radius: 6px; padding: 6px 10px; selection-background-color: {p['ACCENT']}; selection-color: {p['ACCENT_TEXT']};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-bottom: 2px solid {p['ACCENT']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {p['MENU']}; border: 1px solid {p['BORDER']}; selection-background-color: {p['SELECTION']}; selection-color: {p['TEXT']}; outline: none; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator, QTableView::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {p['INPUT_LINE']}; background: {p['INPUT']}; }}
QCheckBox::indicator:checked, QTableView::indicator:checked {{ background: {p['ACCENT']}; border-color: {p['ACCENT']}; image: url({p.get('_CHECK', '')}); }}

QTableView {{
    background: {p['CARD']}; alternate-background-color: {p['CARD_ALT']}; border: 1px solid {p['BORDER']};
    border-radius: 10px; gridline-color: transparent; outline: none;
    selection-background-color: {p['SELECTION']}; selection-color: {p['TEXT']};
}}
QTableView::item {{ padding: 0 8px; border: none; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {p['CARD']}; color: {p['TEXT_2']}; border: none; border-bottom: 1px solid {p['BORDER']};
    padding: 8px 8px; font-weight: 600;
}}
QHeaderView::section:hover {{ color: {p['TEXT']}; }}
QTableCornerButton::section {{ background: {p['CARD']}; border: none; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['SCROLL']}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {p['SCROLL_HOVER']}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['SCROLL']}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QProgressBar {{ background: {p['TRACK']}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {p['ACCENT']}; border-radius: 3px; }}

QMenu {{ background: {p['MENU']}; border: 1px solid {p['BORDER']}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 7px 28px 7px 14px; border-radius: 4px; }}
QMenu::item:selected {{ background: {p['NAV_HOVER']}; }}
QMenu::item:disabled {{ color: {p['DISABLED_TEXT']}; }}
QMenu::separator {{ height: 1px; background: {p['BORDER']}; margin: 4px 8px; }}

QPlainTextEdit {{ background: {p['CODE_BG']}; border: 1px solid {p['BORDER']}; border-radius: 8px; padding: 6px;
    font-family: "Cascadia Mono", "Consolas", monospace; font-size: 9pt; color: {p['CODE_TEXT']}; }}
QMessageBox, QDialog {{ background: {p['CARD']}; }}
"""


def _check_image(p: dict) -> str:
    """Write a small check-mark SVG in the accent-text colour; stylesheets reference it by path."""
    import os
    import tempfile
    path = os.path.join(tempfile.gettempdir(), f"sysvane_check_{p['NAME']}.svg")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
           f'<path d="M3.5 8.5l3 3 6-7" fill="none" stroke="{p["ACCENT_TEXT"]}" stroke-width="2" '
           f'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
    except OSError:
        return ""
    return path.replace("\\", "/")


def _resolved(mode: str) -> dict:
    if mode == "light":
        return LIGHT
    if mode == "dark":
        return DARK
    return DARK if system_prefers_dark() else LIGHT


def apply(app: QApplication, mode: str | None = None) -> None:
    """Apply a theme mode ('system' | 'light' | 'dark'). Safe to call again to switch live."""
    global ICON_FONT, MODE
    if mode:
        MODE = mode
    p = dict(_resolved(MODE))
    p["_CHECK"] = _check_image(p)
    globals().update(p)
    app.setStyle("Fusion")
    pal = QPalette()
    for role, c in [
        (QPalette.Window, p["BG"]), (QPalette.WindowText, p["TEXT"]), (QPalette.Base, p["INPUT"]),
        (QPalette.AlternateBase, p["CARD_ALT"]), (QPalette.Text, p["TEXT"]), (QPalette.Button, p["BUTTON"]),
        (QPalette.ButtonText, p["TEXT"]), (QPalette.Highlight, p["ACCENT"]),
        (QPalette.HighlightedText, p["ACCENT_TEXT"]), (QPalette.ToolTipBase, p["MENU"]),
        (QPalette.ToolTipText, p["TEXT"]), (QPalette.PlaceholderText, p["TEXT_3"]),
    ]:
        pal.setColor(role, QColor(c))
    app.setPalette(pal)
    font = QFont(ui_font_family())
    font.setPointSizeF(10)
    app.setFont(font)
    ICON_FONT = icon_font_family()
    app.setStyleSheet(build_stylesheet(p))
    signals.changed.emit(p["NAME"])


def follow_system(app: QApplication) -> None:
    """Re-apply when Windows switches light/dark while MODE == 'system' (Qt 6.5+)."""
    try:
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda *_: apply(app) if MODE == "system" else None)
    except Exception:
        pass
