"""빠른 실행 버튼. config.json의 quick_actions 항목 중 '내장 동작'에 연결된 것만 실행한다.

보안 원칙
- API는 항목 id만 받는다. 명령어·경로·인자는 API로 받지 않는다.
- config 항목도 셸 명령이 아니라 아래 BUILTINS의 이름(action)만 고를 수 있다.
  새 동작이 필요하면 이 파일의 BUILTINS에 코드로 추가한다(임의 실행 경로를 열지 않기 위해).

config 예:
    "quick_actions": [
      {"id": "lock", "label": "화면 잠금", "action": "lock_workstation"},
      {"id": "monitor_off", "label": "모니터 끄기", "action": "monitor_off"}
    ]
"""
from __future__ import annotations

import logging
import re
import sys
import time
from typing import Callable, Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


def _lock_workstation():
    import ctypes
    if not ctypes.windll.user32.LockWorkStation():
        raise OSError("LockWorkStation 실패")


def _monitor_off():
    import ctypes
    # SendMessage는 응답 없는 창이 있으면 멈출 수 있어 PostMessage로 보낸다.
    HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER = 0xFFFF, 0x0112, 0xF170
    ctypes.windll.user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


BUILTINS: dict[str, tuple[str, Callable[[], None]]] = {
    "lock_workstation": ("화면 잠금", _lock_workstation),
    "monitor_off": ("모니터 끄기", _monitor_off),
}

DEFAULT_QUICK_ACTIONS = [
    {"id": "lock", "label": "화면 잠금", "action": "lock_workstation"},
    {"id": "monitor_off", "label": "모니터 끄기", "action": "monitor_off"},
]


class QuickActions:
    def __init__(self, items: Optional[list] = None, mock: bool = False):
        self.mock = mock
        self.items: list[dict] = []
        self.errors: list[str] = []
        self.history: list[tuple[float, str]] = []  # mock/테스트용 실행 기록
        seen = set()
        for it in (DEFAULT_QUICK_ACTIONS if items is None else items):
            if not isinstance(it, dict):
                continue
            iid, action = str(it.get("id", "")).strip(), str(it.get("action", "")).strip()
            if not ID_RE.match(iid) or iid in seen:
                self.errors.append(f"잘못되었거나 중복된 id: {iid!r}")
                continue
            if action not in BUILTINS:
                self.errors.append(f"{iid}: 지원하지 않는 action {action!r} (내장 동작만 허용: {', '.join(BUILTINS)})")
                continue
            seen.add(iid)
            self.items.append({"id": iid, "label": str(it.get("label") or BUILTINS[action][0])[:20],
                               "action": action, "icon": str(it.get("icon") or action)[:24]})

    def list(self) -> list[dict]:
        return [{"id": i["id"], "label": i["label"], "icon": i["icon"]} for i in self.items]

    def run(self, item_id: str) -> dict:
        it = next((i for i in self.items if i["id"] == item_id), None)
        if it is None:
            return {"ok": False, "status": 404, "error": "등록되지 않은 빠른 실행 항목"}
        self.history.append((time.time(), it["id"]))
        if self.mock:
            return {"ok": True, "status": 200, "id": it["id"], "mock": True}
        if not IS_WINDOWS:
            return {"ok": False, "status": 503, "error": "Windows 전용"}
        try:
            BUILTINS[it["action"]][1]()
        except Exception as e:
            log.warning("quick action %s failed: %s", it["id"], e)
            return {"ok": False, "status": 503, "error": f"{type(e).__name__}: {e}"}
        return {"ok": True, "status": 200, "id": it["id"]}
