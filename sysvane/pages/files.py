"""Two-pane file manager, in the spirit of Directory Opus on the Amiga.

Two listers side by side; the active one has an accent border. Operations go from the active
(source) pane to the other (destination) pane. Button bank along the bottom, like DOpus.
"""
from __future__ import annotations

import os
import string
import threading

from PySide6.QtCore import QDir, QModelIndex, QSortFilterProxyModel, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QCompleter, QDialog, QFileSystemModel, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSplitter,
                               QTreeView, QVBoxLayout)

from ..core import fileops
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, fmt_bytes, reveal_in_explorer
from ..ui import theme
from ..ui.widgets import button, label
from .base import Page

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".svg", ".tif", ".tiff"}


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


# --------------------------------------------------------------------------- model
class FsProxy(QSortFilterProxyModel):
    """Folders first; Size column shows computed folder sizes (GetSizes)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.sizes: dict[str, int] = {}
        self.setSortCaseSensitivity(Qt.CaseInsensitive)
        self.setDynamicSortFilter(True)

    def fs(self) -> QFileSystemModel:
        return self.sourceModel()

    def data(self, index, role=Qt.DisplayRole):
        if index.column() == 1 and role in (Qt.DisplayRole, Qt.TextAlignmentRole):
            src = self.mapToSource(index)
            if role == Qt.TextAlignmentRole:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            if self.fs().isDir(src):
                size = self.sizes.get(_norm(self.fs().filePath(src)))
                return fmt_bytes(size) if size is not None else ""
            return fmt_bytes(self.fs().size(src))
        return super().data(index, role)

    def lessThan(self, left, right) -> bool:
        fs = self.fs()
        ld, rd = fs.isDir(left), fs.isDir(right)
        asc = self.sortOrder() == Qt.AscendingOrder
        if ld != rd:
            return ld if asc else rd                         # folders always on top
        col = left.column()
        if col == 1:
            if ld:
                a = self.sizes.get(_norm(fs.filePath(left)), -1)
                b = self.sizes.get(_norm(fs.filePath(right)), -1)
            else:
                a, b = fs.size(left), fs.size(right)
            if a != b:
                return a < b
        elif col == 3:
            a, b = fs.lastModified(left), fs.lastModified(right)
            if a != b:
                return a < b
        elif col == 2:
            a, b = fs.type(left).lower(), fs.type(right).lower()
            if a != b:
                return a < b
        return fs.fileName(left).lower() < fs.fileName(right).lower()


class PaneView(QTreeView):
    dropped = Signal(list, str, bool)      # paths, target folder, move?
    tab_pressed = Signal()
    focused = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.current_dir = ""
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setSortingEnabled(True)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditKeyPressed)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setStyleSheet("QTreeView { border-radius: 0; border: none; }")

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        self.focused.emit()

    def mousePressEvent(self, e) -> None:
        self.focused.emit()
        super().mousePressEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Tab and not e.modifiers():
            self.tab_pressed.emit()
            return
        super().keyPressEvent(e)

    # drag & drop: accept file URLs (from the other pane or Explorer) and hand them to our copy engine
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.setDropAction(Qt.MoveAction if e.modifiers() & Qt.ShiftModifier else Qt.CopyAction)
            e.accept()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e) -> None:
        if not e.mimeData().hasUrls():
            return super().dropEvent(e)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        target = self.current_dir
        idx = self.indexAt(e.position().toPoint())
        if idx.isValid():
            proxy: FsProxy = self.model()
            src = proxy.mapToSource(idx)
            if proxy.fs().isDir(src):
                target = proxy.fs().filePath(src)
        paths = [p for p in paths if _norm(p) != _norm(target)]
        if paths and target:
            self.dropped.emit(paths, target, bool(e.modifiers() & Qt.ShiftModifier))
        e.acceptProposedAction()


# --------------------------------------------------------------------------- pane
def glyph_button(glyph: str, fallback: str, tip: str, slot) -> QPushButton:
    b = QPushButton()
    b.setObjectName("IconButton")
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedWidth(34)
    if theme.ICON_FONT:
        f = QFont(theme.ICON_FONT)
        f.setPointSizeF(10)
        b.setFont(f)
        b.setText(glyph)
    else:
        b.setText(fallback)
    b.clicked.connect(slot)
    return b


class FilePane(QFrame):
    activated = Signal(object)
    dir_changed = Signal(object)

    def __init__(self, page: "FilesPage", start: str) -> None:
        super().__init__()
        self.page = page
        self.setObjectName("Pane")
        self.history: list[str] = []
        self.hist_pos = -1
        self.filter_pattern = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 8, 8, 6)
        bar.setSpacing(4)
        self.drive_box = QComboBox()
        self.drive_box.setFixedWidth(118)
        self.drive_box.activated.connect(lambda _i: self.navigate(self.drive_box.currentData()))
        bar.addWidget(self.drive_box)
        bar.addWidget(glyph_button("", "←", "Back (Alt+Left)", self.back))
        bar.addWidget(glyph_button("", "→", "Forward (Alt+Right)", self.forward))
        bar.addWidget(glyph_button("", "↑", "Parent folder (Backspace)", self.up))
        self.path = QLineEdit()
        self.path.returnPressed.connect(lambda: self.navigate(self.path.text().strip().strip('"')))
        bar.addWidget(self.path, 1)
        self.fav_btn = glyph_button("", "★", "Favourite places", self.favourites_menu)
        bar.addWidget(self.fav_btn)
        lay.addLayout(bar)

        self.model = QFileSystemModel(self)
        self.model.setReadOnly(False)                  # allows inline rename (F2)
        self.model.setResolveSymlinks(False)
        self._apply_filters()
        self.proxy = FsProxy(self)
        self.proxy.setSourceModel(self.model)
        self.view = PaneView()
        self.view.setModel(self.proxy)
        self.view.sortByColumn(0, Qt.AscendingOrder)
        hh = self.view.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, w in ((1, 90), (2, 120), (3, 140)):
            hh.setSectionResizeMode(col, QHeaderView.Interactive)
            self.view.setColumnWidth(col, w)
        self.view.doubleClicked.connect(self.open_index)
        self.view.activated.connect(self.open_index)
        self.view.focused.connect(lambda: self.activated.emit(self))
        self.view.tab_pressed.connect(lambda: self.page.switch_pane())
        self.view.customContextMenuRequested.connect(self.context_menu)
        self.view.dropped.connect(lambda paths, target, move: self.page.transfer(paths, target, move))
        self.view.selectionModel().selectionChanged.connect(lambda *_: self.update_status())
        self.model.directoryLoaded.connect(lambda _p: self.update_status())
        lay.addWidget(self.view, 1)

        self.status = label("", "Faint")
        self.status.setContentsMargins(10, 5, 10, 6)
        lay.addWidget(self.status)

        comp = QCompleter(self)
        cm = QFileSystemModel(comp)
        cm.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot | QDir.Drives)
        cm.setRootPath("")
        comp.setModel(cm)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        self.path.setCompleter(comp)

        self.refresh_drives()
        self.navigate(start if os.path.isdir(start) else os.path.expanduser("~"))

    # ----------------------------------------------------------------- state
    def _apply_filters(self) -> None:
        flags = QDir.AllEntries | QDir.NoDotAndDotDot | QDir.AllDirs
        if self.page.show_hidden:
            flags |= QDir.Hidden | QDir.System
        self.model.setFilter(flags)
        self.model.setNameFilterDisables(False)
        self.model.setNameFilters([p.strip() for p in self.filter_pattern.split(";") if p.strip()] or [])

    def set_filter(self, pattern: str) -> None:
        self.filter_pattern = pattern
        self._apply_filters()
        self.update_status()

    def refresh_hidden(self) -> None:
        self._apply_filters()

    def set_active(self, active: bool) -> None:
        self.setObjectName("PaneActive" if active else "Pane")
        self.style().unpolish(self)
        self.style().polish(self)

    def refresh_drives(self) -> None:
        self.drive_box.blockSignals(True)
        self.drive_box.clear()
        for d in fileops.drives():
            lab = fileops.drive_label(d) if IS_WINDOWS else ""
            name = d.rstrip("\\")
            self.drive_box.addItem(f"{name}  {lab}".strip() if lab else name, d)
        home = os.path.expanduser("~")
        self.drive_box.addItem("Home", home)
        self.drive_box.blockSignals(False)

    def _sync_drive(self) -> None:
        cur = self.current_dir()
        best = -1
        for i in range(self.drive_box.count()):
            d = self.drive_box.itemData(i)
            if d and _norm(cur).startswith(_norm(d)) and d != os.path.expanduser("~"):
                best = i
        if best >= 0:
            self.drive_box.setCurrentIndex(best)

    def current_dir(self) -> str:
        return self.view.current_dir

    # ----------------------------------------------------------------- navigation
    def navigate(self, path: str, record: bool = True) -> None:
        if not path:
            return
        path = os.path.expandvars(os.path.expanduser(path))
        if os.path.isfile(path):
            path = os.path.dirname(path)
        if not os.path.isdir(path):
            self.status.setText(f"Folder not found: {path}")
            self.path.setText(self.current_dir())
            return
        path = os.path.abspath(path)
        self.model.setRootPath(path)
        self.view.setRootIndex(self.proxy.mapFromSource(self.model.index(path)))
        self.view.current_dir = path
        self.path.setText(path)
        if record:
            del self.history[self.hist_pos + 1:]
            if not self.history or _norm(self.history[-1]) != _norm(path):
                self.history.append(path)
            self.hist_pos = len(self.history) - 1
        self._sync_drive()
        self.view.scrollToTop()
        self.update_status()
        self.dir_changed.emit(self)

    def back(self) -> None:
        if self.hist_pos > 0:
            self.hist_pos -= 1
            self.navigate(self.history[self.hist_pos], record=False)

    def forward(self) -> None:
        if self.hist_pos < len(self.history) - 1:
            self.hist_pos += 1
            self.navigate(self.history[self.hist_pos], record=False)

    def up(self) -> None:
        cur = self.current_dir()
        parent = os.path.dirname(cur.rstrip("\\/")) if cur else ""
        if parent and _norm(parent) != _norm(cur):
            self.navigate(parent)
            idx = self.proxy.mapFromSource(self.model.index(cur))   # keep the folder we came from selected
            if idx.isValid():
                self.view.setCurrentIndex(idx)

    def refresh(self) -> None:
        cur = self.current_dir()
        self.model.setRootPath("")
        self.navigate(cur, record=False)

    def favourites_menu(self) -> None:
        m = QMenu(self)
        home = os.path.expanduser("~")
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
            p = os.path.join(home, name)
            if os.path.isdir(p):
                m.addAction(name, lambda p=p: self.navigate(p))
        m.addAction("Home", lambda: self.navigate(home))
        if IS_WINDOWS:
            m.addSeparator()
            for name, env in (("Temp", "TEMP"), ("AppData", "APPDATA"), ("Program Files", "ProgramFiles")):
                p = os.environ.get(env, "")
                if os.path.isdir(p):
                    m.addAction(name, lambda p=p: self.navigate(p))
        m.exec(self.fav_btn.mapToGlobal(self.fav_btn.rect().bottomLeft()))

    # ----------------------------------------------------------------- selection
    def selected_paths(self) -> list[str]:
        out = []
        for idx in self.view.selectionModel().selectedRows(0):
            out.append(self.model.filePath(self.proxy.mapToSource(idx)))
        return out

    def current_path(self) -> str | None:
        idx = self.view.currentIndex()
        if not idx.isValid():
            return None
        return self.model.filePath(self.proxy.mapToSource(idx.siblingAtColumn(0)))

    def target_paths(self) -> list[str]:
        """Selected items, or the item under the cursor if nothing is selected."""
        sel = self.selected_paths()
        if not sel and self.current_path():
            sel = [self.current_path()]
        return sel

    def select_all(self) -> None:
        self.view.selectAll()

    def select_none(self) -> None:
        self.view.clearSelection()

    def toggle_selection(self) -> None:
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        root = self.view.rootIndex()
        rows = self.proxy.rowCount(root)
        if rows == 0:
            return
        sel = QItemSelection(self.proxy.index(0, 0, root), self.proxy.index(rows - 1, 3, root))
        self.view.selectionModel().select(sel, QItemSelectionModel.Toggle | QItemSelectionModel.Rows)

    def open_index(self, idx: QModelIndex) -> None:
        src = self.proxy.mapToSource(idx.siblingAtColumn(0))
        path = self.model.filePath(src)
        if self.model.isDir(src):
            self.navigate(path)
        else:
            open_file(path)

    def update_status(self) -> None:
        root = self.view.rootIndex()
        n = self.proxy.rowCount(root)
        dirs = files = 0
        for r in range(n):
            if self.model.isDir(self.proxy.mapToSource(self.proxy.index(r, 0, root))):
                dirs += 1
            else:
                files += 1
        sel = self.view.selectionModel().selectedRows(0)
        sel_size = 0
        for idx in sel:
            src = self.proxy.mapToSource(idx)
            if self.model.isDir(src):
                sel_size += self.proxy.sizes.get(_norm(self.model.filePath(src)), 0)
            else:
                sel_size += self.model.size(src)
        parts = [f"{dirs} folders, {files} files"]
        if sel:
            parts.append(f"{len(sel)} selected ({fmt_bytes(sel_size)})")
        if self.filter_pattern:
            parts.append(f"filter: {self.filter_pattern}")
        fs = fileops.free_space(self.current_dir()) if self.current_dir() else None
        if fs:
            parts.append(f"{fmt_bytes(fs[0])} free")
        self.status.setText("  ·  ".join(parts))

    def context_menu(self, pos) -> None:
        idx = self.view.indexAt(pos)
        if idx.isValid() and not self.view.selectionModel().isSelected(idx):
            self.view.setCurrentIndex(idx)
        paths = self.target_paths() if idx.isValid() else []
        pg = self.page
        m = QMenu(self)
        if paths:
            p0 = paths[0]
            m.addAction("Open", lambda: [open_file(p) if os.path.isfile(p) else self.navigate(p) for p in paths[:1]])
            if os.path.isfile(p0):
                if IS_WINDOWS:
                    m.addAction("Open with…", lambda: fileops.open_with_dialog(p0))
                view = m.addMenu("View")
                view.addAction("Read (text)", lambda: pg.view_file("text"))
                view.addAction("HexRead", lambda: pg.view_file("hex"))
                view.addAction("Show (image)", lambda: pg.view_file("image"))
            m.addSeparator()
            m.addAction("Copy to other pane\tF5", lambda: pg.copy_or_move(False))
            m.addAction("Move to other pane\tF6", lambda: pg.copy_or_move(True))
            m.addAction("Rename\tF2", pg.rename)
            m.addAction("Delete\tDel", lambda: pg.delete(False))
            m.addSeparator()
            m.addAction("Copy path", lambda: QGuiApplication.clipboard().setText("\n".join(paths)))
            m.addAction("Show in Explorer", lambda: reveal_in_explorer(p0))
            if IS_WINDOWS:
                m.addAction("Properties", lambda: fileops.show_properties(p0))
        else:
            m.addAction("New folder\tF7", pg.make_dir)
            m.addAction("Refresh", self.refresh)
            m.addAction("Open this folder in Explorer", lambda: reveal_in_explorer(self.current_dir()))
            if IS_WINDOWS:
                m.addAction("Properties", lambda: fileops.show_properties(self.current_dir()))
        m.exec(self.view.viewport().mapToGlobal(pos))


def open_file(path: str) -> None:
    if IS_WINDOWS:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
            return
        except OSError:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


# --------------------------------------------------------------------------- viewer
class FileViewer(QDialog):
    """Read / HexRead / Show, after the Directory Opus buttons."""
    TEXT_LIMIT = 4 * 1024 * 1024
    HEX_LIMIT = 512 * 1024

    def __init__(self, path: str, mode: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{os.path.basename(path)} — {dict(text='Read', hex='HexRead', image='Show')[mode]}")
        self.resize(980, 720)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        size = os.path.getsize(path)
        info = label(f"{path}  ·  {fmt_bytes(size)}", "Faint")
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(info)
        if mode == "image":
            pm = QPixmap(path)
            area = QScrollArea()
            area.setWidgetResizable(True)
            lab = QLabel()
            lab.setAlignment(Qt.AlignCenter)
            if pm.isNull():
                lab.setText("This file isn't an image format SysVane can show.")
            else:
                avail = self.size() * 0.92
                if pm.width() > avail.width() or pm.height() > avail.height():
                    pm = pm.scaled(avail.toSize(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                lab.setPixmap(pm)
                info.setText(info.text() + f"  ·  {QPixmap(path).width()}×{QPixmap(path).height()}")
            area.setWidget(lab)
            lay.addWidget(area, 1)
        else:
            ed = QPlainTextEdit()
            ed.setReadOnly(True)
            ed.setLineWrapMode(QPlainTextEdit.NoWrap)
            ed.setStyleSheet("font-family: 'Cascadia Mono', Consolas, 'DejaVu Sans Mono', monospace; font-size: 10pt;")
            with open(path, "rb") as f:
                data = f.read(self.TEXT_LIMIT if mode == "text" else self.HEX_LIMIT)
            if mode == "text":
                for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
                    try:
                        text = data.decode(enc)
                        break
                    except UnicodeDecodeError:
                        text = None
                if text is None:
                    text = data.decode("cp1252", errors="replace")
                ed.setPlainText(text)
            else:
                ed.setPlainText(hexdump(data))
            if size > len(data):
                info.setText(info.text() + f"  ·  showing first {fmt_bytes(len(data))}")
            lay.addWidget(ed, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Open with default app", on_click=lambda: open_file(path)))
        row.addWidget(button("Close", "Primary", on_click=self.accept))
        lay.addLayout(row)


def hexdump(data: bytes) -> str:
    printable = set(bytes(string.printable, "ascii")) - set(b"\t\n\r\x0b\x0c")
    lines = []
    for off in range(0, len(data), 16):
        chunk = data[off: off + 16]
        hx = " ".join(f"{b:02X}" for b in chunk[:8]) + "  " + " ".join(f"{b:02X}" for b in chunk[8:])
        asc = "".join(chr(b) if b in printable else "." for b in chunk)
        lines.append(f"{off:08X}  {hx:<49}  {asc}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- page
class FilesPage(Page):
    title = "Files"
    subtitle = "Two-pane file manager — a tribute to Directory Opus. Tab switches panes; operations go from the active pane to the other."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.content.setContentsMargins(24, 20, 24, 16)
        self.content.setSpacing(10)
        s = ctx.settings
        self.show_hidden = s.raw("fm_hidden", "0") == "1"
        self.op_cancel: threading.Event | None = None

        self.hidden_btn = QPushButton("Show hidden")
        self.hidden_btn.setCheckable(True)
        self.hidden_btn.setChecked(self.show_hidden)
        self.hidden_btn.toggled.connect(self.set_hidden)
        self.header.add_action(self.hidden_btn)

        home = os.path.expanduser("~")
        left_start = s.raw("fm_left", "") or home
        right_start = s.raw("fm_right", "") or (os.path.join(home, "Downloads") if os.path.isdir(os.path.join(home, "Downloads")) else home)
        self.left = FilePane(self, left_start)
        self.right = FilePane(self, right_start)
        self.panes = [self.left, self.right]
        for p in self.panes:
            p.activated.connect(self.set_active)
            p.dir_changed.connect(self._remember)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.left)
        split.addWidget(self.right)
        split.setHandleWidth(10)
        split.setChildrenCollapsible(False)
        self.content.addWidget(split, 1)

        # operation progress (hidden when idle)
        self.op_host = QFrame()
        self.op_host.setObjectName("Card")
        ol = QHBoxLayout(self.op_host)
        ol.setContentsMargins(14, 8, 10, 8)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.op_label = label("", "Muted")
        self.op_bar = QProgressBar()
        self.op_bar.setRange(0, 1000)
        self.op_bar.setTextVisible(False)
        col.addWidget(self.op_label)
        col.addWidget(self.op_bar)
        ol.addLayout(col, 1)
        self.op_cancel_btn = button("Cancel", on_click=self._cancel_op)
        ol.addWidget(self.op_cancel_btn)
        self.op_host.hide()
        self.content.addWidget(self.op_host)

        # the button bank
        bank = QGridLayout()
        bank.setHorizontalSpacing(6)
        bank.setVerticalSpacing(6)
        self.btn_copy = button("Copy →", on_click=lambda: self.copy_or_move(False), tooltip="Copy to the other pane (F5)")
        self.btn_move = button("Move →", on_click=lambda: self.copy_or_move(True), tooltip="Move to the other pane (F6)")
        layout = [
            [("All", self.sel_all, "Select everything (Ctrl+A)"), ("None", self.sel_none, "Clear selection"),
             ("Toggle", self.sel_toggle, "Invert selection"), self.btn_copy, self.btn_move,
             ("Rename", self.rename, "Rename (F2)"), ("MakeDir", self.make_dir, "New folder (F7)"),
             ("Delete", lambda: self.delete(False), "Move to Recycle Bin (Del) · Shift+Del deletes permanently")],
            [("Read", lambda: self.view_file("text"), "View as text (F3)"),
             ("HexRead", lambda: self.view_file("hex"), "View as hex dump"),
             ("Show", lambda: self.view_file("image"), "View image"),
             ("GetSizes", self.get_sizes, "Calculate folder sizes"),
             ("Filter…", self.set_filter, "Show only matching files, e.g. *.jpg;*.png"),
             ("Swap", self.swap, "Swap the two panes' folders"),
             ("Same", self.same, "Show the active pane's folder in the other pane too"),
             ("Parent", lambda: self.active.up(), "Up one folder (Backspace)")],
        ]
        for r, row in enumerate(layout):
            for c, item in enumerate(row):
                b = item if isinstance(item, QPushButton) else button(item[0], on_click=item[1], tooltip=item[2])
                if not isinstance(item, QPushButton) and item[0] == "Delete":
                    b.setObjectName("Danger")
                b.setMinimumHeight(30)
                bank.addWidget(b, r, c)
        self.content.addLayout(bank)

        self.active = self.left
        self.set_active(self.left)
        self._shortcuts()

    # ----------------------------------------------------------------- panes
    @property
    def other(self) -> FilePane:
        return self.right if self.active is self.left else self.left

    def set_active(self, pane: FilePane) -> None:
        self.active = pane
        for p in self.panes:
            p.set_active(p is pane)
        arrow_right = pane is self.left
        self.btn_copy.setText("Copy →" if arrow_right else "← Copy")
        self.btn_move.setText("Move →" if arrow_right else "← Move")

    def switch_pane(self) -> None:
        self.other.view.setFocus()

    def _remember(self, pane: FilePane) -> None:
        self.ctx.settings.set_raw("fm_left" if pane is self.left else "fm_right", pane.current_dir())

    def set_hidden(self, on: bool) -> None:
        self.show_hidden = on
        self.ctx.settings.set_raw("fm_hidden", "1" if on else "0")
        for p in self.panes:
            p.refresh_hidden()

    def on_shown(self) -> None:
        self.active.view.setFocus()

    def _shortcuts(self) -> None:
        def sc(keys, fn):
            s = QShortcut(QKeySequence(keys), self)
            s.setContext(Qt.WidgetWithChildrenShortcut)
            s.activated.connect(fn)
        sc("F5", lambda: self.copy_or_move(False))
        sc("F6", lambda: self.copy_or_move(True))
        sc("F2", self.rename)
        sc("F7", self.make_dir)
        sc("F3", lambda: self.view_file("text"))
        sc("Delete", lambda: self.delete(False))
        sc("Shift+Delete", lambda: self.delete(True))
        sc("Backspace", lambda: self.active.up() if not self.active.path.hasFocus() else None)
        sc("Alt+Up", lambda: self.active.up())
        sc("Alt+Left", lambda: self.active.back())
        sc("Alt+Right", lambda: self.active.forward())
        sc("Ctrl+H", lambda: self.hidden_btn.toggle())
        sc("Ctrl+L", lambda: (self.active.path.setFocus(), self.active.path.selectAll()))
        sc("Ctrl+R", lambda: self.active.refresh())

    # ----------------------------------------------------------------- selection buttons
    def sel_all(self) -> None:
        self.active.select_all()

    def sel_none(self) -> None:
        self.active.select_none()

    def sel_toggle(self) -> None:
        self.active.toggle_selection()

    def swap(self) -> None:
        a, b = self.left.current_dir(), self.right.current_dir()
        self.left.navigate(b)
        self.right.navigate(a)

    def same(self) -> None:
        self.other.navigate(self.active.current_dir())

    def set_filter(self) -> None:
        text, ok = QInputDialog.getText(self, "Filter", "Show only names matching (separate patterns with ;)\n"
                                        "Leave empty to show everything:", text=self.active.filter_pattern or "*.*")
        if ok:
            t = text.strip()
            self.active.set_filter("" if t in ("", "*", "*.*") else t)

    # ----------------------------------------------------------------- operations
    def _busy(self) -> bool:
        if self.op_cancel is not None:
            self.op_label.setText(self.op_label.text().split("  ·  ")[0] + "  ·  wait for this to finish first")
            return True
        return False

    def copy_or_move(self, move: bool) -> None:
        paths = self.active.target_paths()
        if paths:
            self.transfer(paths, self.other.current_dir(), move)

    def transfer(self, paths: list[str], dest: str, move: bool) -> None:
        if self._busy() or not paths or not dest:
            return
        clashes = fileops.conflicts(paths, dest)
        policy = "replace"
        if clashes:
            box = QMessageBox(self)
            box.setWindowTitle("Files already exist")
            names = ", ".join(clashes[:5]) + (f" and {len(clashes) - 5} more" if len(clashes) > 5 else "")
            box.setText(f"{len(clashes)} item{'s' if len(clashes) != 1 else ''} already exist in\n{dest}\n\n{names}")
            b_rep = box.addButton("Replace", QMessageBox.AcceptRole)
            b_skip = box.addButton("Skip these", QMessageBox.AcceptRole)
            b_both = box.addButton("Keep both", QMessageBox.AcceptRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is b_rep:
                policy = "replace"
            elif clicked is b_skip:
                policy = "skip"
            elif clicked is b_both:
                policy = "rename"
            else:
                return
        verb = "Moving" if move else "Copying"
        what = os.path.basename(paths[0].rstrip("\\/")) if len(paths) == 1 else f"{len(paths)} items"
        self._start_op(f"{verb} {what} → {dest}")

        def progress(d):
            if d.get("total"):
                self.op_bar.setValue(int(d["fraction"] * 1000))
                rate = f"  ·  {fmt_bytes(d['rate'])}/s" if d.get("rate") else ""
                self.op_label.setText(f"{verb} {what} → {dest}  ·  {fmt_bytes(d['bytes'])} of "
                                      f"{fmt_bytes(d['total'])}  ·  {d['files']}/{d['total_files']} files{rate}")
            else:
                self.op_label.setText(f"{verb} {what} → {dest}  ·  {d.get('current', '')}")

        def done(res: fileops.OpResult):
            msg = "Cancelled." if res.cancelled else f"{'Moved' if move else 'Copied'} {res.done} item{'s' if res.done != 1 else ''}"
            if res.bytes:
                msg += f" ({fmt_bytes(res.bytes)})"
            if res.skipped and not res.cancelled:
                msg += f", skipped {len(res.skipped)}"
            self._end_op(msg, res.errors)

        run_async(fileops.transfer, paths, dest, move, policy, cancel=self.op_cancel,
                  on_progress=progress, on_result=done, on_error=lambda e: self._end_op("Failed", [str(e)]))

    def delete(self, permanent: bool) -> None:
        if self._busy():
            return
        paths = self.active.target_paths()
        if not paths:
            return
        what = f"“{os.path.basename(paths[0].rstrip(chr(92) + '/'))}”" if len(paths) == 1 else f"{len(paths)} items"
        if permanent or not IS_WINDOWS:
            if not self.confirm("Delete permanently", f"Permanently delete {what}?\n\nThis can't be undone.",
                                "Delete", danger=True):
                return
        elif not self.confirm("Delete", f"Move {what} to the Recycle Bin?", "Delete"):
            return
        self._start_op(f"Deleting {what}…")
        self.op_bar.setRange(0, 0)       # busy indicator
        run_async(fileops.delete, paths, permanent, cancel=self.op_cancel,
                  on_result=lambda r: self._end_op(f"Deleted {r.done} item{'s' if r.done != 1 else ''}"
                                                   + ("" if permanent or not IS_WINDOWS else " (in Recycle Bin)"), r.errors),
                  on_error=lambda e: self._end_op("Delete failed", [str(e)]))

    def rename(self) -> None:
        idx = self.active.view.currentIndex()
        if idx.isValid():
            self.active.view.setFocus()
            self.active.view.edit(idx.siblingAtColumn(0))

    def make_dir(self) -> None:
        pane = self.active
        name, ok = QInputDialog.getText(self, "MakeDir", f"New folder in\n{pane.current_dir()}", text="New folder")
        name = name.strip()
        if not ok or not name:
            return
        path = os.path.join(pane.current_dir(), name)
        try:
            os.mkdir(path)
        except OSError as exc:
            QMessageBox.warning(self, "MakeDir", f"Couldn't create the folder: {exc.strerror or exc}")
            return
        idx = pane.proxy.mapFromSource(pane.model.index(path))
        if idx.isValid():
            pane.view.setCurrentIndex(idx)

    def view_file(self, mode: str) -> None:
        p = self.active.current_path()
        if not p or not os.path.isfile(p):
            return
        if mode == "text" and os.path.splitext(p)[1].lower() in IMAGE_EXT:
            mode = "image"
        try:
            FileViewer(p, mode, self).exec()
        except OSError as exc:
            QMessageBox.warning(self, "View", f"Couldn't read the file: {exc.strerror or exc}")

    def get_sizes(self) -> None:
        pane = self.active
        targets = [p for p in pane.selected_paths() if os.path.isdir(p)]
        if not targets:
            root = pane.view.rootIndex()
            for r in range(pane.proxy.rowCount(root)):
                src = pane.proxy.mapToSource(pane.proxy.index(r, 0, root))
                if pane.model.isDir(src):
                    targets.append(pane.model.filePath(src))
        if not targets or self._busy():
            return
        scan = self.ctx.cache.get("disk_scan")          # instant answers from a Disk usage scan
        if scan is not None:
            known = 0
            for t in list(targets):
                node = scan.lookup(t)
                if node is not None:
                    pane.proxy.sizes[_norm(t)] = int(scan.size[node])
                    targets.remove(t)
                    known += 1
            if known:
                pane.proxy.invalidate()
                pane.update_status()
            if not targets:
                self._start_op("")
                self._end_op(f"Sizes for {known} folder{'s' if known != 1 else ''} taken from the last Disk usage "
                             "scan. Rescan there for fresh numbers.", [])
                return
        self._start_op(f"Calculating sizes of {len(targets)} folder{'s' if len(targets) != 1 else ''}…")
        self.op_bar.setRange(0, len(targets))
        state = {"n": 0}

        def progress(d):
            pane.proxy.sizes[_norm(d["path"])] = d["size"]
            state["n"] += 1
            self.op_bar.setValue(state["n"])
            idx = pane.proxy.mapFromSource(pane.model.index(d["path"], 1))
            if idx.isValid():
                pane.proxy.dataChanged.emit(idx, idx)
            pane.update_status()

        def done(sizes):
            total = sum(sizes.values())
            pane.proxy.invalidate()
            self._end_op(f"{len(sizes)} folder{'s' if len(sizes) != 1 else ''}: {fmt_bytes(total)} in total", [])

        run_async(fileops.folder_sizes, targets, cancel=self.op_cancel, on_progress=progress, on_result=done,
                  on_error=lambda e: self._end_op("Couldn't calculate sizes", [str(e)]))

    # ----------------------------------------------------------------- op panel
    def _start_op(self, text: str) -> None:
        self.op_cancel = threading.Event()
        self.op_bar.setRange(0, 1000)
        self.op_bar.setValue(0)
        self.op_label.setText(text)
        self.op_cancel_btn.setEnabled(True)
        self.op_cancel_btn.setText("Cancel")
        self.op_host.show()

    def _cancel_op(self) -> None:
        if self.op_cancel is not None:
            self.op_cancel.set()
            self.op_cancel_btn.setEnabled(False)
            self.op_label.setText("Cancelling…")
        else:
            self.op_host.hide()

    def _end_op(self, msg: str, errors: list[str]) -> None:
        self.op_cancel = None
        self.op_bar.setRange(0, 1000)
        self.op_bar.setValue(1000)
        if errors:
            msg += f"  ·  {len(errors)} problem{'s' if len(errors) != 1 else ''}: {errors[0]}"
        self.op_label.setText(msg)
        self.op_cancel_btn.setEnabled(True)
        self.op_cancel_btn.setText("Close")
        for p in self.panes:
            p.update_status()
        if errors and len(errors) > 1:
            QMessageBox.warning(self, "Some items had problems", "\n".join(errors[:25]) +
                                (f"\n…and {len(errors) - 25} more" if len(errors) > 25 else ""))
