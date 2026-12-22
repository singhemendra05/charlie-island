"""Weather: the one feature that uses the internet, off until you turn it on.
Open-Meteo: free, no account; only the city name and its coordinates are sent."""
import json
import logging
import threading
import urllib.parse
import urllib.request

from . import Provider

log = logging.getLogger("charlie.online")

# WMO weather codes -> (text, icon)
WMO = {0: ("Clear", "sun"), 1: ("Mostly clear", "sun"), 2: ("Partly cloudy", "cloud_sun"), 3: ("Cloudy", "cloud"),
       45: ("Fog", "fog"), 48: ("Fog", "fog"), 51: ("Light drizzle", "rain"), 53: ("Drizzle", "rain"),
       55: ("Heavy drizzle", "rain"), 56: ("Freezing drizzle", "rain"), 57: ("Freezing drizzle", "rain"),
       61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"), 66: ("Freezing rain", "rain"),
       67: ("Freezing rain", "rain"), 71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"),
       77: ("Snow grains", "snow"), 80: ("Showers", "rain"), 81: ("Showers", "rain"), 82: ("Heavy showers", "rain"),
       85: ("Snow showers", "snow"), 86: ("Snow showers", "snow"), 95: ("Thunderstorm", "storm"),
       96: ("Thunderstorm", "storm"), 99: ("Thunderstorm", "storm")}


def wmo(code):
    return WMO.get(int(code or 0), ("Weather", "cloud"))


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "CharlieIsland/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(1_000_000).decode("utf-8"))


class WeatherProvider(Provider):
    """Events: 'weather' {...}; 'error' {message}. Updates every 30 minutes."""
    name = "weather"
    INTERVAL = 1800

    def __init__(self, city, units="celsius"):
        self.city = city.strip()
        self.units = units
        self.place = None
        self._stop = threading.Event()
        self._now = threading.Event()

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._loop, name="weather", daemon=True).start()

    paused = False

    def command(self, action, **kw):
        if action == "pause":
            self.paused = bool(kw.get("on"))
            if self.paused:
                return
        if action == "configure":
            if kw.get("city", self.city).strip() != self.city:
                self.place = None
            self.city = kw.get("city", self.city).strip()
            self.units = kw.get("units", self.units)
        self._now.set()

    def _locate(self):
        q = urllib.parse.urlencode({"name": self.city, "count": 1, "format": "json"})
        res = _get("https://geocoding-api.open-meteo.com/v1/search?" + q).get("results") or []
        if not res:
            raise ValueError(f"City not found: {self.city}")
        r = res[0]
        return r["latitude"], r["longitude"], r.get("name", self.city)

    def fetch(self):
        if not self.place:
            self.place = self._locate()
        lat, lon, name = self.place
        q = urllib.parse.urlencode({
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
            "current": "temperature_2m,weather_code,is_day,precipitation",
            "hourly": "temperature_2m,weather_code,precipitation_probability",
            "daily": "temperature_2m_max,temperature_2m_min",
            "temperature_unit": "fahrenheit" if self.units == "fahrenheit" else "celsius"})
        d = _get("https://api.open-meteo.com/v1/forecast?" + q)
        cur = d["current"]
        now_iso = cur["time"][:13]
        hours = []
        h = d["hourly"]
        for i, t in enumerate(h["time"]):
            if t[:13] > now_iso and len(hours) < 6:
                hours.append({"hour": t[11:13], "temp": h["temperature_2m"][i], "code": h["weather_code"][i],
                              "pop": h["precipitation_probability"][i]})
        text, icon = wmo(cur["weather_code"])
        return {"city": name, "temp": cur["temperature_2m"], "code": cur["weather_code"], "text": text, "icon": icon,
                "is_day": bool(cur.get("is_day", 1)), "hi": d["daily"]["temperature_2m_max"][0],
                "lo": d["daily"]["temperature_2m_min"][0], "hours": hours,
                "rain": icon in ("rain", "storm") or (cur.get("precipitation") or 0) > 0,
                "unit": "F" if self.units == "fahrenheit" else "C"}

    def _loop(self):
        while not self._stop.is_set():
            if self.city and not self.paused:
                try:
                    self.emit("weather", self.fetch())
                except Exception as e:
                    log.info("weather failed: %s", e)
                    self.emit("error", {"message": str(e)})
            self._now.wait(self.INTERVAL)
            self._now.clear()

    def stop(self):
        self._stop.set()
        self._now.set()
