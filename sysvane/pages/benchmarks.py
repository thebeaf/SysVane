from __future__ import annotations

import json
import os
import platform
import socket
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout

from ..core import bench_cpu
from ..core.bench_gpu import RESOLUTIONS, TESTS, GpuBenchmark
from ..core.tasks import run_async
from ..ui.widgets import Card, Column, DataTable, button, label
from .base import Page
from .dashboard import cpu_name


class BenchmarksPage(Page):
    title = "Benchmarks"
    subtitle = "Measure CPU and GPU performance. Close other apps first for consistent results."
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.gpu_bench: GpuBenchmark | None = None
        self.last_cpu = None
        self.last_gpu = None

        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(self._cpu_card(), 1)
        row.addWidget(self._gpu_card(), 1)
        self.content.addLayout(row)

        hist = Card("Results history")
        hist.header.addWidget(button("Clear", "Link", on_click=self.clear_history))
        cols = [
            Column("date", "Date", 150),
            Column("machine", "Computer", 140),
            Column("cpu_single", "CPU single", 100, "right", lambda v: f"{v:,}" if v else "—"),
            Column("cpu_multi", "CPU multi", 100, "right", lambda v: f"{v:,}" if v else "—"),
            Column("gpu_score", "GPU score", 100, "right", lambda v: f"{v:,}" if v else "—"),
            Column("detail", "Hardware", 0),
        ]
        self.history = DataTable(cols)
        self.history.setMinimumHeight(200)
        self.history.sortByColumn(0, Qt.DescendingOrder)
        hist.body.addWidget(self.history)
        hist.body.addWidget(label("Results are saved on this PC. Run SysVane on your other computers to "
                                  "compare — scores use the same scale everywhere.", "Faint", wrap=True))
        self.content.addWidget(hist)
        self.content.addStretch(1)
        self._load_history()

    # ----------------------------------------------------------------- CPU
    def _cpu_card(self) -> Card:
        c = Card("Processor")
        c.body.addWidget(label(cpu_name(), "Muted", wrap=True))
        scores = QHBoxLayout()
        scores.setSpacing(28)
        self.cpu_single = label("—", "HugeValue")
        self.cpu_multi = label("—", "HugeValue")
        for title, w in (("Single-core", self.cpu_single), ("All cores", self.cpu_multi)):
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(label(title, "Faint"))
            col.addWidget(w)
            scores.addLayout(col)
        scores.addStretch(1)
        c.body.addLayout(scores)

        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(6)
        g.setColumnStretch(0, 1)
        for i, h in enumerate(["Test", "Single", "All cores"]):
            lab = label(h, "Faint")
            if i:
                lab.setAlignment(Qt.AlignRight)
            g.addWidget(lab, 0, i)
        self.cpu_cells = {}
        for r, (key, title, _unit) in enumerate(bench_cpu.SUBTESTS, start=1):
            s, m = label("—"), label("—")
            s.setAlignment(Qt.AlignRight)
            m.setAlignment(Qt.AlignRight)
            g.addWidget(label(title), r, 0)
            g.addWidget(s, r, 1)
            g.addWidget(m, r, 2)
            self.cpu_cells[key] = (s, m)
        c.body.addLayout(g)

        self.cpu_bar = QProgressBar()
        self.cpu_bar.setRange(0, 1000)
        self.cpu_bar.setTextVisible(False)
        self.cpu_status = label("About 25 seconds. Uses every core at 100% for part of the test.", "Faint", wrap=True)
        c.body.addWidget(self.cpu_bar)
        c.body.addWidget(self.cpu_status)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.btn_cpu = button("Run CPU test", "Primary", on_click=self.run_cpu)
        actions.addWidget(self.btn_cpu)
        c.body.addLayout(actions)
        c.body.addStretch(1)
        return c

    def run_cpu(self) -> None:
        self.btn_cpu.setEnabled(False)
        self.btn_gpu.setEnabled(False)          # never run both at once - they'd skew each other
        self.cpu_bar.setValue(0)
        self.cpu_single.setText("…")
        self.cpu_multi.setText("…")
        for s, m in self.cpu_cells.values():
            s.setText("—")
            m.setText("—")
        self.ctx.processes.paused = True       # keep our own sampling out of the measurement

        def progress(d):
            self.cpu_bar.setValue(int(d.get("fraction", 0) * 1000))
            if "text" in d:
                self.cpu_status.setText(d["text"])
            if "points" in d:
                self.cpu_cells[d["test"]][0].setText(f"{d['points']:,}")

        def done(r: bench_cpu.CpuResult):
            self.ctx.processes.paused = False
            self.btn_cpu.setEnabled(True)
            self.btn_gpu.setEnabled(True)
            self.last_cpu = r
            self.cpu_single.setText(f"{r.single:,}")
            self.cpu_multi.setText(f"{r.multi:,}")
            for key, (s, m) in self.cpu_cells.items():
                s.setText(f"{bench_cpu.points(key, r.single_rates[key]):,}")
                m.setText(f"{bench_cpu.points(key, r.multi_rates[key]):,}")
            self.cpu_status.setText(f"{r.threads} threads · all-core score is {r.scaling:.1f}× single-core. "
                                    "1,000 points = one core of a 2.1 GHz server CPU.")
            self._save({"cpu_single": r.single, "cpu_multi": r.multi, "detail": cpu_name()})

        def failed(exc):
            self.ctx.processes.paused = False
            self.btn_cpu.setEnabled(True)
            self.btn_gpu.setEnabled(True)
            self.cpu_status.setText(f"CPU test failed: {exc}")

        run_async(bench_cpu.run_cpu_benchmark, on_progress=progress, on_result=done, on_error=failed)

    # ----------------------------------------------------------------- GPU
    def _gpu_card(self) -> Card:
        c = Card("Graphics")
        self.gpu_name = label("OpenGL renderer is detected when the test starts.", "Muted", wrap=True)
        c.body.addWidget(self.gpu_name)
        scores = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label("Score", "Faint"))
        self.gpu_score = label("—", "HugeValue")
        col.addWidget(self.gpu_score)
        scores.addLayout(col)
        scores.addSpacing(28)
        self.fps_labels = {}
        for key, title, _src in TESTS:
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(label(title, "Faint"))
            lab = label("— FPS", "MidValue")
            col.addWidget(lab)
            self.fps_labels[key] = lab
            scores.addLayout(col)
        scores.addStretch(1)
        c.body.addLayout(scores)

        prev = QHBoxLayout()
        prev.setSpacing(10)
        self.previews = {}
        for key, _t, _s in TESTS:
            p = QLabel()
            p.setFixedSize(240, 135)
            p.setAlignment(Qt.AlignCenter)
            p.setObjectName("Chip")
            p.setText("preview")
            self.previews[key] = p
            prev.addWidget(p)
        prev.addStretch(1)
        c.body.addLayout(prev)

        self.gpu_bar = QProgressBar()
        self.gpu_bar.setRange(0, 1000)
        self.gpu_bar.setTextVisible(False)
        self.gpu_status = label("Renders two shader-heavy scenes off-screen (no V-Sync limit), ~15 seconds.",
                                "Faint", wrap=True)
        c.body.addWidget(self.gpu_bar)
        c.body.addWidget(self.gpu_status)
        actions = QHBoxLayout()
        actions.addWidget(label("Resolution", "Muted"))
        self.res_box = QComboBox()
        for name in RESOLUTIONS:
            self.res_box.addItem(name, name)
        actions.addWidget(self.res_box)
        actions.addStretch(1)
        self.btn_gpu = button("Run GPU test", "Primary", on_click=self.run_gpu)
        actions.addWidget(self.btn_gpu)
        c.body.addLayout(actions)
        return c

    def run_gpu(self) -> None:
        if self.gpu_bench is not None:
            self.gpu_bench.cancel()
            return
        self.btn_gpu.setText("Cancel")
        self.btn_cpu.setEnabled(False)
        self.res_box.setEnabled(False)
        self.gpu_bar.setValue(0)
        self.gpu_score.setText("…")
        for lab in self.fps_labels.values():
            lab.setText("— FPS")
        size = None
        if os.environ.get("SYSVANE_GPU_TEST_SIZE"):          # dev: tiny render size for software GL
            w, h = os.environ["SYSVANE_GPU_TEST_SIZE"].split("x")
            size = (int(w), int(h))
        self.gpu_bench = GpuBenchmark(self.res_box.currentData(), seconds=6.0, size=size, parent=self)
        self.gpu_bench.progress.connect(self._gpu_progress)
        self.gpu_bench.finished.connect(self._gpu_done)
        self.gpu_bench.failed.connect(self._gpu_failed)
        self.gpu_status.setText("Compiling shaders…")
        self.gpu_bench.start()

    def _gpu_progress(self, d: dict) -> None:
        if self.gpu_bench is not None and not self.gpu_name.property("set"):
            self.gpu_name.setText(f"{self.gpu_bench.renderer}  ·  OpenGL {self.gpu_bench.version.split(' ')[0]}")
            self.gpu_name.setProperty("set", True)
        self.gpu_bar.setValue(int(d["fraction"] * 1000))
        self.gpu_status.setText(d["text"])
        self.fps_labels[d["test"]].setText(f"{d['fps']:,.0f} FPS" if d["fps"] >= 10 else f"{d['fps']:,.1f} FPS")

    def _gpu_end(self) -> None:
        self.btn_gpu.setText("Run GPU test")
        self.btn_cpu.setEnabled(True)
        self.res_box.setEnabled(True)
        if self.gpu_bench is not None:
            self.gpu_bench.deleteLater()
        self.gpu_bench = None

    def _gpu_done(self, r: dict) -> None:
        self._gpu_end()
        self.last_gpu = r
        self.gpu_bar.setValue(1000)
        self.gpu_score.setText(f"{r['score']:,}")
        self.gpu_name.setText(f"{r['renderer']}  ·  OpenGL {r['version'].split(' ')[0]}")
        for key, fps in r["fps"].items():
            self.fps_labels[key].setText(f"{fps:,.0f} FPS" if fps >= 10 else f"{fps:,.1f} FPS")
        for key, img in r["previews"].items():
            self.previews[key].setPixmap(QPixmap.fromImage(img).scaled(
                self.previews[key].size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        note = f"{r['width']}×{r['height']} off-screen. "
        if r["software"]:
            note += "⚠ This is a software renderer, not your GPU — update or reinstall the graphics driver."
        else:
            note += "On laptops with two GPUs, OpenGL may use the integrated one unless set in the GPU control panel."
        self.gpu_status.setText(note)
        self._save({"gpu_score": r["score"], "detail": f"{r['renderer']} @ {r['width']}×{r['height']}"})

    def _gpu_failed(self, msg: str) -> None:
        self._gpu_end()
        self.gpu_score.setText("—")
        self.gpu_status.setText("GPU test cancelled." if msg == "Cancelled" else f"GPU test failed: {msg}")

    # ----------------------------------------------------------------- history
    def _history_rows(self) -> list[dict]:
        try:
            return json.loads(self.ctx.settings.raw("bench_history", "[]"))
        except (TypeError, ValueError):
            return []

    def _load_history(self) -> None:
        self.history.set_rows(self._history_rows())

    def _save(self, entry: dict) -> None:
        rows = self._history_rows()
        row = {"date": time.strftime("%Y-%m-%d %H:%M"), "machine": socket.gethostname() or platform.node(),
               "cpu_single": 0, "cpu_multi": 0, "gpu_score": 0, "detail": ""}
        row.update(entry)
        rows.append(row)
        self.ctx.settings.set_raw("bench_history", json.dumps(rows[-200:]))
        self._load_history()

    def clear_history(self) -> None:
        if self.confirm("Clear history", "Delete all saved benchmark results on this PC?", "Clear"):
            self.ctx.settings.set_raw("bench_history", "[]")
            self._load_history()
