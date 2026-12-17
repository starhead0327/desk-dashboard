"""v3 4번 페이지 API(mock 모드)와 LAN 모드 개인 정보 조회 보호."""
import server
from fastapi.testclient import TestClient


def _app(**over):
    cfg = server.load_config()
    cfg.update({"mock": True, "lan_mode": False, **over})
    return server.create_app(cfg)


def test_reentry_mock_shape(client):
    d = client.get("/api/reentry").json()
    assert d["ok"] and d["status"]["mock"] and d["today"]["segments"] and d["today"]["apps"]
    assert d["privacy"]["ai_summary"] is False and "KakaoTalk.exe" in d["privacy"]["exclude_apps"]
    assert d["card"] and d["card"]["top"]
    assert client.get("/api/badges").json()["reentry_card"] is not None  # 로컬 모드: 카드 포함


def test_reentry_pause_dismiss_focus(client):
    assert client.post("/api/reentry/pause", json={"paused": True}).json()["status"]["paused"] is True
    assert client.post("/api/reentry/pause", json={"paused": False}).json()["status"]["paused"] is False
    card = client.get("/api/reentry").json()["card"]
    assert client.post("/api/reentry/dismiss", json={"id": card["id"]}).json()["ok"]
    r = client.post("/api/reentry/focus", json={"segment_id": 1})
    assert r.status_code == 409 and r.json()["ok"] is False   # mock 모드에서는 창 전환 안 함
    assert client.post("/api/reentry/focus", json={"segment_id": 0}).status_code == 422
    assert client.post("/api/reentry/focus", json={"hwnd": 123}).status_code == 422  # 창 번호를 직접 받지 않음


def test_lan_mode_private_reads_need_token():
    with TestClient(_app(lan_mode=True, api_token="tok")) as c:
        for path in ("/api/reentry", "/api/schedule", "/api/tasks", "/api/claude/sessions"):
            assert c.get(path).status_code == 401, path
            assert c.get(path, headers={"X-API-Token": "tok"}).status_code == 200, path
        # 숫자 배지는 공개, 창 제목이 든 재진입 카드는 토큰이 있어야
        b = c.get("/api/badges").json()
        assert b["ok"] and b["reentry_card"] is None and "_private_ok" not in b
        assert c.get("/api/badges", headers={"X-API-Token": "tok"}).json()["reentry_card"] is not None
        assert c.get("/api/state").status_code == 200   # 1번 페이지 조회는 기존처럼
        assert c.post("/api/reentry/pause", json={"paused": True}).status_code == 401
