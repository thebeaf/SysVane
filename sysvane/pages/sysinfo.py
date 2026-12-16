from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFileDialog, QGridLayout, QWidget

from ..core import sysinfo
from ..core.tasks import run_async
from ..ui.widgets import Card, button, label
from .base import Page


class SysInfoPage(Page):
    title = "System info"
    subtitle = "Hardware and Windows details for this PC."
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.sections: list = []
        self.btn_copy = button("Copy report", on_click=self.copy)
        self.btn_save = button("Save report…", on_click=self.save)
        self.btn_refresh = button("Refresh", on_click=self.load)
        for b in (self.btn_copy, self.btn_save, self.btn_refresh):
            self.header.add_action(b)
        self.loading = label("Gathering system information…", "Muted")
        self.content.addWidget(self.loading)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(16)
        self.content.addWidget(self.grid_host)
        self.content.addStretch(1)

    def load(self) -> None:
        self.loading.show()
        self.btn_refresh.setEnabled(False)
        run_async(sysinfo.collect, on_result=self.show_sections, on_error=self._failed)

    def _failed(self, exc) -> None:
        self.loading.setText(f"Couldn't read system information: {exc}")
        self.btn_refresh.setEnabled(True)

    def show_sections(self, sections) -> None:
        self.sections = sections
        self.loading.hide()
        self.btn_refresh.setEnabled(True)
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, (title, rows) in enumerate(sections):
            card = Card(title)
            g = QGridLayout()
            g.setHorizontalSpacing(18)
            g.setVerticalSpacing(6)
            g.setColumnStretch(1, 1)
            for r, (k, v) in enumerate(rows):
                kl = label(k, "Muted")
                kl.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                vl = label(v or "—", wrap=True)
                vl.setTextInteractionFlags(Qt.TextSelectableByMouse)
                g.addWidget(kl, r, 0)
                g.addWidget(vl, r, 1)
            card.body.addLayout(g)
            card.body.addStretch(1)
            self.grid.addWidget(card, i // 2, i % 2)

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(sysinfo.as_text(self.sections))
        self.btn_copy.setText("Copied ✓")

    def save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save system report",
                                              os.path.expanduser("~/system-report.txt"), "Text (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(sysinfo.as_text(self.sections))
