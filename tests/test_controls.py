"""태블릿 제어(미디어·마이크·출력 장치·빠른 실행) — mock 모드."""
import server
from fastapi.testclient import TestClient

from controllers import quick_actions as qa


def test_state_has_controls(client):
    d = client.get("/api/state").json()
    assert d["media"]["available"] and d["media"]["title"]
    assert d["mic"]["available"] and d["mic"]["muted"] is False
    out = d["outputs"]
    assert len(out["devices"]) == 3 and out["default_id"] == out["devices"][0]["id"]
    assert "power" not in d  # 전원 계획 기능은 제거됨
    assert [q["id"] for q in d["quick_actions"]] == ["lock", "monitor_off", "taskmgr", "explorer", "desktop", "snip"]
    assert {q["id"]: q["confirm"] for q in d["quick_actions"]} == {
        "lock": True, "monitor_off": True, "taskmgr": False, "explorer": False, "desktop": False, "snip": False}


def test_power_plan_api_removed(client):
    assert client.post("/api/power/plan", json={"guid": "x" * 36}).status_code in (404, 405)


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
                          ("/api/audio/output", {"id": "x"}),
                          ("/api/quick/lock", None)):
            assert c.post(url, json=body).status_code == 401, url
            assert c.post(url, json=body, headers={"X-API-Token": "tok123"}).status_code != 401, url
        assert c.app.state.quick.history[-1][1] == "lock"


def test_control_failures_are_not_500(client):
    def boom(*a, **k):
        raise RuntimeError("x")
    st = client.app.state
    st.media.state = boom
    st.audio.snapshot = boom
    r = client.get("/api/state")
    assert r.status_code == 200
    d = r.json()
    assert d["media"] is None and {"media", "volume"} <= d["errors"].keys()


def test_game_quick_actions_are_builtins():
    from controllers.quick_actions import BUILTINS, QuickActions
    assert "overwatch" in BUILTINS and "league_of_legends" in BUILTINS
    q = QuickActions([{"id": "ow", "label": "오버워치", "action": "overwatch"},
                      {"id": "lol", "action": "league_of_legends"},
                      {"id": "bad", "action": "C:\\\\evil.exe"}], mock=True)
    assert [i["id"] for i in q.list()] == ["ow", "lol"] and q.errors   # 경로는 action으로 못 씀
    assert q.list()[1]["label"] == "리그 오브 레전드" and q.list()[0]["confirm"] is False
    assert q.run("ow")["ok"] and q.icon_sources() == {}   # mock: 실행·아이콘 추출 안 함


def test_discord_quick_action(tmp_path, monkeypatch):
    from controllers import quick_actions as qa
    assert qa.BUILTINS["discord"][0] == "디스코드" and qa.BUILTINS["discord"][2] is False
    assert "discord" in qa.ICON_EXE
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert qa.discord_exe() is None                       # 설치 안 됨
    (tmp_path / "Discord").mkdir(); (tmp_path / "Discord" / "Discord.exe").write_bytes(b"MZ")
    assert qa.discord_exe() == str(tmp_path / "Discord" / "Discord.exe")
    calls = []
    monkeypatch.setattr(qa, "_spawn", lambda exe, args: calls.append((exe, args)))
    qa._launch_discord()
    assert calls == [(str(tmp_path / "Discord" / "Discord.exe"), "")]   # 시작 메뉴 바로가기와 같은 실행


def test_game_launch_env_has_no_secrets(monkeypatch):
    from controllers import quick_actions as qa
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x"); monkeypatch.setenv("OPENWEATHER_API_KEY", "y")
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "z"); monkeypatch.setenv("PATH_TEST_OK", "1")
    env = qa._clean_env()
    assert "ANTHROPIC_API_KEY" not in env and "OPENWEATHER_API_KEY" not in env and "DASHBOARD_API_TOKEN" not in env
    assert env.get("PATH_TEST_OK") == "1"


def test_icon_from_png_file(tmp_path):
    from collectors.app_icons import IconCache
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
    good = tmp_path / "a.png"; good.write_bytes(png)
    bad = tmp_path / "b.png"; bad.write_bytes(b"not a png")
    ic = IconCache(None, enabled=True)
    assert ic.resolve_now("k1", "a.png", str(good)) == png      # 스토어 앱 아이콘 그림은 그대로
    assert ic.resolve_now("k2", "b.png", str(bad)) is None       # PNG가 아니면 쓰지 않음


def test_power_off_is_fixed_shutdown_and_needs_double_press(monkeypatch):
    import subprocess
    from controllers import quick_actions as qa
    from controllers.deck import Deck
    label, fn, confirm = qa.BUILTINS["power_off"]
    assert label == "전원 끄기" and confirm is True
    calls = []
    monkeypatch.setattr(qa, "_windows_file", lambda *p: r"C:\Windows\System32\shutdown.exe")
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: calls.append(args))
    fn()
    assert calls == [[r"C:\Windows\System32\shutdown.exe", "/s", "/t", "0"]]
    d = Deck({"pages": [{"name": "a", "buttons": [
        {"slot": 0, "label": "끄기", "steps": [{"type": "action", "action": "power_off"}]}]}]}, mock=True)
    assert d.view(local=False)["pages"][0]["buttons"][0]["confirm"] is True
