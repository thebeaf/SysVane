from __future__ import annotations

import platform

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QWidget

from ..core.monitor import ProcInfo, SystemSample
from ..core.sensors import Reading, pawnio_installed
from ..core.utils import IS_WINDOWS, fmt_bytes, fmt_duration, fmt_rate, fmt_temp, is_admin, open_url
from ..ui import theme
from ..ui.widgets import Banner, Card, StatCard, UsageBar, button, label
from .base import Page


def cpu_name() -> str:
    if IS_WINDOWS:
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return " ".join(str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).split())
        except OSError:
            pass
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "CPU"


class SensorList(QWidget):
    """Temperature rows grouped by hardware; rebuilt only when the sensor set changes."""

    MAX_ROWS = 14

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 4, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(7)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnMinimumWidth(2, 120)
        self._keys: tuple | None = None
        self._cells: dict[tuple, tuple[QLabel, UsageBar]] = {}
        self.empty = label("Waiting for sensor data…", "Muted", wrap=True)
        self.grid.addWidget(self.empty, 0, 0, 1, 3)

    @staticmethod
    def _rank(r: Reading) -> tuple:
        n, h = r.name.lower(), r.hardware.lower()
        if "package" in n or n in ("cpu", "tctl/tdie", "core max"):
            pri = 0
        elif "gpu" in h or "gpu" in n:
            pri = 1
        elif n.startswith(("core", "cpu core", "p-core", "e-core")):
            pri = 3
        else:
            pri = 2
        return (pri, r.hardware, r.name)

    def update_readings(self, readings: list[Reading]) -> None:
        temps = [r for r in readings if r.kind == "temperature" and -20 < r.value < 150]
        temps.sort(key=self._rank)
        temps = temps[: self.MAX_ROWS]
        keys = tuple((r.hardware, r.name) for r in temps)
        if keys != self._keys:
            self._rebuild(temps)
            self._keys = keys
        unit = self.ctx.settings.temp_unit
        for r in temps:
            val, bar = self._cells[(r.hardware, r.name)]
            val.setText(fmt_temp(r.value, unit))
            color = theme.temp_color(r.value)
            val.setStyleSheet(f"color: {color}; font-weight: 600;")
            bar.set_value(r.value, color)

    def _rebuild(self, temps: list[Reading]) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None and w is not self.empty:
                w.deleteLater()
        self._cells.clear()
        if not temps:
            self.empty.setText("No temperature sensors available yet.")
            self.grid.addWidget(self.empty, 0, 0, 1, 3)
            self.empty.show()
            return
        self.empty.hide()
        row = 0
        last_hw = None
        for r in temps:
            if r.hardware != last_hw:
                hw = label(r.hardware, "Faint")
                hw.setStyleSheet("font-size: 8.5pt; font-weight: 600; padding-top: 4px;")
                self.grid.addWidget(hw, row, 0, 1, 3)
                row += 1
                last_hw = r.hardware
            name = label(r.name)
            val = label("—")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setMinimumWidth(56)
            bar = UsageBar()
            self.grid.addWidget(name, row, 0)
            self.grid.addWidget(val, row, 1)
            self.grid.addWidget(bar, row, 2, Qt.AlignVCenter)
            self._cells[(r.hardware, r.name)] = (val, bar)
            row += 1


class DashboardPage(Page):
    title = "Dashboard"
    scrollable = True

    def get_subtitle(self) -> str:
        return cpu_name()

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.uptime = label("", "Chip")
        self.header.add_action(self.uptime)

        self.banner = Banner("", "info")
        self.banner_admin = button("Restart as administrator", on_click=ctx.request_admin)
        self.banner_pawn = button("Get PawnIO", "Link", on_click=lambda: open_url("https://pawnio.eu"))
        self.banner.add_button(self.banner_pawn)
        self.banner.add_button(self.banner_admin)
        self.banner.hide()
        self.content.addWidget(self.banner)

        # next meeting from Microsoft 365 (only when signed in and something is coming up)
        self.meet = Card(None, padding=12)
        mrow = QHBoxLayout()
        mrow.setSpacing(12)
        self.meet_when = label("", "Chip")
        self.meet_text = label("")
        self.meet_text.setStyleSheet("font-weight: 600;")
        self.meet_join = button("Join", "Primary")
        self.meet_join.clicked.connect(self._join_meeting)
        mrow.addWidget(self.meet_when)
        mrow.addWidget(self.meet_text, 1)
        mrow.addWidget(self.meet_join)
        mrow.addWidget(button("Calendar", "Link", on_click=lambda: ctx.navigate("calendar")))
        self.meet.body.addLayout(mrow)
        self.meet.hide()
        self._meet_event = None
        self.content.addWidget(self.meet)
        ctx.m365.changed.connect(self._update_meeting)
        ctx.m365.clock.connect(self._update_meeting)

        grid = QGridLayout()
        grid.setSpacing(16)
        self.cpu = StatCard("Processor", ["CPU"], maximum=100)
        self.mem = StatCard("Memory", ["MEM"], maximum=100)
        self.disk = StatCard("Disk activity", ["DISK", "DISK_2"], legend=["Read", "Write"])
        self.net = StatCard("Network", ["NET", "NET_2"], legend=["Download", "Upload"])
        for i, c in enumerate((self.cpu, self.mem, self.disk, self.net)):
            c.setMinimumHeight(210)
            grid.addWidget(c, i // 2, i % 2)
        self.content.addLayout(grid)

        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        self.temps_card = Card("Temperatures")
        self.temp_source = label("", "Faint")
        self.temps_card.header.addWidget(self.temp_source)
        self.sensors = SensorList(ctx)
        self.temps_card.body.addWidget(self.sensors)
        self.temps_card.body.addStretch(1)
        bottom.addWidget(self.temps_card, 3)

        self.top_card = Card("Top processes")
        self.top_card.header.addWidget(button("View all", "Link", on_click=lambda: ctx.navigate("processes")))
        self.top_grid = QGridLayout()
        self.top_grid.setHorizontalSpacing(16)
        self.top_grid.setVerticalSpacing(8)
        self.top_grid.setColumnStretch(0, 1)
        hdr = [label("Name", "Faint"), label("CPU", "Faint"), label("Memory", "Faint")]
        for c, h in enumerate(hdr):
            if c:
                h.setAlignment(Qt.AlignRight)
            self.top_grid.addWidget(h, 0, c)
        self.top_rows = []
        for r in range(1, 7):
            cells = [label(""), label(""), label("")]
            cells[1].setAlignment(Qt.AlignRight)
            cells[2].setAlignment(Qt.AlignRight)
            for c, w in enumerate(cells):
                self.top_grid.addWidget(w, r, c)
            self.top_rows.append(cells)
        self.top_card.body.addLayout(self.top_grid)
        self.top_card.body.addStretch(1)
        bottom.addWidget(self.top_card, 2)
        self.content.addLayout(bottom)
        self.content.addStretch(1)

        ctx.system.sample.connect(self.on_sample)
        ctx.sensors.readings.connect(self.on_readings)
        ctx.processes.snapshot.connect(self.on_processes)

    def _update_meeting(self) -> None:
        from datetime import datetime
        now = datetime.now().astimezone()
        up = self.ctx.m365.upcoming(now, limit=1) if self.ctx.m365.start_day is None else []
        ev = up[0] if up and (up[0].start - now).total_seconds() < 12 * 3600 else None
        self._meet_event = ev
        if ev is None:
            self.meet.hide()
            return
        secs = (ev.start - now).total_seconds()
        if ev.start <= now:
            when = "Now"
        elif secs < 3600:
            when = f"In {max(int(secs // 60), 1)} min"
        else:
            day = "" if ev.start.date() == now.date() else "Tomorrow "
            when = day + ev.start.strftime("%I:%M %p").lstrip("0")
        self.meet_when.setText(when)
        self.meet_text.setText(ev.subject + (f"   ·   {ev.location}" if ev.location else ""))
        self.meet_join.setVisible(bool(ev.join_url))
        self.meet.show()

    def _join_meeting(self) -> None:
        if self._meet_event is not None and self._meet_event.join_url:
            open_url(self._meet_event.join_url)

    def on_sample(self, s: SystemSample) -> None:
        freq = f"  ·  {s.freq_mhz / 1000:.2f} GHz" if s.freq_mhz else ""
        self.cpu.value.setText(f"{s.cpu:.0f}%")
        self.cpu.detail.setText(f"{len(s.per_cpu)} logical processors{freq}  ·  {s.process_count} processes")
        self.cpu.chart.push(s.cpu)
        self.mem.value.setText(f"{s.mem_percent:.0f}%")
        self.mem.detail.setText(f"{fmt_bytes(s.mem_used)} of {fmt_bytes(s.mem_total)} in use")
        self.mem.chart.push(s.mem_percent)
        self.disk.value.setText(fmt_rate(s.disk_read + s.disk_write))
        self.disk.detail.setText(f"Read {fmt_rate(s.disk_read)}  ·  Write {fmt_rate(s.disk_write)}")
        self.disk.chart.push(s.disk_read, s.disk_write)
        self.net.value.setText(fmt_rate(s.net_recv + s.net_sent))
        self.net.detail.setText(f"Down {fmt_rate(s.net_recv)}  ·  Up {fmt_rate(s.net_sent)}")
        self.net.chart.push(s.net_recv, s.net_sent)
        self.uptime.setText(f"Up {fmt_duration(s.uptime)}")

    def on_readings(self, readings: list[Reading]) -> None:
        self.sensors.update_readings(readings)
        st = self.ctx.sensors.hub.status
        self.temp_source.setText(st.source if readings else "")
        if st.message and IS_WINDOWS:
            self.banner.set_text(st.message)
            self.banner_admin.setVisible(not is_admin())
            self.banner_pawn.setVisible(not pawnio_installed())
            self.banner.show()
        else:
            self.banner.hide()

    def on_processes(self, procs: list[ProcInfo]) -> None:
        if not self.isVisible():
            return
        top = sorted((p for p in procs if p.pid not in (0,) and p.name.lower() != "system idle process"),
                     key=lambda p: p.cpu, reverse=True)[: len(self.top_rows)]
        for cells, p in zip(self.top_rows, top + [None] * (len(self.top_rows) - len(top))):
            if p is None:
                for c in cells:
                    c.setText("")
                continue
            cells[0].setText(p.name)
            cells[1].setText(f"{p.cpu:.1f}%")
            cells[2].setText(fmt_bytes(p.memory))
