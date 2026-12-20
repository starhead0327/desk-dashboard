"""5번 페이지: 카카오톡 채팅창 분할 보기(화면 따기·방 열기). 모두 mock으로 확인."""
import struct
import zlib

from fastapi.testclient import TestClient

import server
from collectors.kakao import KakaoService, bgra_to_rgb, downscale_rgb, png_rgb


def _png_size(b: bytes) -> tuple[int, int]:
    assert b[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", b[16:24])


def test_png_encoder_roundtrip():
    rgb = bytes([10, 20, 30, 40, 50, 60]) * 3  # 2×3
    png = png_rgb(2, 3, rgb)
    assert _png_size(png) == (2, 3)
    idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
    raw = zlib.decompress(idat)
    assert raw == b"".join(b"\x00" + rgb[y * 6:(y + 1) * 6] for y in range(3))


def test_bgra_and_downscale():
    assert bgra_to_rgb(bytes([1, 2, 3, 255, 4, 5, 6, 255])) == bytes([3, 2, 1, 6, 5, 4])
    rgb = bytes(range(4 * 2 * 3))  # 4×2
    w, h, out = downscale_rgb(4, 2, rgb, 2)
    assert (w, h) == (2, 1) and out == rgb[0:3] + rgb[6:9]
    assert downscale_rgb(4, 2, rgb, 0) == (4, 2, rgb)


def test_list_shot_same_and_states(client):
    d = client.get("/api/kakao").json()
    assert d["ok"] and d["running"] and len(d["windows"]) == 3
    assert "Mock 가족방" in d["recent"]
    r = client.get("/api/kakao/shot/1001?w=105")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"
    assert _png_size(r.content) == (105, 180)
    sig = r.headers["x-shot-sig"]
    assert client.get(f"/api/kakao/shot/1001?since={sig}").status_code == 204   # 바뀐 게 없으면 그림 없이
    assert KakaoService({"keep_minimized_visible": False}, mock=True).shot(1003)["status"] == "minimized"
    assert client.get("/api/kakao/shot/999").status_code == 404                 # 카톡 채팅창이 아님


def test_open_and_focus(client):
    r = client.post("/api/kakao/open", json={"name": "새 방"}).json()
    assert r["ok"] and r["title"] == "새 방"
    d = client.get("/api/kakao").json()
    assert any(w["title"] == "새 방" for w in d["windows"]) and d["recent"][0] == "새 방"
    assert client.post("/api/kakao/open", json={"name": "새 방"}).json()["id"] == r["id"]  # 이미 열린 방은 그 창
    assert client.post("/api/kakao/open", json={"name": ""}).status_code == 422
    assert client.post("/api/kakao/open", json={"name": "a\nb"}).status_code == 409
    assert client.post("/api/kakao/focus", json={"id": 1001}).status_code == 200
    assert client.post("/api/kakao/focus", json={"id": 5}).status_code == 409


def test_recent_saved_locally(tmp_path):
    p = tmp_path / "kakao_recent.json"
    k = KakaoService({}, mock=True, recent_path=p)
    k.windows()
    assert p.exists() and "Mock 친구" in KakaoService({}, mock=True, recent_path=p).recent()


def test_kakao_needs_token_on_lan(cfg):
    cfg.update(lan_mode=True, api_token="tok123")
    app = server.create_app(cfg)
    with TestClient(app, base_url="http://192.168.0.10:8000", client=("192.168.0.20", 50000)) as c:
        assert c.get("/api/kakao").status_code == 401
        assert c.get("/api/kakao/shot/1001").status_code == 401
        assert c.post("/api/kakao/open", json={"name": "x"}).status_code == 401
        assert c.get("/api/kakao", headers={"X-API-Token": "tok123"}).status_code == 200


def test_disabled():
    k = KakaoService({"enabled": False})
    assert k.windows()["available"] is False and k.shot(1)["status"] == "error"


def test_downscale_never_below_requested_width():
    rgb = bytes(760 * 2 * 3)
    assert downscale_rgb(760, 2, rgb, 650)[0] == 760   # 반으로 줄이면 380 < 650이라 흐려짐 → 그대로
    assert downscale_rgb(760, 2, rgb, 380)[0] == 380


def test_shot_id_range_and_png_cache(client):
    assert client.get("/api/kakao/shot/99999999999999999999").status_code == 404   # 창 번호 범위 밖
    assert client.post("/api/kakao/focus", json={"id": 2 ** 63}).status_code == 422
    a = client.get("/api/kakao/shot/1001?w=105").content
    b = client.get("/api/kakao/shot/1001?w=105").content
    assert a == b   # 같은 화면·같은 폭이면 같은 PNG(다시 압축하지 않음)


def test_shot_gives_up_when_busy():
    k = KakaoService({}, mock=True)
    k._lock.acquire()
    try:
        import time as _t
        t0 = _t.monotonic()
        r = k.shot(1001)
        assert r["status"] == "error" and _t.monotonic() - t0 < 3   # 멈춘 캡처 뒤에 요청이 무한정 쌓이지 않음
    finally:
        k._lock.release()


def test_crop_to_message_list():
    from collectors.kakao import crop_bgra
    w, h = 20, 20
    bgra = bytes(i % 251 for i in range(w * h * 4))
    cw, ch, out = crop_bgra(w, h, bgra, (2, 3, 12, 15))
    assert (cw, ch) == (10, 12)
    assert out == b"".join(bgra[(y * w + 2) * 4:(y * w + 12) * 4] for y in range(3, 15))
    assert crop_bgra(w, h, bgra, (0, 0, 99, 99))[:2] == (20, 20)    # 범위 밖은 그림 안으로
    assert crop_bgra(40, 40, bytes(40 * 40 * 4), (5, 5, 6, 6))[:2] == (40, 40)   # 너무 작으면 자르지 않음


# ---------------- 최소화된 창도 보이게: 투명하게 숨기기(이미 층 창이면 화면 밖 주차) ----------------
class _U:
    """가짜 user32: 창 상태는 FakeWin.st에 둔다."""
    def __init__(self, fw):
        self.fw = fw

    def IsIconic(self, h):
        return self.fw.st[h]["iconic"]

    def IsWindow(self, h):
        return h in self.fw.st

    def IsWindowVisible(self, h):
        return h in self.fw.st

    def IsHungAppWindow(self, h):
        return self.fw.st.get(h, {}).get("hung", False)

    def IsChild(self, parent, c):   # 가짜 창 번호: 자식은 부모 번호 뒤에 두 자리를 붙인 것(2001 → 200101)
        return c // 100 == parent

    def ShowWindow(self, h, cmd):
        self.fw.calls.append(("show", h, cmd))
        if cmd == 4:
            self.fw.st[h]["iconic"] = False
        return True

    def SetWindowPos(self, *a):
        return True

    def ShowWindowAsync(self, h, cmd):
        self.fw.calls.append(("show_async", h, cmd))
        if cmd in (6, 7):   # SW_MINIMIZE: 최소화하고 초점은 다음 창(30)으로 · SW_SHOWMINNOACTIVE: 최소화만
            self.fw.st[h]["iconic"], self.fw.st[h]["rect"] = True, [-32000, -32000, -31840, -31970]
            if cmd == 6 and self.fw.fg == h:
                self.fw.fg = 30
        return True

    def GetForegroundWindow(self):
        return self.fw.fg

    def SetForegroundWindow(self, h):
        self.fw.fg = h
        return True

    def FlashWindow(self, *a):
        return True


class FakeWin:
    """카톡 채팅창 두 개(10: 최소화, 20: 보통)와 다른 프로그램 창(30)이 있는 화면 1920×1080."""
    VS = (0, 0, 1920, 1080)

    def __init__(self):
        self.u = _U(self)
        self.fg = 30
        self.calls = []
        self.st = {
            10: {"iconic": True, "rect": [-32000, -32000, -31840, -31970], "normal": [100, 100, 520, 820], "flags": 0, "kakao": True},
            20: {"iconic": False, "rect": [600, 100, 1020, 820], "normal": [600, 100, 1020, 820], "flags": 0, "kakao": True},
            30: {"iconic": False, "rect": [0, 0, 800, 600], "normal": [0, 0, 800, 600], "flags": 0, "kakao": False},
        }

    # KakaoService가 쓰는 _Win 메서드
    def top_windows(self):
        return list(self.st)

    def pid(self, h):
        return 7 if self.st[h]["kakao"] else 8

    def cls(self, h):
        return "EVA_Window_Dblclk" if self.st[h]["kakao"] else "Notepad"

    def has_child_class(self, h, name):
        return self.st[h]["kakao"]

    def title(self, h):
        return f"방{h}"

    def rect(self, h):
        l, t, r, b = self.st[h]["rect"]
        return r - l, b - t

    def screen_rect(self, h):
        return tuple(self.st[h]["rect"])

    def virtual_screen(self):
        return self.VS

    def work_area(self):
        return (0, 0, 1920, 1040)

    def foreground(self):
        return self.fg

    def placement(self, h):
        s = self.st[h]
        return {"flags": s["flags"], "normal": list(s["normal"]), "min": [0, 0], "max": [0, 0]}

    def set_placement(self, h, pl, show, wait=True):
        self.calls.append(("place", h, show, list(pl["normal"])))
        s = self.st[h]
        s["normal"] = list(pl["normal"])
        if show == 7:
            s["iconic"], s["rect"] = True, [-32000, -32000, -31840, -31970]
        else:   # 실제 Windows처럼 화면 밖 위치는 화면 안으로 당긴다
            l, t, r, b = pl["normal"]
            dx = min(0, self.VS[2] - r) + max(0, self.VS[0] - l)
            dy = min(0, self.VS[3] - b) + max(0, self.VS[1] - t)
            s["iconic"], s["rect"] = False, [l + dx, t + dy, r + dx, b + dy]
        return True

    def move(self, h, x, y):
        self.calls.append(("move", h, x, y))
        s = self.st[h]
        l, t, r, b = s["rect"]
        s["rect"] = [x, y, x + r - l, y + b - t]
        s["normal"] = list(s["rect"])
        return True

    def no_transitions(self, h, on):
        self.calls.append(("anim_off" if on else "anim_on", h))

    def exstyle(self, h):
        return self.st[h].get("ex", 0x110)

    def is_ghost(self, h):
        return self.exstyle(h) & 0x80020 == 0x80020

    def alpha(self, h):
        return self.st[h].get("alpha", 0 if self.is_ghost(h) else 255)

    def ghost(self, h, on, orig):
        if self.st[h].get("hung"):   # 실제 _Win.ghost처럼 바로 응답하지 않는 창은 건드리지 않는다
            return False
        self.calls.append(("ghost" if on else "unghost", h))
        cur = self.exstyle(h)
        self.st[h]["ex"] = (cur | 0x80020) if on else ((cur & ~0x80020) | (orig & 0x80020))
        return True

    def to_bottom(self, h):
        self.calls.append(("bottom", h))
        return True

    def vscroll(self, lst, lines):
        self.calls.append(("vscroll", lst, lines))
        return True

    def capture(self, h, content_only=True, with_input=False):
        assert self.st[h]["kakao"] and not self.st[h]["iconic"]   # 카톡 창만, 최소화 아닌 상태에서만 그린다
        self.with_input = with_input
        self.last_box = (0, 90, 420, 820) if with_input else (10, 90, 410, 700)   # 대화 목록(키보드 연결 중엔 창 폭 전체 + 입력칸까지)
        self.last_list = (10, 90, 410, 700)                                         # 누르기를 받는 대화 목록
        return 4, 4, b"\x10\x20\x30\xff" * 16

    # 태블릿 조작
    def child_at(self, h, sx, sy):
        return h * 100 + 1     # 대화 목록 자식 창

    def post_click(self, target, sx, sy):
        self.calls.append(("click", target, sx, sy))
        return True

    def post_wheel(self, target, sx, sy, n):
        self.calls.append(("wheel", target, sx, sy, n))
        return True

    def child(self, parent, cls, after=None):
        return {"RICHEDIT50W": parent * 100 + 2, "EVA_VH_ListControl_Dblclk": parent * 100 + 1}.get(cls)

    def force_foreground(self, h, focus=None):
        self.calls.append(("fg", h, focus))
        self.fg = h
        return True

    def bring_front(self, h):
        self.fg = h
        return True


def _ghosted(fw, h):
    """PC 화면에는 안 보이게 투명하게 숨긴 채 복원된 상태(제자리)."""
    return not fw.st[h]["iconic"] and fw.is_ghost(h)


def _back(fw, h, home=(100, 100, 520, 820)):
    """원래 스타일로 돌아왔고 복원 위치도 원래대로."""
    return fw.st[h].get("ex", 0x110) == 0x110 and fw.st[h]["normal"] == list(home)


def _svc(tmp_path=None, **cfg):
    fw = FakeWin()
    s = KakaoService(cfg, win=fw, parked_path=tmp_path / "kakao_parked.json" if tmp_path else None)
    s._kakao_pids = lambda max_age=5.0: {7}
    s._ensure_watch = lambda: None   # 감시는 테스트에서 _watch_tick으로 직접 돌린다
    return s, fw


def test_minimized_window_is_ghosted_in_place_and_captured(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    d = s.windows()
    assert d["keep_visible"] and next(w for w in d["windows"] if w["id"] == 10)["minimized"]
    assert all(w["id"] != 30 for w in d["windows"])          # 다른 프로그램 창은 목록에 없다
    r = s.shot(10, max_w=0)
    assert r["status"] == "ok" and r["w"] == 4
    assert _ghosted(fw, 10) and fw.st[10]["rect"] == [100, 100, 520, 820]   # 화면 안 제자리, 투명·마우스 통과
    kinds = [c[0] for c in fw.calls]
    # 애니메이션 끄고, 최소화된 채 먼저 투명하게(PC 화면에 한 번도 안 비치게), 활성화 없이 복원, z 순서 맨 아래로
    assert kinds[:4] == ["anim_off", "ghost", "place", "bottom"] and fw.calls[2][2] == 4
    w10 = next(w for w in s.windows()["windows"] if w["id"] == 10)
    assert w10["parked"] and not w10["minimized"]
    assert (tmp_path / "kakao_parked.json").exists()            # 강제로 꺼져도 원래 스타일·자리를 알 수 있게
    assert s._load_parked()[10]["ex"] == 0x110


def test_already_layered_window_falls_back_to_offscreen(tmp_path, monkeypatch):
    """이미 층 창인 창은 투명도를 건드리지 않고 예전처럼 모든 모니터 바깥으로 옮긴다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    fw.st[10]["ex"] = 0x80110
    assert s.shot(10)["status"] == "ok"
    st = fw.st[10]
    assert not st["iconic"] and st["rect"][0] >= FakeWin.VS[2] and st["rect"][2] - st["rect"][0] == 420
    assert [c[0] for c in fw.calls][:3] == ["anim_off", "place", "move"] and "ex" not in s._parked[10]
    s.close()
    assert st["iconic"] and st["normal"] == [100, 100, 520, 820] and st["ex"] == 0x80110


def test_parked_window_returns_home_when_user_picks_it(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s._parked_done[10] = 0.0         # 옮기고 시간이 지난 뒤
    fw.fg = 10                       # 작업 표시줄·Alt+Tab으로 그 창을 고름
    s._watch_tick()
    assert fw.st[10]["rect"] == [100, 100, 520, 820] and not fw.st[10]["iconic"]
    assert _back(fw, 10) and ("unghost", 10) in fw.calls         # 제자리 그대로 다시 보이게
    assert fw.calls[-1] == ("anim_on", 10)                       # 애니메이션은 다시 켠다
    assert 10 not in s._parked and not (tmp_path / "kakao_parked.json").exists()


def test_close_restores_and_reminimizes(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s.close()
    assert fw.st[10]["iconic"] and _back(fw, 10)                  # 다시 최소화한 뒤 원래 스타일로
    kinds = [c[0] for c in fw.calls]
    assert kinds.index("unghost") > kinds.index("show_async")    # 안 보이는 채로 최소화한 다음에 되돌린다
    assert fw.st[20]["rect"] == [600, 100, 1020, 820]            # 보통 창은 건드리지 않음


def test_focus_unparks_first(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    assert s.focus(10)["ok"]
    assert fw.st[10]["rect"] == [100, 100, 520, 820] and fw.fg == 10 and _back(fw, 10)


def test_keep_visible_off_keeps_old_behavior(tmp_path):
    s, fw = _svc(tmp_path, keep_minimized_visible=False)
    assert s.shot(10)["status"] == "minimized"
    assert fw.st[10]["iconic"] and not fw.calls
    assert s.windows()["keep_visible"] is False


def test_orphan_offscreen_window_is_adopted_and_recovered(tmp_path, monkeypatch):
    """서버가 강제로 꺼져 숨긴 채 남은 창: 새 서버가 시작하자마자 파일의 원래 자리·스타일로 되돌려 최소화한다.
    시작 뒤에 생긴(기록 없는) 화면 밖 창은 앞으로 오면 작업 영역 가운데로."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s2 = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")   # 강제 종료 뒤 새 서버
    s2._kakao_pids = lambda max_age=5.0: {7}
    s2._ensure_watch = lambda: None
    s2.start()
    assert fw.st[10]["iconic"] and _back(fw, 10) and 10 not in s2._parked
    assert not (tmp_path / "kakao_parked.json").exists()
    # 기록이 없는 화면 밖 창은 앞으로 오면 작업 영역 가운데로
    fw.st[20]["rect"] = [5000, 0, 5420, 720]
    fw.fg = 20
    s2._watch_tick()
    l, t, r, b = fw.st[20]["rect"]
    assert 0 <= l and r <= 1920 and b <= 1040 and r - l == 420


def test_watch_ignores_non_kakao_windows(tmp_path):
    s, fw = _svc(tmp_path)
    fw.st[30]["rect"] = [5000, 0, 5800, 600]   # 화면 밖에 있는 다른 프로그램 창
    fw.fg = 30
    s._watch_tick()
    assert fw.st[30]["rect"] == [5000, 0, 5800, 600] and not fw.calls


def test_watch_cleanup_skips_fresh_park_then_drops_moved(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    fw.st[10]["ex"] = 0x80110                       # 화면 밖 주차(예전 방식)
    s.shot(10)
    fw.st[10]["rect"] = [200, 200, 620, 920]      # 누군가 화면 안으로 옮김
    s._watch_tick(True)
    assert 10 in s._parked                          # 막 옮긴 창은 3초 동안 건드리지 않음
    s._parked_at[10] = 0.0
    s._watch_tick(True)
    assert 10 not in s._parked


def test_half_ghost_window_is_put_back(tmp_path, monkeypatch):
    """숨기기 비트 일부가 풀리면(안 보이는데 클릭은 막는 상태가 될 수 있음) 다시 최소화하고 원래 스타일로."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["ex"] = 0x80110                       # 투명 통과 비트만 빠짐
    s._parked_at[10] = 0.0
    s._watch_tick(True)
    assert fw.st[10]["iconic"] and _back(fw, 10) and 10 not in s._parked


def test_mock_minimized_visible(client):
    assert client.get("/api/kakao/shot/1003").status_code == 200
    w = next(w for w in client.get("/api/kakao").json()["windows"] if w["id"] == 1003)
    assert w["parked"] and not w["minimized"]


def test_foreground_minimized_window_is_not_parked(tmp_path):
    """최소화했는데 키보드가 아직 그 창에 있으면 옮기지 않는다(입력이 안 보이는 창으로 가지 않게)."""
    s, fw = _svc(tmp_path)
    fw.fg = 10
    r = s.shot(10)
    assert r["status"] == "minimized" and "다른 창" in r["error"]
    assert fw.st[10]["iconic"] and not fw.calls and 10 not in s._parked


def test_park_rolls_back_if_window_becomes_foreground(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    def bottom_and_activate(h):
        fw.fg = h           # 복원하면서 카톡이 앞 창이 돼 버린 경우
        return True
    fw.to_bottom = bottom_and_activate
    assert s.shot(10)["status"] == "minimized"
    assert fw.st[10]["iconic"] and _back(fw, 10) and 10 not in s._parked



def test_reminimized_parked_window_keeps_original_home(tmp_path, monkeypatch):
    """Win+D 등으로 화면 밖 창이 다시 최소화돼도, 다시 옮길 때 처음 원래 자리를 지킨다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["iconic"], fw.st[10]["rect"] = True, [-32000, -32000, -31840, -31970]   # rcNormal은 화면 밖 좌표인 채로
    s._cache.clear()
    assert s.shot(10)["status"] == "ok"
    assert s._parked[10]["normal"] == [100, 100, 520, 820]
    s.close()
    assert fw.st[10]["iconic"] and _back(fw, 10)


def test_not_parked_while_kakao_chat_window_has_keyboard(tmp_path):
    s, fw = _svc(tmp_path)
    fw.fg = 20                      # 다른 카톡 채팅창에 입력 중
    r = s.shot(10)
    assert r["status"] == "minimized" and "카톡" in r["error"] and not fw.calls


def test_parked_window_activated_right_after_park_is_reminimized_not_shown(tmp_path, monkeypatch):
    """옮긴 직후 초점이 그 창으로 넘어가면 PC 화면에 띄우지 않고 다시 최소화, 10초 쉰다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    assert s.shot(10)["status"] == "ok"
    fw.fg = 10                      # 카톡이 복원하면서 초점을 넘김
    s._watch_tick()
    assert fw.st[10]["iconic"] and _back(fw, 10) and 10 not in s._parked
    fw.fg = 30
    fw.calls.clear()
    s._cache.clear()
    assert s.shot(10)["status"] == "minimized" and not fw.calls   # 되풀이하지 않음


def test_adopted_window_is_shown_when_picked(tmp_path):
    """주인 없는 화면 밖 창을 맡은 직후 사용자가 고르면 다시 최소화하지 않고 보여 준다."""
    s, fw = _svc(tmp_path)
    fw.st[20]["rect"] = [5000, 0, 5420, 720]
    s.windows()
    assert 20 in s._parked
    fw.fg = 20
    s._watch_tick()
    l, t, r, b = fw.st[20]["rect"]
    assert not fw.st[20]["iconic"] and 0 <= l and r <= 1920


def test_orphan_ghost_window_without_record_is_shown_when_picked(tmp_path):
    """기록 파일까지 없어진 채 숨겨진 창: 숨기기 비트만 빼면 원래 스타일이다."""
    s, fw = _svc(tmp_path)
    fw.st[20]["ex"] = 0x110 | 0x80020
    s.windows()
    assert s._parked[20]["ex"] == 0x110
    fw.fg = 20
    s._watch_tick()
    assert fw.st[20]["ex"] == 0x110 and fw.st[20]["rect"] == [600, 100, 1020, 820] and 20 not in s._parked


def test_idle_parked_window_goes_back_to_minimized(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s._parked_at[10] = 0.0
    s._watch_tick(True)
    assert 10 in s._parked          # 방금 본 창은 그대로
    s._parked_seen[10] = 0.0        # 태블릿이 20초 넘게 그 방을 요청하지 않음
    s._watch_tick(True)
    assert fw.st[10]["iconic"] and _back(fw, 10) and 10 not in s._parked


def test_failed_unpark_is_retried(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["hung"] = True        # 카톡이 응답 없음: 스타일을 바꾸면 같이 멈추므로 미룬다
    s._parked_done[10] = 0.0
    fw.fg = 10
    s._watch_tick()
    assert 10 in s._parked and fw.is_ghost(10)   # 기록을 남겨 두고
    fw.st[10]["hung"] = False
    s._watch_tick()                 # 다음 감시 때 다시 시도
    assert fw.st[10]["rect"] == [100, 100, 520, 820] and _back(fw, 10) and 10 not in s._parked


def test_ghost_record_is_kept_while_unghost_fails_even_if_minimized(tmp_path, monkeypatch):
    """스타일을 못 되돌린 채 기록을 지우면, 나중에 PC에서 복원했을 때 안 보이는 창이 된다: 기록을 지키고 다시 시도."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    orig = fw.ghost
    fw.ghost = lambda h, on, ex: False
    s.close()
    assert fw.st[10]["iconic"] and 10 in s._parked and (tmp_path / "kakao_parked.json").exists()
    fw.ghost = orig
    s2 = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")   # 다음 서버 시작 때 되돌린다
    s2._kakao_pids = lambda max_age=5.0: {7}
    s2._ensure_watch = lambda: None
    s2.start()
    assert fw.st[10]["iconic"] and fw.st[10]["ex"] == 0x110 and 10 not in s2._parked


def test_recovery_runs_even_when_setting_turned_off(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)                      # 여기서 서버가 강제로 꺼졌다고 치고
    s2 = KakaoService({"keep_minimized_visible": False}, win=fw, parked_path=tmp_path / "kakao_parked.json")
    s2._kakao_pids = lambda max_age=5.0: {7}
    s2.start()
    assert fw.st[10]["iconic"] and _back(fw, 10)
    assert not (tmp_path / "kakao_parked.json").exists()


def test_reused_window_number_is_not_moved(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["kakao"] = False      # 카톡 창이 닫히고 그 번호를 다른 프로그램 창이 씀
    fw.calls.clear()
    fw.fg = 10
    s._watch_tick()
    assert not fw.calls and 10 not in s._parked


def test_failed_park_backs_off(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    fw.to_bottom = lambda h: False
    assert s.shot(10)["status"] == "minimized"
    assert fw.st[10]["iconic"] and _back(fw, 10)
    fw.calls.clear()
    s._cache.clear()
    r = s.shot(10)
    assert r["status"] == "minimized" and "잠시 후" in r["error"] and not fw.calls   # 10초 동안 다시 복원·최소화하지 않음


def test_maximized_original_is_maximized_again_when_picked(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    fw.st[10]["flags"] = 2          # 최대화한 채로 최소화했던 창
    s.shot(10)
    assert fw.calls[2][0] == "place" and fw.st[10]["rect"][2] - fw.st[10]["rect"][0] == 420   # 숨긴 동안은 보통 크기
    s._parked_done[10] = 0.0
    fw.fg = 10
    s._watch_tick()
    assert ("show_async", 10, 3) in fw.calls



def _open_env(s, fw, monkeypatch, new_id=40):
    """open()의 검색·Enter 경로: Enter를 누르면 카톡이 새 채팅창을 PC 화면 앞에 띄운다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda t: None)
    s._main_window = lambda: 99
    s._search_box = lambda m: 98
    fw.u.IsHungAppWindow = lambda h: False
    fw.set_text = lambda box, text: True
    def enter(box):
        fw.st[new_id] = {"iconic": False, "rect": [300, 100, 720, 820], "normal": [300, 100, 720, 820], "flags": 0, "kakao": True}
        fw.fg = new_id
    fw.press_enter = enter


def test_room_opened_from_tablet_is_hidden_from_pc(tmp_path, monkeypatch):
    s, fw = _svc(tmp_path)
    _open_env(s, fw, monkeypatch)
    r = s.open("방40")
    assert r["ok"] and r["id"] == 40
    st = fw.st[40]
    assert _ghosted(fw, 40) and st["rect"] == [300, 100, 720, 820]   # PC 화면에는 안 보이게(태블릿에서만 보임)
    assert fw.fg == 30                                          # 키보드는 원래 쓰던 창으로
    assert s._parked[40]["normal"] == [300, 100, 720, 820]      # PC에서 고르면 카톡이 띄운 자리로


def test_opening_minimized_room_never_restores_on_pc(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda t: None)
    s, fw = _svc(tmp_path)
    fw.fg = 10                      # 옮길 수 없는 상황(최소화한 창에 키보드)
    r = s.open("방10")
    assert r["ok"] and r.get("already")
    assert fw.st[10]["iconic"] and not any(c[0] == "show" for c in fw.calls)   # 예전처럼 PC 화면에 복원하지 않는다
    fw.fg = 30
    assert s.open("방10")["ok"] and _ghosted(fw, 10)


def test_open_keeps_pc_behavior_when_setting_off(tmp_path, monkeypatch):
    s, fw = _svc(tmp_path, keep_minimized_visible=False)
    _open_env(s, fw, monkeypatch)
    assert s.open("방40")["ok"]
    assert fw.st[40]["rect"] == [300, 100, 720, 820] and fw.fg == 40   # 설정을 끄면 카톡이 띄운 그대로



# ---------------- 태블릿에서 조작: 누르기·스크롤·PC 키보드 ----------------
def test_click_maps_tablet_point_to_window(tmp_path):
    s, fw = _svc(tmp_path)
    assert s.shot(20)["status"] == "ok"
    assert s.control(20, "click", 0.5, 0.5)["ok"]
    # 창 (600, 100) + 그림 위치(10, 90) + 그림 크기(400×610)의 가운데
    assert fw.calls[-1] == ("click", 2001, 600 + 10 + 200, 100 + 90 + 305)
    # 휠은 대화 목록에 스크롤 메시지로: 한 칸 4.5줄, 남은 반 줄은 다음 휠에(숨긴 창은 휠 메시지를 무시하므로)
    assert s.control(20, "wheel", 0.0, 1.0, 3)["ok"]
    assert fw.calls[-1] == ("vscroll", 2001, 13)
    assert s.control(20, "wheel", 0.0, 1.0, 1)["ok"] and fw.calls[-1] == ("vscroll", 2001, 5)
    assert s.control(20, "wheel", 0.0, 1.0, -2)["ok"] and fw.calls[-1] == ("vscroll", 2001, -9)
    fw.child = lambda parent, cls, after=None: None   # 대화 목록을 못 찾으면 예전처럼 휠 메시지
    assert s.control(20, "wheel", 0.0, 1.0, 3)["ok"]
    assert fw.calls[-1] == ("wheel", 2001, 610, 100 + 90 + 609, 3)


def test_control_refuses_bad_targets(tmp_path):
    s, fw = _svc(tmp_path)
    assert not s.control(20, "click", 0.5, 0.5)["ok"]               # 아직 화면을 받지 않음(위치를 모름)
    s.shot(20)
    assert not s.control(20, "click", 1.2, 0.5)["ok"]               # 그림 밖
    assert not s.control(20, "type", 0.5, 0.5)["ok"]                # 누르기·휠만
    assert not s.control(30, "click", 0.5, 0.5)["ok"]               # 카톡 창이 아님
    assert not s.control(10, "click", 0.5, 0.5)["ok"]               # 최소화
    assert not any(c[0] in ("click", "wheel") for c in fw.calls)
    off, fw2 = _svc(tmp_path, allow_control=False)
    off.shot(20)
    r = off.control(20, "click", 0.5, 0.5)
    assert not r["ok"] and "allow_control" in r["error"] and not off.keyboard(20, True)["ok"]


def test_keyboard_connect_keeps_parked_window_offscreen(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)                                   # 최소화된 창 → 화면 밖
    s._parked_done[10] = 0.0
    r = s.keyboard(10, True)
    assert r["ok"] and fw.calls[-1] == ("fg", 10, 1002) and fw.fg == 10   # 입력칸에 초점
    s._watch_tick()
    assert _ghosted(fw, 10)                        # 키보드가 연결돼 있는 동안 숨긴 그대로(PC 화면에 띄우지 않음)
    assert next(w for w in s.windows()["windows"] if w["id"] == 10)["keyboard"]
    s._cache.clear()
    s.shot(10)
    assert fw.with_input                           # 친 글자가 보이게 입력칸까지
    fw.fg = 30                                     # PC에서 다른 창을 누름 → 연결이 끊긴다
    s._watch_tick()
    assert s._kb == 10                             # 연결 직후(1.5초)는 앞 창이 바뀌는 중일 수 있어 그대로
    s._kb_at = 0.0
    s._watch_tick()
    assert s._kb is None and _ghosted(fw, 10) and fw.calls[-1] == ("bottom", 10)   # 맨 위로 올라왔던 숨긴 창을 다시 맨 아래로


def test_keyboard_disconnect_returns_focus(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(20)
    assert s.keyboard(20, True)["ok"] and fw.fg == 20
    assert s.keyboard(20, False)["ok"]
    assert fw.calls[-1] == ("fg", 30, None) and s._kb is None      # 연결 전에 쓰던 창으로


def test_kakao_control_api(client):
    assert client.post("/api/kakao/input", json={"id": 1001, "kind": "click", "u": 0.5, "v": 0.5}).status_code == 200
    assert client.post("/api/kakao/input", json={"id": 1001, "kind": "wheel", "u": 0.5, "v": 0.5, "n": -3}).status_code == 200
    assert client.post("/api/kakao/input", json={"id": 1001, "kind": "key", "u": 0.5, "v": 0.5}).status_code == 422
    assert client.post("/api/kakao/input", json={"id": 1001, "kind": "click", "u": 2, "v": 0.5}).status_code == 422
    assert client.post("/api/kakao/input", json={"id": 1001, "kind": "wheel", "u": 0.5, "v": 0.5, "n": 50}).status_code == 422
    assert client.post("/api/kakao/input", json={"id": 999, "kind": "click", "u": 0.5, "v": 0.5}).status_code == 409
    assert client.post("/api/kakao/keyboard", json={"id": 1001, "on": True}).json()["keyboard"] is True
    d = client.get("/api/kakao").json()
    assert d["control"] and next(w for w in d["windows"] if w["id"] == 1001)["keyboard"]
    assert client.post("/api/kakao/keyboard", json={"id": 1001, "on": False}).json()["keyboard"] is False



def test_keyboard_disconnects_when_tablet_stops_looking(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s._parked_done[10] = 0.0
    assert s.keyboard(10, True)["ok"] and fw.fg == 10
    s._kb_at = s._kb_seen = 0.0                    # 태블릿이 30초 넘게 그 방을 보지 않음
    s._watch_tick()
    assert s._kb is None and fw.fg == 30           # 연결 전에 쓰던 창으로 키보드를 돌려줌
    assert _ghosted(fw, 10) and fw.calls[-1] == ("bottom", 10)   # 앞 창이 되며 올라온 숨긴 창을 다시 맨 아래로


def test_keyboard_timeout_shows_window_if_focus_cannot_return(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    assert s.keyboard(10, True)["ok"]
    orig = fw.force_foreground
    fw.force_foreground = lambda h, focus=None: False   # 키보드를 돌려주지 못함
    s._kb_at = s._kb_seen = 0.0
    s._watch_tick()
    assert s._kb is None and fw.st[10]["rect"] == [100, 100, 520, 820] and _back(fw, 10)   # 보이지 않는 창에 키보드가 남지 않게 PC 화면에 보이게
    fw.force_foreground = orig


def test_click_with_stale_picture_is_refused(tmp_path):
    s, fw = _svc(tmp_path)
    r = s.shot(20)
    assert r["box"] == (10, 90, 410, 700)
    assert s.control(20, "click", 0.5, 0.5, box=[10, 90, 410, 700])["ok"]
    r = s.control(20, "click", 0.5, 0.5, box=[10, 90, 410, 820])           # 다른 기기에서 키보드를 연결해 그림이 바뀜
    assert not r["ok"] and r.get("stale")
    assert s.control(20, "wheel", 0.5, 0.5, 1, box=[10, 90, 410, 820])["ok"]   # 휠은 위치가 조금 달라도 괜찮다


def test_old_offscreen_record_keeps_old_behavior_after_restart(tmp_path, monkeypatch):
    """예전 형식(ex 없음) 기록: 화면 밖에 남은 창을 시작하자마자 원래 자리로 되돌려 최소화한다(스타일은 건드리지 않음)."""
    import json
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    fw = FakeWin()
    fw.st[10].update(iconic=False, rect=[5000, 0, 5420, 720])
    (tmp_path / "kakao_parked.json").write_text(json.dumps({"10": {"flags": 0, "normal": [100, 100, 520, 820]}}), encoding="utf-8")
    s = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")
    s._kakao_pids = lambda max_age=5.0: {7}
    s._ensure_watch = lambda: None
    s.start()
    assert fw.st[10]["iconic"] and fw.st[10]["normal"] == [100, 100, 520, 820] and 10 not in s._parked
    assert not any(c[0] in ("ghost", "unghost") for c in fw.calls)


def test_start_keeps_record_of_hung_minimized_ghost(tmp_path, monkeypatch):
    """서버 시작 때 카톡이 응답하지 않아 스타일을 못 되돌리면 기록을 지키고(설정을 꺼도) 감시가 다시 시도한다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["iconic"], fw.st[10]["rect"] = True, [-32000, -32000, -31840, -31970]   # 숨긴 채 최소화된 상태에서 강제 종료
    fw.st[10]["hung"] = True
    watched = []
    s2 = KakaoService({"keep_minimized_visible": False}, win=fw, parked_path=tmp_path / "kakao_parked.json")
    s2._kakao_pids = lambda max_age=5.0: {7}
    s2._ensure_watch = lambda: watched.append(1)
    s2.start()
    assert 10 in s2._parked and watched and (tmp_path / "kakao_parked.json").exists()
    fw.st[10]["hung"] = False
    s2._watch_tick(True)
    assert fw.st[10]["iconic"] and fw.st[10]["ex"] == 0x110 and 10 not in s2._parked


def test_ghost_keeps_other_style_bits_kakao_changed(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["ex"] |= 0x8                        # 숨긴 동안 카톡이 '항상 위'를 켬
    s.close()
    assert fw.st[10]["ex"] == 0x118


class _RawU:
    """실제 _Win 메서드를 실제 창 없이 시험하는 가짜 user32."""
    def __init__(self, ex=0x110, slwa=True, alive=True):
        self.ex, self.slwa, self.alive, self.posted, self.redrawn = ex, slwa, alive, [], 0

    def SendMessageTimeoutW(self, *a):
        return 1 if self.alive else 0

    def SetLayeredWindowAttributes(self, h, key, alpha, flags):
        self.alphas = getattr(self, "alphas", []) + [alpha]
        return self.slwa and flags == 2

    def GetLayeredWindowAttributes(self, h, key, pa, pf):
        if not self.ex & 0x80000:
            return 0
        pa._obj.value, pf._obj.value = self.alphas[-1] if getattr(self, "alphas", None) else 255, 2
        return 1

    def RedrawWindow(self, *a):
        self.redrawn += 1
        return True

    def PostMessageW(self, h, msg, wp, lp):
        self.posted.append((h, msg, wp))
        return True


def _raw_win(u):
    from collectors.kakao import _Win
    import ctypes
    from ctypes import wintypes
    w = object.__new__(_Win)
    w.u, w.ct, w.wt = u, ctypes, wintypes
    w._get_long = lambda h, i: u.ex
    def set_long(h, i, v):
        prev, u.ex = u.ex, v
        return prev
    w._set_long = set_long
    return w


def test_real_win_ghost_and_vscroll_logic():
    u = _RawU()
    w = _raw_win(u)
    assert w.ghost(5, True, 0x110) and u.ex == 0x80130 and w.is_ghost(5)
    u.ex |= 0x8
    assert w.ghost(5, False, 0x110) and u.ex == 0x118 and u.redrawn == 1   # 숨기기 비트만 원래대로, 다시 그리기
    u2 = _RawU(slwa=False)
    assert not _raw_win(u2).ghost(5, True, 0x110) and u2.ex == 0x110       # 투명도를 못 정하면 되돌림
    u3 = _RawU(alive=False)
    assert not _raw_win(u3).ghost(5, True, 0x110) and u3.ex == 0x110       # 바로 응답하지 않으면 건드리지 않음
    assert w.vscroll(7, 3) and u.posted == [(7, 0x115, 0)] * 3             # + 위로 = SB_LINEUP
    u.posted.clear()
    assert w.vscroll(7, -2) and u.posted == [(7, 0x115, 1)] * 2            # - 아래로 = SB_LINEDOWN



# ---------------- 숨긴 창 복구: 종료·시작·수동 '모든 카톡 창 보이기' ----------------
def test_real_win_unghost_makes_fully_opaque_and_reads_alpha():
    u = _RawU()
    w = _raw_win(u)
    assert w.alpha(5) == 255                                  # 층 창이 아니면 255
    assert w.ghost(5, True, 0x110) and w.alpha(5) == 0
    assert w.ghost(5, False, 0x110) and u.alphas[-1] == 255   # 되돌리기 전에 투명도 255
    assert u.ex == 0x110 and w.alpha(5) == 255


def test_start_restores_orphan_ghost_without_record(tmp_path, monkeypatch):
    """기록 파일 없이 투명하게 숨긴 채 남은 창(강제 종료 + 파일 삭제 등)도 시작하자마자 원래대로 최소화한다.
    카톡이 스스로 쓰는 층 창(투명도 0이 아님)·최소화된 창·다른 프로그램 창은 건드리지 않는다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    fw = FakeWin()
    fw.st[10].update(iconic=False, rect=[100, 100, 520, 820], ex=0x110 | 0x80020)   # 숨긴 채 남은 창
    fw.st[20]["ex"], fw.st[20]["alpha"] = 0x110 | 0x80020, 200                     # 반투명하게 보이는 층 창
    fw.st[30]["ex"] = 0x80020                                                         # 다른 프로그램
    s = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")
    s._kakao_pids = lambda max_age=5.0: {7}
    s._ensure_watch = lambda: None
    s.start()
    assert fw.st[10]["iconic"] and fw.st[10]["ex"] == 0x110 and not s._parked
    kinds = [c[0] for c in fw.calls if c[1] == 10]
    assert kinds.index("show_async") < kinds.index("unghost")    # 안 보이는 채로 최소화한 다음 되돌린다
    assert fw.st[20]["ex"] == 0x110 | 0x80020 and fw.st[30]["ex"] == 0x80020
    assert not any(c[1] in (20, 30) for c in fw.calls if len(c) > 1)


def test_restore_all_shows_hidden_windows_on_pc(tmp_path, monkeypatch):
    """수동 '모든 카톡 창 보이기': 숨긴 창을 PC 화면에 보이게(활성화 없이). 태블릿이 다시 봐도 보이는 창은 숨기지 않는다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    assert _ghosted(fw, 10)
    r = s.restore_all("noact")
    assert r == {"ok": True, "restored": 1, "left": 0}
    assert not fw.st[10]["iconic"] and fw.st[10]["ex"] == 0x110 and fw.fg == 30   # 보이게, 앞 창은 그대로
    s._cache.clear()
    assert s.shot(10)["status"] == "ok" and fw.st[10]["ex"] == 0x110 and 10 not in s._parked


def test_restore_all_keeps_hung_window_for_retry(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    fw.st[10]["hung"] = True
    r = s.restore_all("noact")
    assert r["ok"] is False and r["left"] == 1 and 10 in s._parked and (tmp_path / "kakao_parked.json").exists()
    fw.st[10]["hung"] = False
    assert s.restore_all("noact")["ok"] and fw.st[10]["ex"] == 0x110


def test_close_twice_is_harmless(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s.close()
    n = len(fw.calls)
    s.close()                                  # atexit·콘솔 처리기·lifespan이 겹쳐 불러도
    assert fw.st[10]["iconic"] and _back(fw, 10) and len(fw.calls) == n


def test_restore_api_is_local_only(cfg):
    app = server.create_app(cfg)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as c:
        r = c.post("/api/kakao/restore")
        assert r.status_code == 200 and r.json()["ok"]
    with TestClient(app) as c:
        assert c.post("/api/kakao/restore").status_code == 403   # 이 PC가 아닌 곳(토큰 없는 로컬 모드라도)
    cfg.update(lan_mode=True, api_token="tok123")
    app = server.create_app(cfg)
    with TestClient(app, base_url="http://192.168.0.10:8000", client=("192.168.0.20", 50000)) as c:
        assert c.post("/api/kakao/restore", headers={"X-API-Token": "tok123"}).status_code == 403   # 토큰이 맞아도 태블릿에서는 안 됨


def test_exit_guard_runs_cleanup_once_on_console_close():
    calls = []
    run_once, on_console = server.make_exit_guard(lambda: calls.append(1))
    assert on_console(0) is False and on_console(1) is False and not calls   # Ctrl+C·Ctrl+Break는 uvicorn 정상 종료에 맡김
    assert on_console(server.CTRL_CLOSE_EVENT) is True and calls == [1]       # 콘솔 창 닫기: 끝까지 정리한 뒤 돌아옴
    run_once()                                                                # atexit가 또 불러도
    assert on_console(server.CTRL_SHUTDOWN_EVENT) is True and calls == [1]


def test_exit_guard_survives_cleanup_error():
    def boom():
        raise RuntimeError("x")
    run_once, on_console = server.make_exit_guard(boom)
    assert on_console(server.CTRL_LOGOFF_EVENT) is True                       # 정리가 실패해도 처리기는 멈추지 않음


def test_install_exit_guards_registers_atexit(monkeypatch):
    import atexit
    got = []
    monkeypatch.setattr(atexit, "register", lambda f: got.append(f))
    import sys
    monkeypatch.setattr(sys, "platform", "linux")   # 시험 중에는 이 프로세스에 콘솔 처리기를 실제로 달지 않는다
    server.install_exit_guards(lambda: None)
    assert len(got) == 1 and callable(got[0])


def test_show_kakao_command_uses_running_server_first(monkeypatch, capsys):
    monkeypatch.setattr(server, "_post_local", lambda port, path, timeout=15.0: {"ok": True, "restored": 2, "left": 0})
    assert server.show_kakao_windows({"kakao": {}}, 8000) == 0
    assert "실행 중인 서버" in capsys.readouterr().out


def test_show_kakao_command_restores_directly_when_server_off(monkeypatch, capsys, tmp_path):
    seen = {}

    class K:
        def __init__(self, cfg, parked_path=None):
            seen["path"] = parked_path

        def recover(self, how):   # 기록 파일까지 읽어 되돌린다(restore_all만으로는 파일 속 최소화된 창을 모름)
            seen["how"] = how
            return {"ok": True, "restored": 1, "left": 0}

    monkeypatch.setattr(server, "_post_local", lambda port, path, timeout=15.0: None)
    monkeypatch.setattr(server, "_port_listening", lambda port: False)
    monkeypatch.setattr(server, "KakaoService", K)
    assert server.show_kakao_windows({"kakao": {}, "data_dir": str(tmp_path)}, 8000) == 0
    assert seen == {"path": tmp_path / "kakao_parked.json", "how": "noact"}
    assert "서버 꺼짐" in capsys.readouterr().out


def test_show_kakao_command_does_not_race_a_server_it_cannot_reach(monkeypatch, capsys):
    """127.0.0.1로는 안 닿지만 그 포트를 누가 듣고 있으면(--host로 LAN 주소만 연 서버 등) 직접 건드리지 않는다."""
    monkeypatch.setattr(server, "_post_local", lambda port, path, timeout=15.0: None)
    monkeypatch.setattr(server, "_port_listening", lambda port: True)
    monkeypatch.setattr(server, "KakaoService", lambda *a, **k: pytest.fail("서버와 같은 창을 동시에 건드림"))
    assert server.show_kakao_windows({"kakao": {}}, 8000) == 1
    assert "듣고 있어" in capsys.readouterr().out


def test_offline_recover_reads_record_of_minimized_ghost(tmp_path, monkeypatch):
    """서버가 숨긴 채 강제로 꺼지고 그 창이 최소화된 경우: 서버 없이 --show-kakao(recover)가 기록 파일을 읽어 스타일을 되돌린다.
    기록을 덮어써 지우지 않는다(예전에는 restore_all만 불러 고아 창만으로 파일을 다시 썼다)."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    assert _ghosted(fw, 10) and (tmp_path / "kakao_parked.json").exists()
    fw.st[10]["iconic"], fw.st[10]["rect"] = True, [-32000, -32000, -31840, -31970]   # 강제 종료 뒤 최소화됨
    s2 = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")   # start()를 부르지 않은 새 프로세스
    s2._kakao_pids = lambda max_age=5.0: {7}
    s2._ensure_watch = lambda: None
    r = s2.recover("noact")
    assert r == {"ok": True, "restored": 1, "left": 0}
    assert fw.st[10]["ex"] == 0x110 and fw.st[10]["normal"] == [100, 100, 520, 820]
    assert not (tmp_path / "kakao_parked.json").exists()


def test_start_restores_minimized_orphan_ghost_without_record(tmp_path, monkeypatch):
    """기록 파일 없이 숨김 스타일(투명도 0)이 남은 채 최소화된 창도 시작 때 되돌린다: 그대로 두면 복원했을 때 안 보이고 클릭이 통과한다."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    fw = FakeWin()
    fw.st[10]["ex"] = 0x110 | 0x80020          # 최소화 + 숨김 스타일
    s = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")
    s._kakao_pids = lambda max_age=5.0: {7}
    s._ensure_watch = lambda: None
    s.start()
    assert fw.st[10]["iconic"] and fw.st[10]["ex"] == 0x110 and fw.st[10]["normal"] == [100, 100, 520, 820]
    assert not s._parked


def test_start_fixes_restore_position_of_minimized_offscreen_record(tmp_path, monkeypatch):
    """예전 방식(화면 밖)으로 숨긴 뒤 최소화된 창: 기록을 버리지 않고 복원 위치를 원래 자리로 되돌린다."""
    import json
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    fw = FakeWin()
    fw.st[10]["normal"] = [1940, 1100, 2360, 1820]   # 화면 밖 복원 위치가 남은 최소화된 창
    (tmp_path / "kakao_parked.json").write_text(json.dumps({"10": {"flags": 0, "normal": [100, 100, 520, 820]}}), encoding="utf-8")
    s = KakaoService({}, win=fw, parked_path=tmp_path / "kakao_parked.json")
    s._kakao_pids = lambda max_age=5.0: {7}
    s._ensure_watch = lambda: None
    s.start()
    assert fw.st[10]["iconic"] and fw.st[10]["normal"] == [100, 100, 520, 820] and not s._parked


def test_no_rehiding_after_close(tmp_path, monkeypatch):
    """종료 정리 중·뒤에 태블릿 요청이 와도 다시 숨기지 않는다(되돌린 창을 숨긴 채 꺼지지 않게)."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(10)
    s.close()
    s._cache.clear()
    s.shot(10)
    assert fw.st[10]["iconic"] and fw.st[10]["ex"] == 0x110 and 10 not in s._parked


def test_hidden_window_is_fitted_to_tablet_slot_and_restored(tmp_path, monkeypatch):
    """숨긴 창은 태블릿 칸에 맞는 크기로 바꿔 찍는다(PC 창 크기와 상관없이 같은 글씨 크기). PC로 되돌릴 때는 원래 크기."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    for how in ("min", "noact"):
        s, fw = _svc(tmp_path)
        fw.st[10]["normal"] = [100, 50, 860, 1010]          # 실제 카톡 창처럼 폭 760
        cap = fw.capture

        def capture(h, content_only=True, with_input=False):   # 실제 카톡처럼 대화 목록이 창 크기를 따라간다(테두리·입력칸 360×350)
            out = cap(h, content_only, with_input)
            l, t_, r, b = fw.st[h]["rect"]
            fw.last_list = (10, 90, 10 + (r - l) - 360, 90 + (b - t_) - 350)
            return out
        fw.capture = capture
        s.shot(10)                                         # 처음: 숨기고 한 번 찍어 테두리·입력칸 크기를 잰다
        assert fw.st[10]["rect"] == [100, 50, 860, 1010]
        s._cache.clear()
        s.shot(10, fit=(384, 400))                         # 대화 목록 400×610인데 칸은 384×400
        l, t, r, b = fw.st[10]["rect"]
        assert _ghosted(fw, 10) and (l, t) == (100, 50) and r - l == 384 + 360 and b - t == 400 + 350
        n = len(fw.calls)
        s._cache.clear()
        s.shot(10, fit=(386, 402))                         # 조금 다른 값은 다시 바꾸지 않는다
        assert not [c for c in fw.calls[n:] if c[0] == "place"]
        assert s.restore_all(how)["ok"]
        assert fw.st[10]["normal"] == [100, 50, 860, 1010] and fw.st[10]["ex"] == 0x110
        assert fw.st[10]["iconic"] == (how == "min")


def test_fit_never_resizes_window_visible_on_pc(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    s.shot(20, fit=(300, 300))                             # PC 화면에 떠 있는 창
    assert fw.st[20]["rect"] == [600, 100, 1020, 820] and not [c for c in fw.calls if c[0] == "place"]


def test_shot_api_passes_fit(cfg, monkeypatch):
    app = server.create_app(cfg)
    seen = {}
    monkeypatch.setattr(app.state.kakao, "shot", lambda wid, max_w=0, since=None, fit=None, viewer="": seen.update(fit=fit, viewer=viewer) or {"status": "gone"})
    with TestClient(app) as c:
        c.get("/api/kakao/shot/5?w=800&fw=384&fh=400&v=tab1")
        assert seen["fit"] == (384, 400) and seen["viewer"].endswith("/tab1")
        c.get("/api/kakao/shot/5?w=800")
        assert seen["fit"] is None


def test_real_win_rect_is_measured_dpi_aware():
    """창 크기는 캡처·대화 목록 위치와 같은 기준(DPI 인식, 실제 픽셀)으로 잰다: 배율 150% 화면에서 창 크기 맞추기가 어긋나지 않게."""
    u = _RawU()
    w = _raw_win(u)
    ctx = []
    w.set_dpi = lambda c: ctx.append(getattr(c, "value", c)) or 1

    def GetWindowRect(h, pr):
        assert ctx and ctx[-1] % 2 ** 64 == 2 ** 64 - 4   # 재는 동안 PER_MONITOR_AWARE_V2(-4)
        r = pr._obj
        r.left, r.top, r.right, r.bottom = 100, 50, 1240, 1760   # 실제 픽셀(150%면 논리 760×1140)
        return 1
    u.GetWindowRect = GetWindowRect
    assert w.rect(9) == (1140, 1710)
    assert ctx[-1] == 1                                   # 원래 문맥으로 되돌림


def test_two_viewers_do_not_fight_over_window_size(tmp_path, monkeypatch):
    """같은 숨긴 방을 두 기기가 보면 먼저 보던 기기 칸에 맞춘다. 그 기기가 15초 쉬면 다음 기기로."""
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    clock = [1000.0]
    monkeypatch.setattr("collectors.kakao.time.monotonic", lambda: clock[0])
    s, fw = _svc(tmp_path)
    s.shot(10)
    s._cache.clear()
    s.shot(10, fit=(300, 300), viewer="tablet")
    size = fw.st[10]["rect"][:]
    for dt in (2, 4, 6):
        clock[0] += dt
        s._cache.clear()
        s.shot(10, fit=(600, 700), viewer="pc")          # 다른 기기: 크기를 바꾸지 않는다
        assert fw.st[10]["rect"] == size
    clock[0] += 16
    s._cache.clear()
    s.shot(10, fit=(600, 700), viewer="pc")              # 먼저 보던 기기가 쉬면 넘겨받는다
    assert fw.st[10]["rect"] != size
