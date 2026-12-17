"""활동 기록기(collectors/activity.py): 가짜 probe·가짜 시계로 오프라인 검증."""
import time
from datetime import datetime

import pytest

from collectors.activity import DEFAULT_EXCLUDE_APPS, ActivityRecorder, is_private_window

T0 = datetime(2026, 12, 18, 10, 0, 0).timestamp()


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class Probe:
    """현재 창 상태를 바꿔 가며 돌려준다."""

    def __init__(self):
        self.calls = 0
        self.set("Code.exe", "main.py - Visual Studio Code")

    def set(self, app, title, idle=0.0, hwnd=100, pid=10):
        self.state = None if app is None and hwnd is None else {
            "hwnd": hwnd, "pid": pid, "app": app, "title": title, "idle_s": idle}

    def __call__(self):
        self.calls += 1
        return None if self.state is None else dict(self.state)


@pytest.fixture
def env(tmp_path):
    clock, probe = Clock(), Probe()
    recs = []

    def make(cfg=None, **kw):
        r = ActivityRecorder(cfg or {}, tmp_path, db_path=tmp_path / "data" / "activity.db",
                             probe=probe, now_fn=clock, **kw)
        recs.append(r)
        return r

    yield make, clock, probe
    for r in recs:
        r.close()


def run(rec, clock, seconds, step=5):
    """seconds 동안 step 간격으로 표본을 찍는다(첫 표본은 현재 시각)."""
    end = clock.t + seconds
    while clock.t < end:
        rec.sample_once()
        clock.t += step
    clock.t = end


def rows(rec):
    return rec._db.execute("SELECT start_ts, end_ts, app, title, away FROM segments ORDER BY id").fetchall()


# ---------------- 저장 ----------------
def test_consecutive_samples_merge_into_one_segment(env):
    make, clock, probe = env
    rec = make()
    for _ in range(10):
        rec.sample_once()
        clock.t += 5
    r = rows(rec)
    assert len(r) == 1
    assert r[0][:2] == (T0, T0 + 45)
    assert r[0][2:] == ("Code.exe", "main.py - Visual Studio Code", 0)
    probe.set("chrome.exe", "문서 - Google Chrome", hwnd=200, pid=20)
    rec.sample_once()
    r = rows(rec)
    assert len(r) == 2 and r[1][0] == T0 + 45 and r[1][2] == "chrome.exe"  # 직전 표본부터 이어 붙는다
    assert rec.status()["last"] == {"app": "chrome.exe", "title": "문서 - Google Chrome"}


def test_gap_becomes_away_segment(env):
    make, clock, probe = env
    rec = make()
    rec.sample_once()
    clock.t += 5
    rec.sample_once()
    clock.t += 300  # 절전 / 서버 중지
    rec.sample_once()
    clock.t += 5
    rec.sample_once()
    r = rows(rec)
    assert [x[4] for x in r] == [0, 1, 0]
    assert r[1][:2] == (T0 + 5, T0 + 305)
    assert r[2][:2] == (T0 + 305, T0 + 310) and r[2][2] == "Code.exe"


def test_idle_and_locked_and_no_window_are_away_without_title(env):
    make, clock, probe = env
    rec = make()
    rec.sample_once()
    clock.t += 5
    probe.set("Code.exe", "secret plan", idle=61)
    rec.sample_once()
    clock.t += 5
    probe.set("LockApp.exe", "Windows 기본 잠금 화면")
    rec.sample_once()
    clock.t += 5
    probe.set(None, None, hwnd=None)
    rec.sample_once()
    r = rows(rec)
    assert len(r) == 2  # 자리 비움 표본은 하나로 합쳐진다
    assert r[1][2:] == (None, None, 1)
    assert "secret plan" not in str(rows(rec))
    assert rec.status()["last"] is None


def test_exclude_apps_store_app_only(env):
    make, clock, probe = env
    rec = make()
    probe.set("kakaotalk.EXE", "엄마와의 대화")
    rec.sample_once()
    clock.t += 5
    probe.set("MyVault.exe", "은행 비밀번호")
    rec.sample_once()
    r = rows(rec)
    assert r[0][2:4] == ("kakaotalk.EXE", None)
    assert r[1][3] == "은행 비밀번호"  # 기본 목록에 없는 앱은 제목 저장
    rec2 = make({"exclude_apps": ["MyVault.exe"]})
    assert rec2._clean({"hwnd": 1, "pid": 1, "app": "myvault.exe", "title": "x", "idle_s": 0})[0][1] is None
    assert "KakaoTalk.exe" in DEFAULT_EXCLUDE_APPS


@pytest.mark.parametrize("app,title", [
    ("chrome.exe", "새 시크릿 탭 - Google Chrome"),
    ("chrome.exe", "Gmail - Google Chrome (Incognito)"),
    ("msedge.exe", "[InPrivate] 새 탭 - Microsoft Edge"),
    ("msedge.exe", "새 탭 - InPrivate - Microsoft\u200b Edge"),
    ("firefox.exe", "Mozilla Firefox Private Browsing"),
    ("firefox.exe", "뉴스 — Mozilla Firefox 사생활 보호 모드"),
    ("whale.exe", "네이버 - 시크릿 모드 - Whale"),
    ("brave.exe", "New Private Window - Brave"),
])
def test_private_browser_windows_have_no_title(env, app, title):
    make, clock, probe = env
    rec = make()
    assert is_private_window(app, title)
    probe.set(app, title)
    rec.sample_once()
    assert rows(rec)[0][2:4] == (app, None)


def test_private_words_outside_browsers_keep_title():
    assert not is_private_window("Code.exe", "incognito.py - Visual Studio Code")
    assert not is_private_window("chrome.exe", "Python 문서 - Google Chrome")


# ---------------- 일시정지·보관 ----------------
def test_pause_persists_across_instances(env):
    make, clock, probe = env
    rec = make()
    rec.sample_once()
    st = rec.set_paused(True)
    assert st["paused"] and not st["recording"] and st["reason"]
    clock.t += 5
    rec.sample_once()
    rec.close()
    rec2 = make()
    assert rec2.status()["paused"] is True
    clock.t += 600
    rec2.sample_once()
    assert len(rows(rec2)) == 1
    rec2.set_paused(False)
    rec2.sample_once()
    r = rows(rec2)
    assert len(r) == 2 and all(x[4] == 0 for x in r)  # 일시정지 구간을 자리 비움으로 채우지 않는다
    assert rec2.pending_card() is None


def test_retention_purge_on_start_and_hourly(env):
    make, clock, probe = env
    rec = make({"retention_days": 7})
    old = T0 - 8 * 86400
    rec._db.execute("INSERT INTO segments(start_ts,end_ts,app,away) VALUES (?,?,?,0)", (old, old + 60, "old.exe"))
    rec._db.execute("INSERT INTO segments(start_ts,end_ts,app,away) VALUES (?,?,?,0)",
                    (T0 - 86400, T0 - 86000, "recent.exe"))
    rec.close()
    rec2 = make({"retention_days": 7})
    apps = [x[2] for x in rows(rec2)]
    assert "old.exe" not in apps and "recent.exe" in apps
    # 실행 중 1시간마다 정리
    clock.t = T0 + 7 * 86400 - 86000 + 3700
    rec2.sample_once()
    assert "recent.exe" not in [x[2] for x in rows(rec2)]


# ---------------- 오늘 요약 ----------------
def test_today_aggregation_and_stable_colors(env):
    make, clock, probe = env
    rec = make()
    probe.set("Code.exe", "a.py")
    run(rec, clock, 120)
    probe.set("chrome.exe", "docs", hwnd=200, pid=20)
    run(rec, clock, 300)
    probe.set("Code.exe", "b.py")
    run(rec, clock, 60)
    probe.set("Code.exe", "x", idle=90)
    run(rec, clock, 100)
    d = rec.today()
    assert d["day_start"] == datetime(2026, 12, 18).timestamp()
    by = {a["app"]: a for a in d["apps"]}
    assert [a["app"] for a in d["apps"]] == ["chrome.exe", "Code.exe"]
    assert by["Code.exe"]["top_title"] == "a.py"
    assert by["Code.exe"]["color"] == 0 and by["chrome.exe"]["color"] == 1  # 먼저 쓰인 순서
    assert d["away_s"] > 0 and d["active_s"] + d["away_s"] == pytest.approx(clock.t - 5 - T0, abs=10)
    assert all(set(s) == {"start", "end", "app", "away", "color"} for s in d["segments"])
    assert any(s["away"] and s["app"] is None and s["color"] is None for s in d["segments"])
    assert all("title" not in s for s in d["segments"])
    before = {a["app"]: a["color"] for a in d["apps"]}
    # 새 앱이 많이 쓰여 1위가 되어도 기존 앱 색은 그대로
    probe.set("Notion.exe", "회의록", hwnd=300, pid=30)
    run(rec, clock, 900)
    d2 = rec.today()
    after = {a["app"]: a["color"] for a in d2["apps"]}
    assert d2["apps"][0]["app"] == "Notion.exe" and after["Notion.exe"] == 2
    assert all(after[k] == v for k, v in before.items())


def test_colors_limited_to_seven_apps(env):
    make, clock, probe = env
    rec = make()
    for i in range(9):
        probe.set(f"app{i}.exe", "t", hwnd=i + 1, pid=i + 1)
        run(rec, clock, 120)
    colors = {a["app"]: a["color"] for a in rec.today()["apps"]}
    assert sorted(c for c in colors.values() if c is not None) == list(range(7))
    assert colors["app7.exe"] is None and colors["app8.exe"] is None


def test_today_is_fast_with_a_full_day(env):
    make, clock, probe = env
    rec = make()
    day0 = datetime(2026, 12, 18).timestamp()
    apps = ["Code.exe", "chrome.exe", "explorer.exe", "WindowsTerminal.exe", "Notion.exe", "KakaoTalk.exe",
            "slack.exe", "Discord.exe", "Spotify.exe", "Teams.exe"]
    data, t, i = [], day0, 0
    while t < day0 + 86400 - 5:  # 하루 17,280 표본을 6표본(30초)마다 창이 바뀌는 최악에 가깝게 합친 것
        d = 30 if i % 13 else 5
        data.append((t, t + d, apps[i % len(apps)], f"title {i % 50}", 0 if i % 17 else 1))
        t += d
        i += 1
    rec._db.executemany("INSERT INTO segments(start_ts,end_ts,app,title,away) VALUES (?,?,?,?,?)", data)
    assert len(data) > 2500
    now = day0 + 86399
    rec.today(now)  # 워밍업
    t1 = time.perf_counter()
    d = rec.today(now)
    took = time.perf_counter() - t1
    assert len(d["segments"]) <= 400
    assert d["active_s"] + d["away_s"] == pytest.approx(min(t, now) - day0, abs=1)
    assert took < 0.1, f"today() {took * 1000:.1f} ms"


# ---------------- 재진입 카드 ----------------
def _work_then_away(rec, clock, probe, away_s):
    probe.set("Code.exe", "activity.py - desk-dashboard")
    run(rec, clock, 600)
    probe.set("chrome.exe", "FastAPI docs", hwnd=200, pid=20)
    run(rec, clock, 300)
    probe.set("KakaoTalk.exe", "친구와 대화", hwnd=300, pid=30)
    run(rec, clock, 120)
    probe.set("explorer.exe", "문서", hwnd=400, pid=40)
    run(rec, clock, 60)
    probe.set("WindowsTerminal.exe", "claude", hwnd=500, pid=50)
    run(rec, clock, 30)
    probe.set("WindowsTerminal.exe", "claude", idle=120, hwnd=500, pid=50)
    run(rec, clock, away_s)
    probe.set("Code.exe", "activity.py - desk-dashboard")
    rec.sample_once()


def test_card_after_five_minutes_away(env):
    make, clock, probe = env
    seen = []
    rec = make(finished_fn=lambda a, b: seen.append((a, b)) or [{"session_id": "s1", "project": "p"}])
    _work_then_away(rec, clock, probe, 300)
    c = rec.pending_card()
    assert c is not None
    assert set(c) == {"id", "away_start", "away_end", "away_s", "top", "last", "summary", "summary_pending",
                      "claude_done"}
    assert c["away_s"] >= 300
    assert [t["app"] for t in c["top"]] == ["Code.exe", "chrome.exe", "KakaoTalk.exe"]
    assert c["top"][2]["title"] is None  # 제외 앱은 제목 없음
    assert c["last"]["app"] == "WindowsTerminal.exe" and c["last"]["title"] == "claude"
    assert isinstance(c["last"]["segment_id"], int)
    assert c["claude_done"] == [{"session_id": "s1", "project": "p"}]
    assert seen == [(c["away_start"], c["away_end"])]
    assert c["summary"] is None and c["summary_pending"] is False


def test_no_card_for_four_minutes(env):
    make, clock, probe = env
    rec = make()
    _work_then_away(rec, clock, probe, 235)
    assert rec.pending_card() is None


def test_card_from_sleep_gap(env):
    make, clock, probe = env
    rec = make()
    run(rec, clock, 60)
    clock.t += 1800
    rec.sample_once()
    c = rec.pending_card()
    assert c and c["away_s"] >= 1800 and c["top"][0]["app"] == "Code.exe"


def test_top_limited_to_lookback(env):
    make, clock, probe = env
    rec = make({"lookback_minutes": 8})
    probe.set("Old.exe", "오래전 작업", hwnd=900, pid=90)
    run(rec, clock, 1800)
    probe.set("Code.exe", "now.py")
    run(rec, clock, 300)
    probe.set("Code.exe", "now.py", idle=100)
    run(rec, clock, 400)
    probe.set("Code.exe", "now.py")
    rec.sample_once()
    c = rec.pending_card()
    assert [t["app"] for t in c["top"]] == ["Code.exe", "Old.exe"]
    assert c["top"][1]["seconds"] == pytest.approx(180, abs=10)  # 8분 창 안의 몫만


def test_dismiss_and_expiry(env):
    make, clock, probe = env
    rec = make({"card_window_minutes": 60})
    _work_then_away(rec, clock, probe, 400)
    c = rec.pending_card()
    assert rec.pending_card(clock.t + 3500) is not None
    assert rec.pending_card(clock.t + 3700) is None  # 돌아온 지 60분 지나면 사라짐
    assert rec.dismiss("nope") is False
    assert rec.dismiss(c["id"]) is True
    assert rec.pending_card() is None
    assert rec.dismiss(c["id"]) is False


def test_card_disabled(env):
    make, clock, probe = env
    rec = make({"card": False})
    _work_then_away(rec, clock, probe, 400)
    assert rec.pending_card() is None


def test_ai_summary_off_never_calls(env):
    make, clock, probe = env
    calls = []
    rec = make({"ai_summary": False}, summarize_fn=lambda text: calls.append(text) or "요약")
    _work_then_away(rec, clock, probe, 400)
    c = rec.pending_card()
    assert c and c["summary"] is None and not c["summary_pending"]
    assert rec._summary_thread is None and calls == []


def test_ai_summary_on_called_once_with_titles_only(env):
    make, clock, probe = env
    calls = []
    rec = make({"ai_summary": True}, summarize_fn=lambda text: calls.append(text) or "desk-dashboard 작업 중이었어요.")
    _work_then_away(rec, clock, probe, 400)
    rec._summary_thread.join(2)
    c = rec.pending_card()
    assert c["summary"] == "desk-dashboard 작업 중이었어요." and c["summary_pending"] is False
    assert len(calls) == 1
    text = calls[0]
    assert "activity.py - desk-dashboard" in text and "KakaoTalk.exe" in text
    assert "친구와 대화" not in text  # 제외 앱 제목은 애초에 저장되지 않는다
    for _ in range(3):  # 다시 조회해도 재호출하지 않는다
        rec.pending_card()
        rec.sample_once()
    assert len(calls) == 1
    assert rec.status()["ai_summary"] is True


def test_ai_summary_failure_is_quiet(env):
    make, clock, probe = env

    def boom(text):
        raise RuntimeError("network down")

    rec = make({"ai_summary": True}, summarize_fn=boom)
    _work_then_away(rec, clock, probe, 400)
    rec._summary_thread.join(2)
    c = rec.pending_card()
    assert c["summary"] is None and c["summary_pending"] is False


# ---------------- 창 전환 ----------------
class FakeWin:
    def __init__(self):
        self.windows = {}  # hwnd -> (pid, exe)
        self.iconic = set()
        self.restored, self.fg = [], []
        self.allow = True

    def is_window(self, h):
        return h in self.windows

    def window_pid(self, h):
        return self.windows[h][0]

    def exe_name(self, pid):
        for p, exe in self.windows.values():
            if p == pid:
                return exe
        return None

    def is_iconic(self, h):
        return h in self.iconic

    def restore(self, h):
        self.restored.append(h)

    def set_foreground(self, h):
        self.fg.append(h)
        return self.allow


def test_focus_rules(env):
    make, clock, probe = env
    win = FakeWin()
    rec = make(win32=win)
    probe.set("Code.exe", "a.py", hwnd=100, pid=10)
    rec.sample_once()
    clock.t += 5
    probe.set("Code.exe", "x", idle=100)
    rec.sample_once()
    seg_id, away_id = [r[0] for r in rec._db.execute("SELECT id FROM segments ORDER BY id")]

    assert rec.focus(9999) == {"ok": False, "reason": "기록을 찾을 수 없어요"}
    assert rec.focus("abc")["ok"] is False
    assert rec.focus(away_id)["ok"] is False
    assert rec.focus(seg_id)["reason"] == "창이 이미 닫혔어요"
    win.windows[100] = (77, "Code.exe")  # 창 번호가 다른 프로세스에 재사용됨
    assert rec.focus(seg_id)["ok"] is False
    win.windows[100] = (10, "notepad.exe")
    assert rec.focus(seg_id)["ok"] is False
    assert win.fg == []
    win.windows[100] = (10, "code.exe")
    win.iconic.add(100)
    assert rec.focus(seg_id) == {"ok": True, "reason": None}
    assert win.restored == [100] and win.fg == [100]
    win.allow = False
    r = rec.focus(seg_id)
    assert r["ok"] is False and r["reason"]


# ---------------- mock ----------------
def test_mock_mode_shapes(tmp_path):
    clock = Clock(datetime(2026, 12, 18, 15, 0).timestamp())
    rec = ActivityRecorder({"ai_summary": True}, tmp_path, mock=True, now_fn=clock)
    try:
        rec.start()
        assert rec._thread is None
        assert not (tmp_path / "data").exists()
        st = rec.status()
        assert st["mock"] and st["available"] and st["recording"] and st["reason"] == "mock 모드"
        d = rec.today()
        assert d["segments"] and d["apps"] and d["active_s"] > 0 and d["away_s"] > 0
        apps = {a["app"]: a for a in d["apps"]}
        assert "Code.exe" in apps and "KakaoTalk.exe" in apps
        assert apps["KakaoTalk.exe"]["top_title"] is None
        c = rec.pending_card()
        assert c["claude_done"] and c["summary"] and len(c["top"]) == 3
        assert rec.focus(c["last"]["segment_id"]) == {"ok": False, "reason": "mock 모드"}
        assert rec.set_paused(True)["paused"] is True
        assert rec.dismiss(c["id"]) and rec.pending_card() is None
    finally:
        rec.close()


def test_disabled_or_unavailable_does_nothing(tmp_path):
    clock, probe = Clock(), Probe()
    rec = ActivityRecorder({"enabled": False}, tmp_path, probe=probe, now_fn=clock)
    try:
        rec.start()
        rec.sample_once()
        assert probe.calls == 0 and rec._thread is None
        st = rec.status()
        assert st["enabled"] is False and st["recording"] is False and st["reason"]
        assert (tmp_path / "data" / "activity.db").exists()
    finally:
        rec.close()


def test_probe_errors_are_swallowed(env):
    make, clock, probe = env

    def bad():
        raise OSError("boom")

    rec = make()
    rec._probe = bad
    rec.sample_once()
    assert rows(rec) == []


def test_thread_start_stop(env):
    make, clock, probe = env
    rec = make({"interval_s": 1})
    rec.start()
    assert rec.status()["recording"] is True
    for _ in range(50):
        if probe.calls:
            break
        time.sleep(0.02)
    rec.stop()
    assert probe.calls >= 1 and rec.status()["recording"] is False
