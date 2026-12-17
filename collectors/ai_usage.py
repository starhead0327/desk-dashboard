"""AI 사용량(세션/주간 한도) 수집기.

어댑터 구조:
    UsageAdapter.fetch() -> 원본 dict  (아래 형식)
    AiUsageService.get() -> 정규화된 dict (UI가 그대로 사용)

원본 형식(ai_usage.example.json 참고). 각 미터는 used/limit 또는 percent 중 하나만 있어도 된다.
    {
      "provider": "Claude", "plan": "Max", "updated_at": "ISO8601",
      "session": {"used": 37, "limit": 100, "resets_at": "ISO8601"},
      "weekly":  {"percent": 58, "resets_at": "ISO8601"}
    }

실데이터 연결: UsageAdapter를 상속해 fetch()를 구현하고 register_adapter("이름", 클래스)로 등록한 뒤
config.json의 ai_usage.adapter 를 그 이름으로 바꾸면 된다.
"""
from __future__ import annotations

import json
import logging
import math
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

METERS = (("session", "세션"), ("weekly", "주간"))


class UsageAdapter(ABC):
    name = "base"

    def __init__(self, cfg: dict, base_dir: Path):
        self.cfg = cfg
        self.base_dir = base_dir

    @abstractmethod
    def fetch(self) -> dict:
        """원본 형식 dict를 돌려준다. 실패 시 예외를 던진다."""


class SampleAdapter(UsageAdapter):
    """데이터가 없을 때 쓰는 샘플. 시간에 따라 천천히 변한다."""

    name = "sample"

    def fetch(self) -> dict:
        now = datetime.now(timezone.utc).astimezone()
        # 세션: 5시간 창, 주간: 7일 창이라고 가정
        sess_start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=now.hour % 5)
        sess_reset = sess_start + timedelta(hours=5)
        sess_frac = (now - sess_start).total_seconds() / (5 * 3600)
        week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        week_reset = week_start + timedelta(days=7)
        week_frac = (now - week_start).total_seconds() / (7 * 86400)
        wobble = 4 * math.sin(time.time() / 90)
        return {
            "provider": "Claude",
            "plan": "샘플",
            "updated_at": now.isoformat(timespec="seconds"),
            "session": {"percent": max(0.0, min(100.0, sess_frac * 70 + 8 + wobble)), "resets_at": sess_reset.isoformat(timespec="seconds")},
            "weekly": {"percent": max(0.0, min(100.0, week_frac * 85 + 5)), "resets_at": week_reset.isoformat(timespec="seconds")},
        }


class JsonFileAdapter(UsageAdapter):
    """로컬 JSON 파일을 읽는다. 다른 스크립트/도구가 이 파일을 갱신하는 방식으로 실데이터를 연결한다."""

    name = "file"

    def __init__(self, cfg: dict, base_dir: Path):
        super().__init__(cfg, base_dir)
        p = Path(cfg.get("path") or "ai_usage.json")
        self.path = p if p.is_absolute() else base_dir / p
        self._cache: Optional[tuple[float, dict]] = None

    def fetch(self) -> dict:
        if not self.path.exists():
            raise FileNotFoundError(f"{self.path.name} 없음")
        mtime = self.path.stat().st_mtime
        if self._cache and self._cache[0] == mtime:
            return self._cache[1]
        try:
            with self.path.open(encoding="utf-8-sig") as f:
                data = json.load(f)
        except ValueError:
            if self._cache:  # 다른 프로그램이 쓰는 중에 읽은 경우: 직전 값을 유지
                return self._cache[1]
            raise
        if not isinstance(data, dict):
            raise ValueError("JSON 최상위가 객체가 아님")
        self._cache = (mtime, data)
        return data


ADAPTERS: dict[str, type[UsageAdapter]] = {
    SampleAdapter.name: SampleAdapter,
    JsonFileAdapter.name: JsonFileAdapter,
}


def register_adapter(name: str, cls: type[UsageAdapter]) -> None:
    ADAPTERS[name] = cls


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _parse_time(v: Any) -> Optional[datetime]:
    if not isinstance(v, str) or not v:
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.astimezone()
    except ValueError:
        return None


def normalize(raw: dict, stale_after_minutes: Optional[float] = None) -> dict:
    out: dict[str, Any] = {
        "provider": raw.get("provider") or "AI",
        "plan": raw.get("plan"),
        "updated_at": raw.get("updated_at"),
        "stale": False,
    }
    for key, label in METERS:
        m = raw.get(key)
        if not isinstance(m, dict):
            out[key] = None
            continue
        used, limit, pct = _num(m.get("used")), _num(m.get("limit")), _num(m.get("percent"))
        if pct is None and used is not None and limit:
            pct = used / limit * 100
        out[key] = {
            "label": m.get("label") or label,
            "used": used,
            "limit": limit,
            "unit": m.get("unit"),
            "percent": None if pct is None else round(max(0.0, min(100.0, pct)), 1),
            "resets_at": m.get("resets_at"),
        }
    upd = _parse_time(raw.get("updated_at"))
    if upd and stale_after_minutes:
        out["stale"] = (datetime.now(timezone.utc) - upd) > timedelta(minutes=stale_after_minutes)
    return out


class AiUsageService:
    def __init__(self, cfg: dict, base_dir: Path, mock: bool = False):
        self.cfg = cfg or {}
        self.base_dir = base_dir
        name = "sample" if mock else self.cfg.get("adapter", "file")
        cls = ADAPTERS.get(name)
        self.config_error = None if cls else f"알 수 없는 어댑터: {name}"
        self.adapter: UsageAdapter = (cls or SampleAdapter)(self.cfg, base_dir)
        self.mock = mock
        self.sample = SampleAdapter(self.cfg, base_dir)

    def get(self) -> dict:
        stale = self.cfg.get("stale_after_minutes")
        error = self.config_error
        source = "mock" if self.mock else self.adapter.name
        try:
            data = normalize(self.adapter.fetch(), stale)
        except Exception as e:  # 파일 부재/파싱 오류 등
            error = f"{type(e).__name__}: {e}"
            if not self.cfg.get("fallback_to_sample", True):
                return {"available": False, "source": source, "error": error}
            data = normalize(self.sample.fetch())
            source = "sample"
        data.update({"available": True, "source": source, "error": error})
        return data


# ============================================================
# 서비스별 확장 슬롯 (기본 비활성)
# ============================================================
# 모든 서비스가 같은 인터페이스(UsageAdapter.fetch → 원본 형식 dict)를 쓰고, 값은 로컬 JSON 파일에서만 읽는다.
# 외부 서비스 로그인·스크래핑은 하지 않는다. 파일은 사용자가 직접 쓰거나 다른 도구가 갱신한다.
PROVIDERS: dict[str, dict[str, str]] = {
    "claude": {"label": "Claude", "path": "ai_usage_claude.json"},
    "chatgpt": {"label": "ChatGPT", "path": "ai_usage_chatgpt.json"},
    "gemini": {"label": "Gemini", "path": "ai_usage_gemini.json"},
    "antigravity": {"label": "Antigravity", "path": "ai_usage_antigravity.json"},
}


class ProviderFileAdapter(JsonFileAdapter):
    """서비스 하나의 사용량 파일. 파일에 provider가 없으면 서비스 이름을 채운다."""

    def __init__(self, key: str, cfg: dict, base_dir: Path):
        meta = PROVIDERS.get(key, {"label": key, "path": f"ai_usage_{key}.json"})
        super().__init__({"path": cfg.get("path") or meta["path"]}, base_dir)
        self.name = key
        self.label = cfg.get("label") or meta["label"]

    def fetch(self) -> dict:
        data = dict(super().fetch())
        data.setdefault("provider", self.label)
        return data


class AiProviders:
    """config.ai_usage.providers 중 enabled인 서비스만 읽는다. mock 모드는 네 서비스 모두 샘플로 보여준다."""

    def __init__(self, cfg: Optional[dict], base_dir: Path, mock: bool = False, stale_after_minutes: Optional[float] = None):
        self.mock = mock
        self.stale = stale_after_minutes
        cfg = cfg or {}
        keys = list(PROVIDERS) if mock else [k for k, v in cfg.items() if isinstance(v, dict) and v.get("enabled")]
        self.adapters = [ProviderFileAdapter(k, cfg.get(k) or {}, base_dir) for k in keys]

    def _sample(self, i: int, label: str) -> dict:
        raw = SampleAdapter({}, Path(".")).fetch()
        for k, off in (("session", 17 * i), ("weekly", 11 * i)):
            raw[k]["percent"] = (raw[k]["percent"] + off) % 100
        raw.update(provider=label, plan="샘플")
        return raw

    def get(self) -> list[dict]:
        out = []
        for i, a in enumerate(self.adapters):
            try:
                raw = self._sample(i, a.label) if self.mock else a.fetch()
                d = normalize(raw, self.stale)
                d.update(id=a.name, available=True, source="mock" if self.mock else "file", error=None)
            except Exception as e:
                d = {"id": a.name, "provider": a.label, "available": False, "source": "file",
                     "error": f"{type(e).__name__}: {e}"}
            out.append(d)
        return out
