from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QScrollArea, QVBoxLayout, QWidget)

from ..core import feeds
from ..core.feeds import Location
from ..core.tasks import run_async
from ..core.utils import open_url
from ..ui.widgets import Card, button, label
from .base import Page


class NewsRow(QFrame):
    def __init__(self, item: feeds.NewsItem, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("NewsItem")
        self.link = item.link
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(item.link)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        t = label(item.title, wrap=True)
        t.setStyleSheet("font-weight: 600;")
        lay.addWidget(t)
        meta = " · ".join(x for x in (item.source, item.age) if x)
        lay.addWidget(label(meta, "Faint"))

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            open_url(self.link)


class NewsList(QScrollArea):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setMinimumHeight(420)
        host = QWidget()
        self.lay = QVBoxLayout(host)
        self.lay.setContentsMargins(0, 0, 4, 0)
        self.lay.setSpacing(2)
        self.setWidget(host)
        self.message("Loading…")

    def _clear(self) -> None:
        while self.lay.count():
            w = self.lay.takeAt(0).widget()
            if w:
                w.deleteLater()

    def message(self, text: str) -> None:
        self._clear()
        self.lay.addWidget(label(text, "Muted", wrap=True))
        self.lay.addStretch(1)

    def set_items(self, items: list[feeds.NewsItem]) -> None:
        self._clear()
        if not items:
            self.message("No stories found.")
            return
        for it in items:
            self.lay.addWidget(NewsRow(it))
        self.lay.addStretch(1)


class LocationDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose location")
        self.setMinimumWidth(440)
        self.chosen: Location | None = None
        self.use_auto = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(label("Search for a city", "SectionTitle"))
        row = QHBoxLayout()
        self.box = QLineEdit()
        self.box.setPlaceholderText("e.g. Boise, Seattle, London")
        self.box.returnPressed.connect(self.search)
        row.addWidget(self.box, 1)
        row.addWidget(button("Search", on_click=self.search))
        lay.addLayout(row)
        self.results = QListWidget()
        self.results.itemDoubleClicked.connect(lambda _i: self.accept_choice())
        lay.addWidget(self.results, 1)
        self.msg = label("", "Faint")
        lay.addWidget(self.msg)
        btns = QHBoxLayout()
        btns.addWidget(button("Detect automatically", "Link", on_click=self.auto))
        btns.addStretch(1)
        btns.addWidget(button("Cancel", on_click=self.reject))
        btns.addWidget(button("Use this place", "Primary", on_click=self.accept_choice))
        lay.addLayout(btns)

    def search(self) -> None:
        q = self.box.text().strip()
        if not q:
            return
        self.msg.setText("Searching…")

        def done(places):
            self.results.clear()
            for p in places:
                it = QListWidgetItem(f"{p.city}, {p.region}, {p.country}".replace(", ,", ","))
                it.setData(Qt.UserRole, p)
                self.results.addItem(it)
            if places:
                self.results.setCurrentRow(0)
            self.msg.setText("" if places else "No matches.")

        run_async(feeds.search_places, q, on_result=done, on_error=lambda e: self.msg.setText(f"Search failed: {e}"))

    def accept_choice(self) -> None:
        it = self.results.currentItem()
        if it:
            self.chosen = it.data(Qt.UserRole)
            self.accept()

    def auto(self) -> None:
        self.use_auto = True
        self.accept()


class NewsPage(Page):
    title = "News & weather"
    subtitle = "Local forecast and headlines for where this PC is."
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.loc: Location | None = None
        self.loc_chip = label("📍 Locating…", "Chip")
        self.header.add_action(self.loc_chip)
        self.header.add_action(button("Change location", on_click=self.change_location))
        self.header.add_action(button("Refresh", on_click=self.refresh_all))

        self.weather_card = self._weather_card()
        self.content.addWidget(self.weather_card)

        news_row = QHBoxLayout()
        news_row.setSpacing(16)
        self.local_card = Card("Local news")
        self.local_list = NewsList()
        self.local_card.body.addWidget(self.local_list)
        news_row.addWidget(self.local_card, 1)

        self.world_card = Card("World news")
        self.source_box = QComboBox()
        for name in feeds.WORLD_SOURCES:
            self.source_box.addItem(name)
        saved = ctx.settings.get("news_world")
        if saved in feeds.WORLD_SOURCES:
            self.source_box.setCurrentText(saved)
        self.source_box.currentTextChanged.connect(self._source_changed)
        self.world_card.header.addWidget(self.source_box)
        self.world_list = NewsList()
        self.world_card.body.addWidget(self.world_list)
        news_row.addWidget(self.world_card, 1)
        self.content.addLayout(news_row)
        credit = label('<a href="https://open-meteo.com/" style="color: inherit;">Weather data by Open-Meteo.com</a> '
                       '(CC BY 4.0) · Local news: Google News · Location: Windows Location (if allowed) or your IP '
                       'address. Click a headline to open it in your browser.', "Faint", wrap=True)
        credit.setOpenExternalLinks(True)
        self.content.addWidget(credit)
        self.content.addStretch(1)

        self.timer = QTimer(self)                  # weather every 30 min, news every 15
        self.timer.setInterval(15 * 60 * 1000)
        self.timer.timeout.connect(self.refresh_all)

    # ----------------------------------------------------------------- weather card
    def _weather_card(self) -> Card:
        c = Card(padding=20)
        top = QHBoxLayout()
        top.setSpacing(22)
        self.w_icon = label("", None)
        self.w_icon.setStyleSheet("font-size: 54pt;")
        top.addWidget(self.w_icon)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.w_temp = label("—", "HugeValue")
        self.w_cond = label("Loading weather…", "MidValue")
        self.w_feels = label("", "Muted")
        col.addWidget(self.w_temp)
        col.addWidget(self.w_cond)
        col.addWidget(self.w_feels)
        top.addLayout(col)
        top.addSpacing(20)
        det = QGridLayout()
        det.setHorizontalSpacing(18)
        det.setVerticalSpacing(6)
        self.w_details = {}
        for i, key in enumerate(("High / low", "Humidity", "Wind", "Rain chance", "Sunrise", "Sunset")):
            det.addWidget(label(key, "Faint"), i % 3, (i // 3) * 2)
            v = label("—")
            det.addWidget(v, i % 3, (i // 3) * 2 + 1)
            self.w_details[key] = v
        top.addLayout(det)
        top.addStretch(1)
        c.body.addLayout(top)

        c.body.addSpacing(6)
        c.body.addWidget(label("Next hours", "Faint"))
        self.hourly = QHBoxLayout()
        self.hourly.setSpacing(6)
        c.body.addLayout(self.hourly)
        c.body.addSpacing(6)
        c.body.addWidget(label("7-day forecast", "Faint"))
        self.daily = QHBoxLayout()
        self.daily.setSpacing(8)
        c.body.addLayout(self.daily)
        return c

    @staticmethod
    def _clear(layout) -> None:
        while layout.count():
            w = layout.takeAt(0).widget()
            if w:
                w.deleteLater()

    def _tile(self, top: str, icon: str, main: str, sub: str = "") -> QFrame:
        f = QFrame()
        f.setObjectName("Tile")
        v = QVBoxLayout(f)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(2)
        for text, obj, style in ((top, "Faint", ""), (icon, None, "font-size: 18pt;"), (main, None, "font-weight: 600;"),
                                 (sub, "Faint", "")):
            if not text:
                continue
            lab = label(text, obj)
            lab.setAlignment(Qt.AlignCenter)
            if style:
                lab.setStyleSheet(style)
            v.addWidget(lab)
        return f

    def show_weather(self, d: dict) -> None:
        u = "°" + d.get("_unit", "F")
        speed = "mph" if d.get("_unit") == "F" else "km/h"
        cur = d.get("current", {})
        day = bool(cur.get("is_day", 1))
        text, icon = feeds.wmo(cur.get("weather_code"), day)
        self.w_icon.setText(icon)
        self.w_temp.setText(f"{cur.get('temperature_2m', 0):.0f}{u}")
        self.w_cond.setText(text)
        self.w_feels.setText(f"Feels like {cur.get('apparent_temperature', 0):.0f}{u}  ·  updated "
                             f"{datetime.now():%I:%M %p}".replace(" 0", " "))
        dl = d.get("daily", {})

        def fmt_time(iso):
            try:
                return datetime.fromisoformat(iso).strftime("%I:%M %p").lstrip("0")
            except (TypeError, ValueError):
                return "—"

        if dl.get("time"):
            self.w_details["High / low"].setText(f"{dl['temperature_2m_max'][0]:.0f}{u} / {dl['temperature_2m_min'][0]:.0f}{u}")
            self.w_details["Rain chance"].setText(f"{dl.get('precipitation_probability_max', [0])[0] or 0}%")
            self.w_details["Sunrise"].setText(fmt_time(dl.get("sunrise", [None])[0]))
            self.w_details["Sunset"].setText(fmt_time(dl.get("sunset", [None])[0]))
        self.w_details["Humidity"].setText(f"{cur.get('relative_humidity_2m', 0)}%")
        self.w_details["Wind"].setText(f"{cur.get('wind_speed_10m', 0):.0f} {speed} {feeds.compass(cur.get('wind_direction_10m'))}")

        self._clear(self.hourly)
        hr = d.get("hourly", {})
        times = hr.get("time", [])
        now_key = cur.get("time", "")[:13]
        start = next((i for i, t in enumerate(times) if t[:13] >= now_key), 0)
        for i in range(start, min(start + 12, len(times))):
            t = datetime.fromisoformat(times[i])
            _txt, ic = feeds.wmo(hr["weather_code"][i], bool(hr.get("is_day", [1] * len(times))[i]))
            pp = hr.get("precipitation_probability", [None] * len(times))[i]
            self.hourly.addWidget(self._tile("Now" if i == start else t.strftime("%I %p").lstrip("0"), ic,
                                             f"{hr['temperature_2m'][i]:.0f}°", f"{pp}%" if pp else "\u00a0"), 1)

        self._clear(self.daily)
        for i, iso in enumerate(dl.get("time", [])):
            dname = "Today" if i == 0 else datetime.fromisoformat(iso).strftime("%a")
            txt, ic = feeds.wmo(dl["weather_code"][i])
            pp = (dl.get("precipitation_probability_max") or [None] * 7)[i]
            tile = self._tile(dname, ic, f"{dl['temperature_2m_max'][i]:.0f}° / {dl['temperature_2m_min'][i]:.0f}°",
                              f"💧 {pp}%" if pp else txt)
            tile.setToolTip(txt)
            self.daily.addWidget(tile, 1)

    # ----------------------------------------------------------------- data flow
    def load(self) -> None:
        self.locate()
        self.timer.start()

    def locate(self) -> None:
        mode = self.ctx.settings.get("loc_mode")
        manual = self.ctx.settings.get("loc_manual")
        self.loc_chip.setText("📍 Locating…")

        def done(loc: Location):
            self.loc = loc
            self.loc_chip.setText(f"📍 {loc.label}  ·  {loc.source}")
            self.local_card.title_label.setText(f"Local news · {loc.city or 'nearby'}")
            self.refresh_all()

        def failed(exc):
            self.loc_chip.setText("📍 Location unknown")
            self.w_cond.setText("Set a location to see the weather.")
            self.local_list.message(f"{exc}\n\nUse “Change location” to pick your city.")
            self.load_world()

        run_async(feeds.detect_location, mode, manual, on_result=done, on_error=failed)

    def refresh_all(self) -> None:
        if self.loc is None:
            self.load_world()
            return
        unit = self.ctx.settings.temp_unit
        run_async(feeds.weather, self.loc.lat, self.loc.lon, unit, on_result=self.show_weather,
                  on_error=lambda e: self.w_cond.setText(f"Weather unavailable: {e}"))
        self.local_list.message("Loading…")
        run_async(feeds.news, feeds.local_news_url(self.loc), on_result=self.local_list.set_items,
                  on_error=lambda e: self.local_list.message(f"Couldn't load local news: {e}"))
        self.load_world()

    def load_world(self) -> None:
        name = self.source_box.currentText()
        self.world_list.message("Loading…")
        run_async(feeds.news, feeds.WORLD_SOURCES[name], name.split(" –")[0], on_result=self.world_list.set_items,
                  on_error=lambda e: self.world_list.message(f"Couldn't load {name}: {e}"))

    def _source_changed(self, name: str) -> None:
        self.ctx.settings.set("news_world", name)
        self.load_world()

    def change_location(self) -> None:
        dlg = LocationDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.use_auto:
            self.ctx.settings.set("loc_mode", "auto")
            self.ctx.settings.set("loc_manual", "")
        elif dlg.chosen:
            self.ctx.settings.set("loc_mode", "manual")
            self.ctx.settings.set("loc_manual", dlg.chosen.to_json())
        self.locate()
