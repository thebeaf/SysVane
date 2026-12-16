from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QProgressBar, QWidget

from ..core import storage
from ..core.tasks import run_async
from ..core.utils import IS_WINDOWS, fmt_bytes, fmt_temp, reveal_in_explorer
from ..ui import theme
from ..ui.widgets import Card, Column, DataTable, UsageBar, button, label
from .base import Page


class StoragePage(Page):
    title = "Storage"
    subtitle = "Drive space, disk health, and a quick speed test."
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.header.add_action(button("Refresh", on_click=self.load))

        # volumes
        self.content.addWidget(label("Drives", "SectionTitle"))
        self.vol_host = QWidget()
        self.vol_grid = QGridLayout(self.vol_host)
        self.vol_grid.setContentsMargins(0, 0, 0, 0)
        self.vol_grid.setSpacing(16)
        self.content.addWidget(self.vol_host)

        # physical disks
        if IS_WINDOWS:
            self.content.addWidget(label("Physical disks", "SectionTitle"))
            cols = [
                Column("name", "Model", 0),
                Column("media", "Type", 80),
                Column("bus", "Bus", 80),
                Column("size", "Capacity", 100, "right", lambda v: fmt_bytes(v, 0)),
                Column("health", "Health", 100, color=lambda v: theme.GOOD if v == "Healthy" else theme.HOT),
                Column("temperature", "Temp", 80, "right", lambda v: fmt_temp(v, self.ctx.settings.temp_unit) if v else "—"),
                Column("wear", "Wear", 70, "right", lambda v: f"{v:.0f}%" if v is not None else "—"),
                Column("power_on_hours", "Power-on", 100, "right", lambda v: f"{v:,} h" if v is not None else "—"),
            ]
            self.disks = DataTable(cols)
            self.disks.setMinimumHeight(150)
            self.disks.setMaximumHeight(230)
            self.content.addWidget(self.disks)
            self.disk_note = label("Temperature, wear and power-on hours need administrator rights.", "Faint")
            self.content.addWidget(self.disk_note)

        # benchmark
        self.bench = Card("Disk speed test")
        self.bench.body.addWidget(label(
            "Writes a temporary file with Windows caching turned off, then reads it back. Single-threaded, "
            "queue depth 1 — numbers will be lower than CrystalDiskMark's multi-queue results, but are good "
            "for comparing drives. The test file is deleted afterwards.", "Muted", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.drive_box = QComboBox()
        self.drive_box.setMinimumWidth(220)
        self.size_box = QComboBox()
        for mb in (256, 512, 1024, 2048, 4096):
            self.size_box.addItem(f"{mb} MB" if mb < 1024 else f"{mb // 1024} GB", mb)
        self.size_box.setCurrentIndex(2)
        self.btn_bench = button("Start test", "Primary", on_click=self.start_bench)
        row.addWidget(label("Drive", "Muted"))
        row.addWidget(self.drive_box)
        row.addSpacing(8)
        row.addWidget(label("File size", "Muted"))
        row.addWidget(self.size_box)
        row.addStretch(1)
        row.addWidget(self.btn_bench)
        self.bench.body.addLayout(row)

        g = QGridLayout()
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(10)
        g.setColumnStretch(3, 1)
        for c, h in enumerate(["Test", "Speed", "IOPS", ""]):
            g.addWidget(label(h, "Faint"), 0, c)
        self.bench_rows = {}
        for r, (key, name) in enumerate(storage.TEST_NAMES.items(), start=1):
            speed = label("—", "MidValue")
            iops = label("—", "Muted")
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(0)
            bar.setTextVisible(False)
            g.addWidget(label(name), r, 0)
            g.addWidget(speed, r, 1)
            g.addWidget(iops, r, 2)
            g.addWidget(bar, r, 3)
            self.bench_rows[key] = (speed, iops, bar)
        self.bench.body.addLayout(g)
        self.bench_status = label("", "Faint")
        self.bench.body.addWidget(self.bench_status)
        self.content.addWidget(self.bench)
        self.content.addStretch(1)

    # ----------------------------------------------------------------- data
    def load(self) -> None:
        run_async(storage.list_volumes, on_result=self._volumes, on_error=lambda e: None)
        if IS_WINDOWS:
            run_async(storage.list_physical_disks, on_result=self._disks_loaded,
                      on_error=lambda e: self.disk_note.setText(f"Couldn't read physical disks: {e}"))

    def _disks_loaded(self, rows) -> None:
        self.disks.set_rows(rows)
        self.ctx.cache["physical_disks"] = rows

    def _volumes(self, vols) -> None:
        while self.vol_grid.count():
            w = self.vol_grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        current = self.drive_box.currentData()
        self.drive_box.clear()
        for i, v in enumerate(vols):
            card = Card(padding=14)
            top = QHBoxLayout()
            name = v.mount.rstrip("\\") if IS_WINDOWS else v.mount
            title = label(f"{v.label}  ({name})" if v.label else name, "SectionTitle")
            top.addWidget(title)
            top.addStretch(1)
            top.addWidget(label(v.fstype, "Faint"))
            card.body.addLayout(top)
            bar = UsageBar()
            color = "HOT" if v.percent >= 90 else "WARN" if v.percent >= 80 else "ACCENT"
            bar.set_value(v.percent, color)
            card.body.addWidget(bar)
            bottom = QHBoxLayout()
            bottom.addWidget(label(f"{fmt_bytes(v.free)} free of {fmt_bytes(v.total)}", "Muted"))
            bottom.addStretch(1)
            open_btn = button("Open", "Link", on_click=lambda _=False, m=v.mount: reveal_in_explorer(m))
            bottom.addWidget(open_btn)
            card.body.addLayout(bottom)
            self.vol_grid.addWidget(card, i // 3, i % 3)
            self.drive_box.addItem(f"{name}  —  {fmt_bytes(v.free)} free", v.mount)
        if current is not None:
            idx = self.drive_box.findData(current)
            if idx >= 0:
                self.drive_box.setCurrentIndex(idx)

    # ----------------------------------------------------------------- benchmark
    def start_bench(self) -> None:
        mount = self.drive_box.currentData()
        if not mount:
            return
        cfg = storage.BenchConfig(folder=storage.default_bench_folder(mount), size_mb=self.size_box.currentData())
        for speed, iops, bar in self.bench_rows.values():
            speed.setText("—")
            iops.setText("—")
            bar.setValue(0)
        self.btn_bench.setEnabled(False)
        self.drive_box.setEnabled(False)
        self.bench_status.setText(f"Testing in {cfg.folder} …  Avoid heavy disk use while it runs.")

        def progress(d):
            if "result" in d:
                r = d["result"]
                speed, iops, bar = self.bench_rows[r.test]
                speed.setText(f"{r.mb_s:,.0f} MB/s" if r.mb_s >= 10 else f"{r.mb_s:,.1f} MB/s")
                iops.setText(f"{r.iops:,.0f}" if r.iops else "")
                bar.setValue(1000)
            else:
                speed, _iops, bar = self.bench_rows[d["test"]]
                speed.setText(f"{d['mb_s']:,.0f} MB/s")
                bar.setValue(int(min(d["fraction"], 1.0) * 1000))

        def done(_results):
            self.btn_bench.setEnabled(True)
            self.drive_box.setEnabled(True)
            self.bench_status.setText("Done. MB/s uses 1 MB = 1,000,000 bytes, like most drive specs.")

        def failed(exc):
            self.btn_bench.setEnabled(True)
            self.drive_box.setEnabled(True)
            msg = str(exc)
            if IS_WINDOWS and "denied" in msg.lower():
                msg += " — try running SysVane as administrator to test this drive."
            self.bench_status.setText(f"Test failed: {msg}")

        run_async(storage.run_benchmark, cfg, on_progress=progress, on_result=done, on_error=failed)
