from __future__ import annotations

from datetime import datetime

import psutil
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton

from ..core.monitor import PRIORITIES, ProcInfo, close_windows_of, kill_process
from ..core.utils import IS_WINDOWS, fmt_bytes, reveal_in_explorer
from ..ui import theme
from ..ui.widgets import Column, DataTable, SearchBox, button, label
from .base import Page


def _cpu_color(v):
    if v is None:
        return None
    if v >= 50:
        return theme.HOT
    if v >= 15:
        return theme.WARN
    return None


# Processes that keep Windows alive; killing them crashes or logs out the session.
CRITICAL = {"system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
            "services.exe", "lsass.exe", "memory compression", "secure system", "dwm.exe"}


class ProcessesPage(Page):
    title = "Processes"
    subtitle = "Everything running right now. Right-click a row for more options."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.count = label("", "Chip")
        self.header.add_action(self.count)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = SearchBox("Filter by name, PID, user or window title")
        self.search.textChanged.connect(lambda t: self.table.set_filter_text(t))
        bar.addWidget(self.search, 1)
        self.seg_all = self._segment("All processes", True)
        self.seg_apps = self._segment("Apps with windows", False)
        bar.addWidget(self.seg_all)
        bar.addWidget(self.seg_apps)
        bar.addSpacing(12)
        self.btn_close = button("Close app", on_click=self.close_selected,
                                tooltip="Ask the app to close normally (like clicking X)")
        self.btn_kill = button("End task", "Danger", on_click=lambda: self.kill_selected(False),
                               tooltip="Force-terminate the selected process (Del)")
        bar.addWidget(self.btn_close)
        bar.addWidget(self.btn_kill)
        self.content.addLayout(bar)

        cols = [
            Column("name", "Name", 0),
            Column("pid", "PID", 80, "right"),
            Column("cpu", "CPU", 80, "right", lambda v: f"{v:.1f}%", _cpu_color),
            Column("memory", "Memory" + (" (private)" if IS_WINDOWS else ""), 130, "right", fmt_bytes),
            Column("threads", "Threads", 80, "right"),
            Column("user", "User", 140),
            Column("window_title", "Window", 260),
        ]
        self.table = DataTable(cols, key="pid")
        self.table.sortByColumn(2, Qt.DescendingOrder)
        self.table.customContextMenuRequested.connect(self.menu)
        self.table.selectionModel().selectionChanged.connect(self._sel_changed)
        self.content.addWidget(self.table, 1)
        self.status = label("", "Faint")
        self.content.addWidget(self.status)

        QShortcut(QKeySequence.Delete, self.table, activated=lambda: self.kill_selected(False))
        ctx.processes.snapshot.connect(self.on_snapshot)
        self._sel_changed()

    def _segment(self, text: str, checked: bool) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("Segment")
        b.setCheckable(True)
        b.setChecked(checked)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: self.set_apps_only(b is self.seg_apps))
        return b

    def set_apps_only(self, apps: bool) -> None:
        self.seg_apps.setChecked(apps)
        self.seg_all.setChecked(not apps)
        self.table.proxy.extra_filter = (lambda p: bool(p.window_title)) if apps else None
        self.table.refilter()
        self._update_count()

    def on_snapshot(self, procs: list[ProcInfo]) -> None:
        if not self.isVisible():
            return
        self.table.set_rows(procs)
        self._update_count()

    def _update_count(self) -> None:
        total = self.table.model_.rowCount()
        shown = self.table.visible_count()
        self.count.setText(f"{shown} of {total}" if shown != total else f"{total} processes")

    def _sel_changed(self, *_):
        sel = self.table.selected_objects()
        self.btn_kill.setEnabled(bool(sel))
        self.btn_close.setEnabled(any(p.window_title for p in sel))

    # ----------------------------------------------------------------- actions
    def kill_selected(self, tree: bool) -> None:
        procs = self.table.selected_objects()
        if not procs:
            return
        names = ", ".join(sorted({p.name for p in procs}))
        crit = [p for p in procs if p.name.lower() in CRITICAL or p.pid in (0, 4)]
        what = "and all of its child processes " if tree else ""
        msg = f"Force-close {names} {what}?\n\nUnsaved work in it will be lost."
        if crit:
            msg = (f"⚠ {', '.join(p.name for p in crit)} is a core Windows process. Ending it will "
                   f"likely crash or sign out Windows.\n\n") + msg
        if not self.confirm("End task", msg, "End task", danger=True):
            return
        killed, errors = 0, []
        for p in procs:
            k, e = kill_process(p.pid, tree)
            killed += k
            errors += e
        self.status.setText(f"Ended {killed} process(es)." + (f"  {errors[0]}" if errors else ""))
        self.ctx.processes.refresh_now()

    def close_selected(self) -> None:
        n = sum(close_windows_of(p.pid) for p in self.table.selected_objects() if p.window_title)
        self.status.setText(f"Sent close request to {n} window(s). Use End task if it doesn't respond.")

    def menu(self, pos) -> None:
        procs = self.table.selected_objects()
        if not procs:
            return
        p = procs[0]
        self.ctx.processes.paused = True
        m = QMenu(self)
        if p.window_title:
            m.addAction("Close app", self.close_selected)
        m.addAction("End task", lambda: self.kill_selected(False))
        m.addAction("End process tree", lambda: self.kill_selected(True))
        m.addSeparator()
        pri = m.addMenu("Set priority")
        for name, value in PRIORITIES:
            a = QAction(name, pri)
            a.triggered.connect(lambda _=False, v=value, n=name: self.set_priority(procs, v, n))
            pri.addAction(a)
        m.addSeparator()
        a = m.addAction("Open file location", lambda: reveal_in_explorer(p.exe))
        a.setEnabled(bool(p.exe))
        m.addAction("Copy path", lambda: QGuiApplication.clipboard().setText(p.exe))
        m.addAction("Details…", lambda: self.details(p))
        m.exec(self.table.viewport().mapToGlobal(pos))
        self.ctx.processes.paused = False

    def set_priority(self, procs, value, name) -> None:
        errs = []
        for p in procs:
            try:
                psutil.Process(p.pid).nice(value)
            except psutil.Error as e:
                errs.append(str(e) or type(e).__name__)
        self.status.setText(f"Priority set to {name}." if not errs else f"Couldn't change priority: {errs[0]}")

    def details(self, p: ProcInfo) -> None:
        lines = [f"Name: {p.name}", f"PID: {p.pid}   Parent PID: {p.ppid}",
                 f"Path: {p.exe or '(access denied)'}", f"User: {p.user or '—'}",
                 f"Started: {datetime.fromtimestamp(p.started):%Y-%m-%d %H:%M:%S}" if p.started else "",
                 f"Threads: {p.threads}", f"Memory: {fmt_bytes(p.memory)}"]
        try:
            proc = psutil.Process(p.pid)
            lines.append("Command line: " + " ".join(proc.cmdline()))
        except psutil.Error:
            pass
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setWindowTitle(p.name)
        box.setText("\n".join(x for x in lines if x))
        box.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.exec()
