"""미디어 재생 정보·제어.

1순위: Windows 미디어 세션(GlobalSystemMediaTransportControlsSessionManager, winrt 패키지)
       → 제목/아티스트/앱, 재생 상태, 이전·재생/일시정지·다음
폴백:  winrt가 없거나 활성 세션이 없으면 미디어 키(VK_MEDIA_*) 입력. 이때는 상태를 읽을 수 없다.

winrt 비동기 호출은 전용 스레드의 asyncio 루프에서 실행하고, /api/state는 캐시만 읽는다.
앨범 커버(세션 썸네일)는 곡(앱·제목·아티스트)이 바뀔 때만 다시 읽어 메모리에 두고, 상태에는
그 버전(해시 앞부분)만 싣는다 → 화면은 /api/media/thumbnail?v=버전 으로 받는다.
"""
from __future__ import annotations

import asyncio
import hashlib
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
MAX_THUMB_BYTES = 4 * 1024 * 1024
THUMB_SETTLE_S = 8.0  # 곡이 바뀐 뒤 이 시간 동안은 매번 커버를 다시 읽는다(앱이 제목보다 커버를 늦게 바꿈)


def _thumb_version(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:10]


def mock_cover(i: int, size: int = 96) -> bytes:
    """mock 모드용 앨범 커버(곡마다 다른 색 그라데이션 PNG)."""
    from collectors.app_icons import png_encode
    base = [(66, 133, 244), (231, 102, 36), (0, 168, 136)][i % 3]
    px = bytearray()
    for y in range(size):
        for x in range(size):
            f = 0.45 + 0.55 * (x + y) / (2 * size)
            px += bytes((int(base[0] * f), int(base[1] * f), int(base[2] * f), 255))
    return png_encode(size, size, bytes(px))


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
            "can_next": source is not None, "can_play_pause": source is not None, "error": error, "thumb": None}


class MockMedia:
    def __init__(self):
        self.tracks = [("Mock Song A", "Mock Artist"), ("Mock Song B", "Another Artist"), ("Mock Song C", "Band")]
        self.i, self.playing = 0, True
        self.last_action: Optional[str] = None

        self._covers: dict[int, bytes] = {}

    def thumbnail(self) -> Optional[tuple[bytes, str]]:
        if self.i == 2:  # 세 번째 곡은 커버 없음 → 앱 아이콘 대체 화면 확인용
            return None
        if self.i not in self._covers:
            self._covers[self.i] = mock_cover(self.i)
        return self._covers[self.i], "image/png"

    def state(self) -> dict:
        t, a = self.tracks[self.i]
        th = self.thumbnail()
        return {"available": True, "source": "mock", "has_session": True, "title": t, "artist": a,
                "app": "MockPlayer", "status": "playing" if self.playing else "paused", "can_prev": True,
                "can_next": True, "can_play_pause": True, "error": None,
                "thumb": _thumb_version(th[0]) if th else None}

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
        self._thumb_sig: Optional[tuple] = None
        self._thumb: Optional[tuple[bytes, str]] = None
        self._thumb_settle_until = 0.0

    async def _read_thumb(self, props) -> Optional[tuple[bytes, str]]:
        ref = props.thumbnail
        if ref is None:
            return None
        from winrt.windows.storage.streams import DataReader
        stream = await ref.open_read_async()
        size = int(stream.size or 0)
        if not 0 < size <= MAX_THUMB_BYTES:
            return None
        reader = DataReader(stream.get_input_stream_at(0))
        n = int(await reader.load_async(size))
        buf = bytearray(n)
        reader.read_bytes(buf)
        return bytes(buf), (stream.content_type or "image/png").lower()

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
            self._thumb, self._thumb_sig = None, None
            return _empty("winrt")
        props = await ses.try_get_media_properties_async()
        info = ses.get_playback_info()
        ctl = info.controls
        app = _app_label(ses.source_app_user_model_id)
        sig = (app, props.title, props.artist)
        # 곡이 바뀐 직후 몇 초, 또는 아직 커버가 없을 때만 다시 읽는다.
        # Chrome·Spotify는 제목을 먼저 바꾸고 커버를 늦게 바꿔서, 바뀐 순간 읽은 그림은 이전 곡 것일 수 있다.
        now = time.monotonic()
        if sig != self._thumb_sig:
            self._thumb_sig, self._thumb_settle_until = sig, now + THUMB_SETTLE_S
        if self._thumb is None or now < self._thumb_settle_until:
            try:
                self._thumb = await self._read_thumb(props)
            except Exception as e:
                log.debug("썸네일 읽기 실패: %s", e)
                self._thumb = None
        return {"available": True, "source": "winrt", "has_session": True,
                "title": props.title or None, "artist": props.artist or None,
                "app": app,
                "status": STATUS.get(int(info.playback_status), None),
                "can_prev": bool(ctl.is_previous_enabled), "can_next": bool(ctl.is_next_enabled),
                "can_play_pause": bool(ctl.is_play_pause_toggle_enabled), "error": None,
                "thumb": _thumb_version(self._thumb[0]) if self._thumb else None}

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

    def thumbnail(self) -> Optional[tuple[bytes, str]]:
        return self._thumb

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

    def thumbnail(self) -> Optional[tuple[bytes, str]]:
        """(이미지 바이트, content-type) 또는 None. 상태를 읽을 때 함께 갱신된 값을 돌려준다."""
        if self._mock:
            return self._mock.thumbnail()
        return self._win.thumbnail() if self._win else None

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
