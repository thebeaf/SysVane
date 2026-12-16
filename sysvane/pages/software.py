from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QMenu

from ..core import software
from ..core.software import Program
from ..core.tasks import run_async
from ..core.utils import fmt_bytes, reveal_in_explorer
from ..ui.widgets import Column, DataTable, SearchBox, button, label
from .base import Page


class SoftwarePage(Page):
    title = "Installed software"
    subtitle = "Desktop programs registered with Windows. Select one and click Uninstall."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.summary = label("", "Chip")
        self.header.add_action(self.summary)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = SearchBox("Search name or publisher")
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search, 1)
        self.btn_refresh = button("Refresh", on_click=self.load)
        self.btn_folder = button("Open folder", on_click=self.open_folder)
        self.btn_uninstall = button("Uninstall", "Danger", on_click=lambda: self.uninstall(False))
        for b in (self.btn_refresh, self.btn_folder, self.btn_uninstall):
            bar.addWidget(b)
        self.content.addLayout(bar)

        cols = [
            Column("name", "Name", 0),
            Column("publisher", "Publisher", 220),
            Column("version", "Version", 140),
            Column("install_date", "Installed", 110),
            Column("size", "Size", 100, "right", lambda v: fmt_bytes(v) if v else ""),
            Column("scope", "Scope", 150),
        ]
        self.table = DataTable(cols)
        self.table.setSelectionMode(DataTable.SingleSelection)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.customContextMenuRequested.connect(self.menu)
        self.table.selectionModel().selectionChanged.connect(self._sel)
        self.table.activated_obj.connect(lambda _p: self.uninstall(False))
        self.content.addWidget(self.table, 1)
        self.status = label("", "Faint")
        self.content.addWidget(self.status)
        self._sel()

    def load(self) -> None:
        self.status.setText("Reading installed programs…")
        self.btn_refresh.setEnabled(False)
        run_async(software.list_programs, on_result=self._loaded, on_error=self._err)

    def _loaded(self, programs: list[Program]) -> None:
        self.btn_refresh.setEnabled(True)
        self.table.set_rows(programs)
        total = sum(p.size for p in programs)
        self.summary.setText(f"{len(programs)} programs · {fmt_bytes(total)}")
        self.status.setText("Tip: double-click a program to uninstall it. Sizes are what the installer reported.")
        self._sel()

    def _err(self, exc) -> None:
        self.btn_refresh.setEnabled(True)
        self.status.setText(f"Couldn't read installed programs: {exc}")

    def _filter(self, text: str) -> None:
        self.table.set_filter_text(text)

    def _sel(self, *_):
        p = self.table.current_object()
        self.btn_uninstall.setEnabled(bool(p and p.can_uninstall))
        self.btn_folder.setEnabled(bool(p and p.location))

    def open_folder(self) -> None:
        p = self.table.current_object()
        if p and p.location:
            reveal_in_explorer(p.location.strip('"'))

    def uninstall(self, quiet: bool) -> None:
        p: Program | None = self.table.current_object()
        if not p or not p.can_uninstall:
            return
        mode = "silently " if quiet else ""
        if not self.confirm("Uninstall", f"Uninstall {p.name} {p.version}?\n\nIts uninstaller will run "
                            f"{mode}and Windows may ask for permission.", "Uninstall", danger=True):
            return
        self.status.setText(f"Running uninstaller for {p.name}… (finish it in its own window)")
        self.btn_uninstall.setEnabled(False)

        def done(ok):
            self.status.setText(f"Uninstaller for {p.name} finished." if ok
                                else f"Uninstall of {p.name} was cancelled or couldn't start.")
            self.load()

        run_async(software.uninstall, p, quiet, on_result=done, on_error=lambda e: (self._err(e), self.load()))

    def menu(self, pos) -> None:
        p: Program | None = self.table.current_object()
        if not p:
            return
        m = QMenu(self)
        a = m.addAction("Uninstall…", lambda: self.uninstall(False))
        a.setEnabled(p.can_uninstall)
        if p.quiet_uninstall or "msiexec" in p.uninstall.lower():
            m.addAction("Uninstall silently…", lambda: self.uninstall(True))
        m.addSeparator()
        a = m.addAction("Open install folder", self.open_folder)
        a.setEnabled(bool(p.location))
        m.addAction("Copy name", lambda: QGuiApplication.clipboard().setText(p.name))
        m.addAction("Copy uninstall command", lambda: QGuiApplication.clipboard().setText(p.uninstall))
        m.addAction("Copy registry key", lambda: QGuiApplication.clipboard().setText(p.key))
        m.exec(self.table.viewport().mapToGlobal(pos))
