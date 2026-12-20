"""되돌릴 수 없는 동작(전원 끄기) 보호: 바로 실행하지 않고 취소할 수 있는 카운트다운(태블릿·PC 양쪽에서 취소).
진짜 전원 끄기는 절대 부르지 않는다: 실행 함수는 모두 가짜로 바꿔 끼운다."""
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

import server
from controllers import quick_actions as qa
from controllers.deck import Deck
from controllers.power_guard import IRREVERSIBLE, PowerCountdown

LOCAL = ("127.0.0.1", 50000)


class FakeNotice:
    """PC 확인 창 대신: 띄운 것·남은 초·닫힘을 기록하고, 사용자가 [취소]를 누른 것처럼 할 수 있다."""
    def __init__(self):
        self.shown, self.ticks, self.closed, self.on_cancel = [], [], 0, None

    def show(self, label, seconds, on_cancel):
        self.shown.append((label, seconds))
        self.on_cancel = on_cancel
        outer = self

        class H:
            def tick(self, left):
                outer.ticks.append(left)

            def close(self):
                outer.closed += 1

        return H()


def _wait(cond, s=3.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def _pc(seconds=0.3):
    n = FakeNotice()
    return PowerCountdown(seconds=seconds, notice=n), n


# ---------------- 카운트다운 자체 ----------------
def test_runs_only_after_countdown():
    pc, n = _pc(0.3)
    ran = []
    r = pc.start("전원 끄기", lambda: ran.append(1))
    assert r["started"] and r["pending"] and 0 < r["left"] <= 0.3 and r["label"] == "전원 끄기"
    assert not ran and n.shown == [("전원 끄기", 0.3)]                # 바로 실행하지 않고 PC 화면에 확인 창
    assert _wait(lambda: ran == [1])
    st = pc.status()
    assert not st["pending"] and st["last"]["result"] == "done" and n.closed == 1   # 실행 직전 확인 창을 닫음


def test_cancel_from_tablet_stops_it_and_closes_pc_notice():
    pc, n = _pc(0.5)
    ran = []
    pc.start("전원 끄기", lambda: ran.append(1))
    assert pc.cancel("tablet")
    time.sleep(0.7)
    assert not ran and n.closed == 1
    assert pc.status()["last"] == {**pc.status()["last"], "result": "cancelled", "by": "tablet"}
    assert not pc.cancel("tablet")                                    # 두 번째 취소는 할 것이 없음


def test_cancel_from_pc_notice():
    pc, n = _pc(0.5)
    ran = []
    pc.start("전원 끄기", lambda: ran.append(1))
    n.on_cancel()                                                     # PC 확인 창에서 [취소]
    time.sleep(0.7)
    assert not ran and pc.status()["last"]["by"] == "pc_notice" and n.closed == 0   # 이미 닫히는 창은 다시 닫지 않음


def test_late_pc_notice_does_not_cancel_the_next_one():
    pc, n = _pc(0.2)
    pc.start("전원 끄기", lambda: None)
    first_cancel = n.on_cancel
    assert _wait(lambda: not pc.status()["pending"])
    ran = []
    pc.start("전원 끄기", lambda: ran.append(1))
    first_cancel()                                                    # 지난번 창이 늦게 닫히며 [취소]로 돌아옴
    assert pc.status()["pending"] and _wait(lambda: ran == [1])


def test_only_one_at_a_time_and_no_cancel_after_it_ran():
    pc, n = _pc(0.2)
    gate, ran = threading.Event(), []

    def slow():
        ran.append(1)
        gate.wait(2)

    assert pc.start("전원 끄기", slow)["started"]
    again = pc.start("전원 끄기", lambda: ran.append(99))
    assert again["started"] is False and again["pending"]             # 걸려 있는 동안 또 걸지 않음
    assert _wait(lambda: ran == [1])
    assert not pc.cancel("tablet")                                    # 이미 실행되기 시작한 것은 취소되지 않는다고 알림
    gate.set()


def test_failure_is_reported():
    pc, n = _pc(0.1)

    def boom():
        raise OSError("shutdown.exe 없음")

    pc.start("전원 끄기", boom)
    assert _wait(lambda: (pc.status()["last"] or {}).get("result") == "failed")


def test_dangerous_builtins_are_all_guarded():
    """전원·재시작·로그오프 같은 이름의 내장 동작은 모두 카운트다운 목록에 있어야 한다(새로 넣을 때 빠뜨리지 않게)."""
    risky = [k for k in qa.BUILTINS if any(w in k for w in ("power", "shutdown", "restart", "reboot", "logoff", "logout",
                                                           "sign_out", "signout", "hibernate"))]
    assert risky and set(risky) <= IRREVERSIBLE
    assert all(qa.BUILTINS[k][2] for k in IRREVERSIBLE)                # 두 번 누르기도 그대로


# ---------------- 덱(잘 준비처럼 묶음 끝의 전원 끄기)·빠른 실행 ----------------
@pytest.mark.skipif(sys.platform != "win32", reason="덱 실행은 Windows 전용")
def test_deck_bundle_runs_steps_then_counts_down_power_off():
    pc, n = _pc(0.4)
    log = []
    d = Deck({"pages": [{"name": "밤", "buttons": [{"slot": 0, "label": "잘 준비", "steps": [
        {"type": "action", "action": "media_play_pause"}, {"type": "action", "action": "power_off"}]}]}]},
        extra_actions={"media_play_pause": ("재생", lambda: log.append("pause"), False),
                       "power_off": ("전원 끄기", lambda: log.append("OFF"), True)},   # 진짜 전원 끄기 대신
        countdown=pc)
    bid = d.pages[0]["buttons"][0]["id"]
    assert d.view(False)["pages"][0]["buttons"][0]["countdown"] is True
    assert d.run(bid)["armed"]                                        # 두 번 누르기는 그대로
    r = d.run(bid)
    assert r["ok"] and r["countdown"]["pending"] and log == ["pause"]   # 앞 단계는 했고 전원 끄기는 아직
    assert pc.cancel("tablet")
    time.sleep(0.6)
    assert log == ["pause"]                                           # 취소하면 끄지 않음
    d.run(bid)
    d.run(bid)
    assert _wait(lambda: log == ["pause", "pause", "OFF"])              # 취소하지 않으면 카운트다운 뒤에 실행


@pytest.mark.skipif(sys.platform != "win32", reason="빠른 실행은 Windows 전용")
def test_quick_action_power_off_goes_through_countdown(monkeypatch):
    log = []
    monkeypatch.setitem(qa.BUILTINS, "power_off", ("전원 끄기", lambda: log.append("OFF"), True))   # 진짜 전원 끄기 대신
    pc, n = _pc(0.4)
    q = qa.QuickActions([{"id": "off", "action": "power_off"}], countdown=pc)
    assert q.list()[0]["countdown"] is True
    r = q.run("off")
    assert r["ok"] and r["countdown"]["pending"] and not log
    assert pc.cancel("pc")
    time.sleep(0.6)
    assert not log


# ---------------- API: 토큰만으로는 바로 꺼지지 않고, 태블릿(토큰)·PC에서 취소 ----------------
def _lan_app():
    cfg = server.load_config(None)
    cfg.update({"mock": True, "lan_mode": True, "api_token": "tok123", "quick_actions": [{"id": "off", "action": "power_off"}]})
    return server.create_app(cfg)


def test_api_countdown_and_cancel_from_tablet():
    app = _lan_app()
    tablet = dict(base_url="http://192.168.0.10:8000", client=("192.168.0.20", 50000))
    with TestClient(app, **tablet) as c:
        h = {"X-API-Token": "tok123"}
        r = c.post("/api/quick/off", headers=h).json()
        assert r["ok"] and r["countdown"]["pending"]                  # 토큰으로 불러도 바로 실행하지 않는다
        st = c.get("/api/power").json()
        assert st["pending"] and st["label"] == "전원 끄기" and st["left"] <= 10
        assert c.post("/api/power/cancel").status_code == 401         # 취소도 토큰이 필요(남이 대신 못 함)
        r = c.post("/api/power/cancel", headers=h)
        assert r.status_code == 200 and not r.json()["pending"] and r.json()["last"]["by"] == "tablet"
        assert c.post("/api/power/cancel", headers=h).status_code == 409


def test_api_cancel_from_pc_and_shutdown_cancels():
    app = _lan_app()
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        assert c.post("/api/quick/off").json()["countdown"]["pending"]
        r = c.post("/api/power/cancel")
        assert r.status_code == 200 and r.json()["last"]["by"] == "pc"
        assert c.post("/api/quick/off").json()["countdown"]["pending"]
    assert not app.state.power.status()["pending"]                    # 서버가 꺼지면 걸려 있던 것은 실행하지 않음
    assert app.state.power.status()["last"]["by"] == "server"


def test_api_deck_button_reports_countdown_flag():
    cfg = server.load_config(None)
    cfg.update({"mock": True, "lan_mode": False, "deck": {"pages": [{"name": "밤", "buttons": [
        {"slot": 0, "label": "잘 준비", "steps": [{"type": "action", "action": "power_off"}]}]}]}})
    app = server.create_app(cfg)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        b = c.get("/api/deck").json()["pages"][0]["buttons"][0]
        assert b["countdown"] and b["confirm"]
        assert c.post(f"/api/deck/run/{b['id']}").json()["armed"]
        r = c.post(f"/api/deck/run/{b['id']}").json()
        assert r["countdown"]["pending"] and c.get("/api/power").json()["pending"]
        assert c.post("/api/power/cancel").status_code == 200


# ---------------- 리뷰 뒤 보강 ----------------
def test_close_cancels_and_blocks_new_ones():
    pc, n = _pc(0.3)
    ran = []
    assert pc.start("전원 끄기", lambda: ran.append(1))["started"]
    assert pc.close("server")
    r = pc.start("전원 끄기", lambda: ran.append(2))      # 종료 중에 들어온 요청
    assert not r["started"] and not r["pending"] and "끄는 중" in r["error"]
    time.sleep(0.5)
    assert ran == [] and pc.status()["last"]["by"] == "server" and n.closed == 1


def test_cancel_while_notice_is_opening_still_closes_it():
    """PC 확인 창을 띄우는 사이 취소가 들어와도 창이 남지 않는다(cancel이 아직 창을 모를 때)."""
    pc_box = {}

    class SlowNotice(FakeNotice):
        def show(self, label, seconds, on_cancel):
            assert pc_box["pc"].cancel("server")            # 창을 만드는 도중 취소
            return super().show(label, seconds, on_cancel)

    n = SlowNotice()
    pc = PowerCountdown(seconds=0.3, notice=n)
    pc_box["pc"] = pc
    ran = []
    assert pc.start("전원 끄기", lambda: ran.append(1))["started"] is False
    time.sleep(0.5)
    assert n.closed == 1 and ran == [] and not pc.status()["pending"]


def test_shutdown_cancels_before_slow_cleanup():
    """서버 종료 정리(카톡 창 되돌리기 등)가 몇 초 걸려도 그 전에 취소된다."""
    app = _lan_app()
    seen = {}
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as c:
        assert c.post("/api/quick/off").json()["countdown"]["pending"]
        orig = app.state.kakao.close
        app.state.kakao.close = lambda: (seen.setdefault("pending", app.state.power.status()["pending"]), orig())
    assert seen == {"pending": False} and app.state.power.status()["last"]["by"] == "server"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows MessageBox")
def test_pc_notice_defaults_to_cancel_and_closes_even_before_it_appears():
    """확인 창의 기본 버튼은 [취소](치던 Enter가 [확인]을 누르지 않게). 창이 뜨기 전에 닫으라고 해도 뜨면 닫는다. 진짜 창은 띄우지 않는다."""
    from controllers.power_guard import _MessageBoxNotice
    posted, flags, gone = [], [], threading.Event()
    finds = {"n": 0}

    class U:
        def MessageBoxW(self, h, text, title, f):
            flags.append(f)
            gone.wait(3)
            return 2

        def FindWindowW(self, cls, title):
            finds["n"] += 1
            return 555 if finds["n"] >= 4 else 0           # 처음 몇 번은 아직 창이 없음

        def PostMessageW(self, h, msg, w, l):
            posted.append((h, msg))
            gone.set()

        def SetWindowTextW(self, h, t):
            pass

    nb = object.__new__(_MessageBoxNotice)
    nb.u = U()
    cancelled = []
    h = nb.show("전원 끄기", 10, lambda: cancelled.append(1))
    h.close()
    assert _wait(lambda: posted == [(555, 0x0010)])
    assert flags and flags[0] & 0x300 == 0x100          # MB_DEFBUTTON2
    time.sleep(0.1)
    assert cancelled == []                              # 우리가 닫은 것은 사용자 취소로 세지 않는다


def test_ctrl_c_cancels_countdown_right_away():
    """Ctrl+C: uvicorn이 연결을 기다리느라 lifespan 정리가 늦어도, 콘솔 처리기가 먼저 전원 끄기를 취소한다(정상 종료는 uvicorn에 맡김)."""
    pc, n = _pc(5.0)
    pc.start("전원 끄기", lambda: pytest.fail("실행됨"))
    cleaned = []
    run_once, on_console = server.make_exit_guard(lambda: cleaned.append(1), on_interrupt=lambda: pc.close("server"))
    assert on_console(0) is False                       # CTRL_C_EVENT: 다음 처리기(uvicorn)로
    assert not pc.status()["pending"] and pc.status()["last"]["by"] == "server"
    assert cleaned == []                                # 느린 정리는 lifespan이 한다
