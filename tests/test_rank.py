"""부하 순위·앱 묶기·리소스별 상세(breakdown)·GPU 카운터 집계 — 하드웨어 무관 순수 로직."""
import pytest

from collectors import process_rank as pr
from collectors import system_stats as ss

NV, IG = "luid_nv", "luid_ig"


def _rows():
    return [
        {"pid": 10, "name": "chrome.exe", "cpu": 5.0, "mem_mb": 800.0, "disk_bps": 0,
         "gpu_by": {NV: 10.0, IG: 2.0}, "vram_by": {NV: 100.0}},
        {"pid": 11, "name": "Chrome.exe", "cpu": 3.0, "mem_mb": 400.0, "disk_bps": 2 * 2**20,
         "gpu_by": {NV: 95.0}, "vram_by": {NV: 50.0}},
        {"pid": 20, "name": "game.exe", "cpu": 40.0, "mem_mb": 3000.0, "disk_bps": 0,
         "gpu_by": {NV: 60.0}, "vram_by": {NV: 2000.0}},
        {"pid": 30, "name": "idle.exe", "cpu": 0.0, "mem_mb": 5.0, "disk_bps": 0, "gpu_by": {}, "vram_by": {}},
    ]


def test_ranker_scores_and_badges():
    r = pr.LoadRanker({"weights": {"cpu": 1, "memory": 0, "gpu": 0, "disk": 0}, "smooth_seconds": 1})
    rows = r.update(_rows(), total_ram_mb=16384)
    game = next(x for x in rows if x["name"] == "game.exe")
    assert game["score"] == pytest.approx(40.0)  # cpu 가중치만 1 → 점수 = CPU%
    assert "CPU" in game["badges"] and "GPU" in game["badges"] and "RAM" in game["badges"]
    assert next(x for x in rows if x["pid"] == 30)["badges"] == []


def test_ranker_moving_average():
    r = pr.LoadRanker({"smooth_seconds": 3}, fast_interval_s=1.0)
    for cpu in (0.0, 0.0, 90.0):
        rows = r.update([{"pid": 1, "name": "a", "cpu": cpu, "mem_mb": 1.0}], 1000)
    assert rows[0]["cpu_avg"] == 30.0  # 순간 스파이크는 평균으로 완화
    rows = r.update([{"pid": 2, "name": "b", "cpu": 10.0, "mem_mb": 1.0}], 1000)
    assert 1 not in {k[0] for k in r._hist}  # 사라진 프로세스의 기록은 정리


def test_weights_normalized_and_bad_values():
    r = pr.LoadRanker({"weights": {"cpu": 2, "memory": 2, "gpu": -5, "disk": 0}})
    assert sum(r.weights.values()) == pytest.approx(1.0) and r.weights["gpu"] == 0


def test_group_by_app_case_insensitive_and_gpu_cap():
    rows = pr.LoadRanker().update(_rows(), 16384)
    g = {x["name"].lower(): x for x in pr.group_by_app(rows)}
    c = g["chrome.exe"]
    assert c["count"] == 2 and c["pids"] == [10, 11] and c["mem_mb"] == 1200.0
    assert c["gpu"] == 100.0 and c["gpu_by"][NV] == 100.0  # 합이 105 → 100 상한
    assert c["vram_mb"] == 150.0


def test_process_view_sorts():
    rows = pr.LoadRanker().update(_rows(), 16384)
    assert pr.process_view(rows, "memory", group=False)[0]["name"] == "game.exe"
    assert pr.process_view(rows, "disk", group=False)[0]["pid"] == 11
    v = pr.process_view(rows, "bogus", group=True, limit=2)
    assert len(v) == 2 and "gpu_by" not in v[0]


def test_breakdown_cpu_ram_gpu():
    rows = pr.LoadRanker().update(_rows(), 16384)
    b = pr.breakdown("cpu", rows, group=True, limit=1, cpu_total=50.0)
    assert b["rows"][0]["name"] == "game.exe" and b["rest"] == {"count": 2, "value": 8.0} and b["sum"] == 48.0
    b = pr.breakdown("ram", rows, group=False, total_ram_mb=16384, used_ram_mb=6000)
    assert b["rows"][0]["value"] == 3000.0 and b["rows"][0]["pct"] == pytest.approx(18.31, abs=0.01)
    assert b["non_process_mb"] == pytest.approx(6000 - 4205)
    ad = [{"luid": NV, "usage": 70.0}, {"luid": IG, "usage": 2.0}]
    b = pr.breakdown("gpu", rows, group=False, adapters=ad)
    assert b["gpu"] == NV and b["rows"][0]["pid"] == 11 and b["total"] == 70.0
    b = pr.breakdown("gpu", rows, group=False, adapters=ad, gpu=IG)
    assert [r["pid"] for r in b["rows"]] == [10]
    with pytest.raises(ValueError):
        pr.breakdown("disk", rows)


def test_aggregate_engines_per_process():
    vals = {
        "pid_1_luid_0x00000000_0x0001471C_phys_0_eng_0_engtype_3D": 30.0,
        "pid_1_luid_0x00000000_0x0001471C_phys_0_eng_1_engtype_3D": 5.0,
        "pid_1_luid_0x00000000_0x0001471C_phys_0_eng_5_engtype_VideoDecode": 20.0,
        "pid_2_luid_0x00000000_0x00015DE3_phys_0_eng_0_engtype_3D": 0.0,
    }
    adapters, procs = ss.aggregate_engines(vals)
    # 엔진(eng_N) 단위로 보고 최댓값: 같은 3D 종류라도 eng_0(30)과 eng_1(5)은 더하지 않는다
    assert adapters["luid_0x00000000_0x0001471c"] == 30.0
    assert procs == {1: {"luid_0x00000000_0x0001471c": 30.0}}  # 0%는 제외
    # 여러 프로세스가 같은 엔진을 쓰면 그 엔진에서 합산
    two = {"pid_1_luid_0x0_0x1_phys_0_eng_0_engtype_3D": 20.0, "pid_2_luid_0x0_0x1_phys_0_eng_0_engtype_3D": 15.0,
           "pid_2_luid_0x0_0x1_phys_0_eng_3_engtype_Copy": 30.0}
    assert ss.aggregate_engines(two)[0] == {"luid_0x0_0x1": 35.0}
    mem = ss.aggregate_process_memory({"pid_7_luid_0x00000000_0x0001471C_phys_0": 512 * 2**20, "x": 1})
    assert mem == {7: {"luid_0x00000000_0x0001471c": 512.0}}


def test_history_ring_buffer():
    h = ss.History(3)
    for v in (1, 2, 3, 4, None):
        h.add("cpu", v)
    assert h.to_dict() == {"cpu": [3.0, 4.0, None]}


def test_mock_sampler_breakdown_and_view():
    s = ss.SystemSampler({"process": {"top_n": 5}}, mock=True)
    s.sample_once()
    s.sample_once()
    snap = s.snapshot()
    assert len(snap["gpu"]) == 2 and snap["io"]["net_down_bps"] is not None and snap["disk"]["free_pct"] > 0
    assert len(snap["history"]["cpu"]) == 2
    b = s.breakdown("gpu", gpu=ss.MOCK_LUID_IGPU)
    assert b["gpu"] == ss.MOCK_LUID_IGPU and all(r["value"] > 0 or r["vram"] > 0 for r in b["rows"])
    v = s.process_view("load", group=True, limit=40)
    chrome = next(r for r in v if r["name"] == "chrome.exe")
    assert chrome["count"] == 3
    hist = s.process_history(chrome["pid"])
    assert len(hist["cpu"]) == 2


def test_history_to_dict_while_adding_keys():
    import threading
    h = ss.History(5)
    stop = threading.Event()

    def writer():
        i = 0
        while not stop.is_set():
            h.add(f"k{i % 500}", i)
            i += 1
    t = threading.Thread(target=writer)
    t.start()
    try:
        for _ in range(3000):
            h.to_dict()  # 키가 추가되는 중에도 RuntimeError 없이 순회
    finally:
        stop.set()
        t.join()


def test_gpu_counters_detect_changed_luid():
    class FakeWin:
        adapters = [{"luid": "luid_old", "vendor": "amd", "name": "x", "dedicated_mb": 0}]

        def read(self):
            return {"gpus": [], "proc_util": {}, "proc_vram": {}, "stale_luids": True}
    g = ss.GpuCollector({"nvidia_smi": False})
    g._win = FakeWin()
    g.read_fast()
    assert g._win is None  # 다음 주기에 카운터를 새로 만든다
