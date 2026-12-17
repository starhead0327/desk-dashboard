"""시스템 볼륨 제어. 폴백 순서: pycaw → nircmd → 오류 메시지(크래시 없음).

COM 객체는 스레드별 초기화가 필요하므로 모든 호출을 전용 단일 워커 스레드에서 실행한다.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


class AudioError(Exception):
    pass


def _com_init() -> None:
    try:
        import comtypes  # Windows 전용
        comtypes.CoInitialize()
    except Exception:
        pass


# ---------------- 백엔드 ----------------
class MockBackend:
    name = "mock"
    readable = True

    def __init__(self):
        self.level, self.muted = 42, False

    def get(self):
        return self.level, self.muted

    def set_level(self, level: int):
        self.level = level

    def set_mute(self, muted: bool):
        self.muted = muted


class PycawBackend:
    name = "pycaw"
    readable = True

    def __init__(self):
        if not IS_WINDOWS:
            raise AudioError("Windows 전용")
        from pycaw.pycaw import AudioUtilities  # noqa: F401  (임포트 가능 여부 확인)
        self._endpoint()  # 기본 출력 장치 확인

    @staticmethod
    def _endpoint():
        # 기본 장치가 바뀔 수 있으므로(헤드폰 연결 등) 매번 다시 얻는다.
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        dev = AudioUtilities.GetSpeakers()
        if dev is None:
            raise AudioError("기본 출력 장치 없음")
        ev = getattr(dev, "EndpointVolume", None)
        if ev is None:  # 구버전 pycaw: IMMDevice를 직접 Activate
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL
            iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            ev = cast(iface, POINTER(IAudioEndpointVolume))
        return ev

    def get(self):
        ev = self._endpoint()
        return int(round(ev.GetMasterVolumeLevelScalar() * 100)), bool(ev.GetMute())

    def set_level(self, level: int):
        self._endpoint().SetMasterVolumeLevelScalar(level / 100.0, None)

    def set_mute(self, muted: bool):
        self._endpoint().SetMute(1 if muted else 0, None)


class NircmdBackend:
    """nircmd는 현재 볼륨을 읽을 수 없어 마지막으로 설정한 값을 기억해 보여준다."""

    name = "nircmd"
    readable = False

    def __init__(self, path: Optional[str] = None):
        exe = path or shutil.which("nircmdc") or shutil.which("nircmd")
        if not exe:
            raise AudioError("nircmd 없음")
        self.exe = exe
        self.level: Optional[int] = None
        self.muted: Optional[bool] = None

    def _run(self, *args):
        r = subprocess.run([self.exe, *args], capture_output=True, timeout=5, creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0:
            raise AudioError(f"nircmd 실패({r.returncode})")

    def get(self):
        return self.level, self.muted

    def set_level(self, level: int):
        self._run("setsysvolume", str(int(65535 * level / 100)))
        self.level = level

    def set_mute(self, muted: bool):
        self._run("mutesysvolume", "1" if muted else "0")
        self.muted = muted


# ---------------- 컨트롤러 ----------------
class AudioController:
    def __init__(self, mock: bool = False, nircmd_path: Optional[str] = None):
        self.mock = mock
        self.nircmd_path = nircmd_path or None
        self._backend: Any = None
        self._errors: list[str] = []
        self._lock = threading.Lock()
        self._pool: Optional[ThreadPoolExecutor] = None
        self._pending = None

    def _executor(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audio", initializer=_com_init)
        return self._pool

    def _select_backend(self):
        if self._backend is not None:
            return self._backend
        if self.mock:
            self._backend = MockBackend()
            return self._backend
        errors = []
        for factory in (PycawBackend, lambda: NircmdBackend(self.nircmd_path)):
            try:
                self._backend = factory()
                log.info("audio backend: %s", self._backend.name)
                return self._backend
            except Exception as e:
                errors.append(f"{getattr(factory, 'name', 'nircmd')}: {e}")
        self._errors = errors
        raise AudioError("사용 가능한 볼륨 백엔드 없음 (" + "; ".join(errors) + ")")

    def _call(self, fn, timeout: float = 3.0):
        # COM 호출이 멈춰도 요청 스레드가 줄줄이 묶이지 않도록, 대기는 짧게 하고 밀린 작업이 있으면 즉시 실패한다.
        if not self._lock.acquire(timeout=timeout):
            raise AudioError("오디오 장치 응답 대기 중")
        try:
            if self._pending is not None and not self._pending.done():
                raise AudioError("오디오 장치가 응답하지 않습니다")
            self._pending = self._executor().submit(fn)
            return self._pending.result(timeout=timeout)
        finally:
            self._lock.release()

    def _state(self, extra_error: Optional[str] = None) -> dict:
        b = self._select_backend()
        level, muted = b.get()
        return {"available": True, "backend": b.name, "readable": b.readable,
                "level": level, "muted": muted, "error": extra_error}

    def _failsafe(self, op) -> dict:
        try:
            return self._call(op)
        except Exception as e:
            # pycaw가 런타임에 실패하면(장치 분리 등) 다음 호출에서 백엔드를 다시 고른다.
            if not self.mock:
                self._backend = None
            log.warning("audio error: %s", e)
            return {"available": False, "backend": None, "readable": False,
                    "level": None, "muted": None, "error": str(e)}

    def get_state(self) -> dict:
        return self._failsafe(self._state)

    def set_level(self, level: float) -> dict:
        lv = int(round(max(0.0, min(100.0, float(level)))))

        def op():
            b = self._select_backend()
            b.set_level(lv)
            return self._state()
        return self._failsafe(op)

    def set_mute(self, muted: Optional[bool] = None) -> dict:
        def op():
            b = self._select_backend()
            target = muted
            if target is None:  # 토글
                cur = b.get()[1]
                target = not bool(cur)
            b.set_mute(bool(target))
            return self._state()
        return self._failsafe(op)

    def close(self):
        if self._pool:
            self._pool.shutdown(wait=False)
            self._pool = None
