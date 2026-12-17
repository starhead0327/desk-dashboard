"""v3 2번 페이지 API(mock 모드): 일정·할 일."""
import server
from fastapi.testclient import TestClient


def test_schedule_week_mock(client):
    d = client.get("/api/schedule").json()
    assert d["ok"] and d["week"]["source"] == "mock" and len(d["week"]["days"]) == 7
    assert d["hours"] == [8, 24]
    assert d["status"]["connected"] is False
    assert d["week"]["events"], "mock 일정이 있어야 한다"
    nxt = client.get("/api/schedule?week=1").json()["week"]
    assert nxt["week_start"] > d["week"]["week_start"]
    assert client.get("/api/schedule?week=99").status_code == 422


def test_tasks_add_complete_undo(client):
    d = client.get("/api/tasks").json()
    assert d["ok"] and d["lists"] and d["list_id"]
    list_id, before = d["list_id"], len(d["tasks"])

    r = client.post("/api/tasks", json={"list_id": list_id, "title": "  우유 사기 ", "due": "2026-12-31"})
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["title"] == "우유 사기" and task["due"] == "2026-12-31"
    assert len(client.get(f"/api/tasks?list_id={list_id}").json()["tasks"]) == before + 1  # 캐시 즉시 갱신

    r = client.post("/api/tasks/done", json={"list_id": list_id, "task_id": task["id"], "done": True})
    assert r.status_code == 200 and r.json()["ok"]
    ids = [t["id"] for t in client.get(f"/api/tasks?list_id={list_id}").json()["tasks"]]
    assert task["id"] not in ids
    r = client.post("/api/tasks/done", json={"list_id": list_id, "task_id": task["id"], "done": False})  # 되돌리기
    assert r.status_code == 200
    ids = [t["id"] for t in client.get(f"/api/tasks?list_id={list_id}").json()["tasks"]]
    assert task["id"] in ids


def test_tasks_validation(client):
    assert client.post("/api/tasks", json={"title": ""}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "due": "2026-13-40"}).status_code == 400
    assert client.post("/api/tasks/done", json={"task_id": "없는-항목"}).status_code in (400, 404)


def test_task_writes_need_token_in_lan_mode():
    cfg = server.load_config()
    cfg.update(mock=True, lan_mode=True, api_token="t0k3n")
    with TestClient(server.create_app(cfg)) as c:
        assert c.post("/api/tasks", json={"title": "x"}).status_code == 401
        assert c.post("/api/tasks/done", json={"task_id": "x"}).status_code == 401
        assert c.get("/api/tasks").status_code == 401  # 할 일은 개인 정보라 LAN 모드에서는 조회도 토큰 필요(v3)
        assert c.get("/api/tasks", headers={"X-API-Token": "t0k3n"}).status_code == 200
        ok = c.post("/api/tasks", json={"title": "x"}, headers={"X-API-Token": "t0k3n"})
        assert ok.status_code == 200
