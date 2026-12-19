"""v3 페이지 구조: 페이지 목록, 배지, 정적 파일 재검증."""
import server
from fastapi.testclient import TestClient


def test_pages_default_order(client):
    d = client.get("/api/pages").json()
    assert [p["id"] for p in d["pages"]] == ["system", "deck", "schedule", "work", "kakao", "pen"]
    assert all(p["enabled"] for p in d["pages"])
    # 작업(Claude+재진입)과 펜 패드는 기본으로 숨김 — 기기마다 '페이지'에서 다시 켬
    assert {p["id"] for p in d["pages"] if p["hidden"]} == {"work", "pen"}


def test_pages_from_config_strings_and_disabled():
    cfg = server.load_config()
    cfg.update(mock=True, lan_mode=False, pages=["schedule", {"id": "system", "enabled": False}, 3, {"x": 1}])
    with TestClient(server.create_app(cfg)) as c:
        d = c.get("/api/pages").json()
    # 예전 설정 파일에 없는 새 페이지(버튼)는 기본 순서대로 바로 앞 페이지(system) 뒤에 들어간다
    assert d["pages"] == [{"id": "schedule", "enabled": True, "hidden": False},
                          {"id": "system", "enabled": False, "hidden": False},
                          {"id": "deck", "enabled": True, "hidden": False}]


def test_pages_legacy_claude_reentry_become_work():
    """예전 설정의 claude·reentry 두 장은 '작업' 한 장으로: 하나라도 켜져 있으면 켜짐, 둘 다 숨겨야 숨김."""
    cfg = server.load_config()
    cfg.update(mock=True, lan_mode=False, pages=[
        "system", {"id": "claude", "enabled": False}, {"id": "reentry", "enabled": True, "hidden": True}, "claude"])
    with TestClient(server.create_app(cfg)) as c:
        d = c.get("/api/pages").json()
    assert d["pages"] == [{"id": "system", "enabled": True, "hidden": False},
                          {"id": "deck", "enabled": True, "hidden": False},
                          {"id": "work", "enabled": True, "hidden": False}]


def test_pages_legacy_merge_ignores_hidden_of_disabled_row():
    """하나는 끄고 하나는 숨겼으면 합친 '작업'은 숨김(꺼진 줄의 hidden:false가 보이게 만들지 않음)."""
    cfg = server.load_config()
    cfg.update(mock=True, lan_mode=False, pages=[{"id": "claude", "enabled": False}, {"id": "reentry", "hidden": True}])
    with TestClient(server.create_app(cfg)) as c:
        d = c.get("/api/pages").json()
    assert d["pages"] == [{"id": "deck", "enabled": True, "hidden": False}, {"id": "work", "enabled": True, "hidden": True}]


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
    for card in ("topbar", "media", "quick", "ai", "audio", "cpu", "gpu", "ram", "io", "net", "disk", "proc", "pagesBtn"):
        assert f'id="{card}"' in html
    for gone in ('id="clock"', 'id="ctrl"', "/api/power", 'id="netSpark"', 'id="netMeta"'):
        assert gone not in html
    # 작업 페이지 = claude.js·reentry.js 조각을 work.js가 묶음(조각이 먼저 실려야 함)
    i_c, i_r, i_w = (html.index(f"/static/pages/{n}.js") for n in ("claude", "reentry", "work"))
    assert i_c < i_w and i_r < i_w and html.index("/static/pages/work.js") < html.index("/static/pages/pager.js")
