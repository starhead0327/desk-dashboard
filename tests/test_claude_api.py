"""v3 3번 페이지 API: hooks 이벤트 수신(이 PC에서만), 세션 목록, 직접 할 일 체크."""
import server
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50123)


def _app(**over):
    cfg = server.load_config()
    cfg.update({"mock": True, "lan_mode": False, **over})
    return server.create_app(cfg)


def ev(name, **kw):
    return {"session_id": "s-test", "cwd": r"C:\work\my-proj", "transcript_path": "", "hook_event_name": name, **kw}


def test_events_only_from_localhost():
    with TestClient(_app(), client=("192.168.0.50", 5000)) as c:
        assert c.post("/api/claude/events", json=ev("SessionStart")).status_code == 403
    with TestClient(_app()) as c:  # 기본 TestClient 주소("testclient")도 거부
        assert c.post("/api/claude/events", json=ev("SessionStart")).status_code == 403


def test_event_flow_and_badges():
    with TestClient(_app(), base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        assert c.post("/api/claude/events", json=ev("SessionStart")).json()["state"] == "input"
        assert c.post("/api/claude/events", json=ev("UserPromptSubmit", prompt="버그 고쳐줘\n자세히")).json()["state"] == "working"
        before = c.get("/api/badges").json()["claude_waiting"]
        r = c.post("/api/claude/events", json=ev("Notification", notification_type="permission_prompt", message="Bash 권한 필요"))
        assert r.json()["state"] == "approval"
        assert c.get("/api/badges").json()["claude_waiting"] == before + 1
        s = c.get("/api/claude/sessions/s-test").json()["session"]
        assert s["project"] == "my-proj" and s["last_prompt"] == "버그 고쳐줘" and s["state"] == "approval"
        assert c.post("/api/claude/events", json=ev("Stop", last_assistant_message="수정했습니다.\n테스트 통과.")).json()["state"] == "done"
        d = c.get("/api/claude/sessions").json()
        assert d["ok"] and any(x["id"] == "s-test" for x in d["sessions"])


def test_event_validation():
    with TestClient(_app(), base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        assert c.post("/api/claude/events", json={"hook_event_name": "Stop"}).status_code == 400   # session_id 없음
        assert c.post("/api/claude/events", json=ev("Bogus")).status_code == 400
        assert c.post("/api/claude/events", content=b"[1,2]", headers={"content-type": "application/json"}).status_code == 400
        assert c.post("/api/claude/events", content=b"x" * 70000, headers={"content-type": "application/json"}).status_code == 413
        assert c.get("/api/claude/sessions/none").status_code == 404


def test_lan_mode_loopback_with_foreign_host_is_rejected():
    """루프백에서 왔어도 Host가 localhost가 아니면(DNS 재바인딩) 토큰이 있어도 거절. 실제 훅은 127.0.0.1로 보낸다."""
    with TestClient(_app(lan_mode=True, api_token="abc"), client=LOCAL) as c:
        assert c.post("/api/claude/events", json=ev("SessionStart")).status_code == 403
        assert c.post("/api/claude/events", json=ev("SessionStart"), headers={"X-API-Token": "abc"}).status_code == 403
    with TestClient(_app(lan_mode=True, api_token="abc"), base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        assert c.post("/api/claude/events", json=ev("SessionStart"), headers={"X-API-Token": "abc"}).status_code == 200


def test_mock_sessions_and_todo(client):
    d = client.get("/api/claude/sessions").json()
    assert d["mock"] and d["sessions"] and "today" in d
    done = next(s for s in d["sessions"] if (s.get("summary") or {}).get("todos"))
    r = client.post(f"/api/claude/sessions/{done['id']}/todo", json={"index": 0, "done": True})
    assert r.status_code == 200
    assert client.get(f"/api/claude/sessions/{done['id']}").json()["session"]["todos_done"][0] is True
    assert client.post(f"/api/claude/sessions/{done['id']}/todo", json={"index": 99, "done": True}).status_code == 400


def test_events_reject_browser_requests():
    """PC 브라우저로 연 다른 웹페이지가 가짜 세션을 넣지 못한다(로컬 모드, 토큰 없음)."""
    with TestClient(_app(), base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        # text/plain 단순 POST(프리플라이트 없음) → 거부
        r = c.post("/api/claude/events", content=b'{"session_id":"x","hook_event_name":"SessionStart"}',
                   headers={"content-type": "text/plain"})
        assert r.status_code == 415
        # Origin이 붙은 요청(브라우저) → 거부. hook(urllib)은 Origin을 붙이지 않는다
        r = c.post("/api/claude/events", json=ev("SessionStart"), headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        assert c.post("/api/claude/events", json=ev("SessionStart")).status_code == 200


def test_new_session_is_not_waiting():
    """새로 연 세션(SessionStart)은 빨간 점·큰 카드 대상이 아니고, 알림으로 온 입력 대기만 센다."""
    with TestClient(_app(), base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        base = c.get("/api/badges").json()["claude_waiting"]
        c.post("/api/claude/events", json=ev("SessionStart", source="startup"))
        s = c.get("/api/claude/sessions/s-test").json()["session"]
        assert s["state"] == "input" and s["waiting"] is False
        assert c.get("/api/badges").json()["claude_waiting"] == base
        c.post("/api/claude/events", json=ev("Notification", notification_type="auth_success", message="ok"))
        assert c.get("/api/badges").json()["claude_waiting"] == base
        c.post("/api/claude/events", json=ev("Notification", notification_type="idle_prompt"))
        s = c.get("/api/claude/sessions/s-test").json()["session"]
        assert s["waiting"] is True and c.get("/api/badges").json()["claude_waiting"] == base + 1
