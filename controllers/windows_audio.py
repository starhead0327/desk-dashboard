"""시스템 볼륨·마이크 음소거·출력 장치 제어. 폴백 순서: pycaw → nircmd → 오류 메시지(크래시 없음).

COM 객체는 스레드별 초기화가 필요하므로 모든 호출을 전용 단일 워커 스레드에서 실행한다.
/api/state는 snapshot()의 캐시를 읽고, 캐시는 같은 워커 스레드가 백그라운드로 갱신한다
(장치 열거는 약 75ms, 기본 장치 조회는 약 16ms라 매 폴링마다 하면 응답이 느려진다).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
import time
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

    OUTPUTS = [{"id": "{0.0.0.mock}.{speakers}", "name": "스피커(Mock Audio)"},
               {"id": "{0.0.0.mock}.{headset}", "name": "헤드셋(Mock USB)"},
               {"id": "{0.0.0.mock}.{monitor}", "name": "모니터(Mock HDMI)"}]

    def __init__(self):
        self.level, self.muted = 42, False
        self.mic_muted = False
        self.default_out = self.OUTPUTS[0]["id"]

    def get(self):
        return self.level, self.muted

    def set_level(self, level: int):
        self.level = level

    def set_mute(self, muted: bool):
        self.muted = muted

    def get_mic(self) -> dict:
        return {"muted": self.mic_muted, "name": "마이크(Mock)", "level": 80}

    def set_mic_mute(self, muted: bool):
        self.mic_muted = muted

    def list_outputs(self) -> list[dict]:
        return [dict(d) for d in self.OUTPUTS]

    def default_output_id(self) -> Optional[str]:
        return self.default_out

    def set_default_output(self, dev_id: str):
        if dev_id not in {d["id"] for d in self.OUTPUTS}:
            raise AudioError("없는 출력 장치")
        self.default_out = dev_id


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
            from comtypes import CLSCTX_ALL
            iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            # ctypes.cast는 참조 카운트를 올리지 않아 같은 포인터를 두 번 Release → 크래시. QueryInterface를 쓴다.
            ev = iface.QueryInterface(IAudioEndpointVolume)
        return ev

    def get(self):
        ev = self._endpoint()
        return int(round(ev.GetMasterVolumeLevelScalar() * 100)), bool(ev.GetMute())

    def set_level(self, level: int):
        self._endpoint().SetMasterVolumeLevelScalar(level / 100.0, None)

    def set_mute(self, muted: bool):
        self._endpoint().SetMute(1 if muted else 0, None)

    # ---- 마이크(기본 녹음 장치) ----
    @staticmethod
    def _mic():
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        dev = AudioUtilities.GetMicrophone()  # IMMDevice (기본 녹음 장치)
        if dev is None:
            raise AudioError("기본 녹음 장치 없음")
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        # ctypes.cast 금지: AddRef 없이 포인터를 복제해 이중 Release(1초마다) → 접근 위반으로 서버가 죽었음
        return iface.QueryInterface(IAudioEndpointVolume), dev.GetId()

    def get_mic(self) -> dict:
        ev, dev_id = self._mic()
        return {"muted": bool(ev.GetMute()), "name": self._names.get(dev_id),
                "level": int(round(ev.GetMasterVolumeLevelScalar() * 100))}

    def set_mic_mute(self, muted: bool):
        self._mic()[0].SetMute(1 if muted else 0, None)

    # ---- 출력 장치 ----
    _names: dict = {}

    def _active(self, flow: str) -> list[dict]:
        from pycaw.constants import DEVICE_STATE, EDataFlow
        from pycaw.pycaw import AudioUtilities
        f = EDataFlow.eRender.value if flow == "render" else EDataFlow.eCapture.value
        out = []
        for d in AudioUtilities.GetAllDevices(f, DEVICE_STATE.ACTIVE.value):
            if d.id:
                out.append({"id": d.id, "name": d.FriendlyName or d.id})
        return out

    def list_outputs(self) -> list[dict]:
        outs = self._active("render")
        names = {d["id"]: d["name"] for d in outs}
        try:
            names.update({d["id"]: d["name"] for d in self._active("capture")})
        except Exception:
            pass
        type(self)._names = names  # 마이크 이름 표시에 재사용
        return outs

    def default_output_id(self) -> Optional[str]:
        from pycaw.pycaw import AudioUtilities
        dev = AudioUtilities.GetSpeakers()
        return getattr(dev, "id", None) if dev is not None else None

    def set_default_output(self, dev_id: str):
        from pycaw.constants import ERole
        from pycaw.pycaw import AudioUtilities
        if dev_id not in {d["id"] for d in self._active("render")}:  # 현재 활성 출력 장치만 허용
            raise AudioError("활성 출력 장치 목록에 없는 id")
        # Windows '기본 장치로 설정'과 같은 역할(콘솔·멀티미디어). 통신 기본 장치는 건드리지 않는다.
        AudioUtilities.SetDefaultDevice(dev_id, roles=[ERole.eConsole, ERole.eMultimedia])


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

    def get_mic(self) -> dict:
        raise AudioError("nircmd 백엔드는 마이크 상태를 읽을 수 없음")

    def set_mic_mute(self, muted: bool):
        raise AudioError("nircmd 백엔드는 마이크 제어 미지원")

    def list_outputs(self) -> list[dict]:
        raise AudioError("nircmd 백엔드는 출력 장치 목록 미지원")

    def default_output_id(self) -> Optional[str]:
        return None

    def set_default_output(self, dev_id: str):
        raise AudioError("nircmd 백엔드는 출력 장치 전환 미지원")


# ---------------- 컨트롤러 ----------------
class AudioController:
    def __init__(self, mock: bool = False, nircmd_path: Optional[str] = None,
                 refresh_s: float = 1.0, devices_refresh_s: float = 15.0):
        self.mock = mock
        self.nircmd_path = nircmd_path or None
        self.refresh_s = refresh_s
        self.devices_refresh_s = devices_refresh_s
        self._backend: Any = None
        self._errors: list[str] = []
        self._lock = threading.Lock()
        self._pool: Optional[ThreadPoolExecutor] = None
        self._pending = None
        self._bg = None                       # 백그라운드 캐시 갱신 future
        self._cache: Optional[dict] = None    # {"volume", "mic", "outputs"}
        self._cache_at = 0.0
        self._devices: Optional[list[dict]] = None
        self._devices_err: Optional[str] = None
        self._devices_at = 0.0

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
            # 단, 워커가 잠깐 바쁜 경우(대기 시간 초과)는 백엔드를 버리지 않는다.
            busy = isinstance(e, (AudioError, TimeoutError)) and ("대기" in str(e) or "응답하지" in str(e) or isinstance(e, TimeoutError))
            if not self.mock and not busy:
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
        st = self._failsafe(op)
        if st.get("available"):  # 실패 응답으로 캐시를 덮지 않는다(다음 갱신에서 실제 상태로)
            self._patch_cache("volume", st)
        return st

    def set_mute(self, muted: Optional[bool] = None) -> dict:
        def op():
            b = self._select_backend()
            target = muted
            if target is None:  # 토글
                cur = b.get()[1]
                target = not bool(cur)
            b.set_mute(bool(target))
            return self._state()
        st = self._failsafe(op)
        if st.get("available"):  # 실패 응답으로 캐시를 덮지 않는다(다음 갱신에서 실제 상태로)
            self._patch_cache("volume", st)
        return st

    # ---- 캐시 스냅샷 (/api/state 용) ----
    @staticmethod
    def _unavailable(err: str) -> dict:
        return {"available": False, "backend": None, "readable": False, "level": None, "muted": None, "error": err}

    def _collect(self) -> dict:
        """워커 스레드에서 실행: 볼륨·마이크·출력 장치 상태를 한 번에 읽는다."""
        try:
            vol = self._state()
        except Exception as e:
            if not self.mock:
                self._backend = None
            return {"volume": self._unavailable(str(e)),
                    "mic": {"available": False, "muted": None, "name": None, "level": None, "error": str(e)},
                    "outputs": {"available": False, "default_id": None, "devices": [], "error": str(e)}}
        b = self._backend
        try:
            mic = {"available": True, "error": None, **b.get_mic()}
        except Exception as e:
            mic = {"available": False, "muted": None, "name": None, "level": None, "error": str(e)}
        now = time.monotonic()
        if self._devices is None or now - self._devices_at >= self.devices_refresh_s:
            try:
                self._devices, self._devices_err = b.list_outputs(), None
            except Exception as e:
                self._devices, self._devices_err = [], str(e)
            self._devices_at = now
        try:
            default_id = b.default_output_id()
        except Exception:
            default_id = None
        outputs = {"available": bool(self._devices), "default_id": default_id,
                   "devices": [dict(d) for d in self._devices or []], "error": self._devices_err}
        return {"volume": vol, "mic": mic, "outputs": outputs}

    def _store(self, data: dict) -> dict:
        self._cache, self._cache_at = data, time.monotonic()
        return data

    def _bg_refresh(self):
        try:
            self._store(self._collect())
        except Exception:
            log.exception("audio cache refresh failed")

    def snapshot(self) -> dict:
        """마지막으로 읽은 오디오 상태. 오래됐으면 백그라운드 갱신을 걸고 즉시 돌려준다."""
        if self._cache is None:
            # 요청 스레드에서 COM을 기다리지 않는다: 워커가 수집해 캐시에 넣은 결과를 잠깐만 기다린다.
            bg = self.start()
            try:
                if bg is not None:
                    bg.result(timeout=0.8)
            except Exception:
                pass
            if self._cache is None:
                err = "오디오 장치 읽는 중"
                return {"volume": self._unavailable(err),
                        "mic": {"available": False, "muted": None, "name": None, "level": None, "error": err},
                        "outputs": {"available": False, "default_id": None, "devices": [], "error": err}}
        elif time.monotonic() - self._cache_at >= self.refresh_s and (self._bg is None or self._bg.done()):
            try:
                self._bg = self._executor().submit(self._bg_refresh)
            except RuntimeError:  # 종료 중
                pass
        return {k: (dict(v) if isinstance(v, dict) else v) for k, v in (self._cache or {}).items()}

    def start(self):
        """백그라운드 첫 수집(서버 시작 시 호출). 이미 진행 중이면 그 future를 돌려준다."""
        if self._bg is None or self._bg.done():
            try:
                self._bg = self._executor().submit(self._bg_refresh)
            except RuntimeError:
                return None
        return self._bg

    def _patch_cache(self, key: str, value: dict):
        if self._cache is not None:
            self._cache = {**self._cache, key: value}

    def set_mic_mute(self, muted: Optional[bool] = None) -> dict:
        def op():
            b = self._select_backend()
            target = muted
            if target is None:
                target = not bool(b.get_mic().get("muted"))
            b.set_mic_mute(bool(target))
            return {"available": True, "error": None, **b.get_mic()}
        try:
            st = self._call(op)
        except Exception as e:
            log.warning("mic error: %s", e)
            return {"available": False, "muted": None, "name": None, "level": None, "error": str(e)}
        self._patch_cache("mic", st)
        return st

    def set_output(self, dev_id: str) -> dict:
        def op():
            b = self._select_backend()
            b.set_default_output(dev_id)
            self._devices_at = 0.0  # 다음 수집 때 목록도 새로
            return self._collect()
        try:
            data = self._call(op, timeout=5.0)
        except Exception as e:
            log.warning("output switch error: %s", e)
            return {"available": False, "default_id": None, "devices": [], "error": str(e)}
        self._store(data)
        out = data["outputs"]
        if out.get("default_id") != dev_id:
            return {**out, "available": False, "error": out.get("error") or "기본 장치가 바뀌지 않았습니다"}
        return out

    def close(self):
        if self._pool:
            self._pool.shutdown(wait=False)
            self._pool = None
