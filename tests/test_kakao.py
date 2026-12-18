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
    assert client.get("/api/kakao/shot/1003").status_code == 409                # 최소화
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
