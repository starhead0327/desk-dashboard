"""작업 표시줄 위젯(ai-usage-widget)이 남긴 usage.json을 읽어 AI 카드용으로 줄인다.

읽기 전용이다. 로그인·CLI 실행·스크래핑은 위젯이 하고, 대시보드는 위젯이 써 둔 파일만 읽는다.
파일 위치는 위젯과 같은 규칙을 따른다: AI_USAGE_WIDGET_DATA_DIR → %LOCALAPPDATA%\\ai-usage-widget.

화면 규칙은 위젯의 display/summary.py와 맞춘다.
- 리셋 시각이 지난 한도는 옛 사용률을 버린다(틀린 값이므로).
- 모델별 추가 한도(이름에 괄호, 예: "주간 한도 (Fable)")는 0%면 숨긴다.
- 파일 갱신이 15분 넘게 없으면 "갱신 지연"으로 표시한다.
- 위젯 settings.json에서 고른 서비스만, 고른 요금제 이름으로 보여 준다.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

WARNING_PCT = 70
SERVICE_IDS = ("claude", "chatgpt", "antigravity")  # 위젯 collector/config.py와 같게
DANGER_PCT = 90


def default_data_dir() -> Path:
    override = os.environ.get("AI_USAGE_WIDGET_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "ai-usage-widget"


def level_of(pct: Optional[float]) -> str:
    if pct is None:
        return "unknown"
    if pct >= DANGER_PCT:
        return "danger"
    return "warning" if pct >= WARNING_PCT else "normal"


def _time(v: Any) -> Optional[datetime]:
    if not isinstance(v, str) or not v:
        return None
    try:
        t = datetime.fromisoformat(v)
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def _pct(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return max(0.0, min(100.0, float(v)))


def _secs(delta: timedelta) -> int:
    return max(0, int(delta.total_seconds()))


def _limit(metric: dict, now: datetime) -> Optional[dict]:
    label = str(metric.get("label") or "한도")
    pct = _pct(metric.get("used_pct"))
    reset = _time(metric.get("resets_at"))
    # 위젯과 같은 순서: 리셋 판정을 먼저 하고, 모델별 추가 한도는 그 뒤에도 0%일 때만 숨긴다.
    if reset and reset <= now:
        pct, state, reset_in = None, "reset", None
    elif reset:
        state, reset_in = "ok", _secs(reset - now)
    else:
        state, reset_in = ("unused" if pct == 0 else "unknown"), None
    if "(" in label and pct == 0:
        return None
    return {"label": label, "group": metric.get("group") or None, "pct": pct,
            "level": level_of(pct), "state": state, "reset_in_s": reset_in}


def _settings(path: Path) -> tuple[Optional[set], dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, {}
    if not isinstance(data, dict):
        return None, {}
    services = data.get("services")
    plans = data.get("plans")
    # 위젯처럼 아는 서비스만 남기고, 하나도 없으면 "아직 고르지 않음"(전부 표시)으로 본다.
    chosen = {s for s in SERVICE_IDS if isinstance(services, list) and s in services} or None
    return chosen, ({str(k): str(v) for k, v in plans.items() if v} if isinstance(plans, dict) else {})


def summarize(report: dict, now: datetime, services: Optional[set] = None, plans: Optional[dict] = None,
              outdated_minutes: float = 15) -> dict:
    """위젯 usage.json 한 장 → 카드용 dict. 형식이 틀리면 예외를 던진다(호출자가 잡는다)."""
    plans = plans or {}
    updated = _time(report.get("updated_at"))
    out_services = []
    for p in report.get("providers") or []:
        if not isinstance(p, dict) or (services is not None and p.get("id") not in services):
            continue
        limits = [x for m in (p.get("metrics") or []) if isinstance(m, dict) for x in [_limit(m, now)] if x]
        fetched = _time(p.get("fetched_at"))
        out_services.append({
            "id": str(p.get("id") or ""),
            "name": str(p.get("name") or p.get("id") or "?"),
            "plan": plans.get(str(p.get("id"))) or p.get("plan") or None,
            "status": p.get("status") or "unknown",
            "error": p.get("error") or None,
            "age_s": _secs(now - fetched) if fetched else None,
            "limits": limits,
        })
    worst = max((l["pct"] for s in out_services for l in s["limits"] if l["pct"] is not None), default=None)
    return {
        "available": True,
        "updated_at": updated.isoformat() if updated else None,
        "age_s": _secs(now - updated) if updated else None,
        "outdated": (updated is None) or (now - updated > timedelta(minutes=outdated_minutes)),
        "worst_pct": worst,
        "worst_level": level_of(worst),
        "services": out_services,
    }


def _mock(now: datetime) -> dict:
    def iso(**kw):
        return (now + timedelta(**kw)).isoformat(timespec="seconds")
    return {
        "updated_at": iso(minutes=-2),
        "providers": [
            {"id": "claude", "name": "Claude", "status": "ok", "fetched_at": iso(minutes=-2), "plan": None, "error": None,
             "metrics": [{"label": "5시간 한도", "used_pct": 34.0, "resets_at": iso(hours=2, minutes=10)},
                         {"label": "주간 한도", "used_pct": 72.0, "resets_at": iso(days=3, hours=4)},
                         {"label": "주간 한도 (Fable)", "used_pct": 0.0, "resets_at": iso(days=3, hours=4)}]},
            {"id": "chatgpt", "name": "ChatGPT", "status": "ok", "fetched_at": iso(minutes=-2), "plan": "Pro", "error": None,
             "metrics": [{"label": "주간 한도", "used_pct": 18.0, "resets_at": iso(days=5, hours=1)}]},
            {"id": "antigravity", "name": "Antigravity", "status": "ok", "fetched_at": iso(minutes=-2), "plan": None, "error": None,
             "metrics": [{"label": "5시간 한도", "used_pct": 0.0, "resets_at": None, "group": "Claude·GPT"},
                         {"label": "주간 한도", "used_pct": 93.0, "resets_at": iso(days=1, hours=6), "group": "Claude·GPT"},
                         {"label": "주간 한도", "used_pct": 4.0, "resets_at": iso(days=1, hours=6), "group": "Gemini"}]},
        ],
    }


class WidgetUsage:
    """usage.json을 수정 시각이 바뀔 때만 다시 읽는다. get()은 예외를 내지 않는다."""

    def __init__(self, cfg: Optional[dict] = None, mock: bool = False, base_dir: Optional[Path] = None):
        cfg = cfg if isinstance(cfg, dict) else {}
        self.enabled = bool(cfg.get("enabled", True))
        p = cfg.get("path")
        path = Path(str(p)) if p else default_data_dir() / "usage.json"
        if not path.is_absolute() and base_dir is not None:  # 다른 설정 경로처럼 프로젝트 폴더 기준
            path = base_dir / path
        self.path = path
        try:
            self.outdated_minutes = float(cfg.get("outdated_minutes") or 15)
        except (TypeError, ValueError):
            self.outdated_minutes = 15.0
        self.mock = mock
        self._lock = threading.Lock()
        self._key: Optional[tuple] = None
        self._raw: Optional[dict] = None
        self._services: Optional[set] = None
        self._plans: dict = {}

    def _stamp(self, p: Path) -> Optional[tuple]:
        try:
            st = p.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _load(self) -> None:
        settings = self.path.with_name("settings.json")
        key = (self._stamp(self.path), self._stamp(settings))
        if key == self._key and self._raw is not None:
            return
        raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("usage.json 형식이 아님")
        self._raw = raw
        self._services, self._plans = _settings(settings)
        self._key = key

    def get(self, now: Optional[datetime] = None) -> dict:
        now = now or datetime.now().astimezone()
        if self.mock:
            return {**summarize(_mock(now), now), "source": "mock"}
        if not self.enabled:
            return {"available": False, "reason": "disabled"}
        with self._lock:
            try:
                if not self.path.exists():
                    self._raw, self._key = None, None
                    return {"available": False, "reason": "not_installed"}
                self._load()
                return {**summarize(self._raw, now, self._services, self._plans, self.outdated_minutes),
                        "source": "ai-usage-widget"}
            except Exception as e:  # 깨진 파일, 쓰는 중 읽기 등: 카드만 "읽기 실패"로
                if self._raw is not None:  # 마지막으로 읽은 값이 있으면 그것으로 계속 보여 준다
                    try:
                        return {**summarize(self._raw, now, self._services, self._plans, self.outdated_minutes),
                                "source": "ai-usage-widget", "error": f"{type(e).__name__}"}
                    except Exception:
                        pass
                return {"available": False, "reason": "read_error", "error": f"{type(e).__name__}: {e}"}
