"""고장 점검(/api/selfcheck): 항목·시간 제한·예외 처리·개인 정보가 결과에 섞이지 않는지."""
import json
import time

from fastapi.testclient import TestClient

import server
from collectors import selfcheck


def _app(**over):
    cfg = server.load_config(None)
    cfg.update({"mock": True, "lan_mode": False, **over})
    return server.create_app(cfg)


def test_selfcheck_runs_all_items():
    with TestClient(_app()) as c:
        r = c.post("/api/selfcheck").json()
        assert r["ok"] and len(r["results"]) == 13
        ids = {x["id"] for x in r["results"]}
        assert {"system", "audio", "screen", "pen", "home", "kakao", "claude"} <= ids
        assert all(x["status"] in ("ok", "warn", "fail", "skip") and isinstance(x["ms"], int) for x in r["results"])
        assert sum(r["counts"].values()) == 13
        text = json.dumps(r, ensure_ascii=False)
        assert "Mock 가족방" not in text            # 카카오톡 창 제목은 결과에 넣지 않는다
        assert "gw-" not in text                     # 네트워크 서명도 내보내지 않는다


def test_selfcheck_needs_token_in_lan_mode():
    with TestClient(_app(lan_mode=True, api_token="tok")) as c:
        assert c.post("/api/selfcheck").status_code == 401
        assert c.post("/api/selfcheck", headers={"X-API-Token": "tok"}).status_code == 200


def test_run_timeout_and_exception():
    def slow():
        time.sleep(1.0)
        return selfcheck.OK, "늦음"

    def boom():
        raise RuntimeError("깨짐")

    t0 = time.monotonic()
    out = selfcheck.run([("a", "느림", slow), ("b", "예외", boom), ("c", "정상", lambda: (selfcheck.OK, "좋음"))], timeout=0.2)
    assert time.monotonic() - t0 < 0.8                       # 멈춘 점검을 기다리지 않는다
    st = {x["id"]: x for x in out}
    assert st["a"]["status"] == "fail" and "끝나지" in st["a"]["detail"]
    assert st["b"]["status"] == "fail" and "RuntimeError" in st["b"]["detail"]
    assert st["c"]["status"] == "ok" and [x["id"] for x in out] == ["a", "b", "c"]


def test_claude_hook_check(tmp_path):
    p = tmp_path / "settings.json"
    assert selfcheck.check_claude_hooks(p)[0] == "warn"                 # 파일 없음
    p.write_text("{깨짐", encoding="utf-8")
    assert selfcheck.check_claude_hooks(p)[0] == "warn"
    p.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python x/other.py"}]}]}}), encoding="utf-8")
    assert selfcheck.check_claude_hooks(p)[0] == "warn"
    cmd = {"hooks": [{"type": "command", "command": "python hooks/claude_hook.py"}]}
    p.write_text(json.dumps({"hooks": {"Stop": [cmd], "SessionStart": [cmd]}}), encoding="utf-8")
    st, detail = selfcheck.check_claude_hooks(p)
    assert st == "ok" and "2개" in detail


def test_stuck_check_is_not_started_twice_and_paths_hidden():
    import threading
    gate = threading.Event()
    started = []

    def stuck():
        started.append(1)
        gate.wait(5)
        return selfcheck.OK, "끝"

    try:
        out1 = selfcheck.run([("stuck_t", "멈춤", stuck)], timeout=0.1)
        out2 = selfcheck.run([("stuck_t", "멈춤", stuck)], timeout=0.1)
        assert out1[0]["status"] == "fail" and out2[0]["status"] == "fail"
        assert len(started) == 1                          # 아직 도는 항목은 다시 띄우지 않는다
    finally:
        gate.set()

    def leak():
        raise FileNotFoundError(r"없음: C:\Users\someone\secret\a.json")
    d = selfcheck.run([("p", "경로", leak)])[0]["detail"]
    assert "someone" not in d and "(경로)" in d



def test_second_run_waits_for_running_check():
    import threading
    gate = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        gate.wait(2)
        return selfcheck.OK, "끝"

    res = {}
    t = threading.Thread(target=lambda: res.setdefault("a", selfcheck.run([("slow_t", "느림", slow)], timeout=3)))
    t.start()
    time.sleep(0.1)
    threading.Timer(0.2, gate.set).start()
    out = selfcheck.run([("slow_t", "느림", slow)], timeout=3)   # 다른 탭에서 동시에 누름
    t.join()
    assert out[0]["status"] == "ok" and res["a"][0]["status"] == "ok" and len(calls) == 1


def test_hide_paths():
    h = selfcheck.hide_paths
    assert h("No such file: 'C:\\Users\\kim\\OneDrive\\문서\\Claude Code\\desk\\config.json'") == "No such file: '(경로)'"
    assert h("'C:/Users/a b/c.txt' x") == "'(경로)' x"
    assert h("url: http://localhost:8000/api/x") == "url: http://localhost:8000/api/x"
    assert h("connect to https://api.example.com/var/x failed") == "connect to https://api.example.com/var/x failed"
    assert h("open /root/a b") == "open (경로)" and h("see ~/x/y") == "see (경로)"
    assert h("share \\\\srv\\pub\\f g") == "share (경로)"
    assert h("plain error 42") == "plain error 42"
