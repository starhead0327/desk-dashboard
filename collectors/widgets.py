"""시계 아래 위젯: 날씨·일정 어댑터 (확장 슬롯, 기본 비활성).

- 키/주소가 없으면 None → UI가 카드를 숨긴다.
- 네트워크 호출은 전용 백그라운드 스레드에서만 하고 /api/state는 캐시만 읽는다.
- 비밀값은 .env(OPENWEATHER_API_KEY, DASHBOARD_CALENDAR_ICS_URL)에 두는 것을 권장한다.
  config.json의 widgets.*에 직접 넣어도 되지만 그 파일은 git에서 제외되어 있어야 한다.

날씨: OpenWeatherMap 현재 날씨 API (무료 키).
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
                         "calendar": CalendarAdapter(cfg.get("calendar") or {})}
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
