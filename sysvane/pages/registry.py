from __future__ import annotations

import os
import time
from collections import Counter

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QMenu, QProgressBar

from ..core import regclean
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, fmt_bytes, is_admin, reveal_in_explorer
from ..ui.widgets import Banner, Column, DataTable, button, label
from .base import Page


class RegistryPage(Page):
    title = "Registry cleaner"
    subtitle = "Finds leftover entries that point to files that no longer exist."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.btn_backups = button("Backups", on_click=self.backups_menu)
        self.header.add_action(self.btn_backups)

        info = Banner("Registry cleaning won't make Windows noticeably faster — it tidies leftovers from removed "
                      "programs (dead startup items, broken uninstall entries, stale “Open with” items). SysVane "
                      "only flags entries whose target file is gone, and saves a backup before every fix.", "info")
        self.content.addWidget(info)
        if IS_WINDOWS and not is_admin():
            warn = Banner("Running as a standard user: system-wide (HKLM) entries will be listed but can only be "
                          "fixed in Administrator mode.")
            warn.add_button(button("Switch to Administrator", on_click=ctx.request_admin))
            self.content.addWidget(warn)

        bar = QHBoxLayout()
        self.summary = label("Click Scan to look for problems.", "Muted")
        bar.addWidget(self.summary, 1)
        self.btn_all = button("Select all", on_click=lambda: self._check_all(True))
        self.btn_none = button("Select none", on_click=lambda: self._check_all(False))
        self.btn_scan = button("Scan", on_click=self.scan)
        self.btn_fix = button("Fix selected", "Danger", on_click=self.fix)
        for b in (self.btn_all, self.btn_none, self.btn_scan, self.btn_fix):
            bar.addWidget(b)
        self.content.addLayout(bar)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.content.addWidget(self.bar)

        cols = [
            Column("checked", "", 36, checkable=True),
            Column("category", "Type", 250, fmt=lambda v: regclean.CATEGORIES.get(v, v)),
            Column("name", "Entry", 220),
            Column("missing", "Missing file", 0),
            Column("root", "Scope", 70, fmt=lambda v: "System" if v == "HKLM" else "User"),
            Column("result", "Result", 140, color=lambda v: "GOOD" if v in ("Fixed", "Already gone")
                   else ("HOT" if v else None)),
        ]
        self.table = DataTable(cols)
        self.table.model_.checks_changed.connect(self._update_buttons)
        self.table.customContextMenuRequested.connect(self.menu)
        self.content.addWidget(self.table, 1)
        self.status = label("", "Faint")
        self.content.addWidget(self.status)
        self._update_buttons()

    def load(self) -> None:
        self.scan()

    def _issues(self) -> list:
        return self.table.model_.rows

    def _check_all(self, v: bool) -> None:
        self.table.model_.set_checked_all("checked", v, lambda i: not i.result)

    def _update_buttons(self) -> None:
        n = sum(1 for i in self._issues() if i.checked and not i.result)
        self.btn_fix.setEnabled(n > 0)
        self.btn_fix.setText(f"Fix selected ({n})" if n else "Fix selected")
        has = bool(self._issues())
        self.btn_all.setEnabled(has)
        self.btn_none.setEnabled(has)

    def scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.btn_fix.setEnabled(False)
        self.bar.show()
        self.bar.setValue(0)

        def progress(d):
            if "fraction" in d:
                self.bar.setValue(int(d["fraction"] * 1000))
            self.summary.setText(d.get("text", ""))

        def done(issues):
            self.bar.hide()
            self.btn_scan.setEnabled(True)
            self.table.set_rows(issues)
            self.ctx.cache["registry_issues"] = len(issues)
            if not issues:
                self.summary.setText("No problems found. Your registry is tidy.")
            else:
                counts = Counter(i.category for i in issues)
                parts = [f"{n} {regclean.SHORT[c]}" for c, n in counts.most_common()]
                self.summary.setText(f"{len(issues)} issue{'s' if len(issues) != 1 else ''} found  ·  "
                                     + ", ".join(parts))
            self._update_buttons()

        def failed(exc):
            self.bar.hide()
            self.btn_scan.setEnabled(True)
            self.summary.setText(f"Scan failed: {exc}")

        run_async(regclean.scan, on_progress=progress, on_result=done, on_error=failed)

    def fix(self) -> None:
        todo = [i for i in self._issues() if i.checked and not i.result]
        if not todo:
            return
        hklm = sum(1 for i in todo if i.needs_admin)
        extra = ""
        if hklm and not is_admin():
            extra = f"\n\n{hklm} system-wide entr{'y' if hklm == 1 else 'ies'} will be skipped (needs Administrator mode)."
        if not self.confirm("Fix registry entries", f"Remove {len(todo)} entr{'y' if len(todo) == 1 else 'ies'}? "
                            f"A backup is saved first and can be restored from the Backups button.{extra}",
                            "Back up and fix", danger=True):
            return
        if not IS_WINDOWS:
            for i in todo:
                i.result = "Fixed"
            self.table.model_.set_checked_all("checked", False, lambda i: i in todo)
            self.status.setText("(Demo mode — nothing changed.)")
            return
        self.btn_fix.setEnabled(False)
        self.btn_scan.setEnabled(False)
        self.bar.show()

        def progress(d):
            self.bar.setValue(int(d.get("fraction", 0) * 1000))
            self.summary.setText(d.get("text", ""))

        def done(r):
            self.bar.hide()
            self.btn_scan.setEnabled(True)
            for i in todo:
                i.checked = False
            self.table.model_.set_checked_all("checked", False, lambda i: i in todo)
            msg = f"Fixed {r['fixed']}"
            if r["failed"]:
                msg += f", {r['failed']} failed"
            if r["skipped_admin"]:
                msg += f", {r['skipped_admin']} need Administrator mode"
            self.summary.setText(msg + ".")
            if r["backup"]:
                self.status.setText(f"Backup saved: {r['backup']}")
            self._update_buttons()

        def failed(exc):
            self.bar.hide()
            self.btn_scan.setEnabled(True)
            self._update_buttons()
            self.summary.setText(f"Nothing was changed: {exc}")

        run_async(regclean.fix, todo, on_progress=progress, on_result=done, on_error=failed)

    def menu(self, pos) -> None:
        it = self.table.current_object()
        if not it:
            return
        m = QMenu(self)
        m.addAction("Copy registry location", lambda: QGuiApplication.clipboard().setText(it.location))
        m.addAction("Copy missing path", lambda: QGuiApplication.clipboard().setText(it.missing))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def backups_menu(self) -> None:
        m = QMenu(self)
        backups = regclean.list_backups() if IS_WINDOWS else []
        if not backups:
            a = m.addAction("No backups yet")
            a.setEnabled(False)
        for path, mtime, size in backups[:15]:
            sub = m.addMenu(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime))}   ({fmt_bytes(size)})")
            sub.addAction("Restore this backup…", lambda p=path: self.restore(p))
            sub.addAction("Show in folder", lambda p=path: reveal_in_explorer(p))
        m.addSeparator()
        if IS_WINDOWS:
            m.addAction("Open backups folder", lambda: reveal_in_explorer(regclean.backup_dir()))
        m.exec(self.btn_backups.mapToGlobal(self.btn_backups.rect().bottomLeft()))

    def restore(self, path: str) -> None:
        if not self.confirm("Restore backup", f"Put back every entry saved in\n{os.path.basename(path)}?",
                            "Restore"):
            return
        run_async(regclean.restore, path,
                  on_result=lambda ok: (self.summary.setText("Backup restored. Rescan to refresh the list." if ok
                                                             else "Restore was cancelled or failed."), self.scan() if ok else None),
                  on_error=lambda e: self.summary.setText(f"Restore failed: {e}"))
