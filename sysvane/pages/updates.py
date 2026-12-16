from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QHBoxLayout, QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core import updates
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, open_url
from ..ui.widgets import Banner, Column, DataTable, StatusDelegate, button, label
from .base import Page


class UpdatesPage(Page):
    title = "Updates"
    subtitle = "Find newer versions of your apps (via winget) and pending Windows updates."

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self._busy = False
        self._os_checked = False
        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.seg_apps = self._segment("Apps", True, 0)
        self.seg_os = self._segment("Windows Update", False, 1)
        seg.addWidget(self.seg_apps)
        seg.addWidget(self.seg_os)
        seg.addStretch(1)
        self.content.addLayout(seg)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._apps_panel())
        self.stack.addWidget(self._os_panel())
        self.content.addWidget(self.stack, 1)

        self.anim = QTimer(self)            # repaints indeterminate bars while busy
        self.anim.setInterval(40)
        self.anim.timeout.connect(self.apps_table.viewport().update)

    def _segment(self, text, checked, index) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("Segment")
        b.setCheckable(True)
        b.setChecked(checked)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: self._switch(index))
        return b

    def _switch(self, i: int) -> None:
        self.seg_apps.setChecked(i == 0)
        self.seg_os.setChecked(i == 1)
        self.stack.setCurrentIndex(i)
        if i == 1 and not self._os_checked:
            self.check_os()

    # ----------------------------------------------------------------- apps
    def _apps_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(12)
        if IS_WINDOWS and not updates.winget_path():
            b = Banner("winget isn't installed. Get “App Installer” from the Microsoft Store to enable app updates.")
            b.add_button(button("Open Store", on_click=lambda: open_url("ms-windows-store://pdp/?productid=9NBLGGH4NNS1")))
            lay.addWidget(b)
        bar = QHBoxLayout()
        self.apps_status = label("Click “Check for updates” to scan installed apps.", "Muted")
        bar.addWidget(self.apps_status, 1)
        self.btn_check = button("Check for updates", on_click=self.check_apps)
        self.btn_update_sel = button("Update selected", on_click=self.update_selected)
        self.btn_update_all = button("Update all", "Primary", on_click=self.update_all)
        for b in (self.btn_check, self.btn_update_sel, self.btn_update_all):
            bar.addWidget(b)
        lay.addLayout(bar)

        # overall progress (only visible while updating)
        self.overall_host = QWidget()
        ov = QVBoxLayout(self.overall_host)
        ov.setContentsMargins(0, 0, 0, 0)
        ov.setSpacing(4)
        self.overall_label = label("", "Muted")
        self.overall_bar = QProgressBar()
        self.overall_bar.setTextVisible(False)
        ov.addWidget(self.overall_label)
        ov.addWidget(self.overall_bar)
        self.overall_host.hide()
        lay.addWidget(self.overall_host)

        cols = [
            Column("name", "Name", 0),
            Column("id", "Package ID", 240),
            Column("version", "Installed", 130),
            Column("available", "Available", 130, color=lambda _v: "ACCENT"),
            Column("status", "Progress", 230, fmt=lambda _v: ""),
        ]
        self.apps_table = DataTable(cols, key="id")
        self.apps_table.setItemDelegateForColumn(4, StatusDelegate(self.apps_table))
        self.apps_table.verticalHeader().setDefaultSectionSize(40)
        self.apps_table.selectionModel().selectionChanged.connect(self._apps_sel)
        lay.addWidget(self.apps_table, 3)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("winget output will appear here.")
        self.log.setMaximumBlockCount(2000)
        self.log.setMaximumHeight(150)
        lay.addWidget(self.log, 1)
        self.btn_update_all.setEnabled(False)
        self.btn_update_sel.setEnabled(False)
        return w

    def _pending(self):
        return [u for u in self.apps_table.model_.rows if u.status["state"] != "done"]

    def _apps_sel(self, *_):
        sel = [u for u in self.apps_table.selected_objects() if u.status["state"] != "done"]
        self.btn_update_sel.setEnabled(not self._busy and bool(sel))

    def load(self) -> None:
        if updates.winget_path() or not IS_WINDOWS:
            self.check_apps()

    def check_apps(self) -> None:
        self.apps_status.setText("Checking for app updates… (winget can take up to a minute)")
        self.btn_check.setEnabled(False)
        self.btn_update_all.setEnabled(False)
        run_async(updates.check_app_updates, on_result=self._apps_loaded, on_error=self._apps_err)

    def _apps_loaded(self, rows) -> None:
        self.btn_check.setEnabled(not self._busy)
        self.apps_table.model_.rows = []           # fresh list: reset statuses
        self.apps_table.set_rows(rows)
        n = len(rows)
        self.apps_status.setText("Everything is up to date." if n == 0 else
                                 f"{n} update{'s' if n != 1 else ''} available.")
        self.btn_update_all.setEnabled(n > 0 and not self._busy)
        self.ctx.set_badge("updates", n)

    def _apps_err(self, exc) -> None:
        self.btn_check.setEnabled(True)
        self.apps_status.setText(f"Couldn't check for updates: {exc}")

    def update_selected(self) -> None:
        self._run_updates([u for u in self.apps_table.selected_objects() if u.status["state"] != "done"])

    def update_all(self) -> None:
        rows = [u for u in self._pending() if not u.explicit]
        if rows and self.confirm("Update all", f"Install {len(rows)} update(s)? Apps being updated may close. "
                                 "Windows may ask for permission for some installers.", "Update all"):
            self._run_updates(rows)

    def _set_status(self, u, state: str, fraction=None, text: str = "") -> None:
        u.status = {"state": state, "fraction": fraction, "text": text}
        self.apps_table.model_.refresh_obj(u)

    def _run_updates(self, rows) -> None:
        if not rows or self._busy:
            return
        self._busy = True
        for b in (self.btn_check, self.btn_update_all, self.btn_update_sel):
            b.setEnabled(False)
        self.log.clear()
        by_id = {u.id: u for u in rows}
        for u in rows:
            self._set_status(u, "queued", None, "Queued")
        total = len(rows)
        self.overall_bar.setRange(0, total * 100)
        self.overall_bar.setValue(0)
        self.overall_host.show()
        self.anim.start()
        jobs = [(u.name, u.id) for u in rows]
        state = {"index": 0, "ok": 0}

        def work(progress):
            results = []
            for i, (name, pid) in enumerate(jobs):
                progress({"start": pid, "index": i, "name": name})
                ok, text = updates.upgrade_app(
                    pid, lambda line: progress({"log": line}),
                    lambda st, pid=pid: progress({"id": pid, **st}))
                results.append(ok)
                progress({"finish": pid, "ok": ok, "text": text})
            return results

        def on_progress(ev: dict) -> None:
            if "log" in ev:
                self.log.appendPlainText(ev["log"])
            elif "start" in ev:
                state["index"] = ev["index"]
                self.overall_label.setText(f"Updating {ev['index'] + 1} of {total}  ·  {ev['name']}")
                self.log.appendPlainText(f"▶ {ev['name']} ({ev['start']})")
                self._set_status(by_id[ev["start"]], "running", None, "Starting…")
                self.overall_bar.setValue(ev["index"] * 100)
            elif "finish" in ev:
                u = by_id[ev["finish"]]
                state["ok"] += 1 if ev["ok"] else 0
                self._set_status(u, "done" if ev["ok"] else "failed", 1.0, ev["text"])
                self.log.appendPlainText(f"{'✔' if ev['ok'] else '✖'} {u.name}: {ev['text']}\n")
                self.overall_bar.setValue((state["index"] + 1) * 100)
            elif "id" in ev:
                u = by_id[ev["id"]]
                frac = ev.get("fraction")
                self._set_status(u, "running", frac, ev.get("text", ""))
                if frac is not None:
                    self.overall_bar.setValue(int((state["index"] + frac) * 100))

        def finish():
            self._busy = False
            self.anim.stop()
            self.apps_table.viewport().update()
            self.btn_check.setEnabled(True)
            pending = self._pending()
            self.btn_update_all.setEnabled(bool(pending))
            self._apps_sel()
            self.ctx.set_badge("updates", len(pending))

        def done(results):
            ok = sum(results)
            self.overall_label.setText(f"Finished: {ok} of {len(results)} updated.")
            left = len(self._pending())
            self.apps_status.setText("All updates installed." if not left else
                                     f"{left} update{'s' if left != 1 else ''} still available.")
            finish()

        def failed(exc):
            self.log.appendPlainText(f"Error: {exc}")
            self.overall_label.setText(f"Stopped: {exc}")
            for u in rows:
                if u.status["state"] in ("queued", "running"):
                    self._set_status(u, "failed", None, "Not run")
            finish()

        run_async(work, on_progress=on_progress, on_result=done, on_error=failed)

    # ----------------------------------------------------------------- Windows Update
    def _os_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(12)
        bar = QHBoxLayout()
        self.os_status = label("", "Muted")
        bar.addWidget(self.os_status, 1)
        self.btn_os_check = button("Check again", on_click=self.check_os)
        bar.addWidget(self.btn_os_check)
        bar.addWidget(button("Open Windows Update", "Primary",
                             on_click=lambda: open_url("ms-settings:windowsupdate")))
        lay.addLayout(bar)
        cols = [
            Column("title", "Update", 0),
            Column("kb", "KB", 110),
            Column("categories", "Category", 200),
            Column("severity", "Severity", 100),
            Column("size_mb", "Size", 90, "right", lambda v: f"{v:,.1f} MB" if v else ""),
            Column("downloaded", "Downloaded", 100, "center", lambda v: "Yes" if v else "No"),
        ]
        self.os_table = DataTable(cols)
        lay.addWidget(self.os_table, 1)
        lay.addWidget(label("Install Windows updates from Windows Update settings; SysVane lists them so "
                            "you can see what's pending.", "Faint", wrap=True))
        return w

    def check_os(self) -> None:
        self._os_checked = True
        if not IS_WINDOWS:
            self.os_status.setText("Windows Update is only available on Windows.")
            return
        self.os_status.setText("Searching Windows Update… this can take a few minutes.")
        self.btn_os_check.setEnabled(False)

        def done(rows):
            self.btn_os_check.setEnabled(True)
            self.os_table.set_rows(rows)
            self.ctx.cache["os_updates"] = len(rows)
            self.os_status.setText("Windows is up to date." if not rows else
                                   f"{len(rows)} Windows update{'s' if len(rows) != 1 else ''} pending.")

        def err(exc):
            self.btn_os_check.setEnabled(True)
            self.os_status.setText(f"Couldn't search Windows Update: {exc}")

        run_async(updates.check_os_updates, on_result=done, on_error=err)
