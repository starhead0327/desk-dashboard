"""카카오톡 칸 누르기 좌표: 태블릿 칸(2·3·4분할, 확대·전체 보기) → 그림 안 (u, v) → 창 안 픽셀 → 대화 목록 안인지 → DPI 배율 환산.
JS 쪽(static/pages/kakao_geom.js)은 node로 실제 코드를 돌린다(node가 없으면 그 시험만 건너뜀)."""
import ctypes
import json
import shutil
import subprocess
from ctypes import wintypes
from pathlib import Path

import pytest

from collectors.kakao import CLICK_OUTSIDE, in_box, tap_point
from tests.test_kakao import _svc

GEOM_JS = Path(__file__).resolve().parent.parent / "static" / "pages" / "kakao_geom.js"
NODE = shutil.which("node")

# 실제 캡처와 같은 모양: 창 420×900, 대화 목록 (10, 90)–(410, 700), 키보드 연결 중 그림은 창 폭 전체 + 입력칸까지
LIST = (10, 90, 410, 700)
PIC = LIST
PIC_KB = (0, 90, 420, 900)


def _uv(cases):
    """kakao_geom.js의 uvIn을 node로 돌린다. cases: [(rect, natW, natH, fit, x, y)] → [{u, v} | None]."""
    js = (f"const g = require({json.dumps(str(GEOM_JS))});"
          f"const cases = {json.dumps(cases)};"
          "process.stdout.write(JSON.stringify(cases.map(c => g.uvIn(...c))));")
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=20, check=True).stdout
    return json.loads(out)


def _rect(left, top, width, height):
    return {"left": left, "top": top, "width": width, "height": height}


# ---------------- 서버: 그림 안 (u, v) → 창 안 픽셀 ----------------
def test_tap_point_maps_corners_and_center():
    assert tap_point(0.0, 0.0, PIC) == (10, 90)
    assert tap_point(0.5, 0.5, PIC) == (10 + 200, 90 + 305)
    assert tap_point(1.0, 1.0, PIC) == (409, 699)          # 끝은 그림 안 마지막 픽셀(목록 밖으로 넘지 않음)
    assert in_box(LIST, *tap_point(1.0, 1.0, PIC))
    assert not in_box(None, 50, 100) and not in_box(LIST, 410, 100) and not in_box(LIST, 50, 700)


def test_keyboard_picture_only_list_part_is_clickable():
    """키보드 연결 중 그림에는 입력칸·버튼이 보이지만 누를 수 있는 곳은 대화 목록뿐."""
    assert in_box(LIST, *tap_point(0.5, 0.3, PIC_KB))
    assert not in_box(LIST, *tap_point(0.5, 0.95, PIC_KB))     # 입력칸·전송 버튼 줄
    assert not in_box(LIST, *tap_point(0.99, 0.95, PIC_KB))    # 오른쪽 아래 전송 버튼
    assert not in_box(LIST, *tap_point(0.005, 0.3, PIC_KB))    # 목록 왼쪽 여백(창 테두리)
    assert not in_box(LIST, *tap_point(0.995, 0.3, PIC_KB))    # 스크롤 막대 쪽


# ---------------- 태블릿: 2·3·4분할 칸 위 좌표 → (u, v) (실제 JS) ----------------
@pytest.mark.skipif(not NODE, reason="node가 없음")
def test_uv_in_split_layouts_and_zoom():
    nat_w, nat_h = 400, 610   # 보낸 그림 크기(대화 목록)
    # 칸 폭에 맞춘 그림(아래쪽 기준, 높이는 비율대로): 2분할 990px, 3분할 650px, 4분할(2×2) 990px 칸
    tiles = {"n2": _rect(10, 60, 990, 990 * nat_h / nat_w), "n3": _rect(1340, -200, 650, 650 * nat_h / nat_w),
             "n4": _rect(1000, 640, 990, 990 * nat_h / nat_w)}
    cases = []
    for r in tiles.values():
        cases += [[r, nat_w, nat_h, False, r["left"], r["top"]],                                   # 왼쪽 위
                  [r, nat_w, nat_h, False, r["left"] + r["width"] / 2, r["top"] + r["height"] / 2],  # 가운데
                  [r, nat_w, nat_h, False, r["left"] + r["width"], r["top"] + r["height"]],          # 오른쪽 아래
                  [r, nat_w, nat_h, False, r["left"] - 1, r["top"] + 5]]                             # 칸 밖
    # 크게(×1.5): 그림 폭 1.5배, 왼쪽으로 25% 밀림 → 보이는 칸 왼쪽 끝은 그림의 1/6 지점
    z = _rect(10 - 990 * 0.5 * 0.5, 60, 990 * 1.5, 990 * 1.5 * nat_h / nat_w)
    cases += [[z, nat_w, nat_h, False, 10, 60 + z["height"] / 2]]
    got = _uv(cases)
    for k in range(3):
        tl, mid, br, out = got[k * 4:k * 4 + 4]
        assert tl == {"u": 0, "v": 0} and br == {"u": 1, "v": 1} and out is None
        assert abs(mid["u"] - 0.5) < 1e-9 and abs(mid["v"] - 0.5) < 1e-9
    assert abs(got[-1]["u"] - 1 / 6) < 1e-9 and abs(got[-1]["v"] - 0.5) < 1e-9


@pytest.mark.skipif(not NODE, reason="node가 없음")
def test_uv_fit_mode_ignores_letterbox():
    """창 전체 보기(object-fit: contain): 위아래·좌우 빈 여백은 그림 밖."""
    nat_w, nat_h = 420, 810
    r = _rect(0, 0, 990, 540)                       # 4분할 칸: 가로가 남아 좌우 여백
    k = min(990 / nat_w, 540 / nat_h)
    w = nat_w * k
    x0 = (990 - w) / 2
    got = _uv([[r, nat_w, nat_h, True, x0, 0], [r, nat_w, nat_h, True, x0 + w, 540],
               [r, nat_w, nat_h, True, x0 - 2, 270], [r, nat_w, nat_h, True, 495, 270],
               [r, 0, 0, True, 10, 10]])
    assert got[0] == {"u": 0, "v": 0} and got[1] == {"u": 1, "v": 1}
    assert got[2] is None and abs(got[3]["u"] - 0.5) < 1e-9 and got[4] is None


@pytest.mark.skipif(not NODE, reason="node가 없음")
def test_tablet_tap_to_window_pixel_end_to_end():
    """칸 위 한 점 → (u, v)(JS) → 창 안 픽셀(서버) → 대화 목록 안이면 누르고, 입력칸이면 거부."""
    nat_w, nat_h = PIC_KB[2] - PIC_KB[0], PIC_KB[3] - PIC_KB[1]
    r = _rect(1340, 80, 650, 650 * nat_h / nat_w)   # 3분할 칸, 키보드 연결 중 그림
    mid, bottom = _uv([[r, nat_w, nat_h, False, 1340 + 325, 80 + r["height"] * 0.4],
                       [r, nat_w, nat_h, False, 1340 + 600, 80 + r["height"] * 0.97]])
    assert in_box(LIST, *tap_point(mid["u"], mid["v"], PIC_KB))
    assert not in_box(LIST, *tap_point(bottom["u"], bottom["v"], PIC_KB))


# ---------------- 서비스: 대화 목록 밖 누르기는 보내지 않는다 ----------------
def test_click_outside_list_is_refused_while_keyboard_connected(tmp_path, monkeypatch):
    monkeypatch.setattr("collectors.kakao.time.sleep", lambda s: None)
    s, fw = _svc(tmp_path)
    assert s.keyboard(20, True)["ok"]
    r = s.shot(20)
    assert r["box"] == (0, 90, 420, 820)                      # 그림은 입력칸까지
    for u, v in [(0.5, 0.95), (0.99, 0.99), (0.01, 0.5)]:     # 입력칸·전송 버튼·왼쪽 테두리
        res = s.control(20, "click", u, v)
        assert not res["ok"] and res["outside"] and res["error"] == CLICK_OUTSIDE
    assert not any(c[0] == "click" for c in fw.calls)
    assert s.control(20, "click", 0.5, 0.3)["ok"]              # 대화 목록 안은 그대로
    assert fw.calls[-1] == ("click", 2001, 600 + 210, 100 + 90 + 219)
    assert s.control(20, "wheel", 0.5, 0.95, 1)["ok"]          # 스크롤은 대화 목록에 보내므로 위치와 상관없이


def test_click_refused_when_point_is_not_list_window(tmp_path):
    s, fw = _svc(tmp_path)
    s.shot(20)
    fw.child_at = lambda h, sx, sy: h * 100 + 2                # 그 자리 창이 입력칸(목록이 아님)
    assert s.control(20, "click", 0.5, 0.5)["outside"]
    fw.child_at = lambda h, sx, sy: 200101                     # 대화 목록 안의 자식 창은 된다
    assert s.control(20, "click", 0.5, 0.5)["ok"] and fw.calls[-1][1] == 200101


def test_click_refused_when_list_not_found(tmp_path):
    s, fw = _svc(tmp_path)
    s.shot(20)
    s._list_box[20] = None                                     # 캡처 때 대화 목록을 못 찾음(창 전체 그림)
    assert s.control(20, "click", 0.5, 0.5)["outside"] and not any(c[0] == "click" for c in fw.calls)


# ---------------- DPI 배율: 실제 픽셀 화면 좌표 → 그 창이 보는 좌표 ----------------
def _dpi_win(f, mon_origin, client_origin):
    """f = 창 DPI / 모니터 DPI(카톡은 시스템 DPI 인식). 가짜 user32로 실제 _Win._client_lparam을 돌린다."""
    from collectors.kakao import _Win
    w = object.__new__(_Win)
    w.ct, w.wt, w.set_dpi = ctypes, wintypes, None
    mx, my = mon_origin
    cx, cy = client_origin

    class U:
        pass

    u = U()

    def ctx(h):
        return None

    def p2l(h, ppt):   # 모니터 원점 기준으로 배율만큼(Windows의 PhysicalToLogicalPointForPerMonitorDPI처럼)
        pt = ppt._obj
        pt.x, pt.y = round(mx + (pt.x - mx) * f), round(my + (pt.y - my) * f)
        return 1

    def s2c(h, ppt):
        pt = ppt._obj
        pt.x, pt.y = pt.x - cx, pt.y - cy
        return 1

    u.GetWindowDpiAwarenessContext, u.PhysicalToLogicalPointForPerMonitorDPI, u.ScreenToClient = ctx, p2l, s2c
    w.u = u
    return w


@pytest.mark.parametrize("f", [1.0, 96 / 120, 96 / 144, 96 / 168, 144 / 96])
@pytest.mark.parametrize("mon", [(0, 0), (-2560, 0), (1920, -300)])   # 주 모니터 · 왼쪽 모니터(음수 좌표) · 위로 어긋난 오른쪽 모니터
def test_client_lparam_scales_by_dpi(f, mon):
    sx, sy = mon[0] + 900, mon[1] + 600                        # 실제 픽셀 화면 좌표
    lx, ly = round(mon[0] + 900 * f), round(mon[1] + 600 * f)  # 그 창이 보는 화면 좌표
    client = (lx - 50, ly - 40)                                # 창 안 (50, 40)을 누른 것이 되도록 창 위치를 정함
    lp = _dpi_win(f, mon, client)._client_lparam(7, sx, sy)
    assert lp == (40 << 16) | 50


def test_client_lparam_packs_negative_like_windows():
    lp = _dpi_win(1.0, (0, 0), (100, 100))._client_lparam(7, 95, 90)   # 창 왼쪽 위 바깥(-5, -10)
    assert lp & 0xFFFF == 0xFFFB and lp >> 16 == 0xFFF6               # MAKELPARAM처럼 16비트씩
