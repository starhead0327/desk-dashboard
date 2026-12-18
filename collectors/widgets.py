"""시계 아래 위젯: 날씨·일정 어댑터 (확장 슬롯, 기본 비활성).

- 키/주소가 없으면 None → UI가 카드를 숨긴다.
- 네트워크 호출은 전용 백그라운드 스레드에서만 하고 /api/state는 캐시만 읽는다.
- 비밀값은 .env(OPENWEATHER_API_KEY, DASHBOARD_CALENDAR_ICS_URL)에 두는 것을 권장한다.
  config.json의 widgets.*에 직접 넣어도 되지만 그 파일은 git에서 제외되어 있어야 한다.

날씨: OpenWeatherMap 현재 날씨 API (무료 키).
12시간 예보: Open-Meteo(키 없음). 위도·경도만 보낸다. widgets.forecast.lat/lon이 없으면 꺼진다.
일정: 캘린더의 비공개 iCal(ICS) 주소. 반복 일정(RRULE)은 펼치지 않고 첫 회차만 본다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

log = logging.getLogger(__name__)
UA = {"User-Agent": "desk-dashboard/2"}


def _get(url: str, timeout: float = 6.0) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (설정된 https 주소만)
        return r.read(2_000_000)


# ---------------- 날씨 ----------------
class WeatherAdapter:
    name = "openweathermap"

    def __init__(self, cfg: dict):
        self.key = (cfg.get("api_key") or os.environ.get("OPENWEATHER_API_KEY") or "").strip()
        self.city = (cfg.get("city") or "").strip()
        self.lat, self.lon = cfg.get("lat"), cfg.get("lon")
        self.interval_s = max(300.0, float(cfg.get("refresh_minutes", 15)) * 60)

    @property
    def configured(self) -> bool:
        return bool(self.key and (self.city or (self.lat is not None and self.lon is not None)))

    def fetch(self) -> dict:
        q: dict[str, Any] = {"appid": self.key, "units": "metric", "lang": "kr"}
        if self.lat is not None and self.lon is not None:
            q.update(lat=self.lat, lon=self.lon)
        else:
            q["q"] = self.city
        d = json.loads(_get("https://api.openweathermap.org/data/2.5/weather?" + urllib.parse.urlencode(q)))
        w = (d.get("weather") or [{}])[0]
        m = d.get("main") or {}
        return {"temp": m.get("temp"), "feels_like": m.get("feels_like"), "humidity": m.get("humidity"),
                "temp_min": m.get("temp_min"), "temp_max": m.get("temp_max"),
                "desc": w.get("description"), "icon": w.get("icon"), "main": w.get("main"),
                "city": d.get("name") or self.city or None}


# ---------------- 12시간 예보 (Open-Meteo, 키 없음) ----------------
# WMO 날씨 코드 → (한국어 설명, 아이콘 종류). 아이콘 그림은 화면(index.html)에서 그린다.
WMO = {
    0: ("맑음", "clear"), 1: ("대체로 맑음", "clear"), 2: ("구름 조금", "partly"), 3: ("흐림", "cloudy"),
    45: ("안개", "fog"), 48: ("안개", "fog"),
    51: ("이슬비", "drizzle"), 53: ("이슬비", "drizzle"), 55: ("이슬비", "drizzle"),
    56: ("어는 이슬비", "sleet"), 57: ("어는 이슬비", "sleet"),
    61: ("약한 비", "rain"), 63: ("비", "rain"), 65: ("강한 비", "rain"),
    66: ("어는 비", "sleet"), 67: ("어는 비", "sleet"),
    71: ("약한 눈", "snow"), 73: ("눈", "snow"), 75: ("강한 눈", "snow"), 77: ("싸락눈", "snow"),
    80: ("소나기", "rain"), 81: ("소나기", "rain"), 82: ("강한 소나기", "rain"),
    85: ("눈 소나기", "snow"), 86: ("강한 눈 소나기", "snow"),
    95: ("뇌우", "thunder"), 96: ("우박 동반 뇌우", "thunder"), 99: ("우박 동반 뇌우", "thunder"),
}


def wmo(code) -> tuple[str, str]:
    try:
        return WMO.get(int(code), ("알 수 없음", "cloudy"))
    except (TypeError, ValueError):
        return ("알 수 없음", "cloudy")


def parse_open_meteo(d: dict, now: Optional[datetime] = None, hours: int = 13) -> dict:
    """Open-Meteo 응답 → {current, hours[지금 시각부터 hours개], temp_min, temp_max}. 시각은 그 지역 시간."""
    h = d.get("hourly") or {}
    times = h.get("time") or []
    tz_off = int(d.get("utc_offset_seconds") or 0)
    now = now or datetime.now(timezone.utc)
    local_now = (now.astimezone(timezone.utc) + timedelta(seconds=tz_off)).replace(tzinfo=None)
    start = local_now.replace(minute=0, second=0, microsecond=0)

    def col(name, i):
        v = h.get(name) or []
        return v[i] if i < len(v) else None

    out = []
    for i, t in enumerate(times):
        try:
            ts = datetime.fromisoformat(t)
        except (TypeError, ValueError):
            continue
        if ts < start:
            continue
        desc, icon = wmo(col("weather_code", i))
        day = col("is_day", i)
        # ms: 그 시각의 절대 시각(UTC epoch ms). 태블릿 시간대와 예보 지역 시간대가 달라도 '지금 이후'를 바르게 고른다
        ms = int((ts - timedelta(seconds=tz_off)).replace(tzinfo=timezone.utc).timestamp() * 1000)
        out.append({"t": t, "ms": ms, "hour": ts.hour, "temp": col("temperature_2m", i),
                    "pop": col("precipitation_probability", i), "precip": col("precipitation", i),
                    "code": col("weather_code", i), "is_day": (6 <= ts.hour < 18) if day is None else bool(day),
                    "desc": desc, "icon": icon})
        if len(out) >= hours:
            break
    c = d.get("current") or {}
    cdesc, cicon = wmo(c.get("weather_code"))
    temps = [x["temp"] for x in out if isinstance(x["temp"], (int, float))]
    return {"current": {"temp": c.get("temperature_2m"), "feels_like": c.get("apparent_temperature"),
                        "humidity": c.get("relative_humidity_2m"), "code": c.get("weather_code"),
                        "is_day": bool(c.get("is_day", 1)), "desc": cdesc, "icon": cicon},
            "hours": out, "temp_min": min(temps) if temps else None, "temp_max": max(temps) if temps else None}


class ForecastAdapter:
    """Open-Meteo 시간별 예보. 보내는 값은 위도·경도뿐이다(키·계정 없음)."""
    name = "open-meteo"

    def __init__(self, cfg: dict):
        self.lat, self.lon = cfg.get("lat"), cfg.get("lon")
        self.place = (cfg.get("place") or "").strip() or None
        try:
            minutes = float(cfg.get("refresh_minutes") or 30)
        except (TypeError, ValueError):
            minutes = 30.0
        self.interval_s = max(600.0, minutes * 60)

    @property
    def configured(self) -> bool:
        try:
            return -90 <= float(self.lat) <= 90 and -180 <= float(self.lon) <= 180
        except (TypeError, ValueError):
            return False

    def fetch(self) -> dict:
        q = {"latitude": f"{float(self.lat):.4f}", "longitude": f"{float(self.lon):.4f}", "timezone": "auto",
             "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,is_day",
             "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code,is_day",
             "forecast_days": 2}
        d = json.loads(_get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)))
        # 30분마다 받으므로 몇 시간 넉넉히 받아 두고, 화면이 지금 시각부터 13칸(지금 + 12시간)을 잘라 쓴다
        return {"place": self.place, **parse_open_meteo(d, hours=16)}


def _mock_forecast() -> dict:
    now = datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)
    codes = [1, 1, 2, 3, 3, 61, 63, 61, 3, 2, 0, 0, 0]
    temps = [4.2, 4.6, 4.1, 3.3, 2.6, 2.1, 1.8, 1.5, 1.1, 0.6, 0.2, -0.3, -0.6]
    pops = [0, 5, 10, 20, 40, 70, 85, 60, 30, 10, 0, 0, 0]
    hours = []
    for i in range(13):
        t = now + timedelta(hours=i)
        desc, icon = wmo(codes[i])
        hours.append({"t": t.strftime("%Y-%m-%dT%H:00"), "ms": int(t.timestamp() * 1000), "hour": t.hour, "temp": temps[i], "pop": pops[i],
                      "precip": 0.6 if pops[i] >= 60 else 0.0, "code": codes[i], "is_day": 7 <= t.hour < 18,
                      "desc": desc, "icon": icon})
    return {"place": "Mock 시", "current": {"temp": 4.0, "feels_like": 1.2, "humidity": 55, "code": 1,
                                            "is_day": 7 <= now.hour < 18, "desc": "대체로 맑음", "icon": "clear"},
            "hours": hours, "temp_min": min(temps), "temp_max": max(temps)}


# ---------------- 일정(ICS) ----------------
def _ics_unescape(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            out.append(" " if nxt in "nN" else nxt)  # \n → 공백, \, \; \\ → 그 문자
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _ics_time(prop: str, value: str) -> tuple[Optional[datetime], bool]:
    """(local aware datetime, all_day). TZID는 로컬 시간으로 근사한다."""
    value = value.strip()
    try:
        if "VALUE=DATE" in prop.upper() or re.fullmatch(r"\d{8}", value):
            d = datetime.strptime(value[:8], "%Y%m%d")
            return d.astimezone(), True
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(), False
        return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").astimezone(), False
    except ValueError:
        return None, False


def parse_ics(text: str, now: Optional[datetime] = None, days: int = 2, limit: int = 5) -> list[dict]:
    now = now or datetime.now().astimezone()
    horizon = now + timedelta(days=days)
    text = re.sub(r"\r?\n[ \t]", "", text)  # 줄 접기 풀기
    events = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, flags=re.S):
        block = re.sub(r"BEGIN:VALARM.*?END:VALARM", "", block, flags=re.S)  # 알람의 SUMMARY 등은 제외
        props: dict[str, tuple[str, str]] = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            base = k.split(";", 1)[0].upper()
            props.setdefault(base, (k, v))
        if "DTSTART" not in props:
            continue
        start, all_day = _ics_time(*props["DTSTART"])
        if start is None:
            continue
        end = _ics_time(*props["DTEND"])[0] if "DTEND" in props else None
        end = end or (start + timedelta(days=1) if all_day else start)
        if end <= now or start >= horizon:
            continue
        if props.get("STATUS", ("", ""))[1].strip().upper() == "CANCELLED":
            continue
        events.append({"title": _ics_unescape(props.get("SUMMARY", ("", "(제목 없음)"))[1].strip()) or "(제목 없음)",
                       "start": start.isoformat(timespec="minutes"), "all_day": all_day,
                       "ongoing": start <= now})
    events.sort(key=lambda e: e["start"])
    return events[:limit]


class CalendarAdapter:
    name = "ics"

    def __init__(self, cfg: dict):
        self.url = (cfg.get("ics_url") or os.environ.get("DASHBOARD_CALENDAR_ICS_URL") or "").strip()
        self.days = int(cfg.get("days", 2))
        self.limit = int(cfg.get("limit", 4))
        self.interval_s = max(120.0, float(cfg.get("refresh_minutes", 10)) * 60)

    @property
    def configured(self) -> bool:
        return self.url.lower().startswith(("https://", "http://"))

    def fetch(self) -> dict:
        text = _get(self.url).decode("utf-8", "replace")
        return {"events": parse_ics(text, days=self.days, limit=self.limit)}


# ---------------- 서비스 ----------------
def _mock(kind: str) -> dict:
    now = datetime.now().astimezone()
    if kind == "forecast":
        return _mock_forecast()
    if kind == "weather":
        return {"temp": 3.4, "feels_like": 0.8, "humidity": 52, "temp_min": -1.0, "temp_max": 6.0,
                "desc": "맑음", "icon": "01d", "main": "Clear", "city": "Mock City"}
    base = now.replace(minute=0, second=0, microsecond=0)
    return {"events": [
        {"title": "팀 회의", "start": (base + timedelta(hours=1)).isoformat(timespec="minutes"), "all_day": False, "ongoing": False},
        {"title": "캡스톤 발표 준비", "start": (base + timedelta(hours=4)).isoformat(timespec="minutes"), "all_day": False, "ongoing": False},
        {"title": "마감일", "start": (now + timedelta(days=1)).date().isoformat() + "T00:00", "all_day": True, "ongoing": False},
    ]}


class WidgetService:
    def __init__(self, cfg: Optional[dict], mock: bool = False):
        cfg = cfg or {}
        self.mock = mock
        self.adapters = {"weather": WeatherAdapter(cfg.get("weather") or {}),
                         "calendar": CalendarAdapter(cfg.get("calendar") or {}),
                         "forecast": ForecastAdapter(cfg.get("forecast") or {})}
        self.enabled = {k: (mock or (bool((cfg.get(k) or {}).get("enabled", True)) and a.configured))
                        for k, a in self.adapters.items()}
        self._data: dict[str, Optional[dict]] = {k: None for k in self.adapters}
        self._next: dict[str, float] = {k: 0.0 for k in self.adapters}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self):
        if self.mock or not any(self.enabled.values()) or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="widgets", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            now = time.monotonic()
            for k, a in self.adapters.items():
                if self.enabled[k] and now >= self._next[k]:
                    self._refresh(k, a)
            self._stop.wait(5)

    def _refresh(self, k: str, a):
        try:
            data = {"available": True, "error": None, **a.fetch(),
                    "updated_at": datetime.now().astimezone().isoformat(timespec="seconds")}
            self._next[k] = time.monotonic() + a.interval_s
        except Exception as e:  # 키·주소는 로그에 남기지 않는다
            log.warning("widget %s 갱신 실패: %s", k, type(e).__name__)
            prev = self._data.get(k) or {}
            data = {**prev, "available": bool(prev.get("available")), "error": f"{type(e).__name__}"}
            self._next[k] = time.monotonic() + 120
        self._data[k] = data

    def get(self) -> dict:
        out: dict[str, Optional[dict]] = {}
        for k in self.adapters:
            if not self.enabled[k]:
                out[k] = None  # 설정 없음 → 카드 숨김
            elif self.mock:
                out[k] = {"available": True, "error": None, "source": "mock", **_mock(k)}
            else:
                out[k] = self._data.get(k) or {"available": False, "error": "불러오는 중"}
        return out
