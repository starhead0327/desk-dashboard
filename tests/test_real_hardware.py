"""실기 테스트 — DASHBOARD_REAL_TESTS=1 일 때만 실행 (Windows).

- 볼륨: 원래 볼륨(정확한 스칼라 값)/음소거 상태를 저장하고 반드시 되돌린다.
- 종료: 이 테스트가 직접 띄운 notepad.exe만 종료한다. 기존에 떠 있던 notepad는 건드리지 않는다.
"""
import os
import subprocess
import sys
import time

import psutil
import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("DASHBOARD_REAL_TESTS") != "1",
    reason="실기 테스트는 Windows + DASHBOARD_REAL_TESTS=1 에서만",
)


def test_real_volume_roundtrip():
    from controllers.windows_audio import AudioController, PycawBackend
    a = AudioController(mock=False)
    st = a.get_state()
    if not st["available"]:
        a.close()
        pytest.skip(f"볼륨 백엔드 없음: {st['error']}")
    ev = None
    if st["backend"] == "pycaw":
        ev = a._call(lambda: (PycawBackend._endpoint().GetMasterVolumeLevelScalar(), PycawBackend._endpoint().GetMute()))
    orig = (st["level"], st["muted"])
    try:
        target = 30 if orig[0] != 30 else 40
        assert a.set_level(target)["level"] == target
        assert a.set_mute(not orig[1])["muted"] == (not orig[1])
        assert a.set_mute(None)["muted"] == orig[1]  # 토글로 원래대로
    finally:
        a.set_level(orig[0])
        a.set_mute(orig[1])
        if ev is not None:  # 반올림 오차 없이 정확한 원래 스칼라로 복원
            a._call(lambda: PycawBackend._endpoint().SetMasterVolumeLevelScalar(ev[0], None))
        final = a.get_state()
        a.close()
    assert (final["level"], final["muted"]) == orig


def _notepads():
    return {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "notepad.exe"}


def test_real_kill_own_notepad():
    from controllers.process_control import KillResult, ProcessController
    before = _notepads()
    t0 = time.time()
    subprocess.Popen([r"C:\Windows\System32\notepad.exe"])
    target = None
    for _ in range(50):  # Win11 메모장은 런처가 Store 앱 프로세스를 새로 띄운다
        time.sleep(0.2)
        cands = [p for p in psutil.process_iter(["name", "create_time"])
                 if (p.info["name"] or "").lower() == "notepad.exe" and p.pid not in before
                 and p.info["create_time"] >= t0 - 1]
        if cands:
            target = cands[0]
            break
    if target is None:
        pytest.skip("새 notepad 프로세스를 식별하지 못함(기존 창에 탭으로 열렸을 수 있음) → 종료하지 않음")
    pc = ProcessController()
    name = target.name()
    with pytest.raises(KillResult) as e:
        pc.kill(target.pid, name, confirm=False)
    assert e.value.status == 400
    res = pc.kill(target.pid, name, confirm=True)
    assert res["ok"] and res["terminated"]
    assert not psutil.pid_exists(target.pid)
    assert before <= _notepads()  # 기존 notepad는 그대로


# ---------------- v2 제어 (모두 원래 상태로 되돌린다) ----------------
def _com_defaults():
    """콘솔·멀티미디어 역할의 현재 기본 출력 장치 id."""
    import comtypes
    from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
    from pycaw.constants import CLSID_MMDeviceEnumerator
    comtypes.CoInitialize()
    en = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
    return {role: en.GetDefaultAudioEndpoint(0, role).GetId() for role in (0, 1)}  # eRender, eConsole/eMultimedia


def test_real_mic_mute_roundtrip():
    from controllers.windows_audio import AudioController
    a = AudioController(mock=False)
    try:
        st = a.snapshot()["mic"]
        if not st["available"]:
            pytest.skip(f"마이크 없음: {st['error']}")
        orig = st["muted"]
        try:
            assert a.set_mic_mute(not orig)["muted"] == (not orig)
            assert a.set_mic_mute(None)["muted"] == orig  # 토글로 원래대로
        finally:
            a.set_mic_mute(orig)
        assert a.get_state()["available"] and a.snapshot()["mic"]["muted"] == orig
    finally:
        a.close()


def test_real_output_switch_roundtrip():
    from concurrent.futures import ThreadPoolExecutor

    from controllers.windows_audio import AudioController
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities
    with ThreadPoolExecutor(1) as ex:
        orig = ex.submit(_com_defaults).result()
    a = AudioController(mock=False)
    try:
        out = a.snapshot()["outputs"]
        others = [d for d in out["devices"] if d["id"] != orig[1]]
        if not others:
            pytest.skip("전환할 다른 출력 장치 없음")
        try:
            r = a.set_output(others[0]["id"])
            assert r["available"] and r["default_id"] == others[0]["id"], r
        finally:
            def restore():
                import comtypes
                comtypes.CoInitialize()
                AudioUtilities.SetDefaultDevice(orig[0], roles=[ERole.eConsole])
                AudioUtilities.SetDefaultDevice(orig[1], roles=[ERole.eMultimedia])
            with ThreadPoolExecutor(1) as ex:
                ex.submit(restore).result()
        with ThreadPoolExecutor(1) as ex:
            assert ex.submit(_com_defaults).result() == orig
    finally:
        a.close()


def test_real_power_plans_read_and_reapply_active():
    """계획이 하나뿐인 PC도 있으므로, 현재 활성 계획을 다시 적용(변화 없음)해 경로만 검증한다."""
    from controllers.power import PowerController
    p = PowerController(mock=False)
    st = p.state()
    assert st["available"], st
    orig = st["active"]
    others = [x for x in st["plans"] if x["guid"] != orig]
    try:
        r = p.set_plan(orig)
        assert r["ok"] and r["active"] == orig
        if others:  # 다른 계획이 있으면 잠깐 전환했다가 되돌린다
            assert p.set_plan(others[0]["guid"])["active"] == others[0]["guid"]
    finally:
        p.set_plan(orig)
    assert p.state()["active"] == orig


def test_real_media_read_and_restore():
    """재생 중일 때만 일시정지→재개로 왕복한다. 멈춰 있으면 건드리지 않는다(갑자기 소리가 나지 않게)."""
    from controllers.media import MediaController
    m = MediaController(mock=False)
    try:
        st = m.state()
        assert st["source"] in ("winrt", "media-key")
        if st.get("status") != "playing":
            return
        try:
            assert m.command("play_pause")["ok"]
            time.sleep(0.5)
        finally:
            r = m.command("play_pause")
        assert r.get("status") == "playing"
    finally:
        m.close()
