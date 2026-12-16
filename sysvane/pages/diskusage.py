"""Disk usage (WinDirStat-style): folder tree by size, file types, largest files, cushion treemap."""
from __future__ import annotations

import os
import threading
from datetime import datetime

import numpy as np
from PySide6.QtCore import QAbstractItemModel, QModelIndex, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFileIconProvider, QFrame, QHBoxLayout,
                               QHeaderView, QMenu, QProgressBar, QPushButton, QSplitter, QStackedWidget,
                               QStyledItemDelegate, QToolTip, QTreeView, QVBoxLayout, QWidget)

from ..core import diskscan, fileops
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, fmt_bytes, is_admin, reveal_in_explorer
from ..ui import theme
from ..ui.treemap import OTHER, palette_color, render
from ..ui.widgets import Banner, Column, DataTable, button, label
from .base import Page


# --------------------------------------------------------------------------- tree model
class DiskTreeModel(QAbstractItemModel):
    COLS = ["Name", "Size", "% of folder", "Files", "Modified"]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.r: diskscan.ScanResult | None = None
        prov = QFileIconProvider()
        self.icon_dir = prov.icon(QFileIconProvider.Folder)
        self.icon_file = prov.icon(QFileIconProvider.File)
        self.icon_drive = prov.icon(QFileIconProvider.Drive)

    def set_result(self, r) -> None:
        self.beginResetModel()
        self.r = r
        self.endResetModel()

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.COLS[section]
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole and section in (1, 3):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def node(self, index: QModelIndex) -> int:
        return int(index.internalId())

    def rowCount(self, parent=QModelIndex()) -> int:
        if self.r is None:
            return 0
        if not parent.isValid():
            return 1
        if parent.column() > 0:
            return 0
        n = self.node(parent)
        return int(len(self.r.children(n))) if bool(self.r.is_dir[n]) else 0

    def hasChildren(self, parent=QModelIndex()) -> bool:
        if self.r is None:
            return False
        if not parent.isValid():
            return True
        n = self.node(parent)
        return bool(self.r.is_dir[n] and self.r._kend[n] > self.r._kstart[n])

    def index(self, row, column, parent=QModelIndex()) -> QModelIndex:
        if self.r is None:
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, self.r.root) if row == 0 else QModelIndex()
        kids = self.r.children(self.node(parent))
        if row >= len(kids):
            return QModelIndex()
        return self.createIndex(row, column, int(kids[row]))

    def parent(self, index: QModelIndex) -> QModelIndex:
        if self.r is None or not index.isValid():
            return QModelIndex()
        n = self.node(index)
        if n == self.r.root:
            return QModelIndex()
        p = int(self.r.parent[n])
        return self.index_of(p)

    def index_of(self, node: int, column: int = 0) -> QModelIndex:
        if self.r is None:
            return QModelIndex()
        if node == self.r.root:
            return self.createIndex(0, column, node)
        p = int(self.r.parent[node])
        kids = self.r.children(p)
        pos = np.nonzero(kids == node)[0]
        if len(pos) == 0:
            return QModelIndex()
        return self.createIndex(int(pos[0]), column, node)

    def data(self, index, role=Qt.DisplayRole):
        if self.r is None or not index.isValid():
            return None
        n, c, r = self.node(index), index.column(), self.r
        if role == Qt.DisplayRole:
            if c == 0:
                return r.name(n)
            if c == 1:
                return fmt_bytes(int(r.size[n]))
            if c == 2:
                return ""
            if c == 3:
                return f"{int(r.files[n]):,}" if r.is_dir[n] else ""
            if c == 4:
                t = float(r.mtime[n])
                return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t > 0 else ""
        if role == Qt.DecorationRole and c == 0:
            if n == r.root:
                return self.icon_drive if len(r.root_path) <= 3 else self.icon_dir
            return self.icon_dir if r.is_dir[n] else self.icon_file
        if role == Qt.TextAlignmentRole and c in (1, 3):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.UserRole:            # fraction of parent, for the bar
            if n == r.root:
                return 1.0
            p = int(r.parent[n])
            return float(r.size[n]) / float(r.size[p]) if r.size[p] > 0 else 0.0
        if role == Qt.ToolTipRole and c == 0:
            return r.path(n)
        return None


class PercentDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index) -> None:
        QStyledItemDelegate.paint(self, painter, option, index)
        frac = index.data(Qt.UserRole) or 0.0
        rect = QRectF(option.rect).adjusted(6, 7, -48, -7)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.qcolor("TRACK"))
        painter.drawRoundedRect(rect, 3, 3)
        if frac > 0:
            painter.setBrush(theme.qcolor("ACCENT"))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top(), max(rect.width() * frac, 3), rect.height()), 3, 3)
        painter.setPen(theme.qcolor("TEXT_2"))
        painter.drawText(QRectF(option.rect.right() - 46, option.rect.top(), 44, option.rect.height()),
                         Qt.AlignRight | Qt.AlignVCenter, f"{frac * 100:.1f}%")
        painter.restore()


# --------------------------------------------------------------------------- treemap widget
class TreemapWidget(QWidget):
    node_clicked = Signal(int)
    node_activated = Signal(int)
    node_menu = Signal(int, object)
    hovered = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(160)
        self.result = None
        self.root = None
        self.image: QImage | None = None
        self.rend = None
        self.selected: int | None = None
        self._pending = False
        self._cancel: threading.Event | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(160)
        self._timer.timeout.connect(self._render)
        self.message = "Scan a drive to see its treemap."

    def set_data(self, result, root) -> None:
        self.result, self.root = result, root
        self.selected = None
        self.schedule()

    def schedule(self) -> None:
        self._timer.start()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.schedule()

    def _render(self) -> None:
        if self.result is None or self.root is None:
            return
        if self._cancel is not None:
            self._cancel.set()
        cancel = threading.Event()
        self._cancel = cancel
        w, h = max(self.width(), 4), max(self.height(), 4)
        result, root = self.result, self.root

        def done(rend):
            if cancel.is_set() or rend.rgb is None:
                return
            arr = np.ascontiguousarray(rend.rgb)
            img = QImage(arr.data, arr.shape[1], arr.shape[0], arr.shape[1] * 3, QImage.Format_RGB888).copy()
            self.image, self.rend = img, rend
            self.message = ""
            self.update()

        self.message = "Drawing treemap…" if self.image is None else self.message
        run_async(render, result, root, w, h, cancel, on_result=done, on_error=lambda e: None)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), theme.qcolor("CARD"))
        if self.image is not None:
            if self.image.width() != self.width() or self.image.height() != self.height():
                p.drawImage(QRectF(self.rect()), self.image)
            else:
                p.drawImage(0, 0, self.image)
        if self.message:
            p.setPen(theme.qcolor("TEXT_2"))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
        if self.rend is not None and self.selected is not None and self.selected in self.rend.node_rects:
            x, y, w, h = self.rend.node_rects[self.selected]
            sx = self.width() / self.rend.w
            sy = self.height() / self.rend.h
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(255, 255, 255), 2.5))
            p.drawRect(QRectF(x * sx + 1, y * sy + 1, max(w * sx - 2, 2), max(h * sy - 2, 2)))
            p.setPen(QPen(QColor(0, 0, 0), 1))
            p.drawRect(QRectF(x * sx + 2.5, y * sy + 2.5, max(w * sx - 5, 1), max(h * sy - 5, 1)))
        p.end()

    def _node_at(self, pos) -> int | None:
        if self.rend is None:
            return None
        return self.rend.node_at(pos.x() * self.rend.w / max(self.width(), 1),
                                 pos.y() * self.rend.h / max(self.height(), 1))

    def mouseMoveEvent(self, e) -> None:
        n = self._node_at(e.position())
        if n is not None and self.result is not None:
            r = self.result
            txt = f"{r.path(n)}  ·  {fmt_bytes(int(r.size[n]))}"
            self.hovered.emit(txt)
            QToolTip.showText(e.globalPosition().toPoint(), txt, self)

    def mousePressEvent(self, e) -> None:
        n = self._node_at(e.position())
        if n is None:
            return
        if e.button() == Qt.LeftButton:
            self.selected = n
            self.update()
            self.node_clicked.emit(n)
        elif e.button() == Qt.RightButton:
            self.node_menu.emit(n, e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e) -> None:
        n = self._node_at(e.position())
        if n is not None:
            self.node_activated.emit(n)

    def select(self, node: int | None) -> None:
        self.selected = node
        self.update()


# --------------------------------------------------------------------------- page
class DiskUsagePage(Page):
    title = "Disk usage"
    subtitle = "See exactly what's filling a drive — folder sizes, file types, the biggest files and a treemap."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.content.setSpacing(10)
        self.result: diskscan.ScanResult | None = None
        self.cancel: threading.Event | None = None
        self.map_root: int | None = None

        self.target = QComboBox()
        self.target.setMinimumWidth(260)
        self.target.activated.connect(self._target_chosen)
        self.btn_scan = button("Scan", "Primary", on_click=self.start_scan)
        self.method_chip = label("", "Chip")
        self.method_chip.hide()
        self.header.add_action(self.method_chip)
        self.header.add_action(self.target)
        self.header.add_action(self.btn_scan)

        if IS_WINDOWS and not is_admin():
            b = Banner("The fast NTFS scan reads the drive's Master File Table directly and finishes a whole drive "
                       "in seconds — it needs Administrator mode. In User mode SysVane scans folder by folder "
                       "instead, which works but is much slower on big drives.", "info")
            b.add_button(button("Switch to Administrator", on_click=ctx.request_admin))
            self.content.addWidget(b)

        # progress
        self.prog_host = QFrame()
        self.prog_host.setObjectName("Card")
        pl = QHBoxLayout(self.prog_host)
        pl.setContentsMargins(14, 8, 10, 8)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.prog_label = label("", "Muted")
        self.prog_bar = QProgressBar()
        self.prog_bar.setTextVisible(False)
        col.addWidget(self.prog_label)
        col.addWidget(self.prog_bar)
        pl.addLayout(col, 1)
        pl.addWidget(button("Cancel", on_click=self._cancel_scan))
        self.prog_host.hide()
        self.content.addWidget(self.prog_host)

        self.summary = label("Choose a drive or folder and click Scan.", "Muted", wrap=True)
        self.content.addWidget(self.summary)

        # tree | (file types / largest files)
        self.model = DiskTreeModel(self)
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(14)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setItemDelegateForColumn(2, PercentDelegate(self.tree))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.doubleClicked.connect(lambda idx: self._activate(self.model.node(idx)))
        hh = self.tree.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in ((1, 84), (2, 128), (3, 70), (4, 118)):
            hh.setSectionResizeMode(c, QHeaderView.Interactive)
            self.tree.setColumnWidth(c, w)
        self.tree.selectionModel().currentChanged.connect(self._tree_current)
        self.tree.setStyleSheet("QTreeView { border: 1px solid palette(mid); border-radius: 10px; }")

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.seg_types = self._segment("File types", True, 0)
        self.seg_big = self._segment("Largest files", False, 1)
        seg.addWidget(self.seg_types)
        seg.addWidget(self.seg_big)
        seg.addStretch(1)
        rl.addLayout(seg)
        self.side = QStackedWidget()
        self.types = DataTable([
            Column("swatch", "", 30, "center", color=lambda v: v),
            Column("ext", "Type", 0),
            Column("size", "Size", 90, "right", fmt_bytes),
            Column("pct", "%", 60, "right", lambda v: f"{v:.1f}%"),
            Column("count", "Files", 80, "right", lambda v: f"{v:,}"),
        ])
        self.types.model_.columns[0].fmt = lambda _v: "■"
        self.types.sortByColumn(2, Qt.DescendingOrder)
        self.big = DataTable([
            Column("name", "Name", 190),
            Column("size", "Size", 84, "right", fmt_bytes),
            Column("folder", "Folder", 0),
        ])
        self.big.sortByColumn(1, Qt.DescendingOrder)
        self.big.activated_obj.connect(lambda o: self.select_node(o["node"]))
        self.big.clicked.connect(lambda idx: self.select_node(idx.data(self.big.model_.OBJ_ROLE)["node"]))
        self.big.customContextMenuRequested.connect(self._big_menu)
        self.side.addWidget(self.types)
        self.side.addWidget(self.big)
        rl.addWidget(self.side, 1)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.tree)
        top.addWidget(right)
        top.setStretchFactor(0, 3)
        top.setStretchFactor(1, 2)
        top.setSizes([760, 420])
        top.setHandleWidth(10)

        # treemap
        mapbox = QFrame()
        mapbox.setObjectName("Card")
        ml = QVBoxLayout(mapbox)
        ml.setContentsMargins(10, 8, 10, 10)
        ml.setSpacing(6)
        mbar = QHBoxLayout()
        self.map_title = label("Treemap", "SectionTitle")
        mbar.addWidget(self.map_title)
        self.map_hover = label("", "Faint")
        mbar.addWidget(self.map_hover, 1)
        self.btn_zoom_out = button("Zoom out", on_click=self.zoom_out)
        self.btn_zoom_out.setEnabled(False)
        mbar.addWidget(self.btn_zoom_out)
        ml.addLayout(mbar)
        self.treemap = TreemapWidget()
        self.treemap.node_clicked.connect(lambda n: self.select_node(n, from_map=True))
        self.treemap.node_activated.connect(self._map_double)
        self.treemap.node_menu.connect(lambda n, pos: self._menu_for(n, pos))
        self.treemap.hovered.connect(self.map_hover.setText)
        ml.addWidget(self.treemap, 1)

        vsplit = QSplitter(Qt.Vertical)
        vsplit.addWidget(top)
        vsplit.addWidget(mapbox)
        vsplit.setStretchFactor(0, 1)
        vsplit.setStretchFactor(1, 1)
        vsplit.setHandleWidth(10)
        self.content.addWidget(vsplit, 1)
        self._fill_targets()

    def _segment(self, text, checked, index) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("Segment")
        b.setCheckable(True)
        b.setChecked(checked)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: (self.seg_types.setChecked(index == 0), self.seg_big.setChecked(index == 1),
                                   self.side.setCurrentIndex(index)))
        return b

    # ----------------------------------------------------------------- targets
    def _fill_targets(self) -> None:
        self.target.clear()
        for d in fileops.drives():
            fs = fileops.free_space(d)
            lab = fileops.drive_label(d) if IS_WINDOWS else ""
            name = d.rstrip("\\") if IS_WINDOWS else d
            extra = f"  —  {fmt_bytes(fs[1] - fs[0], 0)} used of {fmt_bytes(fs[1], 0)}" if fs else ""
            self.target.addItem(f"{name} {lab}{extra}".replace("  ", " ", 1) if lab else f"{name}{extra}", d)
        self.target.addItem("Choose a folder…", "__folder__")

    def _target_chosen(self, _i) -> None:
        if self.target.currentData() == "__folder__":
            path = QFileDialog.getExistingDirectory(self, "Folder to analyse", os.path.expanduser("~"))
            if path:
                self.target.insertItem(self.target.count() - 1, path, path)
                self.target.setCurrentIndex(self.target.count() - 2)
            else:
                self.target.setCurrentIndex(0)

    # ----------------------------------------------------------------- scanning
    def start_scan(self) -> None:
        path = self.target.currentData()
        if not path or path == "__folder__":
            return
        if self.cancel is not None:
            return
        self.cancel = threading.Event()
        self.btn_scan.setEnabled(False)
        self.prog_host.show()
        self.prog_bar.setRange(0, 0)
        ok, why = diskscan.can_fast_scan(path)
        self.prog_label.setText("Reading the drive's file index (fast NTFS scan)…" if ok else
                                f"Scanning folders… ({why})" if IS_WINDOWS else "Scanning folders…")

        def progress(d):
            if d.get("fraction") is None:
                self.prog_bar.setRange(0, 0)
            else:
                self.prog_bar.setRange(0, 1000)
                self.prog_bar.setValue(int(d["fraction"] * 1000))
            rate = f"  ·  {fmt_bytes(d['rate'])}/s" if d.get("rate") else ""
            self.prog_label.setText(d.get("text", "") + rate)

        def done(res: diskscan.ScanResult):
            self._scan_done(res)

        def failed(exc):
            self.cancel = None
            self.btn_scan.setEnabled(True)
            self.prog_host.hide()
            self.summary.setText("Scan cancelled." if "Cancelled" in str(exc) else f"Scan failed: {exc}")

        def work(progress):
            r = diskscan.scan(path, True, progress, self.cancel)
            r.extension_stats()
            return r

        run_async(work, on_progress=progress, on_result=done, on_error=failed)

    def _cancel_scan(self) -> None:
        if self.cancel is not None:
            self.cancel.set()
            self.prog_label.setText("Cancelling…")

    def _scan_done(self, res: diskscan.ScanResult) -> None:
        self.cancel = None
        self.btn_scan.setEnabled(True)
        self.prog_host.hide()
        self.result = res
        self.ctx.cache["disk_scan"] = res
        self.method_chip.setText(("⚡ " if "MFT" in res.method else "") + res.method)
        self.method_chip.show()
        fs = fileops.free_space(res.root_path)
        free = f"  ·  {fmt_bytes(fs[0])} free of {fmt_bytes(fs[1])}" if fs else ""
        self.summary.setText(f"{res.root_path}  ·  {fmt_bytes(int(res.size[res.root]))} in {res.count_files:,} files "
                             f"and {res.count_dirs:,} folders  ·  scanned in {res.elapsed:.1f} s{free}")
        self.model.set_result(res)
        root_idx = self.model.index(0, 0)
        self.tree.expand(root_idx)
        self.tree.setCurrentIndex(root_idx)
        self._fill_side()
        self.map_root = res.root
        self.btn_zoom_out.setEnabled(False)
        self.map_title.setText("Treemap")
        self.treemap.set_data(res, res.root)

    def _fill_side(self) -> None:
        r = self.result
        if r is None:
            return
        total = max(int(r.size[r.root]), 1)
        rows = []
        for rank, (ext, size, count) in enumerate(r.extension_stats()[:300]):
            rgb = palette_color(rank if rank < OTHER else OTHER)
            rows.append({"swatch": "#%02x%02x%02x" % rgb, "ext": ext, "size": size,
                         "pct": 100 * size / total, "count": count})
        self.types.set_rows(rows)
        big = []
        for n in r.largest_files(500).tolist():
            p = r.path(n)
            big.append({"node": n, "name": r.names[n], "size": int(r.size[n]), "folder": os.path.dirname(p)})
        self.big.set_rows(big)

    # ----------------------------------------------------------------- selection sync
    def _tree_current(self, cur: QModelIndex, _prev) -> None:
        if cur.isValid():
            self.treemap.select(self.model.node(cur))

    def select_node(self, node: int, from_map: bool = False) -> None:
        r = self.result
        if r is None:
            return
        chain = r.ancestors(node)
        for a in chain[:-1]:
            self.tree.expand(self.model.index_of(a))
        idx = self.model.index_of(node)
        if idx.isValid():
            self.tree.setCurrentIndex(idx)
            self.tree.scrollTo(idx, QAbstractItemView.PositionAtCenter)
        if not from_map:
            self.treemap.select(node)

    def _activate(self, node: int) -> None:
        r = self.result
        if r is None:
            return
        if r.is_dir[node]:
            self.zoom_to(node)
        else:
            from .files import open_file
            open_file(r.path(node))

    def _map_double(self, node: int) -> None:
        r = self.result
        if r is None:
            return
        target = node if r.is_dir[node] else int(r.parent[node])
        if target != self.map_root:
            self.zoom_to(target)

    def zoom_to(self, node: int) -> None:
        r = self.result
        if r is None:
            return
        self.map_root = node
        self.btn_zoom_out.setEnabled(node != r.root)
        self.map_title.setText("Treemap" if node == r.root else f"Treemap · {r.path(node)}")
        self.treemap.set_data(r, node)

    def zoom_out(self) -> None:
        r = self.result
        if r is None or self.map_root is None or self.map_root == r.root:
            return
        self.zoom_to(int(r.parent[self.map_root]))

    # ----------------------------------------------------------------- actions
    def _tree_menu(self, pos) -> None:
        idx = self.tree.indexAt(pos)
        if idx.isValid():
            self._menu_for(self.model.node(idx), self.tree.viewport().mapToGlobal(pos))

    def _big_menu(self, pos) -> None:
        o = self.big.current_object()
        if o:
            self._menu_for(o["node"], self.big.viewport().mapToGlobal(pos))

    def _menu_for(self, node: int, global_pos) -> None:
        r = self.result
        if r is None:
            return
        path = r.path(node)
        m = QMenu(self)
        if r.is_dir[node]:
            m.addAction("Zoom treemap here", lambda: self.zoom_to(node))
            m.addAction("Open in Files", lambda: self._open_in_files(path))
        else:
            from .files import open_file
            m.addAction("Open", lambda: open_file(path))
        m.addAction("Show in Explorer", lambda: reveal_in_explorer(path))
        m.addAction("Copy path", lambda: QGuiApplication.clipboard().setText(path))
        if IS_WINDOWS:
            m.addAction("Properties", lambda: fileops.show_properties(path))
        if node != r.root:
            m.addSeparator()
            m.addAction("Delete (Recycle Bin)…", lambda: self._delete(node))
        m.exec(global_pos)

    def _open_in_files(self, path: str) -> None:
        self.ctx.navigate("files")
        page = self.ctx.window.pages.get("files")
        if page is not None:
            page.active.navigate(path)

    def _delete(self, node: int) -> None:
        r = self.result
        if r is None:
            return
        path = r.path(node)
        freed = int(r.size[node])
        what = "folder" if r.is_dir[node] else "file"
        if not self.confirm("Delete", f"Move this {what} to the Recycle Bin?\n\n{path}\n\n"
                            f"{fmt_bytes(int(r.size[node]))}", "Delete", danger=True):
            return

        def done(res: fileops.OpResult):
            if res.errors:
                self.summary.setText(f"Couldn't delete: {res.errors[0]}")
                return
            parent = int(r.parent[node])
            r.remove(node)
            self.model.set_result(r)
            self.select_node(parent)
            self._fill_side()
            self.treemap.set_data(r, self.map_root if self.map_root is not None and not r.removed[self.map_root]
                                  else r.root)
            self.summary.setText(f"Moved {path} to the Recycle Bin ({fmt_bytes(freed)}). Empty the Recycle Bin "
                                 "to get the space back.")

        run_async(fileops.delete, [path], False, on_result=done,
                  on_error=lambda e: self.summary.setText(f"Couldn't delete: {e}"))
