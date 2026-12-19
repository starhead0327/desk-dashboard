"""버튼 페이지(스트림덱처럼): 검증·보안(누르기는 id만, 고치기는 이 PC만)·저장·실행 제한. mock으로 확인."""
import json
import threading

import pytest
from fastapi.testclient import TestClient

import server
from controllers import deck as dk
from controllers.deck import Deck, parse_keys, target_kind

LOCAL = ("127.0.0.1", 50000)


def _app(**over):
    cfg = server.load_config(None)
    cfg.update({"mock": True, "lan_mode": False, **over})
    return server.create_app(cfg)


def _local(app):
    return TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL)


def _btn(slot=0, steps=None, **kw):
    return {"slot": slot, "label": kw.pop("label", "버튼"), "steps": [{"type": "keys", "keys": "ctrl+c"}] if steps is None else steps, **kw}


# ---------- 키 이름 ----------
def test_parse_keys_orders_modifiers_and_rejects_unknown():
    assert parse_keys("Shift + Ctrl + M") == ["ctrl", "shift", "m"]
    assert parse_keys("win+shift+s") == ["shift", "win", "s"]
    assert parse_keys("control+escape") == ["ctrl", "esc"]
    assert parse_keys("f13") == ["f13"] and parse_keys("volumeup") == ["volumeup"]
    for bad in ("", "ctrl+", "ctrl+ctrl", "ctrl+보기", "a+b+c+d+e+f", None, 3, "cmd.exe"):
        with pytest.raises(ValueError):
            parse_keys(bad)


def test_target_kind_allows_only_paths_and_listed_schemes():
    assert target_kind("https://example.com/x") == "url"
    assert target_kind("steam://rungameid/570") == "url"
    assert target_kind("C:\\Windows\\notepad.exe") == "path" and target_kind("D:/games") == "path"
    for bad in ("file:///C:/x.exe", "javascript:alert(1)", "ms-msdt:/id", "\\\\server\\share\\a.exe", "//server/a",
                "notepad.exe", "..\\x.exe", "https://", "https://a b.com", "search-ms:query=x"):
        with pytest.raises(ValueError):
            target_kind(bad)


# ---------- 검증 ----------
def test_validate_cleans_and_rejects(tmp_path):
    f = tmp_path / "app.exe"
    f.write_bytes(b"MZ")
    d = Deck({}, mock=True)
    ok, errs = d.replace([{"name": "  작업  ", "buttons": [
        _btn(0, [{"type": "open", "target": f'"{f}"'}], label=""),                   # 따옴표 경로 → 벗김, 이름 자동
        _btn(1, [{"type": "keys", "keys": "Alt+Tab"}, {"type": "wait", "ms": 200}, {"type": "text", "text": "안녕\r\n"}],
             color="nope", icon="🎵🎵🎵🎵🎵", extra="x"),
        _btn(2, [{"type": "action", "action": "lock_workstation"}]),
    ]}])
    assert ok and not errs
    p = d.snapshot()[0]
    assert p["name"] == "작업"
    b0, b1, b2 = p["buttons"]
    assert b0["steps"] == [{"type": "open", "target": str(f)}] and b0["label"] == "app"
    assert b1["color"] == "none" and len(b1["icon"]) <= dk.ICON_MAX and "extra" not in b1
    assert b1["steps"][0] == {"type": "keys", "keys": "alt+tab"} and b1["steps"][2]["text"] == "안녕\n"
    assert all(dk.ID_RE.match(b["id"]) for b in p["buttons"]) and len({b["id"] for b in p["buttons"]}) == 3
    assert d.confirm_of(b2) is True and d.confirm_of(b1) is False   # 화면 잠금은 언제나 두 번 누르기

    bad_cases = [
        [_btn(0, [{"type": "open", "target": str(tmp_path / "없음.exe")}])],      # 없는 파일
        [_btn(0, [{"type": "open", "target": "calc.exe"}])],                      # 상대 경로
        [_btn(0, [{"type": "open", "target": "\\\\evil\\share\\x.exe"}])],        # 네트워크 경로
        [_btn(0, [{"type": "open", "target": "file:///C:/x.exe"}])],
        [_btn(0, [{"type": "action", "action": "C:\\evil.exe"}])],
        [_btn(0, [{"type": "cmd", "cmd": "calc"}])],
        [_btn(0, [])],
        [_btn(0, [{"type": "keys", "keys": "ctrl+c"}] * (dk.MAX_STEPS + 1))],
        [_btn(0, [{"type": "wait", "ms": 6000}])],
        [_btn(0, [{"type": "wait", "ms": 5000}, {"type": "wait", "ms": 5000}, {"type": "wait", "ms": 10}])],   # 합 10초 넘음
        [_btn(0, [{"type": "text", "text": "x" * (dk.MAX_TEXT + 1)}])],
        [_btn(0, [{"type": "text", "text": "a\x1bb"}])],
        [_btn(15)], [_btn(-1)], [_btn(True)], [_btn("0")],
        [_btn(3), _btn(3)],                                                        # 같은 칸에 둘
    ]
    for buttons in bad_cases:
        ok, errs = d.replace([{"name": "x", "buttons": buttons}])
        assert not ok and errs, buttons
    assert d.snapshot()[0]["name"] == "작업"   # 거절되면 그대로
    assert not d.replace([])[0] and not d.replace("x")[0]
    assert not d.replace([{"buttons": []}] * (dk.MAX_PAGES + 1))[0]


def test_config_load_drops_only_bad_buttons():
    d = Deck({"pages": [{"name": "a", "buttons": [_btn(0), _btn(1, [{"type": "action", "action": "rm -rf"}]),
                                                  _btn(0, label="중복 칸")]}]}, mock=True)
    assert [b["slot"] for b in d.snapshot()[0]["buttons"]] == [0] and len(d.errors) == 2
    assert Deck({"pages": "x"}, mock=True).snapshot() == [{"name": "기본", "buttons": []}]


def test_default_deck_is_valid_in_server():
    app = _app()
    deck = app.state.deck
    assert not deck.errors
    btns = deck.snapshot()[0]["buttons"]
    assert len(btns) == dk.SLOTS and {s["type"] for b in btns for s in b["steps"]} >= {"keys", "action", "open"}


# ---------- API: 보기·누르기 ----------
def test_view_hides_steps_from_other_devices():
    app = _app()
    with TestClient(app) as c:   # 기본 TestClient 주소 = 다른 기기(태블릿)
        d = c.get("/api/deck").json()
        assert d["ok"] and d["local"] is False and "actions" not in d and "keys" not in d
        b = d["pages"][0]["buttons"][0]
        assert "steps" not in b and "confirm_set" not in b and {"id", "slot", "label", "kind", "confirm"} <= b.keys()
        assert "https://www.google.com" not in json.dumps(d)
    with _local(app) as c:
        d = c.get("/api/deck").json()
        assert d["local"] is True and d["pages"][0]["buttons"][0]["steps"] and d["actions"] and "ctrl" in d["keys"]
        assert {"media_play_pause", "mic_mute", "volume_up", "lock_workstation"} <= {a["name"] for a in d["actions"]}


def test_run_accepts_only_known_ids():
    app = _app()
    deck = app.state.deck
    with TestClient(app) as c:
        bid = deck.snapshot()[0]["buttons"][5]["id"]
        r = c.post(f"/api/deck/run/{bid}")
        assert r.status_code == 200 and r.json()["mock"] is True
        assert deck.history[-1][1] == bid
        for bad in ("ctrl+c", "C:%5CWindows%5Cnotepad.exe", "b0000000", "B00000001", "b000000010", "x" * 40):
            assert c.post(f"/api/deck/run/{bad}").status_code == 404, bad
        assert len(deck.history) == 1


def test_one_button_at_a_time():
    d = Deck({"pages": [{"name": "a", "buttons": [_btn(0)]}]}, mock=True)
    bid = d.snapshot()[0]["buttons"][0]["id"]
    assert d._busy.acquire(blocking=False)
    try:
        assert d.run(bid)["status"] == 409
    finally:
        d._busy.release()
    assert d.run(bid)["ok"]


def test_run_real_mode_reports_step_failure(monkeypatch):
    """mock이 아닐 때: 단계가 실패하면 몇 번째인지 알려 주고, 실행 잠금은 풀린다(실제 키 입력은 가로채서 안 보냄)."""
    monkeypatch.setattr(dk, "IS_WINDOWS", True)
    calls = []

    def boom():
        raise OSError("안 됨")
    d = Deck({"pages": [{"name": "a", "buttons": [
        _btn(0, [{"type": "keys", "keys": "ctrl+c"}, {"type": "action", "action": "x_boom"}]),
        _btn(1, [{"type": "keys", "keys": "ctrl+shift+m"}, {"type": "text", "text": "hi"}])]}]},
        mock=False, extra_actions={"x_boom": ("터짐", boom, False)})
    monkeypatch.setattr(dk, "send_keys", lambda vks: calls.append(("k", vks)))
    monkeypatch.setattr(dk, "send_text", lambda t: calls.append(("t", t)))
    b0, b1 = (b["id"] for b in d.snapshot()[0]["buttons"])
    r = d.run(b0)
    assert r["status"] == 503 and "2번째" in r["error"] and calls == [("k", [0x11, 0x43])]
    r = d.run(b1)
    assert r["ok"] and calls[1:] == [("k", [0x11, 0x10, 0x4D]), ("t", "hi")]


def test_run_long_macro_answers_running(monkeypatch):
    monkeypatch.setattr(dk, "IS_WINDOWS", True)
    monkeypatch.setattr(dk, "REPLY_WAIT_S", 0.05)
    gate = threading.Event()
    d = Deck({"pages": [{"name": "a", "buttons": [_btn(0, [{"type": "action", "action": "x_slow"}])]}]},
             mock=False, extra_actions={"x_slow": ("느림", lambda: gate.wait(5), False)})
    bid = d.snapshot()[0]["buttons"][0]["id"]
    r = d.run(bid)
    assert r["ok"] and r["running"] is True
    assert d.run(bid)["status"] == 409   # 끝날 때까지 다른 실행은 거절
    gate.set()
    for _ in range(100):
        if d._busy.acquire(timeout=0.05):
            d._busy.release()
            break
    else:
        raise AssertionError("실행 잠금이 풀리지 않음")


# ---------- API: 저장 ----------
def test_save_is_local_only_and_persists(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text('{"api_token": "keep", "pages": ["system"]}', encoding="utf-8")
    cfg = server.load_config(cfg_file)
    cfg.update({"mock": True, "lan_mode": False, "_config_path": str(cfg_file)})
    app = server.create_app(cfg)
    pages = [{"name": "게임", "buttons": [_btn(4, [{"type": "keys", "keys": "f9"}], label="녹화")]}]
    assert TestClient(app).post("/api/deck/save", json={"pages": pages}).status_code == 403   # 태블릿은 못 고친다
    with _local(app) as c:
        r = c.post("/api/deck/save", json={"pages": pages})
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] and d["saved"] is True and d["pages"][0]["name"] == "게임"
        bid = d["pages"][0]["buttons"][0]["id"]
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert data["api_token"] == "keep" and data["pages"] == ["system"]   # 다른 값은 그대로
        assert data["deck"]["pages"][0]["buttons"][0] == {"id": bid, "slot": 4, "label": "녹화", "icon": "", "color": "none",
                                                          "confirm": False, "steps": [{"type": "keys", "keys": "f9"}]}
        # 잘못된 내용은 저장하지 않는다(파일·메모리 모두 그대로)
        r = c.post("/api/deck/save", json={"pages": [{"name": "x", "buttons": [_btn(0, [{"type": "open", "target": "calc"}])]}]})
        assert r.status_code == 400 and r.json()["errors"]
        assert c.post("/api/deck/save", json={"pages": []}).status_code == 422
        assert json.loads(cfg_file.read_text(encoding="utf-8"))["deck"]["pages"][0]["name"] == "게임"
        assert c.post(f"/api/deck/run/{bid}").status_code == 200
    # 다시 켜도 저장한 덱을 읽는다
    app2 = server.create_app({**server.load_config(cfg_file), "mock": True, "lan_mode": False})
    assert app2.state.deck.snapshot()[0]["buttons"][0]["id"] == bid


def test_save_and_run_need_token_in_lan_mode():
    app = _app(lan_mode=True, api_token="tok123")
    with TestClient(app) as c:
        bid = app.state.deck.snapshot()[0]["buttons"][0]["id"]
        assert c.get("/api/deck").status_code == 401                     # 버튼 이름도 토큰이 있어야 본다
        assert c.post(f"/api/deck/run/{bid}").status_code == 401
        h = {"X-API-Token": "tok123"}
        assert c.get("/api/deck", headers=h).status_code == 200
        assert c.post(f"/api/deck/run/{bid}", headers=h).status_code == 200
        # 토큰이 있어도 다른 기기는 고칠 수 없다
        assert c.post("/api/deck/save", headers=h, json={"pages": [{"name": "x", "buttons": []}]}).status_code == 403


def test_save_rejects_cross_origin_even_from_pc():
    app = _app()
    with _local(app) as c:
        r = c.post("/api/deck/save", json={"pages": [{"name": "x", "buttons": []}]}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403
        r = c.post("/api/deck/save", json={"pages": [{"name": "x", "buttons": []}]}, headers={"Host": "evil.example"})
        assert r.status_code == 403   # DNS 재바인딩(Host가 다른 이름)도 이 PC로 보지 않는다


def test_deck_page_disabled_in_config_stays_off():
    app = _app(pages=["system", {"id": "deck", "enabled": False}])
    with TestClient(app) as c:
        assert c.get("/api/pages").json()["pages"] == [{"id": "system", "enabled": True, "hidden": False},
                                                       {"id": "deck", "enabled": False, "hidden": False}]


def test_static_deck_files(client):
    html = client.get("/").text
    assert "/static/pages/deck.js" in html and "/static/pages/deck.css" in html
    assert html.index("/static/pages/deck.js") < html.index("/static/pages/pager.js")
    assert client.get("/static/pages/deck.js").status_code == 200


# ---------- 리뷰 반영 ----------
def test_missing_file_kept_on_load_and_resave(tmp_path):
    """외장 드라이브를 뺀 채 켜도 그 버튼이 사라지지 않고, 다른 버튼을 고쳐 저장해도 남는다. 새로 넣는 없는 경로는 거절."""
    gone = str(tmp_path / "빠진드라이브" / "music.exe")
    d = Deck({"pages": [{"name": "a", "buttons": [_btn(0, [{"type": "open", "target": gone}], label="음악")]}]}, mock=True)
    assert not d.errors and d.snapshot()[0]["buttons"][0]["steps"][0]["target"] == gone
    pages = d.snapshot()
    pages[0]["buttons"].append(_btn(1, label="새 버튼"))
    ok, errs = d.replace(pages)
    assert ok and not errs and [b["label"] for b in d.snapshot()[0]["buttons"]] == ["음악", "새 버튼"]
    other = str(tmp_path / "없는파일.exe")
    pages = d.snapshot()
    pages[0]["buttons"].append(_btn(2, [{"type": "open", "target": other}]))
    assert not d.replace(pages)[0]


def test_failure_message_hides_paths(monkeypatch):
    monkeypatch.setattr(dk, "IS_WINDOWS", True)
    secret = "C:\\Users\\me\\비밀계획.docx"

    def startfile(t):
        raise FileNotFoundError(2, "지정된 파일을 찾을 수 없습니다", t)
    monkeypatch.setattr(dk.os, "startfile", startfile, raising=False)
    d = Deck({"pages": [{"name": "a", "buttons": [_btn(0, [{"type": "open", "target": secret}])]}]},
             mock=False, exists_fn=lambda p: True)
    monkeypatch.setattr(dk.os.path, "exists", lambda p: True)
    r = d.run(d.snapshot()[0]["buttons"][0]["id"])
    assert r["status"] == 503 and "비밀계획" not in r["error"] and "C:\\" not in r["error"]
    assert "1번째 동작(열기)" in r["error"] and "찾지 못했습니다" in r["error"]
    for e, want in ((OSError(None, "x", "https://secret", 1155), "열 프로그램이 없습니다"), (PermissionError(13, "x"), "권한")):
        assert want in dk._public_error({"type": "open"}, e)


def test_confirm_is_enforced_by_server(monkeypatch):
    d = Deck({"pages": [{"name": "a", "buttons": [_btn(0, [{"type": "action", "action": "lock_workstation"}]),
                                                  _btn(1, confirm=True), _btn(2)]}]}, mock=True)
    lock, conf, plain = (b["id"] for b in d.snapshot()[0]["buttons"])
    for bid in (lock, conf):
        r = d.run(bid)
        assert r["ok"] and r.get("armed") and not any(h[1] == bid for h in d.history)   # 첫 누름은 실행 안 함
        r = d.run(bid)
        assert r["ok"] and not r.get("armed") and d.history[-1][1] == bid             # 두 번째에 실행
    assert d.run(plain).get("armed") is None and d.history[-1][1] == plain
    t = [1000.0]
    monkeypatch.setattr(dk.time, "monotonic", lambda: t[0])
    assert d.run(lock).get("armed")
    t[0] += dk.CONFIRM_WINDOW_S + 1                                                        # 너무 늦으면 다시 처음부터
    assert d.run(lock).get("armed")


def test_send_keys_always_releases(monkeypatch):
    sent = []

    def fake_send(events):
        sent.append(events)
        if len(sent) == 1:
            raise OSError("막힘")
    monkeypatch.setattr(dk, "_send", fake_send)
    monkeypatch.setattr(dk, "_key_event", lambda vk, up: (vk, 0, 2 if up else 0))
    with pytest.raises(OSError):
        dk.send_keys([0x11, 0x43])
    assert sent[-1] == [(0x43, 0, 2), (0x11, 0, 2)]   # 누르기가 실패해도 떼기는 보냄


def test_local_mode_rejects_dns_rebinding():
    """로컬 모드(토큰 없음)에서 남의 도메인을 127.0.0.1로 돌린 웹페이지는 버튼을 보거나 누를 수 없다."""
    app = _app()
    bid = app.state.deck.snapshot()[0]["buttons"][5]["id"]
    with TestClient(app, base_url="http://evil.example:8000", client=LOCAL) as c:
        assert c.get("/api/deck").status_code == 403
        assert c.post(f"/api/deck/run/{bid}").status_code == 403
        assert c.post("/api/quick/lock").status_code == 403
    assert not app.state.deck.history
    with _local(app) as c:
        assert c.post(f"/api/deck/run/{bid}").status_code == 200


def test_save_rejects_too_many_buttons():
    d = Deck({}, mock=True)
    ok, errs = d.replace([{"name": "a", "buttons": [_btn(i % dk.SLOTS) for i in range(dk.SLOTS + 1)]}])
    assert not ok and any("15개까지" in e for e in errs)
