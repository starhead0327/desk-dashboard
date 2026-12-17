"""전원 계획 전환. `powercfg /list`에 이미 있는 계획 사이의 전환(/setactive)만 한다.
새 계획 생성·삭제·수정, 세부 설정 변경은 구현하지 않는다."""
from __future__ import annotations

import logging
import re
import subprocess
import sys
import threading
import time
from typing import Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
LINE_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s*\((.*?)\)\s*(\*)?")


def parse_powercfg_list(text: str) -> list[dict]:
    plans = []
    for line in text.splitlines():
        m = LINE_RE.search(line)
        if m:
            plans.append({"guid": m.group(1).lower(), "name": m.group(2).strip() or m.group(1),
                          "active": bool(m.group(3))})
    return plans


def _powercfg(*args: str) -> str:
    r = subprocess.run(["powercfg", *args], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
    out = r.stdout.decode("oem", "replace") if IS_WINDOWS else r.stdout.decode(errors="replace")
    if r.returncode != 0:
        err = r.stderr.decode("oem", "replace").strip() if IS_WINDOWS else ""
        raise OSError(f"powercfg 실패({r.returncode}) {err}".strip())
    return out


class MockPower:
    def __init__(self):
        self.plans = [{"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "균형 조정", "active": True},
                      {"guid": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "name": "고성능", "active": False},
                      {"guid": "a1841308-3541-4fab-bc81-f71556f20b4a", "name": "절전", "active": False}]

    def list(self) -> list[dict]:
        return [dict(p) for p in self.plans]

    def set_active(self, guid: str):
        for p in self.plans:
            p["active"] = p["guid"] == guid


class WindowsPower:
    def list(self) -> list[dict]:
        return parse_powercfg_list(_powercfg("/list"))

    def set_active(self, guid: str):
        _powercfg("/setactive", guid)


class PowerController:
    def __init__(self, mock: bool = False, refresh_s: float = 20.0):
        self.mock = mock
        self.refresh_s = refresh_s
        self._impl = MockPower() if mock else (WindowsPower() if IS_WINDOWS else None)
        self._cache: Optional[dict] = None
        self._cache_at = 0.0
        self._busy = threading.Lock()
        self._gen = 0  # set_plan이 저장할 때마다 증가 → 그 전에 시작한 백그라운드 조회 결과는 버린다

    def _read(self) -> dict:
        if self._impl is None:
            return {"available": False, "plans": [], "active": None, "error": "Windows 전용"}
        try:
            plans = self._impl.list()
        except Exception as e:
            return {"available": False, "plans": [], "active": None, "error": f"{type(e).__name__}: {e}"}
        active = next((p["guid"] for p in plans if p["active"]), None)
        return {"available": bool(plans), "plans": plans, "active": active, "error": None if plans else "전원 계획 없음"}

    def _refresh(self):
        if not self._busy.acquire(blocking=False):
            return
        try:
            gen = self._gen
            data = self._read()
            if gen == self._gen:
                self._cache, self._cache_at = data, time.monotonic()
        finally:
            self._busy.release()

    def start(self):
        """서버 시작 시 미리 읽어 둔다(첫 /api/state가 powercfg를 기다리지 않게)."""
        threading.Thread(target=self._refresh, name="power-refresh", daemon=True).start()

    def state(self) -> dict:
        """캐시를 돌려준다(powercfg 실행은 약 50ms라 백그라운드로 갱신)."""
        if self._cache is None:
            t = threading.Thread(target=self._refresh, name="power-refresh", daemon=True)
            t.start()
            t.join(0.5)
        elif time.monotonic() - self._cache_at >= self.refresh_s and not self._busy.locked():
            threading.Thread(target=self._refresh, name="power-refresh", daemon=True).start()
        c = self._cache or {"available": False, "plans": [], "active": None, "error": "읽는 중"}
        return {**c, "plans": [dict(p) for p in c["plans"]]}

    def set_plan(self, guid: str) -> dict:
        guid = (guid or "").strip().lower()
        if not GUID_RE.match(guid):
            return {"ok": False, "status": 400, "error": "GUID 형식이 아닙니다"}
        if self._impl is None:
            return {"ok": False, "status": 503, "error": "Windows 전용"}
        cur = self._read()  # 최신 목록으로 검증: 목록에 있는 계획만 전환
        if not cur["available"] and cur.get("error") != "전원 계획 없음":
            return {"ok": False, "status": 503, "error": cur.get("error") or "전원 계획을 읽지 못했습니다"}
        if guid not in {p["guid"] for p in cur["plans"]}:
            return {"ok": False, "status": 404, "error": "powercfg /list 에 없는 전원 계획"}
        try:
            self._impl.set_active(guid)
        except Exception as e:
            return {"ok": False, "status": 503, "error": f"{type(e).__name__}: {e}"}
        self._gen += 1
        self._cache, self._cache_at = self._read(), time.monotonic()
        ok = self._cache.get("active") == guid
        return {"ok": ok, "status": 200 if ok else 503, **self._cache,
                **({} if ok else {"error": "전환 후에도 활성 계획이 바뀌지 않았습니다"})}
