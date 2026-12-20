"""LAN 모드 보조 기능 테스트 (네트워크 설정은 읽기만 하며, 방화벽 점검은 끈 상태로 테스트)."""
import json

import lan
import server
from fastapi.testclient import TestClient


def _cfg_file(tmp_path, **over):
    data = {"port": 8000, "lan_mode": True, "api_token": "", "process": {"top_n": 5}}
    data.update(over)
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def test_ensure_config_file_copies_example(tmp_path):
    ex = tmp_path / "config.example.json"
    ex.write_text('{"lan_mode": true}', encoding="utf-8")
    cfg = tmp_path / "config.json"
    assert lan.ensure_config_file(cfg, ex) is True
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"lan_mode": True}
    cfg.write_text('{"lan_mode": false}', encoding="utf-8")
    assert lan.ensure_config_file(cfg, ex) is False  # 기존 파일은 덮어쓰지 않음
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"lan_mode": False}


def test_token_generated_and_persisted(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_LAN_MODE")  # conftest가 끈 LAN 모드를 파일 값(true)대로
    p = _cfg_file(tmp_path)
    cfg = server.load_config(p)
    tok = lan.ensure_api_token(cfg, p)
    assert tok and len(tok) >= 24 and cfg["api_token"] == tok
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["api_token"] == tok and saved["process"] == {"top_n": 5}  # 다른 키 보존
    # 두 번째 실행: 저장된 토큰을 그대로 사용
    cfg2 = server.load_config(p)
    assert lan.ensure_api_token(cfg2, p) is None and cfg2["api_token"] == tok
    assert not (tmp_path / "config.json.tmp").exists()


def test_no_token_when_not_lan_or_already_set(tmp_path, monkeypatch):
    p = _cfg_file(tmp_path, lan_mode=False)
    cfg = server.load_config(p)
    cfg["lan_mode"] = False
    assert lan.ensure_api_token(cfg, p) is None
    assert json.loads(p.read_text(encoding="utf-8"))["api_token"] == ""
    # 환경변수로 토큰을 준 경우 파일에 쓰지 않음
    p2 = _cfg_file(tmp_path)
    monkeypatch.setenv("DASHBOARD_LAN_MODE", "1")
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "from-env")
    cfg = server.load_config(p2)
    assert lan.ensure_api_token(cfg, p2) is None and cfg["api_token"] == "from-env"
    assert json.loads(p2.read_text(encoding="utf-8"))["api_token"] == ""


def test_token_save_failure_falls_back_to_memory(tmp_path):
    missing_dir = tmp_path / "nope" / "config.json"
    cfg = {"lan_mode": True, "api_token": ""}
    tok = lan.ensure_api_token(cfg, missing_dir)
    assert tok and cfg["api_token"] == tok and not missing_dir.exists()


def test_generated_token_works_with_app(tmp_path):
    p = _cfg_file(tmp_path)
    cfg = server.load_config(p)
    cfg["lan_mode"] = True  # conftest가 env로 LAN을 꺼 두었으므로 명시적으로 켬
    tok = lan.ensure_api_token(cfg, p)
    with TestClient(server.create_app(cfg)) as c:
        assert c.get("/api/state").json()["lan_mode"] is True
        assert c.post("/api/volume", json={"level": 20}).status_code == 401
        assert c.post("/api/volume", json={"level": 20}, headers={"X-API-Token": tok}).status_code == 200


def test_lan_ipv4s_shape():
    ips = lan.lan_ipv4s()
    assert isinstance(ips, list)
    for d in ips:
        assert {"ip", "iface", "primary", "virtual"} <= d.keys()
        assert not d["ip"].startswith("127.")
    assert sum(d["primary"] for d in ips) <= 1


def test_startup_banner(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "lan_ipv4s", lambda: [
        {"ip": "172.20.0.1", "iface": "vEthernet (WSL)", "primary": False, "virtual": True, "private": True},
        {"ip": "192.168.0.23", "iface": "Wi-Fi", "primary": True, "virtual": False, "private": True},
    ])
    cfg = {"lan_mode": True, "api_token": "abc123"}
    b = lan.startup_banner("0.0.0.0", 8000, cfg, tmp_path / "config.json", True, check_firewall=False)
    assert "http://192.168.0.23:8000/?token=abc123" in b and "방금 새로 만듦" in b
    assert "172.20.0.1:8000/?token" not in b  # 가상 어댑터 주소는 접속 주소로 안내하지 않음
    local = lan.startup_banner("127.0.0.1", 8000, {"lan_mode": False}, tmp_path / "c.json", False, check_firewall=False)
    assert "adb reverse" in local and "token" not in local


def test_firewall_check_never_raises(monkeypatch):
    import subprocess

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("powershell", 1)
    monkeypatch.setattr(subprocess, "run", boom)
    assert lan.windows_network_check(8000) == []


# ---------------- 토큰 재발급(회전): 이 PC에서만, 예전 토큰은 바로 막힘, 새 토큰은 화면·로그에 내보내지 않음 ----------------
def _lan_app(tmp_path):
    p = _cfg_file(tmp_path, api_token="old-token-123")
    cfg = server.load_config(p)
    cfg.update(mock=True, lan_mode=True, _config_path=str(p))
    return server.create_app(cfg), p


TABLET = dict(base_url="http://192.168.0.10:8000", client=("192.168.0.20", 50000))
PC = dict(base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))


def test_rotate_token_from_pc_blocks_old_token(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("DASHBOARD_API_TOKEN", raising=False)
    app, p = _lan_app(tmp_path)
    with TestClient(app, **TABLET) as tab, TestClient(app, **PC) as pc:
        old = {"X-API-Token": "old-token-123"}
        assert tab.get("/api/deck", headers=old).status_code == 200
        r = pc.post("/api/token/rotate")
        assert r.status_code == 200 and r.json() == {"ok": True, "saved": True}   # 새 토큰은 응답에 없다
        new = json.loads(p.read_text(encoding="utf-8"))["api_token"]
        assert new and new != "old-token-123" and len(new) >= 24
        assert tab.get("/api/deck", headers=old).status_code == 401             # 예전 토큰은 바로 막힘
        assert tab.get("/api/deck", headers={"X-API-Token": new}).status_code == 200
        pair = pc.get("/api/pair")
        if pair.status_code == 200:                                               # LAN 주소가 있는 PC: QR에 새 토큰
            assert new in pair.json()["url"]
    assert new not in caplog.text                                                # 로그에 새 토큰을 남기지 않음


def test_rotate_token_refused_from_tablet_even_with_token(tmp_path):
    app, p = _lan_app(tmp_path)
    with TestClient(app, **TABLET) as tab:
        r = tab.post("/api/token/rotate", headers={"X-API-Token": "old-token-123"})
        assert r.status_code == 403
    assert json.loads(p.read_text(encoding="utf-8"))["api_token"] == "old-token-123"


def test_rotate_token_refused_when_token_comes_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "env-token")
    p = _cfg_file(tmp_path, api_token="x")
    try:
        lan.rotate_api_token({"api_token": "env-token"}, p)
        assert False, "환경변수 토큰은 바꾸지 않아야 함"
    except ValueError as e:
        assert "DASHBOARD_API_TOKEN" in str(e)
    assert json.loads(p.read_text(encoding="utf-8"))["api_token"] == "x"


def test_rotate_token_command_offline_writes_file_without_printing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DASHBOARD_API_TOKEN", raising=False)
    p = _cfg_file(tmp_path, api_token="old")
    monkeypatch.setattr(server, "_post_local", lambda port, path, timeout=15.0: None)   # 서버 꺼짐
    monkeypatch.setattr(server, "_port_listening", lambda port: False)
    assert server.rotate_token_command({"api_token": "old"}, p, 8000) == 0
    new = json.loads(p.read_text(encoding="utf-8"))["api_token"]
    out = capsys.readouterr().out
    assert new != "old" and new not in out and "태블릿 연결" in out
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["process"] == {"top_n": 5}                                       # 다른 설정은 그대로


def test_rotate_token_command_refuses_when_port_busy_but_unreachable(tmp_path, monkeypatch, capsys):
    """127.0.0.1로 안 닿는데 포트는 쓰이는 중(--host로 LAN 주소만 연 서버 등): 파일만 바꾸면 그 서버는 예전 토큰을 계속 받으므로 바꾸지 않는다."""
    monkeypatch.delenv("DASHBOARD_API_TOKEN", raising=False)
    p = _cfg_file(tmp_path, api_token="old")
    monkeypatch.setattr(server, "_post_local", lambda port, path, timeout=15.0: None)
    monkeypatch.setattr(server, "_port_listening", lambda port: True)
    assert server.rotate_token_command({"api_token": "old"}, p, 8000) == 1
    assert json.loads(p.read_text(encoding="utf-8"))["api_token"] == "old"
    assert "바꾸지 않았습니다" in capsys.readouterr().out


def test_post_local_tells_refused_from_timeout():
    """연결 거부 = 서버 없음(None). 받아 놓고 답이 없으면 = 서버가 바쁨(오류): 이때 '서버 꺼짐' 경로로 가면 안 된다."""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    assert server._post_local(free, "/x", timeout=1.0) is None   # Windows는 거부까지 2초쯤 걸려도 None
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)                 # 받기만 하고 답하지 않는 서버
    try:
        r = server._post_local(srv.getsockname()[1], "/x", timeout=0.5)
        assert r is not None and r["ok"] is False and "답하지" in r["error"]
    finally:
        srv.close()


def test_rotate_token_command_uses_running_server(monkeypatch, capsys, tmp_path):
    calls = []
    monkeypatch.setattr(server, "_post_local", lambda port, path, timeout=15.0: calls.append(path) or {"ok": True, "saved": True})
    assert server.rotate_token_command({}, tmp_path / "config.json", 8000) == 0
    assert calls == ["/api/token/rotate"] and "실행 중인 서버" in capsys.readouterr().out


def test_temporary_token_is_not_logged(caplog):
    cfg = server.load_config(None)
    cfg.update(mock=True, lan_mode=True, api_token="")
    server.create_app(cfg)
    assert cfg["api_token"] and cfg["api_token"] not in caplog.text
