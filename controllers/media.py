"""미디어 재생 정보·제어.

1순위: Windows 미디어 세션(GlobalSystemMediaTransportControlsSessionManager, winrt 패키지)
       → 제목/아티스트/앱, 재생 상태, 이전·재생/일시정지·다음
폴백:  winrt가 없거나 활성 세션이 없으면 미디어 키(VK_MEDIA_*) 입력. 이때는 상태를 읽을 수 없다.

winrt 비동기 호출은 전용 스레드의 asyncio 루프에서 실행하고, /api/state는 캐시만 읽는다.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from typing import Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
ACTIONS = ("play_pause", "next", "prev")
VK = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1}  # VK_MEDIA_PLAY_PAUSE / NEXT_TRACK / PREV_TRACK
STATUS = {0: "closed", 1: "opened", 2: "changing", 3: "stopped", 4: "playing", 5: "paused"}


def send_media_key(action: str) -> None:
    import ctypes
    vk = VK[action]
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 1, 0)       # KEYEVENTF_EXTENDEDKEY
    user32.keybd_event(vk, 0, 1 | 2, 0)   # + KEYEVENTF_KEYUP


def _app_label(aumid: Optional[str]) -> Optional[str]:
    if not aumid:
        return None
    s = aumid.split("!")[-1]  # UWP: Package!App
    s = s.rsplit("\\", 1)[-1]
    if s.lower().endswith(".exe"):
        s = s[:-4]
    return s


def _empty(source: Optional[str], error: Optional[str] = None) -> dict:
    return {"available": source is not None, "source": source, "has_session": False, "title": None,
            "artist": None, "app": None, "status": None, "can_prev": source is not None,
            "can_next": source is not None, "can_play_pause": source is not None, "error": error}


class MockMedia:
    def __init__(self):
        self.tracks = [("Mock Song A", "Mock Artist"), ("Mock Song B", "Another Artist"), ("Mock Song C", "Band")]
        self.i, self.playing = 0, True
        self.last_action: Optional[str] = None

    def state(self) -> dict:
        t, a = self.tracks[self.i]
        return {"available": True, "source": "mock", "has_session": True, "title": t, "artist": a,
                "app": "MockPlayer", "status": "playing" if self.playing else "paused", "can_prev": True,
                "can_next": True, "can_play_pause": True, "error": None}

    def command(self, action: str) -> dict:
        self.last_action = action
        if action == "play_pause":
            self.playing = not self.playing
        elif action == "next":
            self.i = (self.i + 1) % len(self.tracks)
        elif action == "prev":
            self.i = (self.i - 1) % len(self.tracks)
        return {"ok": True, "method": "mock", **self.state()}


class WinrtMedia:
    """전용 스레드에서 asyncio 루프를 돌리며 세션 관리자를 재사용한다."""

    def __init__(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager  # noqa: F401
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="media", daemon=True)
        self._thread.start()
        self._mgr = None

    def _run(self, coro, timeout: float = 3.0):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _manager(self):
        if self._mgr is None:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
            self._mgr = await M.request_async()
        return self._mgr

    async def _read(self) -> dict:
        mgr = await self._manager()
        ses = mgr.get_current_session()
        if ses is None:
            return _empty("winrt")
        props = await ses.try_get_media_properties_async()
        info = ses.get_playback_info()
        ctl = info.controls
        return {"available": True, "source": "winrt", "has_session": True,
                "title": props.title or None, "artist": props.artist or None,
                "app": _app_label(ses.source_app_user_model_id),
                "status": STATUS.get(int(info.playback_status), None),
                "can_prev": bool(ctl.is_previous_enabled), "can_next": bool(ctl.is_next_enabled),
                "can_play_pause": bool(ctl.is_play_pause_toggle_enabled), "error": None}

    async def _cmd(self, action: str) -> Optional[bool]:
        mgr = await self._manager()
        ses = mgr.get_current_session()
        if ses is None:
            return None
        if action == "play_pause":
            return bool(await ses.try_toggle_play_pause_async())
        if action == "next":
            return bool(await ses.try_skip_next_async())
        return bool(await ses.try_skip_previous_async())

    def state(self) -> dict:
        return self._run(self._read())

    def command(self, action: str) -> Optional[bool]:
        return self._run(self._cmd(action))

    def close(self):
        self._loop.call_soon_threadsafe(self._loop.stop)


class MediaController:
    def __init__(self, mock: bool = False, refresh_s: float = 1.0):
        self.mock = mock
        self.refresh_s = refresh_s
        self._mock = MockMedia() if mock else None
        self._win: Optional[WinrtMedia] = None
        self._win_error: Optional[str] = None
        self._cache: Optional[dict] = None
        self._cache_at = 0.0
        self._refreshing = threading.Lock()
        self._gen = 0
        if not mock and IS_WINDOWS:
            try:
                self._win = WinrtMedia()
            except Exception as e:
                self._win_error = f"winrt 없음({type(e).__name__}) → 미디어 키로 제어"

    # ---- 상태 ----
    def _read(self) -> dict:
        if self._mock:
            return self._mock.state()
        if self._win:
            try:
                return self._win.state()
            except Exception as e:
                return _empty("media-key", f"미디어 세션 읽기 실패: {type(e).__name__}: {e}")
        if IS_WINDOWS:
            return _empty("media-key", self._win_error)
        return _empty(None, "Windows 전용")

    def _refresh(self):
        if not self._refreshing.acquire(blocking=False):
            return
        try:
            gen = self._gen
            data = self._read()
            if gen == self._gen:  # 그 사이 명령이 실행됐으면 오래된 결과는 버림
                self._cache, self._cache_at = data, time.monotonic()
        finally:
            self._refreshing.release()

    def start(self):
        if not self._mock:
            threading.Thread(target=self._refresh, name="media-refresh", daemon=True).start()

    def state(self) -> dict:
        if self._mock:
            return self._mock.state()
        if self._cache is None:
            t = threading.Thread(target=self._refresh, name="media-refresh", daemon=True)
            t.start()
            t.join(0.5)  # 첫 조회도 요청을 오래 붙잡지 않는다
        elif time.monotonic() - self._cache_at >= self.refresh_s and not self._refreshing.locked():
            threading.Thread(target=self._refresh, name="media-refresh", daemon=True).start()
        return dict(self._cache or _empty(None, "읽는 중"))

    # ---- 제어 ----
    def command(self, action: str) -> dict:
        if action not in ACTIONS:
            return {"ok": False, "error": f"알 수 없는 동작: {action}"}
        if self._mock:
            return self._mock.command(action)
        method = None
        if self._win:
            try:
                r = self._win.command(action)
                if r is not None:
                    method = "winrt" if r else None
            except Exception as e:
                log.warning("winrt media command failed: %s", e)
        if method is None:
            if not IS_WINDOWS:
                return {"ok": False, "error": "Windows 전용"}
            try:
                send_media_key(action)
                method = "media-key"
            except Exception as e:
                return {"ok": False, "error": f"미디어 키 전송 실패: {e}"}
        time.sleep(0.25)  # 플레이어가 상태를 반영할 시간
        self._gen += 1
        data = self._read()
        self._cache, self._cache_at = data, time.monotonic()
        return {"ok": True, "method": method, **data}

    def close(self):
        if self._win:
            self._win.close()
