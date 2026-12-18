"""mock 모드 API 테스트."""
import os

import server
from fastapi.testclient import TestClient


def test_state_shape(client):
    r = client.get("/api/state")
    assert r.status_code == 200
    d = r.json()
    for key in ("cpu", "gpu", "ram", "processes", "volume", "ai_usage", "errors", "server_time", "poll_interval_ms"):
        assert key in d
    assert d["mock"] is True and d["ok"] is True
    assert 0 <= d["cpu"]["usage"] <= 100
    assert d["gpu"] and d["gpu"][0]["name"]
    assert d["volume"]["available"] and d["volume"]["backend"] == "mock"
    assert d["ai_usage"]["source"] == "mock"
    assert 0 < len(d["processes"]) <= d["process_count"]
    assert all("killable" in p for p in d["processes"])
    assert d["errors"] == {}


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Desk Dashboard" in r.text


def test_volume_set_and_validate(client):
    r = client.post("/api/volume", json={"level": 73})
    assert r.status_code == 200 and r.json()["level"] == 73
    assert client.get("/api/state").json()["volume"]["level"] == 73
    assert client.post("/api/volume", json={"level": 150}).status_code == 422
    assert client.post("/api/volume", json={"level": -1}).status_code == 422
    assert client.post("/api/volume", json={}).status_code == 422


def test_mute_explicit_and_toggle(client):
    assert client.post("/api/mute", json={"muted": True}).json()["muted"] is True
    assert client.post("/api/mute", json={"muted": False}).json()["muted"] is False
    assert client.post("/api/mute", json={}).json()["muted"] is True  # 토글
    assert client.post("/api/mute").json()["muted"] is False  # 본문 없이도 토글


def _pid(client, name):
    store = client.app.state.mock_store
    return next(p["pid"] for p in store.rows() if p["name"] == name)


def test_process_detail(client):
    pid = _pid(client, "notepad.exe")
    d = client.get(f"/api/process/{pid}").json()
    assert d["ok"] and d["name"] == "notepad.exe" and d["killable"] is True
    assert {"exe", "status", "mem_mb", "cpu"} <= d.keys()
    blocked = client.get(f"/api/process/{_pid(client, 'svchost.exe')}").json()
    assert blocked["killable"] is False and "차단" in blocked["block_reason"]
    assert client.get("/api/process/999999").status_code == 404


def test_kill_requires_confirm_and_name(client):
    pid = _pid(client, "notepad.exe")
    assert client.post("/api/process/kill", json={"pid": pid, "name": "notepad.exe"}).status_code == 400
    assert client.post("/api/process/kill", json={"pid": pid, "confirm": True}).status_code == 400
    assert client.post("/api/process/kill", json={"pid": pid, "name": "chrome.exe", "confirm": True}).status_code == 409


def test_kill_blocklist_and_self(client):
    for name in ("svchost.exe", "explorer.exe", "dwm.exe", "lsass.exe"):
        r = client.post("/api/process/kill", json={"pid": _pid(client, name), "name": name, "confirm": True})
        assert r.status_code == 403, name
    r = client.post("/api/process/kill", json={"pid": os.getpid(), "name": "python.exe", "confirm": True})
    assert r.status_code == 403
    for pid in (0, 4):
        assert client.post("/api/process/kill", json={"pid": pid, "name": "System", "confirm": True}).status_code == 403


def test_kill_success_and_missing(client):
    pid = _pid(client, "notepad.exe")
    r = client.post("/api/process/kill", json={"pid": pid, "name": "NOTEPAD.EXE", "confirm": True})
    assert r.status_code == 200 and r.json()["terminated"] is True
    assert client.post("/api/process/kill", json={"pid": pid, "name": "notepad.exe", "confirm": True}).status_code == 404


def test_blocklist_cannot_be_removed_by_config(cfg):
    cfg["process"]["kill_blocklist"] = ["foo.exe"]  # 필수 항목 누락된 설정
    app = server.create_app(cfg)
    assert app.state.procs.block_reason(1234, "svchost.exe")
    assert app.state.procs.block_reason(1234, "foo.exe")


def test_lan_mode_token(cfg):
    cfg.update(lan_mode=True, api_token="s3cret")
    with TestClient(server.create_app(cfg)) as c:
        assert c.get("/api/state").status_code == 200  # 조회는 허용
        assert c.post("/api/volume", json={"level": 10}).status_code == 401
        assert c.post("/api/volume", json={"level": 10}, headers={"X-API-Token": "nope"}).status_code == 401
        assert c.post("/api/mute", json={}, headers={"X-API-Token": "s3cret"}).status_code == 200
        assert c.post("/api/process/kill", json={"pid": 1, "name": "x", "confirm": True}).status_code == 401


def test_lan_mode_empty_token_generates_one(cfg):
    cfg.update(lan_mode=True, api_token="")
    app = server.create_app(cfg)
    assert len(app.state.cfg["api_token"]) >= 16
    with TestClient(app) as c:
        assert c.post("/api/mute", json={}, headers={"X-API-Token": ""}).status_code == 401


def test_state_survives_collector_failures(client):
    app = client.app

    def boom(*a, **k):
        raise RuntimeError("센서 폭발")
    app.state.sampler.snapshot = boom
    app.state.sampler.process_view = boom
    app.state.ai.get = boom
    r = client.get("/api/state")
    assert r.status_code == 200
    d = r.json()
    assert d["cpu"] is None and d["ai_usage"] is None and d["processes"] == []
    assert "system" in d["errors"] and "ai_usage" in d["errors"]


def test_audio_failure_returns_error_not_crash(cfg):
    import controllers.windows_audio as wa
    app = server.create_app(cfg)
    audio = app.state.audio

    class Broken:
        name, readable = "broken", True

        def get(self):
            raise wa.AudioError("장치 없음")
        set_level = set_mute = lambda self, *_: (_ for _ in ()).throw(wa.AudioError("장치 없음"))
    audio._backend = Broken()
    with TestClient(app) as c:
        r = c.post("/api/volume", json={"level": 30})
        assert r.status_code == 503 and r.json()["ok"] is False and "장치 없음" in r.json()["error"]
        st = c.get("/api/state")
        assert st.status_code == 200


def test_config_env_overrides(monkeypatch, tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"port": 9100, "lan_mode": false}', encoding="utf-8")
    monkeypatch.setenv("DASHBOARD_LAN_MODE", "1")
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "tok")
    c = server.load_config(p)
    assert c["port"] == 9100 and c["lan_mode"] is True and c["api_token"] == "tok" and c["mock"] is True
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert server.load_config(bad)["port"] == 8000  # 깨진 설정 → 기본값


def test_invalid_pid_values(client):
    assert client.post("/api/process/kill", json={"pid": -5, "name": "x", "confirm": True}).status_code == 422
    assert client.post("/api/process/kill", json={"pid": 2**40, "name": "x", "confirm": True}).status_code == 422
    assert client.get("/api/process/-1").status_code == 404


def test_state_process_sort_and_group(client):
    d = client.get("/api/state", params={"proc_sort": "memory", "proc_group": "true", "proc_limit": 5}).json()
    assert d["process_sort"] == "memory" and len(d["processes"]) <= 5
    mems = [p["mem_mb"] for p in d["processes"]]
    assert mems == sorted(mems, reverse=True)
    assert any(p["name"] == "chrome.exe" and p["count"] == 3 for p in d["processes"])
    assert all({"score", "badges", "cpu_avg"} <= p.keys() for p in d["processes"])
    d = client.get("/api/state", params={"proc_sort": "x", "proc_group": "false"}).json()
    assert d["process_sort"] == "load" and all(p["count"] == 1 for p in d["processes"])
    assert {"io", "disk", "history", "alerts", "memory_source"} <= d.keys()
    assert client.get("/api/state", params={"proc_limit": 0}).status_code == 422


def test_breakdown_endpoints(client):
    for kind in ("cpu", "ram", "gpu"):
        r = client.get(f"/api/breakdown/{kind}")
        assert r.status_code == 200, kind
        d = r.json()
        assert d["ok"] and d["kind"] == kind and "rest" in d and isinstance(d["history"], list)
        vals = [x["value"] for x in d["rows"]]
        assert vals == sorted(vals, reverse=True)
    d = client.get("/api/breakdown/gpu", params={"group": "false"}).json()
    luids = [a["luid"] for a in d["adapters"]]
    assert len(luids) == 2 and d["gpu"] == luids[0]
    d2 = client.get("/api/breakdown/gpu", params={"gpu": luids[1]}).json()
    assert d2["gpu"] == luids[1]
    assert client.get("/api/breakdown/disk").status_code == 400


def test_breakdown_failure_is_not_500(client):
    def boom(*a, **k):
        raise RuntimeError("x")
    client.app.state.sampler.breakdown = boom
    r = client.get("/api/breakdown/cpu")
    assert r.status_code == 200 and r.json()["ok"] is False


def test_process_detail_has_history(client):
    pid = client.get("/api/state").json()["processes"][0]["pid"]
    d = client.get(f"/api/process/{pid}").json()
    assert d["ok"] and isinstance(d["history"]["cpu"], list)


def test_cross_origin_post_rejected(client):
    """다른 사이트에서 보낸 변경 요청(CSRF)은 로컬 모드에서도 403. 같은 출처·Origin 없는 요청은 통과."""
    r = client.post("/api/volume", json={"level": 30}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/volume", json={"level": 30}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200
    assert client.post("/api/volume", json={"level": 31}).status_code == 200


def test_data_dir_moves_out_of_onedrive(tmp_path, monkeypatch):
    """저장소가 OneDrive 안이면 활동·세션 DB를 %LOCALAPPDATA%로 옮겨 클라우드 동기화를 피한다."""
    import server
    od, local = tmp_path / "OneDrive", tmp_path / "Local"
    repo = od / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "activity.db").write_bytes(b"A")
    (repo / "data" / "activity.db-wal").write_bytes(b"W")
    monkeypatch.setenv("OneDrive", str(od))
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    monkeypatch.delenv("OneDriveCommercial", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    d = server.resolve_data_dir("", repo)
    assert d == local / "desk-dashboard" / "data"
    assert (d / "activity.db").read_bytes() == b"A" and (d / "activity.db-wal").read_bytes() == b"W"
    assert not (repo / "data" / "activity.db").exists()
    # 설정값이 있으면 그대로(상대 경로는 저장소 기준), OneDrive 밖 저장소는 data/
    assert server.resolve_data_dir("mydata", repo) == repo / "mydata"
    other = tmp_path / "plain"
    other.mkdir()
    assert server.resolve_data_dir(None, other) == other / "data"
