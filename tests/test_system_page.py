"""1번 페이지(시스템) 개편: 로컬 요청 토큰 면제, 아이콘·앨범 커버 API, 상위 앱, GPU 짧은 이름."""
import struct
import time
import zlib

import pytest
from fastapi.testclient import TestClient

import server
from collectors.app_icons import IconCache, icon_key, png_encode
from collectors.process_rank import top_apps
from collectors.system_stats import short_gpu_name


# ---------------- 토큰: 이 PC(localhost)는 면제, LAN은 필수 ----------------
@pytest.fixture
def lan_cfg(cfg):
    cfg.update(lan_mode=True, api_token="tok123")
    return cfg


def test_localhost_post_and_private_get_without_token(lan_cfg):
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as c:
        assert c.post("/api/media", json={"action": "next"}).status_code == 200
        assert c.get("/api/tasks").status_code == 200
        st = c.get("/api/state").json()
        assert st["token_required"] is False and st["token_ok"] is True
        assert c.get("/api/auth").json() == {"ok": True, "token_required": False, "token_ok": True}
    with TestClient(app, base_url="http://localhost:8000", client=("::1", 50000)) as c:
        assert c.post("/api/mic/mute", json={}).status_code == 200


def test_lan_client_still_needs_token(lan_cfg):
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://192.168.0.10:8000", client=("192.168.0.20", 50000)) as c:
        assert c.post("/api/media", json={"action": "next"}).status_code == 401
        assert c.get("/api/tasks").status_code == 401
        st = c.get("/api/state").json()
        assert st["token_required"] is True and st["token_ok"] is False
        assert c.get("/api/auth", headers={"X-API-Token": "tok123"}).json()["token_ok"] is True
        assert c.get("/api/auth", headers={"X-API-Token": "nope"}).json()["token_ok"] is False
        assert c.post("/api/media", json={"action": "next"}, headers={"X-API-Token": "tok123"}).status_code == 200


def test_dns_rebinding_host_is_not_local(lan_cfg):
    """루프백에서 왔어도 Host가 다른 도메인이면(DNS 재바인딩) 토큰 면제를 주지 않는다."""
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://evil.example:8000", client=("127.0.0.1", 50000)) as c:
        assert c.post("/api/media", json={"action": "next"}).status_code == 401
        assert c.get("/api/reentry").status_code == 401


def test_localhost_still_blocks_cross_origin_post(lan_cfg):
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as c:
        r = c.post("/api/media", json={"action": "next"}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403


# ---------------- 태블릿 연결 QR (/api/pair): 이 PC 화면에서만 ----------------
@pytest.fixture
def fake_ips(monkeypatch):
    import lan
    monkeypatch.setattr(lan, "lan_ipv4s", lambda: [
        {"ip": "192.168.35.85", "iface": "이더넷 2", "primary": True, "virtual": False, "private": True},
        {"ip": "25.1.2.3", "iface": "Hamachi", "primary": False, "virtual": True, "private": False},
        {"ip": "192.168.0.7", "iface": "Wi-Fi", "primary": False, "virtual": False, "private": True},
    ])


def test_pair_on_localhost_gives_token_url_and_qr(lan_cfg, fake_ips):
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as c:
        r = c.get("/api/pair")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        d = r.json()
        assert d["address"] == "http://192.168.35.85:8000"
        assert d["url"] == "http://192.168.35.85:8000/?token=tok123"
        assert d["others"] == ["http://192.168.0.7:8000"]  # 가상 어댑터(Hamachi)는 뺀다
        assert d["svg"].startswith("<svg") and "<script" not in d["svg"]


def test_pair_refused_from_lan_even_with_token(lan_cfg, fake_ips):
    """토큰이 든 URL이므로 다른 기기에는 토큰이 맞아도 주지 않는다."""
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://192.168.35.85:8000", client=("192.168.35.40", 50000)) as c:
        assert c.get("/api/pair").status_code == 403
        assert c.get("/api/pair", headers={"X-API-Token": "tok123"}).status_code == 403
    with TestClient(app, base_url="http://evil.example:8000", client=("127.0.0.1", 50000)) as c:
        assert c.get("/api/pair").status_code == 403  # DNS 재바인딩


def test_pair_url_escapes_token(lan_cfg, fake_ips):
    lan_cfg["api_token"] = "a+b&c#d"
    app = server.create_app(lan_cfg)
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as c:
        assert c.get("/api/pair").json()["url"] == "http://192.168.35.85:8000/?token=a%2Bb%26c%23d"


def test_frame_headers_block_clickjacking(client):
    r = client.get("/")
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["content-security-policy"] == "frame-ancestors 'self'"


def test_pair_not_in_lan_mode(cfg, fake_ips):
    cfg.update(lan_mode=False)
    app = server.create_app(cfg)
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as c:
        assert c.get("/api/pair").status_code == 404


def test_qr_matrix_structure():
    import qr
    for text, ver in (("hi", 1), ("http://192.168.35.85:8000/?token=" + "x" * 43, 5), ("y" * 213, 10)):
        m = qr.matrix(text)
        n = len(m)
        assert n == 17 + 4 * ver and all(len(row) == n for row in m)
        for cx, cy in ((0, 0), (n - 7, 0), (0, n - 7)):  # 위치 찾기 패턴 7x7: 테두리·가운데 3x3 어둡게
            for dy in range(7):
                for dx in range(7):
                    ring = max(abs(dx - 3), abs(dy - 3))
                    assert m[cy + dy][cx + dx] == (ring != 2)
        assert m[n - 8][8] is True  # 항상 어두운 모듈
    with pytest.raises(ValueError):
        qr.matrix("z" * 214)


def test_qr_decodes_with_opencv():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    import qr
    text = "http://192.168.35.85:8000/?token=AbC-dEf_0123456789abcdefghijklmnopqrstuvwx"
    m = qr.matrix(text)
    q, sc = 4, 8
    n = len(m) + 2 * q
    img = np.full((n, n), 255, np.uint8)
    for y, row in enumerate(m):
        for x, dark in enumerate(row):
            if dark:
                img[y + q, x + q] = 0
    img = cv2.resize(img, (n * sc, n * sc), interpolation=cv2.INTER_NEAREST)
    assert cv2.QRCodeDetector().detectAndDecode(img)[0] == text


# ---------------- 아이콘 ----------------
def _png_ok(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    idat = data.index(b"IDAT")
    ln = struct.unpack(">I", data[idat - 4:idat])[0]
    raw = zlib.decompress(data[idat + 4: idat + 4 + ln])
    assert len(raw) == h * (w * 4 + 1)
    return w, h


def test_png_encode_roundtrip():
    assert _png_ok(png_encode(3, 2, bytes(range(24)))) == (3, 2)


def test_icon_cache_background_and_disk(tmp_path):
    calls = []
    png = png_encode(2, 2, b"\xff" * 16)
    cache = IconCache(tmp_path, enabled=True, extract_fn=lambda p: calls.append(p) or png,
                      path_fn=lambda pid: f"C:\\app{pid}.exe")
    assert cache.lookup("Foo.exe", 42) is None          # 처음엔 예약만
    for _ in range(100):
        if cache.lookup("Foo.exe", 42):
            break
        time.sleep(0.02)
    key = cache.lookup("foo.EXE", 42)                     # 이름 대소문자 무관
    assert key == icon_key("foo.exe") and len(key) == 12
    assert cache.get_png(key) == png and calls == ["C:\\app42.exe"]
    assert (tmp_path / f"{key}.png").read_bytes() == png
    # 재시작(새 캐시)해도 디스크에서 바로 읽고 다시 추출하지 않는다
    cache2 = IconCache(tmp_path, enabled=True, extract_fn=lambda p: pytest.fail("다시 추출함"))
    assert cache2.lookup("Foo.exe") == key


def test_icon_cache_failure_is_negative_cached(tmp_path):
    n = {"x": 0}

    def fail(path):
        n["x"] += 1
        return None
    cache = IconCache(tmp_path, enabled=True, extract_fn=fail, path_fn=lambda pid: None)
    assert cache.resolve_now(icon_key("sys.exe"), "sys.exe", 4) is None
    assert cache.lookup("sys.exe", 4) is None and cache.lookup("sys.exe", 4) is None
    assert n["x"] == 0  # 경로를 못 읽으면 추출도 안 함
    assert cache._q.empty()  # 실패 기록 동안은 다시 예약하지 않음


def test_icon_endpoint(client):
    icons = client.app.state.icons
    png = png_encode(1, 1, b"\x00\x00\x00\xff")
    icons._png[icon_key("x.exe")] = png
    r = client.get(f"/api/icon/{icon_key('x.exe')}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == png
    for bad in ("..%2Fconfig.json", "ZZZZZZZZZZZZ", "abc", icon_key("none.exe")):
        assert client.get(f"/api/icon/{bad}").status_code == 404


def test_state_rows_have_icon_field(client):
    d = client.get("/api/state?proc_limit=5").json()
    assert all("icon" in p for p in d["processes"])  # mock에선 None → 첫 글자 배지


# ---------------- 앨범 커버 ----------------
def test_media_thumbnail_mock(client):
    m = client.get("/api/state").json()["media"]
    assert m["thumb"] and len(m["thumb"]) == 10
    r = client.get(f"/api/media/thumbnail?v={m['thumb']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    _png_ok(r.content)
    # 다음 곡으로 넘기면 버전이 바뀌고, 세 번째 곡은 커버가 없다(앱 아이콘 대체)
    m2 = client.post("/api/media", json={"action": "next"}).json()
    assert m2["thumb"] and m2["thumb"] != m["thumb"]
    m3 = client.post("/api/media", json={"action": "next"}).json()
    assert m3["thumb"] is None and "app_icon" not in m3
    assert client.get("/api/media/thumbnail").status_code == 404
    client.post("/api/media", json={"action": "next"})  # 다시 첫 곡(커버 있음)
    assert client.get(f"/api/media/thumbnail?v={m['thumb']}").status_code == 200
    # 옛 버전 주소로는 지금 곡의 그림을 주지 않는다(브라우저 캐시 오염 방지)
    assert client.get(f"/api/media/thumbnail?v={m2['thumb']}").status_code == 404
    assert "app_icon" in client.get("/api/state").json()["media"]


# ---------------- 상위 앱 · GPU 이름 ----------------
def test_top_apps_groups_and_skips_zero():
    rows = [
        {"pid": 1, "name": "chrome.exe", "cpu_avg": 5.0, "mem_mb": 300.0, "gpu_by": {"L1": 3.0}},
        {"pid": 2, "name": "chrome.exe", "cpu_avg": 4.0, "mem_mb": 500.0, "gpu_by": {"L1": 1.0}},
        {"pid": 3, "name": "code.exe", "cpu_avg": 7.0, "mem_mb": 900.0, "gpu_by": {}},
        {"pid": 4, "name": "idle.exe", "cpu_avg": 0.0, "mem_mb": 10.0, "gpu_by": {}},
        {"pid": 5, "name": "game.exe", "cpu_avg": 1.0, "mem_mb": 50.0, "gpu_by": {"L1": 40.0}},
    ]
    t = top_apps(rows, ["L1", "L2"])
    assert [(a["name"], a["value"]) for a in t["cpu"]] == [("chrome.exe", 9.0), ("code.exe", 7.0)]
    assert [a["name"] for a in t["ram"]] == ["code.exe", "chrome.exe", "game.exe"]
    assert t["ram"][1]["count"] == 2 and t["ram"][1]["value"] == 800
    assert [(a["name"], a["value"]) for a in t["gpu"]["L1"]] == [("game.exe", 40.0), ("chrome.exe", 4.0)]
    assert t["gpu"]["L2"] == []


def test_state_has_top_apps(client):
    d = client.get("/api/state").json()
    t = d["top_apps"]
    assert len(t["cpu"]) <= 2 and len(t["ram"]) == 3 and all("icon" in a for a in t["ram"])
    assert set(t["gpu"]) == {g["luid"] for g in d["gpu"]}
    assert all(g["short_name"] for g in d["gpu"])


@pytest.mark.parametrize("name,short", [
    ("NVIDIA GeForce RTX 5060 Laptop GPU", "RTX 5060 Laptop GPU"),
    ("AMD Ryzen 7 8845HS w/ Radeon 780M Graphics", "Radeon 780M Graphics"),
    ("Intel(R) Arc(TM) Graphics", "Arc Graphics"),
    ("AMD Radeon RX 7800 XT", "Radeon RX 7800 XT"),
    ("NVIDIA RTX A2000", "RTX A2000"),
    ("Intel(R) UHD Graphics 770", "UHD Graphics 770"),
    ("Mock RTX GPU", "Mock RTX GPU"),
    ("NVIDIA", "NVIDIA"),
    ("", "GPU"),
    (None, "GPU"),
])
def test_short_gpu_name(name, short):
    assert short_gpu_name(name) == short
