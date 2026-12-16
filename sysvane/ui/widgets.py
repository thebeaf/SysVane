"""Reusable widgets: cards, charts, tables, banners."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QPointF, QRectF, QSortFilterProxyModel,
                            Qt, Signal)
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QStyledItemDelegate, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QTableView, QVBoxLayout, QWidget)

from . import theme


def label(text: str = "", obj: str | None = None, wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if obj:
        lab.setObjectName(obj)
    lab.setWordWrap(wrap)
    return lab


def button(text: str, obj: str | None = None, on_click: Callable | None = None,
           tooltip: str = "") -> QPushButton:
    b = QPushButton(text)
    if obj:
        b.setObjectName(obj)
    if on_click:
        b.clicked.connect(on_click)
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def icon_text(glyph: str, text: str) -> str:
    """Prefix text with an icon glyph if Segoe Fluent Icons is available (else text only)."""
    return text


class Card(QFrame):
    def __init__(self, title: str | None = None, parent=None, padding: int = 16) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding - 2, padding, padding)
        self.body.setSpacing(8)
        if title:
            self.header = QHBoxLayout()
            self.title_label = label(title, "SectionTitle")
            self.header.addWidget(self.title_label)
            self.header.addStretch(1)
            self.body.addLayout(self.header)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label(title, "PageTitle"))
        self.subtitle = label(subtitle, "PageSubtitle", wrap=True)
        if subtitle:
            col.addWidget(self.subtitle)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)

    def add_action(self, w: QWidget) -> None:
        self.actions.addWidget(w, 0, Qt.AlignBottom)


class Banner(QFrame):
    """Inline notice with optional action buttons."""

    def __init__(self, text: str = "", kind: str = "warn", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Banner" if kind == "warn" else "BannerInfo")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        self.text = label(text, wrap=True)
        lay.addWidget(self.text, 1)
        self.buttons = QHBoxLayout()
        lay.addLayout(self.buttons)

    def add_button(self, b: QPushButton) -> None:
        self.buttons.addWidget(b)

    def set_text(self, t: str) -> None:
        self.text.setText(t)


class SearchBox(QLineEdit):
    def __init__(self, placeholder: str = "Search", parent=None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(260)


# --------------------------------------------------------------------------- charts
class LineChart(QWidget):
    """Smooth filled line chart for one or more live series."""

    def __init__(self, colors: list[str], points: int = 60, maximum: float | None = None,
                 parent=None, height: int = 70) -> None:
        super().__init__(parent)
        self.colors = list(colors)        # palette keys ('CPU') or hex, resolved at paint time
        self.series = [deque([0.0] * points, maxlen=points) for _ in colors]
        self.maximum = maximum
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def push(self, *values: float) -> None:
        for s, v in zip(self.series, values):
            s.append(float(v or 0))
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 4, -1, -1)
        grid = QPen(theme.qcolor(theme.GRID), 1)
        p.setPen(grid)
        for i in range(1, 4):
            y = r.top() + r.height() * i / 4
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        peak = self.maximum or max(max((max(s) for s in self.series), default=1.0) * 1.15, 1e-9)
        for s, key in reversed(list(zip(self.series, self.colors))):
            color = theme.qcolor(key)
            n = len(s)
            if n < 2:
                continue
            step = r.width() / (n - 1)
            pts = [QPointF(r.left() + i * step, r.bottom() - min(v / peak, 1.0) * r.height())
                   for i, v in enumerate(s)]
            path = QPainterPath(pts[0])
            for a, b in zip(pts, pts[1:]):
                mx = (a.x() + b.x()) / 2
                path.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
            fill = QPainterPath(path)
            fill.lineTo(r.right(), r.bottom())
            fill.lineTo(r.left(), r.bottom())
            fill.closeSubpath()
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            c1 = QColor(color)
            c1.setAlpha(90)
            c2 = QColor(color)
            c2.setAlpha(0)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.fillPath(fill, QBrush(g))
            p.setPen(QPen(color, 1.8))
            p.drawPath(path)
        p.end()


class StatCard(Card):
    """Title + big number + detail line + live chart."""

    def __init__(self, title: str, colors: list[str], maximum: float | None = None,
                 legend: list[str] | None = None, parent=None) -> None:
        super().__init__(title, parent)
        self.value = label("—", "BigValue")
        self.detail = label("", "Muted")
        self.body.addWidget(self.value)
        self.body.addWidget(self.detail)
        if legend:
            row = QHBoxLayout()
            row.setSpacing(14)
            for name, c in zip(legend, colors):
                row.addWidget(Dot(c))
                row.addWidget(label(name, "Faint"))
            row.addStretch(1)
            self.body.addLayout(row)
        self.chart = LineChart(colors, maximum=maximum)
        self.body.addWidget(self.chart, 1)


class UsageBar(QWidget):
    """Thin horizontal bar (0-100) drawn manually so colour can change per value."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.value = 0.0
        self.color = "ACCENT"          # palette key or hex
        self.setFixedHeight(6)

    def set_value(self, v: float, color: str | None = None) -> None:
        self.value = max(0.0, min(100.0, v))
        if color:
            self.color = color
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor("TRACK"))
        p.drawRoundedRect(r, 3, 3)
        if self.value > 0:
            w = max(r.width() * self.value / 100, 6)
            p.setBrush(theme.qcolor(self.color))
            p.drawRoundedRect(QRectF(r.left(), r.top(), w, r.height()), 3, 3)
        p.end()


class Dot(QWidget):
    def __init__(self, color_key: str, size: int = 9, parent=None) -> None:
        super().__init__(parent)
        self.key = color_key
        self.setFixedSize(size + 2, size + 2)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor(self.key))
        p.drawEllipse(QRectF(1, 1, self.width() - 2, self.height() - 2))
        p.end()


# --------------------------------------------------------------------------- tables
@dataclass
class Column:
    key: str
    title: str
    width: int = 0                     # 0 = stretch/auto
    align: str = "left"                # left | right | center
    fmt: Callable[[Any], str] | None = None
    color: Callable[[Any], str | None] | None = None
    checkable: bool = False            # boolean attribute shown as a checkbox


class RecordModel(QAbstractTableModel):
    """Table model over a list of objects (dataclasses or dicts) with keyed incremental updates."""

    SORT_ROLE = Qt.UserRole + 1
    OBJ_ROLE = Qt.UserRole + 2
    checks_changed = Signal()

    def __init__(self, columns: list[Column], key: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.columns = columns
        self.key = key
        self.rows: list[Any] = []

    @staticmethod
    def _get(obj, key):
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal:
            col = self.columns[section]
            if role == Qt.DisplayRole:
                return col.title
            if role == Qt.TextAlignmentRole:
                return int((Qt.AlignRight if col.align == "right" else Qt.AlignLeft) | Qt.AlignVCenter)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        obj = self.rows[index.row()]
        col = self.columns[index.column()]
        val = self._get(obj, col.key)
        if col.checkable:
            if role == Qt.CheckStateRole:
                return Qt.Checked if val else Qt.Unchecked
            if role == Qt.DisplayRole:
                return ""
        if role == Qt.DisplayRole:
            if col.fmt:
                return col.fmt(val)
            return "" if val is None else str(val)
        if role == self.SORT_ROLE:
            if isinstance(val, str):
                return val.lower()
            return val if val is not None else -1
        if role == self.OBJ_ROLE:
            return obj
        if role == Qt.ToolTipRole and isinstance(val, str) and len(val) > 40:
            return val
        if role == Qt.TextAlignmentRole:
            if col.align == "right":
                return int(Qt.AlignRight | Qt.AlignVCenter)
            if col.align == "center":
                return int(Qt.AlignCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and col.color:
            c = col.color(val)
            return theme.qcolor(c) if c else None
        return None

    def flags(self, index):
        f = super().flags(index)
        if index.isValid() and self.columns[index.column()].checkable:
            f |= Qt.ItemIsUserCheckable
        return f

    def setData(self, index, value, role=Qt.EditRole) -> bool:
        col = self.columns[index.column()]
        if col.checkable and role == Qt.CheckStateRole:
            obj = self.rows[index.row()]
            checked = Qt.CheckState(value) == Qt.Checked if not isinstance(value, bool) else value
            if isinstance(obj, dict):
                obj[col.key] = checked
            else:
                setattr(obj, col.key, checked)
            self.dataChanged.emit(index, index, [Qt.CheckStateRole])
            self.checks_changed.emit()
            return True
        return False

    def set_checked_all(self, key: str, checked: bool, predicate=None) -> None:
        for obj in self.rows:
            if predicate is None or predicate(obj):
                if isinstance(obj, dict):
                    obj[key] = checked
                else:
                    setattr(obj, key, checked)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.columns) - 1))
        self.checks_changed.emit()

    def set_rows(self, rows: list[Any]) -> None:
        if self.key is None or not self.rows:
            self.beginResetModel()
            self.rows = list(rows)
            self.endResetModel()
            return
        # keyed diff: remove gone, update existing in place, append new -> keeps selection/scroll
        new_by_key = {self._get(r, self.key): r for r in rows}
        for i in range(len(self.rows) - 1, -1, -1):
            if self._get(self.rows[i], self.key) not in new_by_key:
                self.beginRemoveRows(QModelIndex(), i, i)
                del self.rows[i]
                self.endRemoveRows()
        present = set()
        for i, old in enumerate(self.rows):
            k = self._get(old, self.key)
            self.rows[i] = new_by_key[k]
            present.add(k)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.columns) - 1))
        fresh = [r for k, r in new_by_key.items() if k not in present]
        if fresh:
            start = len(self.rows)
            self.beginInsertRows(QModelIndex(), start, start + len(fresh) - 1)
            self.rows.extend(fresh)
            self.endInsertRows()


    def refresh_obj(self, obj) -> None:
        """Repaint the row holding obj (after mutating it in place)."""
        for i, r in enumerate(self.rows):
            if r is obj:
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(self.columns) - 1))
                return


class StatusDelegate(QStyledItemDelegate):
    """Draws a progress bar, spinner-ish indeterminate bar, or a ✓ / ✗ mark.
    The cell value must be a dict: {'state': idle|queued|running|done|failed, 'fraction': 0..1|None, 'text': str}"""

    def paint(self, painter, option, index) -> None:
        QStyledItemDelegate.paint(self, painter, option, index)   # background/selection (column text is "")
        obj = index.data(RecordModel.OBJ_ROLE)
        col = index.model().sourceModel().columns[index.column()] if hasattr(index.model(), "sourceModel") else None
        st = RecordModel._get(obj, col.key) if col else None
        if not isinstance(st, dict):
            return
        state, frac, text = st.get("state", "idle"), st.get("fraction"), st.get("text", "")
        r = QRectF(option.rect).adjusted(10, 0, -10, 0)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if state in ("done", "failed"):
            good = state == "done"
            c = theme.qcolor("GOOD" if good else "HOT")
            cx, cy = r.left() + 9, r.center().y()
            painter.setPen(Qt.NoPen)
            painter.setBrush(c)
            painter.drawEllipse(QPointF(cx, cy), 8, 8)
            pen = QPen(QColor(theme.CARD), 2.0)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            if good:
                path = QPainterPath(QPointF(cx - 4, cy))
                path.lineTo(cx - 1, cy + 3)
                path.lineTo(cx + 4, cy - 3)
                painter.drawPath(path)
            else:
                painter.drawLine(QPointF(cx - 3, cy - 3), QPointF(cx + 3, cy + 3))
                painter.drawLine(QPointF(cx + 3, cy - 3), QPointF(cx - 3, cy + 3))
            painter.setPen(c)
            painter.drawText(QRectF(r.left() + 24, r.top(), r.width() - 24, r.height()),
                             Qt.AlignVCenter | Qt.AlignLeft, text or ("Updated" if good else "Failed"))
        elif state in ("running", "queued"):
            bar = QRectF(r.left(), r.center().y() + 5, r.width(), 5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor("TRACK"))
            painter.drawRoundedRect(bar, 2.5, 2.5)
            if state == "running":
                painter.setBrush(theme.qcolor("ACCENT"))
                if frac is None:   # indeterminate: moving segment
                    import time as _t
                    t = (_t.monotonic() * 0.8) % 1.0
                    w = bar.width() * 0.3
                    x = bar.left() + (bar.width() + w) * t - w
                    seg = QRectF(max(x, bar.left()), bar.top(), min(w, bar.right() - x, x + w - bar.left()), bar.height())
                    if seg.width() > 0:
                        painter.drawRoundedRect(seg, 2.5, 2.5)
                else:
                    painter.drawRoundedRect(QRectF(bar.left(), bar.top(), max(bar.width() * frac, 5), bar.height()), 2.5, 2.5)
            painter.setPen(theme.qcolor("TEXT_2"))
            painter.drawText(QRectF(r.left(), r.top() + 2, r.width(), r.height() / 2 + 2),
                             Qt.AlignVCenter | Qt.AlignLeft, text)
        else:
            painter.setPen(theme.qcolor("TEXT_3"))
            painter.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()


class FilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSortRole(RecordModel.SORT_ROLE)
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterKeyColumn(-1)
        self.setDynamicSortFilter(True)
        self.extra_filter: Callable[[Any], bool] | None = None

    def filterAcceptsRow(self, row, parent) -> bool:
        if self.extra_filter is not None:
            obj = self.sourceModel().rows[row]
            if not self.extra_filter(obj):
                return False
        return super().filterAcceptsRow(row, parent)


class DataTable(QTableView):
    """Styled, sortable, filterable table bound to a RecordModel."""
    activated_obj = Signal(object)

    def __init__(self, columns: list[Column], key: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.model_ = RecordModel(columns, key, self)
        self.proxy = FilterProxy(self)
        self.proxy.setSourceModel(self.model_)
        self.setModel(self.proxy)
        self.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        self.setSortingEnabled(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideRight)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(34)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        hh = self.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionsMovable(True)
        stretch_done = False
        for i, c in enumerate(columns):
            if c.width:
                hh.setSectionResizeMode(i, QHeaderView.Interactive)
                self.setColumnWidth(i, c.width)
            elif not stretch_done:
                hh.setSectionResizeMode(i, QHeaderView.Stretch)
                stretch_done = True
            else:
                hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.doubleClicked.connect(lambda idx: self.activated_obj.emit(idx.data(RecordModel.OBJ_ROLE)))

    def set_rows(self, rows: list[Any]) -> None:
        self.model_.set_rows(rows)

    def selected_objects(self) -> list[Any]:
        seen, out = set(), []
        for idx in self.selectionModel().selectedRows():
            obj = idx.data(RecordModel.OBJ_ROLE)
            if id(obj) not in seen:
                seen.add(id(obj))
                out.append(obj)
        return out

    def current_object(self):
        objs = self.selected_objects()
        return objs[0] if objs else None

    def set_filter_text(self, text: str) -> None:
        self.proxy.setFilterFixedString(text)

    def refilter(self) -> None:
        self.proxy.invalidateFilter() if hasattr(self.proxy, "invalidateFilter") else self.proxy.invalidate()

    def visible_count(self) -> int:
        return self.proxy.rowCount()
