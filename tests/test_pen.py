"""6번 페이지: 펜 패드(태블릿 펜 → PC 펜 입력). mock으로 상태 전환·보안·끊김 처리를 확인."""
from fastapi.testclient import TestClient

import server
from controllers.pen_input import (F_BARREL, F_CONTACT, F_RANGE, FIRST_DOWN, FIRST_UP, PF_DOWN, PF_INCONTACT,
                                   PF_INRANGE, PF_UP, PF_UPDATE, SECOND_DOWN, SECOND_UP, PenInput)

LOCAL = ("127.0.0.1", 50000)
HOME = "gw-mock-home"                                # mock 네트워크 서명
ON = {"enabled": True, "home_networks": [HOME]}      # 늘 켜 둠 + 지금 네트워크가 집


def _app(**over):
    cfg = server.load_config(None)
    cfg.update({"mock": True, "lan_mode": False, **over})
    return server.create_app(cfg)


def test_off_by_default_and_only_pc_can_turn_on():
    with TestClient(_app()) as c:   # 기본 TestClient 주소는 다른 기기로 본다
        st = c.get("/api/pen").json()
        assert st["ok"] and st["on"] is False and st["local"] is False and len(st["monitors"]) == 2
        ev = {"ev": [[0.5, 0.5, 0, 0, 0, F_RANGE]]}
        r = c.post("/api/pen/input", json=ev)
        assert r.status_code == 403 and r.json()["off"] is True
        assert c.post("/api/pen/power", json={"on": True}).status_code == 403   # 태블릿이 스스로 켤 수 없다
    with TestClient(_app(pen={"home_networks": [HOME]}), base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        assert c.get("/api/pen").json()["local"] is True
        assert c.post("/api/pen/power", json={"on": True}).json()["on"] is True
        assert c.post("/api/pen/input", json={"ev": [[0.5, 0.5, 0, 0, 0, F_RANGE]]}).json()["ok"]
        assert c.post("/api/pen/power", json={"on": False}).json()["on"] is False


def test_enabled_in_config_and_validation():
    with TestClient(_app(pen=ON)) as c:
        assert c.get("/api/pen").json()["on"] is True
        assert c.post("/api/pen/input", json={"ev": [[0.1, 0.2, 0.5, 0, 0, F_RANGE | F_CONTACT]]}).json()["ok"]
        assert c.post("/api/pen/input", json={"ev": [[0.1, 0.2, 0.5]]}).status_code == 422    # 값 6개
        assert c.post("/api/pen/input", json={"ev": [[0.1] * 7]}).status_code == 422
        assert c.post("/api/pen/input", json={"ev": []}).status_code == 422
        assert c.post("/api/pen/input", json={"ev": [[0, 0, 0, 0, 0, 1]] * 129}).status_code == 422
        assert c.post("/api/pen/input", json={"mon": 99, "ev": [[0, 0, 0, 0, 0, 1]]}).status_code == 422
        assert c.post("/api/pen/input", json={"ev": [["a", 0, 0, 0, 0, 1]]}).status_code == 422


def test_lan_mode_needs_token():
    with TestClient(_app(lan_mode=True, api_token="tok", pen=ON)) as c:
        ev = {"ev": [[0.5, 0.5, 0, 0, 0, F_RANGE]]}
        assert c.post("/api/pen/input", json=ev).status_code == 401
        assert c.post("/api/pen/input", json=ev, headers={"X-API-Token": "tok"}).status_code == 200


def _flags(p):
    return [(f[0], f[7]) for f in p.frames]


def test_stroke_sequence_and_mapping():
    p = PenInput(ON, mock=True)
    # 2번 모니터(2560×1440, 왼쪽 1920)의 가운데 → 화면 좌표로
    p.feed(1, [[0.5, 0.5, 0, 0, 0, F_RANGE]])
    assert p.frames[-1][1:3] == (1920 + round(0.5 * 2559), round(0.5 * 1439))
    p.feed(1, [[0.5, 0.5, 0.5, 10, -20, F_RANGE | F_CONTACT], [0.6, 0.5, 1.0, 10, -20, F_RANGE | F_CONTACT],
               [0.6, 0.5, 0, 0, 0, F_RANGE], [0.6, 0.5, 0, 0, 0, 0]])
    fl = _flags(p)
    assert fl[0] == (PF_INRANGE | PF_UPDATE, 0)                                   # 호버
    assert fl[1][0] & (PF_DOWN | PF_INCONTACT) == PF_DOWN | PF_INCONTACT and fl[1][1] == FIRST_DOWN
    assert fl[2][0] & PF_INCONTACT and fl[2][0] & PF_UPDATE
    assert fl[3] == (PF_INRANGE | PF_UP, FIRST_UP)                                # 뗌
    assert fl[4] == (PF_UPDATE, 0)                                                # 범위 밖
    assert p.frames[1][3] == 512 and p.frames[2][3] == 1024 and p.frames[1][4:6] == (10, -20)   # 필압·기울기


def test_barrel_is_second_button_and_bad_values_dropped():
    p = PenInput(ON, mock=True)
    p.feed(0, [[0.2, 0.2, 0.4, 0, 0, F_RANGE | F_CONTACT | F_BARREL], [0.2, 0.2, 0, 0, 0, F_RANGE]])
    changes = [f[7] for f in p.frames]
    assert SECOND_DOWN in changes and SECOND_UP in changes
    n = len(p.frames)
    p.feed(0, [[float("nan"), 0, 0, 0, 0, F_RANGE]])
    assert len(p.frames) == n
    p.feed(0, [[5, -3, 9, 400, -400, F_RANGE | F_CONTACT]])   # 범위 밖 값은 잘라서
    x, y, pres, tx, ty = p.frames[-1][1:6]
    assert (x, y, pres, tx, ty) == (1919, 0, 1024, 90, -90)


def test_lost_connection_lifts_pen():
    p = PenInput(ON, mock=True)
    p.feed(0, [[0.5, 0.5, 0.5, 0, 0, F_RANGE | F_CONTACT]])
    p.tick(now=p._last + 0.1)
    assert p._contact   # 아직 기다림
    p.tick(now=p._last + p.CONTACT_TIMEOUT_S + 0.1)
    assert not p._contact and not p._range
    assert _flags(p)[-2:] == [(PF_INRANGE | PF_UP, FIRST_UP), (PF_UPDATE, 0)]


def test_turning_off_lifts_pen():
    p = PenInput(ON, mock=True)
    p.feed(0, [[0.5, 0.5, 0.5, 0, 0, F_RANGE | F_CONTACT]])
    p.set_on(False)
    assert not p._contact and _flags(p)[-1] == (PF_UPDATE, 0)
    assert p.feed(0, [[0.5, 0.5, 0, 0, 0, F_RANGE]])["ok"] is False


def test_page_in_default_order():
    with TestClient(_app()) as c:
        ids = [x["id"] for x in c.get("/api/pages").json()["pages"]]
        assert ids[-1] == "pen"


def test_closed_rejects_input():
    p = PenInput(ON, mock=True)
    p.feed(0, [[0.5, 0.5, 0.5, 0, 0, F_RANGE | F_CONTACT]])
    p.close()
    assert not p._contact and p.on is False
    assert p.feed(0, [[0.5, 0.5, 0.5, 0, 0, F_RANGE | F_CONTACT]])["ok"] is False


def test_screen_background():
    with TestClient(_app()) as c:
        assert c.get("/api/pen/screen").status_code == 403          # 꺼져 있으면 화면도 안 줌
    with TestClient(_app(pen=ON)) as c:
        r = c.get("/api/pen/screen?mon=1&w=800")
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
        assert r.headers["cache-control"] == "no-store"
        sig = r.headers["x-shot-sig"]
        assert c.get(f"/api/pen/screen?since={sig}").status_code == 204   # 바뀐 게 없으면 그림 없이
        assert c.get("/api/pen/screen?w=50").status_code == 422


def test_screen_needs_token_in_lan_mode():
    with TestClient(_app(lan_mode=True, api_token="tok", pen=ON)) as c:
        assert c.get("/api/pen/screen").status_code == 401
        assert c.get("/api/pen").status_code == 401
        assert c.get("/api/pen/screen", headers={"X-API-Token": "tok"}).status_code == 200


def test_screen_fast_and_quality_params():
    with TestClient(_app(pen=ON)) as c:
        assert c.get("/api/pen/screen?w=1360&q=60&fast=1").status_code == 200
        assert c.get("/api/pen/screen?q=10").status_code == 422
        assert c.get("/api/pen/screen?q=99").status_code == 422


class _Net:
    def __init__(self, sig):
        self.sig = sig

    def __call__(self):
        return self.sig


def test_home_only_follows_network():
    net = _Net(HOME)
    p = PenInput(ON, mock=True, net_fn=net)
    assert p.on is True and p.at_home is True
    p.feed(0, [[0.5, 0.5, 0.5, 0, 0, F_RANGE | F_CONTACT]])
    net.sig = "gw-cafe"
    p.check_network()                                   # 집을 벗어나면 바로 끄고 펜도 뗀다
    assert p.on is False and p.at_home is False and not p._contact
    assert p.feed(0, [[0.5, 0.5, 0, 0, 0, F_RANGE]])["ok"] is False
    assert p.set_on(True) and p.on is False             # 집이 아니면 PC에서도 켤 수 없다(이유를 돌려줌)
    net.sig = None
    p.check_network()
    assert p.on is False
    net.sig = HOME
    p.check_network()                                   # 집으로 돌아오면 설정대로 다시 켠다
    assert p.on is True


def test_home_only_respects_user_off_and_unregistered():
    net = _Net(HOME)
    p = PenInput({"enabled": True}, mock=True, net_fn=net)   # 집이 아직 등록되지 않음
    assert p.on is False and p.at_home is False
    p = PenInput(ON, mock=True, net_fn=net)
    assert p.set_on(False) is None and p.on is False
    net.sig = "gw-cafe"; p.check_network()
    net.sig = HOME; p.check_network()
    assert p.on is False                                # PC에서 끈 뒤에는 집에 돌아와도 저절로 켜지 않는다
    assert p.set_on(True) is None and p.on is True


def test_home_only_off_keeps_old_behavior():
    p = PenInput({"enabled": True, "home_only": False}, mock=True, net_fn=_Net(None))
    assert p.on is True
    p.check_network()
    assert p.on is True


def test_register_home_is_local_only_and_saved(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text('{"api_token": "keep", "pen": {"enabled": true}}', encoding="utf-8")
    cfg = server.load_config(cfg_file)
    cfg.update({"mock": True, "lan_mode": False, "_config_path": str(cfg_file)})
    app = server.create_app(cfg)
    net = _Net(HOME)
    app.state.pen._net_fn = net
    # 태블릿은 못 바꾼다(lifespan 없이 요청만: 펜이 닫히지 않게)
    assert TestClient(app).post("/api/pen/home", json={"action": "add"}).status_code == 403
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        st = c.get("/api/pen").json()
        assert st["on"] is False and st["at_home"] is False and st["network_known"] is True
        assert c.post("/api/pen/power", json={"on": True}).status_code == 409
        r = c.post("/api/pen/home", json={"action": "add"}).json()
        assert r["ok"] and r["saved"] is True and r["on"] is True and r["at_home"] is True
        assert "home_networks" not in r                                       # 서명은 화면에 내보내지 않는다
        import json
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert data["api_token"] == "keep" and data["pen"] == {"enabled": True, "home_networks": [HOME]}
        r = c.post("/api/pen/home", json={"action": "clear"}).json()
        assert r["ok"] and r["on"] is False
        assert c.post("/api/pen/home", json={"action": "x"}).status_code == 422
        net.sig = None
        assert c.post("/api/pen/home", json={"action": "add"}).status_code == 409   # 네트워크를 모르면 등록 불가


def test_brief_unknown_network_does_not_cut_stroke():
    net = _Net(HOME)
    p = PenInput(ON, mock=True, net_fn=net)
    p.feed(0, [[0.5, 0.5, 0.5, 0, 0, F_RANGE | F_CONTACT]])
    net.sig = None                                       # ARP 한두 번 실패
    for _ in range(p.UNKNOWN_GRACE - 1):
        assert p.check_network() is True and p.on is True and p._contact
    net.sig = HOME
    p.check_network()
    net.sig = None
    for _ in range(p.UNKNOWN_GRACE - 1):
        p.check_network()
    assert p.on is True                                  # 집 신호를 다시 받으면 실패 횟수는 처음부터
    p.check_network()
    assert p.on is False and not p._contact              # 계속 못 읽으면 끈다
    net.sig = "gw-cafe"
    p2 = PenInput(ON, mock=True, net_fn=_Net(HOME)); p2._net_fn = net
    p2.check_network()
    assert p2.on is False                                # 다른 네트워크로 확인되면 바로 끈다


def test_manual_on_comes_back_home():
    net = _Net(HOME)
    p = PenInput({"home_networks": [HOME]}, mock=True, net_fn=net)   # 설정은 꺼짐, PC에서 켬
    assert p.on is False and p.set_on(True) is None and p.on is True
    net.sig = "gw-cafe"; p.check_network()
    assert p.on is False
    net.sig = HOME; p.check_network()
    assert p.on is True                                  # PC에서 켜 둔 상태도 집으로 돌아오면 되살린다


def test_stale_network_result_is_dropped():
    net = _Net(HOME)
    p = PenInput(ON, mock=True, net_fn=net)

    def slow_home():
        p._net_fn = _Net("gw-cafe")
        p.check_network()                                # 그사이 더 새 확인(카페)이 끝나 펜을 끔
        return HOME                                      # 먼저 시작한 확인은 옛 '집' 결과를 늦게 돌려준다
    p._net_fn = slow_home
    p.check_network()
    assert p.on is False and p.at_home is False          # 옛 결과가 펜을 다시 켜지 않는다


def test_closed_stays_off():
    p = PenInput(ON, mock=True, net_fn=_Net(HOME))
    p.close()
    assert p.set_on(True) and p.on is False
    assert p.check_network() is None and p.on is False
    assert p.probe()["ok"] in (True, False) and p.on is False


def test_reregister_moves_home_to_end():
    p = PenInput({"home_networks": [HOME] + [f"gw-{i}" for i in range(7)]}, mock=True, net_fn=_Net(HOME))
    p.add_home()
    assert p.home_networks[-1] == HOME and len(p.home_networks) == 8
    p._net_fn = _Net("gw-new"); p.add_home()
    assert HOME in p.home_networks and "gw-0" not in p.home_networks



def test_grace_not_used_after_clear_and_off_after_close_is_ok():
    net = _Net(HOME)
    p = PenInput(ON, mock=True, net_fn=net)
    assert p.on is True
    p.clear_home()
    assert p.on is False                                 # 등록을 지우면 유예 없이 바로 끈다
    p = PenInput(ON, mock=True, net_fn=net)
    net.sig = None
    p.clear_home()
    assert p.on is False
    p.close()
    assert p.set_on(False) is None                       # 끝난 뒤 '끄기'는 오류가 아니다


def test_set_on_and_add_home_use_their_own_reading():
    net = _Net("gw-cafe")
    p = PenInput(ON, mock=True, net_fn=net)
    assert p.on is False
    net.sig = HOME
    assert p.set_on(True) is None and p.on is True and p.at_home is True   # 옛 '카페' 상태가 아닌 지금 읽은 값으로
    q = PenInput({"enabled": True}, mock=True, net_fn=_Net("gw-office"))
    q.add_home()
    assert q.home_networks == ["gw-office"] and q.on is True
