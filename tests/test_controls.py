"""태블릿 제어(미디어·마이크·출력 장치·전원 계획·빠른 실행) — mock 모드."""
import server
from fastapi.testclient import TestClient

from controllers import power as pw
from controllers import quick_actions as qa


def test_state_has_controls(client):
    d = client.get("/api/state").json()
    assert d["media"]["available"] and d["media"]["title"]
    assert d["mic"]["available"] and d["mic"]["muted"] is False
    out = d["outputs"]
    assert len(out["devices"]) == 3 and out["default_id"] == out["devices"][0]["id"]
    assert d["power"]["available"] and d["power"]["active"] and len(d["power"]["plans"]) == 3
    assert [q["id"] for q in d["quick_actions"]] == ["lock", "monitor_off"]


def test_media_commands(client):
    t0 = client.get("/api/state").json()["media"]["title"]
    r = client.post("/api/media", json={"action": "next"})
    assert r.status_code == 200 and r.json()["title"] != t0
    assert client.post("/api/media", json={"action": "play_pause"}).json()["status"] == "paused"
    assert client.post("/api/media", json={"action": "rm -rf"}).status_code == 422


def test_mic_toggle_and_explicit(client):
    assert client.post("/api/mic/mute", json={"muted": True}).json()["muted"] is True
    assert client.get("/api/state").json()["mic"]["muted"] is True  # 캐시에도 반영
    assert client.post("/api/mic/mute", json={}).json()["muted"] is False


def test_output_switch(client):
    devs = client.get("/api/state").json()["outputs"]["devices"]
    r = client.post("/api/audio/output", json={"id": devs[1]["id"]})
    assert r.status_code == 200 and r.json()["default_id"] == devs[1]["id"]
    assert client.get("/api/state").json()["outputs"]["default_id"] == devs[1]["id"]
    r = client.post("/api/audio/output", json={"id": "{없는 장치}"})
    assert r.status_code == 503 and r.json()["ok"] is False


def test_power_plan_switch(client):
    plans = client.get("/api/state").json()["power"]["plans"]
    target = next(p for p in plans if not p["active"])
    r = client.post("/api/power/plan", json={"guid": target["guid"]})
    assert r.status_code == 200 and r.json()["active"] == target["guid"]
    assert client.post("/api/power/plan", json={"guid": "00000000-0000-0000-0000-000000000000"}).status_code == 404
    assert client.post("/api/power/plan", json={"guid": "not-a-guid-not-a-guid-not-a-guid-xxx"}).status_code == 400
    assert client.post("/api/power/plan", json={"guid": "x"}).status_code == 422


def test_parse_powercfg_list():
    text = ("기존 전원 구성표 (* 활성)\n-----------------------------------\n"
            "전원 구성표 GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (균형 조정) *\n"
            "Power Scheme GUID: 8C5E7FDA-E8BF-4A96-9A85-A6E23A8C635C  (High performance)\n")
    plans = pw.parse_powercfg_list(text)
    assert plans == [{"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "균형 조정", "active": True},
                     {"guid": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "name": "High performance", "active": False}]


def test_quick_actions_only_whitelisted_ids(client):
    quick = client.app.state.quick
    assert client.post("/api/quick/lock").status_code == 200
    assert quick.history[-1][1] == "lock"
    for bad in ("cmd.exe", "..%2F..%2Fwindows", "notepad", "LOCK"):
        assert client.post(f"/api/quick/{bad}").status_code == 404
    assert len(quick.history) == 1


def test_quick_actions_config_rejects_commands():
    q = qa.QuickActions([{"id": "x", "label": "셸", "action": "cmd /c calc"},
                         {"id": "Bad Id", "action": "lock_workstation"},
                         {"id": "lock", "action": "lock_workstation"},
                         {"id": "lock", "action": "monitor_off"},
                         {"id": "p", "action": "monitor_off", "command": "calc.exe", "path": "C:\\x.exe"}], mock=True)
    assert [i["id"] for i in q.list()] == ["lock", "p"]
    assert len(q.errors) == 3
    assert "command" not in q.items[1] and "path" not in q.items[1]


def test_controls_require_token_in_lan_mode(cfg):
    cfg.update(lan_mode=True, api_token="tok123")
    with TestClient(server.create_app(cfg)) as c:
        for url, body in (("/api/media", {"action": "next"}), ("/api/mic/mute", {}),
                          ("/api/audio/output", {"id": "x"}), ("/api/power/plan", {"guid": "x" * 36}),
                          ("/api/quick/lock", None)):
            assert c.post(url, json=body).status_code == 401, url
            assert c.post(url, json=body, headers={"X-API-Token": "tok123"}).status_code != 401, url
        assert c.app.state.quick.history[-1][1] == "lock"


def test_control_failures_are_not_500(client):
    def boom(*a, **k):
        raise RuntimeError("x")
    st = client.app.state
    st.media.state = boom
    st.power.state = boom
    st.audio.snapshot = boom
    r = client.get("/api/state")
    assert r.status_code == 200
    d = r.json()
    assert d["media"] is None and d["power"] is None and {"media", "power", "volume"} <= d["errors"].keys()
