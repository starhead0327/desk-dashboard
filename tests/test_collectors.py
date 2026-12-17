"""하드웨어 없이도 도는 수집기/폴백 테스트 (OS 무관)."""
import sys

import pytest

from collectors import system_stats as ss
from controllers import windows_audio as wa
from controllers.process_control import ProcessController


def test_parse_nvidia_smi_with_na():
    out = ss.parse_nvidia_smi("0, NVIDIA GeForce RTX 5060 Laptop GPU, 21, 54, 1109, 8151, 16.32, [N/A], 2100\n"
                              "1, Old GPU, [Not Supported], N/A, 10, 20, [N/A], 30, 300\n")
    assert out[0]["usage"] == 21 and out[0]["temp"] == 54 and out[0]["fan_pct"] is None and out[0]["power_w"] == 16.3
    assert out[1]["usage"] is None and out[1]["temp"] is None and out[1]["fan_pct"] == 30


def test_nvidia_smi_absent(monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda *_: None)
    assert ss.query_nvidia_smi() is None


def test_pick_temps_prefers_package():
    sensors = [
        {"Name": "Core #1", "Parent": "/amdcpu/0", "Value": 61.0},
        {"Name": "Core (Tctl/Tdie)", "Parent": "/amdcpu/0", "Value": 66.5},
        {"Name": "GPU Core", "Parent": "/gpu-nvidia/0", "Value": 55.0},
        {"Name": "GPU Hot Spot", "Parent": "/gpu-nvidia/0", "Value": 70.0},
        {"Name": "GPU Core", "Parent": "/gpu-amd/0", "Value": 49.0},
        {"Name": "Temperature", "Parent": "/nvme/0", "Value": 40.0},
        {"Name": "bogus", "Parent": "/amdcpu/0", "Value": None},
    ]
    t = ss.pick_temps(sensors)
    assert t["cpu"] == 66.5 and t["gpu"] == {"nvidia": 55.0, "amd": 49.0}
    assert ss.pick_temps([{"Name": "CPU Core #1", "Parent": "/intelcpu/0", "Value": 50}])["cpu"] == 50


def test_temperature_provider_without_wmi(monkeypatch):
    monkeypatch.setitem(sys.modules, "wmi", None)  # import wmi → ImportError
    monkeypatch.setattr(ss, "IS_WINDOWS", True)
    t = ss.TemperatureProvider(retry_s=0).read()
    assert t["cpu"] is None and t["source"] is None and t["error"]


def test_aggregate_engine_util():
    vals = {
        "pid_1_luid_0x00000000_0x0001471C_phys_0_eng_0_engtype_3D": 30.0,
        "pid_2_luid_0x00000000_0x0001471C_phys_0_eng_0_engtype_3D": 25.0,
        "pid_2_luid_0x00000000_0x0001471C_phys_0_eng_5_engtype_VideoDecode": 70.0,
        "pid_3_luid_0x00000000_0x00015DE3_phys_0_eng_0_engtype_3D": 4.2,
        "garbage": 99,
    }
    u = ss.aggregate_engine_util(vals)
    assert u == {"luid_0x00000000_0x0001471c": 70.0, "luid_0x00000000_0x00015de3": 4.2}


def test_gpu_collector_survives_failures(monkeypatch):
    def boom(*_):
        raise RuntimeError("nvidia-smi 깨짐")
    monkeypatch.setattr(ss, "query_nvidia_smi", boom)
    g = ss.GpuCollector({"nvidia_smi": True, "windows_counters": False})
    assert g.read() == [] and "nvidia-smi" in g.errors


def test_real_sampler_with_everything_broken(monkeypatch):
    monkeypatch.setattr(ss, "read_cpu", lambda *_: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(ss.GpuCollector, "read", lambda *_: (_ for _ in ()).throw(RuntimeError("y")))
    monkeypatch.setattr(ss.TemperatureProvider, "read", lambda *_: (_ for _ in ()).throw(RuntimeError("z")))
    s = ss.SystemSampler({"process": {"top_n": 5}}, mock=False)
    snap = s.snapshot()
    assert snap["cpu"] is None and snap["gpu"] == []
    assert {"cpu", "gpu", "temps"} <= snap["errors"].keys()
    assert snap["ram"]["total_gb"] > 0  # 나머지는 정상
    assert len(snap["processes"]) <= 5


def test_process_sampler_reads_processes():
    ps = ss.ProcessSampler()
    ps.sample()
    rows = ps.sample()
    assert rows and all({"pid", "name", "cpu", "mem_mb"} <= r.keys() for r in rows)
    assert all(0 <= r["cpu"] <= 100 for r in rows)


def test_process_sampler_psutil_fallback():
    ps = ss.ProcessSampler()
    ps._nt_ok = False
    rows = ps.sample()
    assert rows and rows[0]["pid"] != 0


def test_block_reason_is_case_insensitive():
    pc = ProcessController()
    for n in ("SVCHOST.EXE", "Explorer.exe", "System", "Idle", "csrss.exe", "winlogon.exe", "smss.exe"):
        assert pc.block_reason(99999, n), n
    assert pc.block_reason(99999, "notepad.exe") is None
    import os
    assert pc.block_reason(os.getpid(), "anything")


def test_audio_without_any_backend(monkeypatch):
    def fail(*_a, **_k):
        raise wa.AudioError("없음")
    monkeypatch.setattr(wa.PycawBackend, "__init__", fail)
    monkeypatch.setattr(wa.NircmdBackend, "__init__", fail)
    a = wa.AudioController(mock=False)
    try:
        st = a.get_state()
        assert st["available"] is False and "볼륨 백엔드 없음" in st["error"]
        assert a.set_level(50)["available"] is False
        assert a.set_mute(True)["available"] is False
    finally:
        a.close()


def test_nircmd_backend_remembers_last_value(monkeypatch, tmp_path):
    calls = []
    b = wa.NircmdBackend(path=str(tmp_path / "nircmd.exe"))
    monkeypatch.setattr(b, "_run", lambda *args: calls.append(args))
    assert b.get() == (None, None)
    b.set_level(50)
    b.set_mute(True)
    assert calls == [("setsysvolume", "32767"), ("mutesysvolume", "1")] and b.get() == (50, True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 전용")
def test_dxgi_lists_adapters():
    names = [a["name"] for a in ss.dxgi_adapters()]
    assert names  # 최소 Microsoft Basic Render Driver


def test_snapshot_does_not_collect_on_request_thread_when_running(monkeypatch):
    """샘플러 스레드가 돌고 있으면 요청 스레드는 수집하지 않고 기다리기만 한다(COM 객체 스레드 안전)."""
    import threading
    s = ss.SystemSampler({}, mock=True)
    callers = []
    orig = s._sample_once
    monkeypatch.setattr(s, "_sample_once", lambda: (callers.append(threading.current_thread().name), orig())[1])
    s.start()
    try:
        snap = s.snapshot()
        s.request_refresh(drop_pid=snap["processes"][0]["pid"])
        assert snap["cpu"] is not None
        assert set(callers) == {"sampler"}
    finally:
        s.stop()


def test_sampler_loop_survives_exceptions(monkeypatch):
    import time as _t
    s = ss.SystemSampler({"sampler": {"fast_interval_s": 0.05}}, mock=True)
    n = {"c": 0}

    def flaky():
        n["c"] += 1
        if n["c"] == 1:
            raise RuntimeError("일시 오류")
    monkeypatch.setattr(s, "_sample_once", flaky)
    s.start()
    _t.sleep(0.4)
    alive = s._thread.is_alive()
    s.stop()
    assert alive and n["c"] >= 2


def test_audio_hung_backend_fails_fast():
    import threading
    import time as _t
    a = wa.AudioController(mock=True)
    gate = threading.Event()

    class Hung(wa.MockBackend):
        def get(self):
            gate.wait(5)
            return 1, False
    a._backend = Hung()
    try:
        t0 = _t.time()
        assert a.get_state()["available"] is False          # 3초 타임아웃
        t1 = _t.time()
        assert a.get_state()["available"] is False          # 밀린 작업 → 즉시 실패
        assert _t.time() - t1 < 1.0 and t1 - t0 < 4.5
    finally:
        gate.set()
        a.close()


def test_ai_file_partial_write_keeps_last_value(tmp_path):
    import json
    from collectors.ai_usage import AiUsageService
    f = tmp_path / "u.json"
    f.write_text(json.dumps({"session": {"percent": 10}}), encoding="utf-8")
    svc = AiUsageService({"adapter": "file", "path": "u.json"}, tmp_path)
    assert svc.get()["session"]["percent"] == 10
    import os
    f.write_text('{"session": {"perc', encoding="utf-8")
    os.utime(f, (1, 1))  # mtime 변경 보장
    d = svc.get()
    assert d["source"] == "file" and d["session"]["percent"] == 10
