"""Location, weather (Open-Meteo, no API key) and news (RSS) for the News & weather page."""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .utils import APP_NAME, APP_VERSION, IS_WINDOWS

UA = {"User-Agent": f"{APP_NAME}/{APP_VERSION} (Windows desktop app)"}


def http_get(url: str, timeout: float = 12) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_json(url: str, timeout: float = 12):
    return json.loads(http_get(url, timeout).decode("utf-8"))


# --------------------------------------------------------------------------- location
@dataclass
class Location:
    city: str
    region: str
    country: str
    country_code: str
    lat: float
    lon: float
    source: str           # "Windows location" | "IP address" | "Manual"

    @property
    def label(self) -> str:
        parts = [self.city, self.region if self.region and self.region != self.city else ""]
        if self.country_code and self.country_code.upper() != "US":
            parts.append(self.country)
        return ", ".join(p for p in parts if p)

    def to_json(self) -> str:
        return json.dumps(self.__dict__)

    @staticmethod
    def from_json(s: str) -> "Location | None":
        try:
            return Location(**json.loads(s))
        except Exception:
            return None


def windows_location(timeout: float = 10) -> tuple[float, float] | None:
    """Precise position from Windows Location services (needs the optional winrt packages,
    Location turned on, and 'Let desktop apps access your location' allowed)."""
    if not IS_WINDOWS:
        return None
    try:
        import asyncio
        from winrt.windows.devices.geolocation import Geolocator  # type: ignore

        async def get():
            pos = await Geolocator().get_geoposition_async()
            c = pos.coordinate.point.position
            return c.latitude, c.longitude

        return asyncio.run(asyncio.wait_for(get(), timeout))
    except Exception:
        return None


def reverse_geocode(lat: float, lon: float) -> dict:
    url = ("https://api.bigdatacloud.net/data/reverse-geocode-client?" +
           urllib.parse.urlencode({"latitude": lat, "longitude": lon, "localityLanguage": "en"}))
    d = http_json(url)
    return {"city": d.get("city") or d.get("locality") or "", "region": d.get("principalSubdivision") or "",
            "country": d.get("countryName") or "", "country_code": d.get("countryCode") or ""}


def ip_location() -> Location:
    errors = []
    try:
        d = http_json("https://ipapi.co/json/")
        if d.get("latitude") is not None:
            return Location(d.get("city", ""), d.get("region", ""), d.get("country_name", ""),
                            d.get("country_code", ""), float(d["latitude"]), float(d["longitude"]), "IP address")
        errors.append(d.get("reason", "ipapi.co: no data"))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ipapi.co: {exc}")
    try:
        d = http_json("https://ipinfo.io/json")
        lat, lon = (float(x) for x in d["loc"].split(","))
        cc = d.get("country", "")
        return Location(d.get("city", ""), d.get("region", ""), cc, cc, lat, lon, "IP address")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ipinfo.io: {exc}")
    raise RuntimeError("Couldn't determine location from IP address (" + "; ".join(errors) + ")")


def detect_location(mode: str = "auto", manual: str = "") -> Location:
    """mode: 'auto' (Windows location, then IP) | 'ip' | 'manual'."""
    if mode == "manual":
        loc = Location.from_json(manual) if manual else None
        if loc:
            return loc
    if mode == "auto":
        pos = windows_location()
        if pos:
            try:
                g = reverse_geocode(*pos)
            except Exception:
                g = {"city": f"{pos[0]:.2f}, {pos[1]:.2f}", "region": "", "country": "", "country_code": ""}
            return Location(g["city"], g["region"], g["country"], g["country_code"], pos[0], pos[1],
                            "Windows location")
    return ip_location()


def search_places(query: str) -> list[Location]:
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
        {"name": query, "count": 8, "language": "en", "format": "json"})
    out = []
    for r in http_json(url).get("results", []) or []:
        out.append(Location(r.get("name", ""), r.get("admin1", ""), r.get("country", ""),
                            r.get("country_code", ""), float(r["latitude"]), float(r["longitude"]), "Manual"))
    return out


# --------------------------------------------------------------------------- weather
WMO = {
    0: ("Clear", "☀️", "🌙"), 1: ("Mostly clear", "🌤️", "🌙"), 2: ("Partly cloudy", "⛅", "☁️"),
    3: ("Overcast", "☁️", "☁️"), 45: ("Fog", "🌫️", "🌫️"), 48: ("Freezing fog", "🌫️", "🌫️"),
    51: ("Light drizzle", "🌦️", "🌧️"), 53: ("Drizzle", "🌦️", "🌧️"), 55: ("Heavy drizzle", "🌧️", "🌧️"),
    56: ("Freezing drizzle", "🌧️", "🌧️"), 57: ("Freezing drizzle", "🌧️", "🌧️"),
    61: ("Light rain", "🌦️", "🌧️"), 63: ("Rain", "🌧️", "🌧️"), 65: ("Heavy rain", "🌧️", "🌧️"),
    66: ("Freezing rain", "🌧️", "🌧️"), 67: ("Freezing rain", "🌧️", "🌧️"),
    71: ("Light snow", "🌨️", "🌨️"), 73: ("Snow", "🌨️", "🌨️"), 75: ("Heavy snow", "❄️", "❄️"),
    77: ("Snow grains", "🌨️", "🌨️"), 80: ("Light showers", "🌦️", "🌧️"), 81: ("Showers", "🌧️", "🌧️"),
    82: ("Heavy showers", "⛈️", "⛈️"), 85: ("Snow showers", "🌨️", "🌨️"), 86: ("Heavy snow showers", "❄️", "❄️"),
    95: ("Thunderstorm", "⛈️", "⛈️"), 96: ("Thunderstorm, hail", "⛈️", "⛈️"), 99: ("Thunderstorm, hail", "⛈️", "⛈️"),
}


def wmo(code, day: bool = True) -> tuple[str, str]:
    text, d, n = WMO.get(int(code or 0), ("—", "🌡️", "🌡️"))
    return text, d if day else n


def weather(lat: float, lon: float, unit: str = "F") -> dict:
    params = {
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "timezone": "auto", "forecast_days": 7,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,"
                   "wind_direction_10m,is_day,precipitation",
        "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,"
                 "uv_index_max",
        "temperature_unit": "fahrenheit" if unit == "F" else "celsius",
        "wind_speed_unit": "mph" if unit == "F" else "kmh",
        "precipitation_unit": "inch" if unit == "F" else "mm",
    }
    d = http_json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params))
    d["_unit"] = unit
    return d


def compass(deg) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int(((deg or 0) + 22.5) // 45) % 8]


# --------------------------------------------------------------------------- news
@dataclass
class NewsItem:
    title: str
    link: str
    source: str
    published: datetime | None

    @property
    def age(self) -> str:
        if not self.published:
            return ""
        secs = (datetime.now(timezone.utc) - self.published).total_seconds()
        if secs < 3600:
            return f"{max(int(secs // 60), 1)} min ago"
        if secs < 86400:
            return f"{int(secs // 3600)} h ago"
        return f"{int(secs // 86400)} d ago"


def _gnews(query: str | None = None, topic: str | None = None, country: str = "US") -> str:
    loc = f"hl=en-{country}&gl={country}&ceid={country}:en"
    if topic:
        return f"https://news.google.com/rss/headlines/section/topic/{topic}?{loc}"
    return f"https://news.google.com/rss/search?q={urllib.parse.quote(query or '')}&{loc}"


WORLD_SOURCES = {
    "AP News": _gnews("site:apnews.com when:1d"),
    "Reuters": _gnews("site:reuters.com when:1d"),
    "BBC World": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "NPR World": "https://feeds.npr.org/1004/rss.xml",
    "Google News – World": _gnews(topic="WORLD"),
    "Google News – Top stories": "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en",
}


def local_news_url(loc: Location) -> str:
    place = f'"{loc.city}"' + (f" {loc.region}" if loc.region else "")
    cc = (loc.country_code or "US").upper()
    return _gnews(f"{place} when:3d", country=cc if cc in ("US", "GB", "CA", "AU", "IN", "IE", "NZ") else "US")


_TAGS = re.compile(r"<[^>]+>")


def parse_rss(data: bytes, limit: int = 25) -> list[NewsItem]:
    root = ET.fromstring(data)
    items = []
    for it in root.iter("item"):
        title = html.unescape(_TAGS.sub("", it.findtext("title") or "")).strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None and src_el.text else ""
        if not source and " - " in title:                 # Google News: "Headline - Publisher"
            title, source = title.rsplit(" - ", 1)
        elif source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        pub = None
        raw = it.findtext("pubDate")
        if raw:
            try:
                pub = parsedate_to_datetime(raw)
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pub = None
        if title and link:
            items.append(NewsItem(title, link, source, pub))
    items.sort(key=lambda n: n.published or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return items[:limit]


def news(url: str, default_source: str = "") -> list[NewsItem]:
    items = parse_rss(http_get(url))
    for n in items:
        if not n.source:
            n.source = default_source
    return items
