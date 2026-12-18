"""v3 페이지 구조: 페이지 목록, 배지, 정적 파일 재검증."""
import server
from fastapi.testclient import TestClient


def test_pages_default_order(client):
    d = client.get("/api/pages").json()
    assert [p["id"] for p in d["pages"]] == ["system", "schedule", "claude", "reentry", "kakao", "pen"]
    assert all(p["enabled"] for p in d["pages"])


def test_pages_from_config_strings_and_disabled():
    cfg = server.load_config()
    cfg.update(mock=True, lan_mode=False, pages=["claude", {"id": "system", "enabled": False}, 3, {"x": 1}])
    with TestClient(server.create_app(cfg)) as c:
        d = c.get("/api/pages").json()
    assert d["pages"] == [{"id": "claude", "enabled": True}, {"id": "system", "enabled": False}]


def test_badges_shape(client):
    d = client.get("/api/badges").json()
    assert d["ok"] is True
    for k in ("alerts", "claude_waiting", "reentry_card"):
        assert k in d
    assert isinstance(d["alerts"], int)


def test_static_revalidate_and_pager_script(client):
    r = client.get("/static/pages/pager.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    html = client.get("/").text
    assert 'id="pager"' in html and 'id="pg-system"' in html and "/static/pages/pager.js" in html
    # 1번 페이지: 상단 바 + 카드(시계 카드·전원 계획은 v4 개편에서 상단 바·빠른 실행으로 바뀜)
    for card in ("topbar", "media", "quick", "ai", "audio", "cpu", "gpu", "ram", "net", "disk", "proc"):
        assert f'id="{card}"' in html
    for gone in ('id="clock"', 'id="ctrl"', "/api/power"):
        assert gone not in html
