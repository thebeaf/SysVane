"""Partition manager in the style of AOMEI Partition Assistant: queue changes, preview, then Apply."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QInputDialog, QLineEdit,
                               QMessageBox, QScrollArea, QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from ..core import disks as D
from ..core.disks import GiB, MiB, Disk, Gap, Op, OpQueue, Part
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, fmt_bytes, is_admin, reveal_in_explorer
from ..ui import theme
from ..ui.widgets import Banner, Card, Column, DataTable, StatusDelegate, button, label
from .base import Page

FS_COLORS = {"NTFS": "#3b82f6", "FAT32": "#22c55e", "EXFAT": "#14b8a6", "REFS": "#8b5cf6", "FAT": "#84cc16",
             "": "#94a3b8"}


def part_color(p: Part) -> QColor:
    if p.special:
        return QColor("#a855f7" if p.ptype == "System" else "#64748b")
    return QColor(FS_COLORS.get(p.fs.upper(), "#f59e0b"))


# --------------------------------------------------------------------------- disk map
class DiskMap(QWidget):
    """One disk drawn as a bar of partitions, like AOMEI's lower pane."""
    picked = Signal(object)          # Part | Gap | Disk

    def __init__(self, disk: Disk, parent=None) -> None:
        super().__init__(parent)
        self.disk = disk
        self.selected = None
        self.rects: list[tuple[QRectF, object]] = []
        self.setMinimumHeight(74)
        self.setCursor(Qt.PointingHandCursor)

    def set_selected(self, obj) -> None:
        self.selected = obj
        self.update()

    def _items(self):
        items: list = list(self.disk.parts) + list(self.disk.gaps())
        return sorted(items, key=lambda x: x.offset)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = self.disk
        W, H = self.width(), self.height()
        head_w = 150
        head = QRectF(0, 0, head_w - 8, H)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor("CARD_ALT"))
        p.drawRoundedRect(head, 8, 8)
        p.setPen(theme.qcolor("TEXT"))
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        p.drawText(head.adjusted(10, 6, -6, -H / 2), Qt.AlignLeft | Qt.AlignVCenter, f"Disk {d.number}")
        f.setBold(False)
        p.setFont(f)
        p.setPen(theme.qcolor("TEXT_2"))
        style = "Not initialised" if d.style == "RAW" else d.style
        p.drawText(head.adjusted(10, H / 2 - 6, -6, -6), Qt.AlignLeft | Qt.AlignVCenter,
                   f"{fmt_bytes(d.size, 0)} · {style}" + (" · offline" if d.offline else ""))
        bar = QRectF(head_w, 0, W - head_w, H)
        self.rects = []
        items = self._items()
        if not items:
            r = bar.adjusted(1, 1, -1, -1)
            self._draw_block(p, r, None, "Not initialised" if d.style == "RAW" else "Empty")
            self.rects.append((r, d))
            p.end()
            return
        total = max(d.size, 1)
        min_w = 54.0
        widths = [max(bar.width() * it.size / total, min_w) for it in items]
        scale = bar.width() / sum(widths)
        x = bar.left()
        for it, w in zip(items, widths):
            w *= scale
            r = QRectF(x + 1, 1, max(w - 2, 4), H - 2)
            self._draw_block(p, r, it, None)
            self.rects.append((r, it))
            x += w
        p.end()

    def _draw_block(self, p: QPainter, r: QRectF, it, text: str | None) -> None:
        sel = it is not None and self.selected is not None and _same(it, self.selected)
        p.setPen(QPen(theme.qcolor("ACCENT"), 2.5) if sel else QPen(theme.qcolor("BORDER"), 1))
        p.setBrush(theme.qcolor("CARD"))
        p.drawRoundedRect(r, 6, 6)
        if isinstance(it, Part):
            col = part_color(it)
            # used-space fill like AOMEI
            frac = (it.used / it.size) if it.used is not None and it.size else 0
            strip = QRectF(r.left() + 1, r.top() + 1, r.width() - 2, 5)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(strip, 2, 2)
            if frac > 0:
                c2 = QColor(col)
                c2.setAlpha(55)
                p.setBrush(c2)
                p.drawRect(QRectF(r.left() + 1, strip.bottom(), (r.width() - 2) * min(frac, 1), r.height() - 7))
            if it.pending:
                p.setBrush(QBrush(theme.qcolor("WARN"), Qt.BDiagPattern))
                p.drawRoundedRect(r.adjusted(1, 6, -1, -1), 5, 5)
            title = it.name
            sub = f"{fmt_bytes(it.size, 1)} {it.fs or 'RAW' if not it.special else ''}".strip()
        elif isinstance(it, Gap):
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(theme.qcolor("TEXT_3"), Qt.Dense6Pattern))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
            title, sub = "Unallocated", fmt_bytes(it.size, 1)
        else:
            title, sub = text or "", ""
        p.setPen(theme.qcolor("TEXT"))
        fm = p.fontMetrics()
        inner = r.adjusted(6, 8, -4, -4)
        p.drawText(inner.adjusted(0, 0, 0, -inner.height() / 2), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(title, Qt.ElideRight, int(inner.width())))
        p.setPen(theme.qcolor("TEXT_2"))
        p.drawText(inner.adjusted(0, inner.height() / 2, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(sub, Qt.ElideRight, int(inner.width())))

    def mousePressEvent(self, e) -> None:
        pt = e.position()
        for r, it in self.rects:
            if r.contains(pt):
                self.picked.emit(it)
                return
        self.picked.emit(self.disk)


def _same(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, Disk):
        return a.number == b.number
    return a.disk == b.disk and a.offset == b.offset


# --------------------------------------------------------------------------- dialogs
class FormDialog(QDialog):
    def __init__(self, title: str, intro: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(18, 16, 18, 14)
        if intro:
            self.lay.addWidget(label(intro, "Muted", wrap=True))
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(10)
        self.lay.addLayout(self.form)
        self.note = label("", "Faint", wrap=True)
        self.lay.addWidget(self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add to pending operations")
        bb.button(QDialogButtonBox.Ok).setObjectName("Primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.lay.addWidget(bb)


def size_spin(max_mb: int, value_mb: int, min_mb: int = 1) -> QSpinBox:
    s = QSpinBox()
    s.setRange(min_mb, max(max_mb, min_mb))
    s.setValue(min(max(value_mb, min_mb), max(max_mb, min_mb)))
    s.setSuffix(" MB")
    s.setSingleStep(1024)
    s.setGroupSeparatorShown(True)
    return s


def letter_combo(free: list[str], current: str = "", allow_auto: bool = True) -> QComboBox:
    c = QComboBox()
    if allow_auto:
        c.addItem("Automatic", "auto")
    c.addItem("None", "")
    for L in free:
        c.addItem(f"{L}:", L)
    if current:
        c.insertItem(1 if allow_auto else 0, f"{current}: (current)", current)
        c.setCurrentIndex(1 if allow_auto else 0)
    return c


# --------------------------------------------------------------------------- page
class PartitionsPage(Page):
    title = "Partitions"
    subtitle = "Create, delete, format and resize partitions. Changes are queued and previewed — nothing happens until you click Apply."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.content.setSpacing(10)
        self.queue = OpQueue()
        self.view: list[Disk] = []
        self.selected = None
        self.admin = is_admin() or not IS_WINDOWS
        self.busy = False

        self.btn_refresh = button("Refresh", on_click=self.load)
        self.btn_undo = button("Undo", on_click=self.undo)
        self.btn_discard = button("Discard", on_click=self.discard)
        self.btn_apply = button("Apply", "Primary", on_click=self.apply)
        for b in (self.btn_refresh, self.btn_undo, self.btn_discard, self.btn_apply):
            self.header.add_action(b)
        if not self.admin:
            bn = Banner("Partitions can only be changed in Administrator mode. You can look around, but every "
                        "operation is disabled.")
            bn.add_button(button("Switch to Administrator", on_click=ctx.request_admin))
            self.content.addWidget(bn)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(10)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(10)
        cols = [
            Column("disk", "Disk", 50, "right"),
            Column("name", "Partition", 0),
            Column("fs", "File system", 95),
            Column("size", "Capacity", 95, "right", lambda v: fmt_bytes(v, 1)),
            Column("used", "Used", 90, "right", lambda v: fmt_bytes(v, 1) if v is not None else ""),
            Column("free", "Free", 90, "right", lambda v: fmt_bytes(v, 1) if v is not None else ""),
            Column("type", "Type", 130),
            Column("status", "Status", 120, color=lambda v: "WARN" if v and v.startswith("Pending") else None),
        ]
        self.table = DataTable(cols)
        self.table.setSortingEnabled(False)
        self.table.proxy.sort(-1)                      # keep disk/offset order
        self.table.setSelectionMode(DataTable.SingleSelection)
        self.table.clicked.connect(lambda idx: self.pick(idx.data(self.table.model_.OBJ_ROLE)["obj"]))
        self.table.setMinimumHeight(200)
        ll.addWidget(self.table, 3)
        self.map_host = QWidget()
        self.map_lay = QVBoxLayout(self.map_host)
        self.map_lay.setContentsMargins(0, 0, 0, 0)
        self.map_lay.setSpacing(8)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.map_host)
        ll.addWidget(area, 4)
        split.addWidget(left)

        right = QWidget()
        right.setFixedWidth(300)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(10)
        self.sel_card = Card("Selected")
        self.sel_text = label("Click a partition or free space.", "Muted", wrap=True)
        self.sel_card.body.addWidget(self.sel_text)
        rl.addWidget(self.sel_card)
        ops = Card("Operations")
        self.op_buttons = {}
        for key, text in [("create", "Create partition"), ("delete", "Delete partition"), ("format", "Format"),
                          ("resize", "Resize / extend"), ("letter", "Change drive letter"), ("label", "Change label"),
                          ("active", "Set active"), ("check", "Check for errors"), ("explore", "Open in Files"),
                          ("wipe", "Wipe disk…"), ("init", "Initialise disk…"), ("convert", "Convert MBR ⇄ GPT"),
                          ("online", "Bring online / take offline")]:
            b = button(text, on_click=lambda _=False, k=key: self.do(k))
            b.setStyleSheet("text-align: left; padding-left: 12px;")
            if key == "wipe":
                b.setObjectName("Danger")
            self.op_buttons[key] = b
            ops.body.addWidget(b)
        rl.addWidget(ops)
        pend = Card("Pending operations")
        self.pending = DataTable([Column("desc", "Operation", 0), Column("status", "", 110, fmt=lambda _v: "")])
        self.pending.setItemDelegateForColumn(1, StatusDelegate(self.pending))
        self.pending.horizontalHeader().hide()
        self.pending.setSortingEnabled(False)
        self.pending.proxy.sort(-1)                    # run order, never alphabetical
        self.pending.setMinimumHeight(140)
        pend.body.addWidget(self.pending)
        rl.addWidget(pend, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        self.content.addWidget(split, 1)
        self.status = label("", "Faint")
        self.content.addWidget(self.status)
        self._update_buttons()

    # ----------------------------------------------------------------- data
    def load(self) -> None:
        self.status.setText("Reading disks…")
        self.btn_refresh.setEnabled(False)

        def done(disks):
            self.btn_refresh.setEnabled(True)
            self.queue.set_real(disks)
            self.queue.clear()
            self.selected = None
            self.status.setText(f"{len(disks)} disk{'s' if len(disks) != 1 else ''}"
                                + ("" if IS_WINDOWS else "  ·  sample data (not Windows)"))
            self.refresh_view()

        def failed(exc):
            self.btn_refresh.setEnabled(True)
            self.status.setText(f"Couldn't read disks: {exc}")

        run_async(D.load_disks, on_result=done, on_error=failed)

    def refresh_view(self) -> None:
        try:
            self.view = self.queue.virtual()
        except ValueError as exc:            # shouldn't happen: ops are validated on add
            self.status.setText(f"Pending operations no longer fit: {exc}")
            self.queue.clear()
            self.view = self.queue.virtual()
        rows = []
        for d in self.view:
            for it in sorted(list(d.parts) + list(d.gaps()), key=lambda x: x.offset):
                if isinstance(it, Part):
                    flags = [f for f, on in (("Boot", it.is_boot), ("System", it.is_system), ("Active", it.is_active)) if on]
                    rows.append({"obj": it, "disk": d.number, "name": it.name, "fs": it.fs or ("" if it.special else "RAW"),
                                 "size": it.size, "used": it.used, "free": (it.size - it.used) if it.used is not None else None,
                                 "type": it.display_type, "status": f"Pending: {it.pending}" if it.pending else ", ".join(flags) or "Healthy"})
                else:
                    rows.append({"obj": it, "disk": d.number, "name": "Unallocated", "fs": "", "size": it.size,
                                 "used": None, "free": None, "type": "Free space", "status": ""})
            if d.style == "RAW" or d.offline:
                rows.append({"obj": d, "disk": d.number, "name": d.name, "fs": "", "size": d.size, "used": None,
                             "free": None, "type": "Not initialised" if d.style == "RAW" else "Offline", "status": ""})
        self.table.set_rows(rows)
        # maps
        while self.map_lay.count():
            w = self.map_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.maps = []
        for d in self.view:
            card = QFrame()
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 10)
            cl.setSpacing(4)
            tag = "  ·  Windows disk" if d.protected else ("  ·  removable" if d.removable else "")
            cl.addWidget(label(f"{d.name}  ·  {d.bus}{tag}", "Faint"))
            m = DiskMap(d)
            m.picked.connect(self.pick)
            cl.addWidget(m)
            self.map_lay.addWidget(card)
            self.maps.append(m)
        self.map_lay.addStretch(1)
        self.pending.set_rows(list(self.queue.ops))
        n = len(self.queue.ops)
        self.btn_apply.setText(f"Apply ({n})" if n else "Apply")
        # keep the selection if it still exists
        if self.selected is not None:
            self.selected = self._find(self.selected)
        self.pick(self.selected)

    def _find(self, obj):
        for d in self.view:
            if isinstance(obj, Disk) and d.number == obj.number:
                return d
            if getattr(obj, "disk", None) == d.number:
                pool = d.parts if isinstance(obj, Part) else d.gaps()
                for it in pool:
                    if it.offset == obj.offset or (isinstance(obj, Gap) and it.offset <= obj.offset < it.end):
                        return it
        return None

    def disk_of(self, obj) -> Disk | None:
        num = obj.number if isinstance(obj, Disk) else getattr(obj, "disk", None)
        return next((d for d in self.view if d.number == num), None)

    # ----------------------------------------------------------------- selection
    def pick(self, obj) -> None:
        self.selected = obj
        for m in getattr(self, "maps", []):
            m.set_selected(obj)                     # each map only highlights items on its own disk
        d = self.disk_of(obj) if obj is not None else None
        if isinstance(obj, Part):
            lines = [f"<b>{obj.name}</b>", f"Disk {obj.disk} · partition {obj.number if obj.number > 0 else '(new)'}",
                     f"{obj.fs or 'Not formatted'} · {fmt_bytes(obj.size)}"]
            if obj.used is not None:
                lines.append(f"{fmt_bytes(obj.used)} used · {fmt_bytes(obj.size - obj.used)} free")
            if obj.protected:
                lines.append("<span style='color:%s'>Windows needs this partition — protected.</span>" % theme.WARN)
            self.sel_text.setText("<br>".join(lines))
        elif isinstance(obj, Gap):
            self.sel_text.setText(f"<b>Unallocated space</b><br>Disk {obj.disk} · {fmt_bytes(obj.size)}")
        elif isinstance(obj, Disk):
            self.sel_text.setText(f"<b>Disk {obj.number}</b> · {obj.name}<br>{fmt_bytes(obj.size)} · "
                                  f"{'Not initialised' if obj.style == 'RAW' else obj.style} · {obj.bus}"
                                  + ("<br>Windows boots from this disk." if obj.protected else ""))
        else:
            self.sel_text.setText("Click a partition or free space.")
        self._update_buttons(d)

    def _update_buttons(self, d: Disk | None = None) -> None:
        s = self.selected
        ok = self.admin and not self.busy
        part = s if isinstance(s, Part) else None
        en = {
            "create": isinstance(s, Gap),
            "delete": part is not None and not part.protected,
            "format": part is not None and not part.protected,
            "resize": part is not None and not part.special and part.fs.upper() in ("NTFS", "REFS"),
            "letter": part is not None and not part.special and bool(part.fs),
            "label": part is not None and bool(part.fs) and not part.special,
            "active": part is not None and d is not None and d.style == "MBR" and not part.is_active,
            "check": part is not None and bool(part.letter) and not part.new,
            "explore": part is not None and bool(part.letter) and not part.new,
            "wipe": d is not None and not d.protected,
            "init": d is not None and d.style == "RAW",
            "convert": d is not None and not d.protected and d.style != "RAW" and not d.parts,
            "online": d is not None and not d.protected,
        }
        for k, b in self.op_buttons.items():
            always = k in ("explore",)
            b.setEnabled(bool(en.get(k)) and (ok or always))
        has = bool(self.queue.ops)
        self.btn_undo.setEnabled(has and not self.busy)
        self.btn_discard.setEnabled(has and not self.busy)
        self.btn_apply.setEnabled(has and ok)

    # ----------------------------------------------------------------- operations
    def queue_op(self, op: Op) -> None:
        try:
            self.queue.add(op)
        except ValueError as exc:
            QMessageBox.warning(self, "Can't do that", str(exc))
            return
        self.status.setText(f"Queued: {op.desc}. Click Apply when you're ready.")
        self.refresh_view()

    def do(self, key: str) -> None:
        s = self.selected
        d = self.disk_of(s) if s is not None else None
        if d is None:
            return
        free = D.free_letters(self.view)
        if key == "create" and isinstance(s, Gap):
            dlg = FormDialog("Create partition", f"In {fmt_bytes(s.size)} of free space on disk {d.number}.", self)
            max_mb = s.size // MiB
            sz = size_spin(max_mb, max_mb)
            fs = QComboBox()
            fs.addItems(D.FILE_SYSTEMS)
            lab = QLineEdit("New Volume")
            let = letter_combo(free)
            dlg.form.addRow("Size", sz)
            slider = QSlider(Qt.Horizontal)
            slider.setRange(1, max_mb)
            slider.setValue(max_mb)
            slider.valueChanged.connect(sz.setValue)
            sz.valueChanged.connect(slider.setValue)
            dlg.form.addRow("", slider)
            dlg.form.addRow("File system", fs)
            dlg.form.addRow("Label", lab)
            dlg.form.addRow("Drive letter", let)
            dlg.note.setText("FAT32 is limited to 32 GB by Windows' formatter. exFAT works for large USB drives; "
                             "NTFS is best for internal disks.")
            if dlg.exec() != QDialog.Accepted:
                return
            size = sz.value() * MiB
            letter = let.currentData()
            preview_letter = (free[0] if free else "") if letter == "auto" else letter
            self.queue_op(Op("create", d.number, s.offset, {"size": size, "fs": fs.currentText(), "label": lab.text(),
                                                            "letter": letter, "letter_resolved": preview_letter,
                                                            "style": d.style},
                             f"Create {fmt_bytes(size, 1)} {fs.currentText()} on disk {d.number}"))
        elif key == "delete" and isinstance(s, Part):
            self.queue_op(Op("delete", d.number, s.offset, desc=f"Delete {s.name} ({fmt_bytes(s.size, 1)}) on disk {d.number}"))
        elif key == "format" and isinstance(s, Part):
            dlg = FormDialog("Format partition", f"Everything on {s.name} will be erased.", self)
            fs = QComboBox()
            fs.addItems(D.FILE_SYSTEMS)
            if s.fs.upper() in [x.upper() for x in D.FILE_SYSTEMS]:
                fs.setCurrentIndex([x.upper() for x in D.FILE_SYSTEMS].index(s.fs.upper()))
            lab = QLineEdit(s.label)
            cl = QComboBox()
            for t, v in (("Default", 0), ("4 KB", 4096), ("8 KB", 8192), ("16 KB", 16384), ("32 KB", 32768), ("64 KB", 65536)):
                cl.addItem(t, v)
            dlg.form.addRow("File system", fs)
            dlg.form.addRow("Label", lab)
            dlg.form.addRow("Cluster size", cl)
            if dlg.exec() != QDialog.Accepted:
                return
            self.queue_op(Op("format", d.number, s.offset, {"fs": fs.currentText(), "label": lab.text(),
                                                            "cluster": cl.currentData()},
                             f"Format {s.name} as {fs.currentText()}"))
        elif key == "resize" and isinstance(s, Part):
            gap = d.gap_after(s)
            room = (gap.end - s.end) if gap else 0
            rng = D.supported_size(d.number, s.offset) if not s.new and not s.pending else None
            min_b = rng[0] if rng else max(s.used or 0, 64 * MiB)
            if s.is_boot and s.used is not None:
                min_b = max(min_b, s.used + 2 * GiB)
            max_b = min(rng[1], s.size + room) if rng else s.size + room
            if max_b <= min_b:
                QMessageBox.information(self, "Resize", "This partition can't be resized right now.")
                return
            dlg = FormDialog("Resize partition", f"{s.name}: now {fmt_bytes(s.size)}. "
                             f"It can go from {fmt_bytes(min_b)} to {fmt_bytes(max_b)}.", self)
            sz = size_spin(max_b // MiB, s.size // MiB, min_b // MiB + 1)
            slider = QSlider(Qt.Horizontal)
            slider.setRange(min_b // MiB + 1, max_b // MiB)
            slider.setValue(s.size // MiB)
            slider.valueChanged.connect(sz.setValue)
            sz.valueChanged.connect(slider.setValue)
            dlg.form.addRow("New size", sz)
            dlg.form.addRow("", slider)
            dlg.note.setText("Shrinking frees space after the partition. Extending uses free space directly after "
                             "it. Windows can't move partitions, so free space before a partition can't be added.")
            if dlg.exec() != QDialog.Accepted:
                return
            new = sz.value() * MiB
            verb = "Shrink" if new < s.size else "Extend"
            self.queue_op(Op("resize", d.number, s.offset, {"size": new}, f"{verb} {s.name} to {fmt_bytes(new, 1)}"))
        elif key == "letter" and isinstance(s, Part):
            dlg = FormDialog("Change drive letter", f"{s.name}", self)
            let = letter_combo(free, s.letter, allow_auto=False)
            dlg.form.addRow("Drive letter", let)
            if dlg.exec() != QDialog.Accepted or let.currentData() == s.letter:
                return
            new = let.currentData()
            self.queue_op(Op("letter", d.number, s.offset, {"letter": new, "old": s.letter},
                             f"{'Change' if new else 'Remove'} drive letter of {s.name}" + (f" to {new}:" if new else "")))
        elif key == "label" and isinstance(s, Part):
            text, ok = QInputDialog.getText(self, "Change label", f"New label for {s.name}:", text=s.label)
            if ok and text != s.label:
                self.queue_op(Op("label", d.number, s.offset, {"label": text}, f"Label {s.name} “{text}”"))
        elif key == "active" and isinstance(s, Part):
            self.queue_op(Op("active", d.number, s.offset, desc=f"Set {s.name} active"))
        elif key == "check" and isinstance(s, Part) and s.letter:
            self.status.setText(f"Checking {s.letter}: …")
            run_async(D.check_volume, s.letter, on_result=lambda r: self.status.setText(f"{s.letter}: {r}"),
                      on_error=lambda e: self.status.setText(f"Check failed: {e}"))
        elif key == "explore" and isinstance(s, Part) and s.letter:
            self.ctx.navigate("files")
            page = self.ctx.window.pages.get("files")
            if page is not None:
                page.active.navigate(f"{s.letter}:\\")
            else:
                reveal_in_explorer(f"{s.letter}:\\")
        elif key == "wipe":
            style, ok = QInputDialog.getItem(self, "Wipe disk", f"Erase ALL partitions on disk {d.number} "
                                             f"({d.name}, {fmt_bytes(d.size)}) and start fresh as:", ["GPT", "MBR"], 0, False)
            if not ok:
                return
            typed, ok = QInputDialog.getText(self, "Confirm wipe", f"Type the disk number ({d.number}) to confirm:")
            if not ok or typed.strip() != str(d.number):
                return
            self.queue_op(Op("wipe", d.number, -1, {"style": style}, f"Wipe disk {d.number} ({d.name}) → empty {style}"))
        elif key == "init":
            style, ok = QInputDialog.getItem(self, "Initialise disk", f"Partition style for disk {d.number}:",
                                             ["GPT (recommended)", "MBR (old PCs, disks under 2 TB)"], 0, False)
            if ok:
                st = style.split()[0]
                self.queue_op(Op("init", d.number, -1, {"style": st}, f"Initialise disk {d.number} as {st}"))
        elif key == "convert":
            to = "MBR" if d.style == "GPT" else "GPT"
            if to == "MBR" and d.size > 2 * 1024 * GiB:
                QMessageBox.warning(self, "Convert", "MBR can't use more than 2 TB of a disk. Keep it GPT.")
                return
            self.queue_op(Op("convert", d.number, -1, {"style": to}, f"Convert disk {d.number} to {to}"))
        elif key == "online":
            want = not d.offline
            verb = "Take disk offline" if want else "Bring disk online"
            if not self.confirm(verb, f"{verb}: disk {d.number} ({d.name})?", verb):
                return
            run_async(D.set_offline, d.number, want, on_result=lambda _r: self.load(),
                      on_error=lambda e: self.status.setText(f"Couldn't change disk state: {e}"))

    # ----------------------------------------------------------------- queue controls
    def undo(self) -> None:
        op = self.queue.undo()
        if op:
            self.status.setText(f"Undid: {op.desc}")
            self.refresh_view()

    def discard(self) -> None:
        if self.queue.ops and self.confirm("Discard", "Throw away all pending operations?", "Discard"):
            self.queue.clear()
            self.refresh_view()

    def apply(self) -> None:
        ops = list(self.queue.ops)
        if not ops:
            return
        listing = "\n".join(f"  {i + 1}. {op.desc}" for i, op in enumerate(ops))
        destructive = any(op.kind in ("delete", "format", "wipe") for op in ops)
        warn = "\n\nData on deleted, formatted or wiped partitions will be lost." if destructive else ""
        if not self.confirm("Apply changes", f"SysVane will now do this, in order:\n\n{listing}{warn}\n\n"
                            "Don't unplug drives or turn off the PC until it finishes.", "Apply", danger=destructive):
            return
        self.busy = True
        self._update_buttons()

        def work(progress):
            for i, op in enumerate(ops):
                progress({"i": i, "state": "running"})
                try:
                    D.run_op(op)
                except Exception as exc:  # noqa: BLE001
                    progress({"i": i, "state": "failed", "error": str(exc)})
                    return i
                progress({"i": i, "state": "done"})
            return len(ops)

        def on_progress(ev):
            op = ops[ev["i"]]
            text = {"running": "Working…", "done": "Done", "failed": "Failed"}[ev["state"]]
            op.status = {"state": ev["state"], "fraction": None, "text": text}
            self.pending.model_.refresh_obj(op)
            if ev["state"] == "failed":
                QMessageBox.warning(self, "Operation failed", f"{op.desc}\n\n{ev.get('error', '')}\n\n"
                                    "The remaining operations were not run.")

        def done(n):
            self.busy = False
            self.status.setText(f"Applied {n} of {len(ops)} operation{'s' if len(ops) != 1 else ''}.")
            self.load()

        def failed(exc):
            self.busy = False
            self.status.setText(f"Stopped: {exc}")
            self.load()

        run_async(work, on_progress=on_progress, on_result=done, on_error=failed)
