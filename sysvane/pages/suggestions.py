from __future__ import annotations

import subprocess

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..core import health
from ..core.health import CRITICAL, GOOD, INFO, WARN
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, fmt_bytes, open_url, reveal_in_explorer
from ..ui import theme
from ..ui.widgets import Card, button, label
from .base import Page

LEVEL_COLOR = {CRITICAL: "HOT", WARN: "WARN", INFO: "INFO", GOOD: "GOOD"}
LEVEL_WORD = {CRITICAL: "Important", WARN: "Recommended", INFO: "Optional", GOOD: "OK"}


class LevelIcon(QWidget):
    """Coloured circle with !, i or ✓ drawn in it."""

    def __init__(self, level: str, size: int = 26, parent=None) -> None:
        super().__init__(parent)
        self.level = level
        self.setFixedSize(size, size)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = theme.qcolor(LEVEL_COLOR[self.level])
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(Qt.NoPen)
        fill = theme.qcolor(LEVEL_COLOR[self.level])
        fill.setAlpha(45)
        p.setBrush(fill)
        p.drawEllipse(r)
        pen = QPen(c, 2.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        cx, cy, s = r.center().x(), r.center().y(), r.width()
        if self.level == GOOD:
            path = QPainterPath(QPointF(cx - s * .2, cy))
            path.lineTo(cx - s * .05, cy + s * .15)
            path.lineTo(cx + s * .22, cy - s * .15)
            p.drawPath(path)
        elif self.level == INFO:
            p.drawLine(QPointF(cx, cy - s * .02), QPointF(cx, cy + s * .2))
            p.drawPoint(QPointF(cx, cy - s * .2))
        else:
            p.drawLine(QPointF(cx, cy - s * .22), QPointF(cx, cy + s * .05))
            p.drawPoint(QPointF(cx, cy + s * .2))
        p.end()


class SuggestionsPage(Page):
    title = "Suggestions"
    subtitle = "Checks that keep this PC clean, secure and quick — with one-click fixes."
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.btn_scan = button("Check again", on_click=self.scan)
        self.header.add_action(self.btn_scan)

        self.summary_card = Card(padding=18)
        row = QHBoxLayout()
        self.summary_icon = LevelIcon(GOOD, 44)
        row.addWidget(self.summary_icon)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.summary_title = label("Checking your PC…", "MidValue")
        self.summary_text = label("", "Muted", wrap=True)
        col.addWidget(self.summary_title)
        col.addWidget(self.summary_text)
        row.addLayout(col, 1)
        self.summary_card.body.addLayout(row)
        self.content.addWidget(self.summary_card)

        self.list_host = QWidget()
        self.list = QVBoxLayout(self.list_host)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(10)
        self.content.addWidget(self.list_host)

        self.passed_toggle = QPushButton()
        self.passed_toggle.setObjectName("Link")
        self.passed_toggle.setCursor(Qt.PointingHandCursor)
        self.passed_toggle.clicked.connect(self._toggle_passed)
        self.content.addWidget(self.passed_toggle, 0, Qt.AlignLeft)
        self.passed_card = Card()
        self.passed_card.hide()
        self.content.addWidget(self.passed_card)
        self.status = label("", "Faint")
        self.content.addWidget(self.status)
        self.content.addStretch(1)

        ctx.sensors.readings.connect(self._track_temp)

    def _track_temp(self, readings) -> None:
        temps = [r.value for r in readings if r.kind == "temperature" and r.name.lower().startswith(("cpu", "core"))
                 and "gpu" not in r.hardware.lower() and 0 < r.value < 125]
        if temps:
            self.ctx.cache["max_cpu_temp"] = max(max(temps), self.ctx.cache.get("max_cpu_temp", 0))

    def load(self) -> None:
        self.scan()

    def scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.summary_title.setText("Checking your PC…")
        self.summary_text.setText("This takes a few seconds.")
        run_async(health.run_checks, dict(self.ctx.cache), on_result=self._show, on_error=self._failed)

    def _failed(self, exc) -> None:
        self.btn_scan.setEnabled(True)
        self.summary_title.setText("Couldn't finish the checks")
        self.summary_text.setText(str(exc))

    def _clear(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear(item.layout())

    def _show(self, checks) -> None:
        self.btn_scan.setEnabled(True)
        self._clear(self.list)
        self._clear(self.passed_card.body)
        todo = [c for c in checks if c.level != GOOD]
        passed = [c for c in checks if c.level == GOOD]
        important = sum(1 for c in todo if c.level in (CRITICAL, WARN))
        if important:
            worst = CRITICAL if any(c.level == CRITICAL for c in todo) else WARN
            self.summary_icon.level = worst
            self.summary_title.setText(f"{important} thing{'s' if important != 1 else ''} worth doing")
        elif todo:
            self.summary_icon.level = INFO
            self.summary_title.setText("Looking good — a few optional tips")
        else:
            self.summary_icon.level = GOOD
            self.summary_title.setText("Everything looks good")
        self.summary_icon.update()
        self.summary_text.setText(f"{len(passed)} checks passed · {len(todo)} suggestion{'s' if len(todo) != 1 else ''}")
        for c in todo:
            self.list.addWidget(self._card(c))
        for c in passed:
            r = QHBoxLayout()
            r.addWidget(LevelIcon(GOOD, 20))
            r.addWidget(label(c.title))
            if c.detail:
                r.addWidget(label(c.detail, "Faint"), 1)
            else:
                r.addStretch(1)
            self.passed_card.body.addLayout(r)
        self.passed_toggle.setVisible(bool(passed))
        self._passed_open = getattr(self, "_passed_open", False)
        self._update_toggle(len(passed))

    def _update_toggle(self, n=None) -> None:
        if n is not None:
            self._passed_n = n
        self.passed_card.setVisible(self._passed_open)
        self.passed_toggle.setText(f"{'Hide' if self._passed_open else 'Show'} {self._passed_n} passed checks")

    def _toggle_passed(self) -> None:
        self._passed_open = not self._passed_open
        self._update_toggle()

    def _card(self, c: health.Check) -> Card:
        card = Card(padding=14)
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(LevelIcon(c.level), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        top.addWidget(label(c.title, "SectionTitle"))
        tag = label(LEVEL_WORD[c.level], "Faint")
        top.addWidget(tag)
        top.addStretch(1)
        col.addLayout(top)
        if c.detail:
            col.addWidget(label(c.detail, "Muted", wrap=True))
        row.addLayout(col, 1)
        for i, (text, action) in enumerate(c.actions):
            b = button(text, "Primary" if i == 0 and c.level in (CRITICAL, WARN) else None)
            b.clicked.connect(lambda _=False, a=action, btn=b: self.do(a, btn))
            row.addWidget(b, 0, Qt.AlignVCenter)
        card.body.addLayout(row)
        return card

    # ----------------------------------------------------------------- actions
    def do(self, action: str, btn: QPushButton) -> None:
        if action.startswith("uri:"):
            open_url(action[4:])
        elif action.startswith("nav:"):
            self.ctx.navigate(action[4:])
        elif action.startswith("open:"):
            reveal_in_explorer(action[5:])
        elif action == "clean_temp":
            if not self.confirm("Clean temp files", "Delete temporary files older than 24 hours? Files that are "
                                "in use are skipped automatically.", "Clean"):
                return
            btn.setEnabled(False)
            btn.setText("Cleaning…")

            def done(r):
                btn.setText("Done ✓")
                self.status.setText(f"Removed {r['removed']:,} files, freed {fmt_bytes(r['freed'])}"
                                    + (f" ({r['skipped']:,} in use, skipped)." if r["skipped"] else "."))
                self.scan()

            run_async(health.clean_temp, on_result=done, on_error=lambda e: btn.setText(f"Failed: {e}"))
        elif action == "empty_recycle":
            if not self.confirm("Empty Recycle Bin", "Permanently delete everything in the Recycle Bin?",
                                "Empty", danger=True):
                return
            ok = health.empty_recycle_bin()
            self.status.setText("Recycle Bin emptied." if ok else "Couldn't empty the Recycle Bin.")
            self.scan()
        elif action == "restart":
            if IS_WINDOWS and self.confirm("Restart", "Restart Windows in 60 seconds? Save your work first. "
                                           "(Run `shutdown /a` to cancel.)", "Restart"):
                subprocess.Popen(["shutdown", "/r", "/t", "60"], creationflags=0x08000000)
                self.status.setText("Windows will restart in 60 seconds.")
