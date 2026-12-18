"""작업 재진입용 활동 기록기 (로컬 전용).

5초마다 앞에 있는 창의 앱 이름(프로세스 exe)과 창 제목을 기록하고, 마지막 입력 후 지난 시간
(GetLastInputInfo)으로 자리 비움을 판정한다. 기록은 SQLite(data/activity.db)에만 저장하며,
이 모듈은 네트워크를 전혀 쓰지 않는다. (AI 요약을 켠 경우에만 호출자가 넘겨 준 summarize_fn이
앱 이름·창 제목만 받는다.)

저장 방식: 같은 (앱, 제목, 자리 비움) 표본이 이어지면 새 행을 넣지 않고 end_ts만 늘린다.
표본 간격이 interval_s의 3배를 넘으면(절전, 서버 중지) 그 사이를 자리 비움 구간으로 기록한다.

개인정보:
- exclude_apps에 든 앱은 앱 이름만 저장하고 창 제목은 NULL.
- 브라우저 시크릿/InPrivate 창은 창 제목 NULL.
- 일시정지 중에는 아무것도 기록하지 않는다(상태는 DB meta에 저장되어 재시작 후에도 유지).
- 창이 없거나 잠금 화면(LockApp.exe)이면 자리 비움으로 보고 제목을 남기지 않는다.
"""
from __future__ import annotations

import logging
import random
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

DEFAULT_EXCLUDE_APPS: list[str] = ["KakaoTalk.exe", "1Password.exe", "Bitwarden.exe", "KeePass.exe",
                                   "KeePassXC.exe", "LastPass.exe"]

DEFAULTS: dict[str, Any] = {
    "enabled": True, "interval_s": 5, "idle_s": 60, "retention_days": 7, "away_minutes": 5,
    "lookback_minutes": 30, "card_window_minutes": 60, "exclude_apps": DEFAULT_EXCLUDE_APPS,
    "card": True, "ai_summary": False,
}

BROWSER_APPS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "whale.exe", "opera.exe",
                "opera_gx.exe", "vivaldi.exe", "librewolf.exe", "waterfox.exe", "iexplore.exe"}
PRIVATE_TITLE_RE = re.compile(
    r"inprivate|incognito|private\s*browsing|private\s*window|시크릿|프라이빗|"
    r"개인\s*정보\s*보호\s*모드|사생활\s*보호|비공개\s*브라우징",
    re.IGNORECASE)
LOCK_APPS = {"lockapp.exe", "logonui.exe"}

TITLE_MAX = 300
COLOR_SLOTS = 7          # 오늘 색을 받는 앱 수(0..6). 나머지는 None(기타/회색)
COLOR_MIN_S = 60         # 누적 활동이 이만큼 된 순서대로 색을 준다 → 새 앱이 생겨도 기존 색은 안 바뀐다
TIMELINE_MAX = 400
TIMELINE_MIN_S = 20.0
PURGE_EVERY_S = 3600


# ============================================================
# Win32 (ctypes). Windows가 아니면 만들지 않는다.
# ============================================================
class Win32:
    """전경 창 조회와 창 앞으로 가져오기. 테스트는 같은 메서드를 가진 가짜 객체를 주입한다."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes
        self._wt = wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        HWND = wintypes.HWND

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        self._LII = LASTINPUTINFO
        u.GetForegroundWindow.restype = HWND
        u.GetForegroundWindow.argtypes = []
        u.GetWindowTextLengthW.argtypes = [HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
        u.GetLastInputInfo.restype = wintypes.BOOL
        u.IsWindow.argtypes = [HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.IsIconic.argtypes = [HWND]
        u.IsIconic.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
        u.keybd_event.restype = None
        self._ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, wintypes.LPARAM)
        u.EnumChildWindows.argtypes = [HWND, self._ENUMPROC, wintypes.LPARAM]
        u.EnumChildWindows.restype = wintypes.BOOL
        k.GetTickCount.restype = wintypes.DWORD
        k.GetTickCount.argtypes = []
        self._u, self._k = u, k

    # ---- 조회 ----
    def idle_seconds(self) -> float:
        lii = self._LII()
        lii.cbSize = self._ct.sizeof(lii)
        if not self._u.GetLastInputInfo(self._ct.byref(lii)):
            return 0.0
        return ((self._k.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0

    def window_title(self, hwnd: int) -> str:
        n = self._u.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = self._ct.create_unicode_buffer(n + 1)
        self._u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def window_pid(self, hwnd: int) -> Optional[int]:
        pid = self._wt.DWORD(0)
        self._u.GetWindowThreadProcessId(hwnd, self._ct.byref(pid))
        return int(pid.value) or None

    @staticmethod
    def exe_name(pid: Optional[int]) -> Optional[str]:
        if not pid:
            return None
        try:
            import psutil
            return psutil.Process(pid).name() or None
        except Exception:
            return None

    def _uwp_child_pid(self, hwnd: int, host_pid: int) -> Optional[int]:
        """UWP 앱은 ApplicationFrameHost.exe가 앞에 나오므로 실제 앱 프로세스를 자식 창에서 찾는다."""
        found: list[int] = []

        def cb(child, _lp):
            p = self.window_pid(child)
            if p and p != host_pid:
                found.append(p)
                return False
            return True

        try:
            self._u.EnumChildWindows(hwnd, self._ENUMPROC(cb), 0)
        except Exception:
            pass
        return found[0] if found else None

    def probe(self) -> Optional[dict]:
        idle = self.idle_seconds()
        hwnd = self._u.GetForegroundWindow()
        if not hwnd:
            return {"hwnd": None, "pid": None, "app": None, "title": None, "idle_s": idle}
        hwnd = int(hwnd)
        pid = self.window_pid(hwnd)
        app = self.exe_name(pid)
        if app and app.lower() == "applicationframehost.exe" and pid:
            real = self._uwp_child_pid(hwnd, pid)
            if real:
                app = self.exe_name(real) or app
        return {"hwnd": hwnd, "pid": pid, "app": app or "(알 수 없음)", "title": self.window_title(hwnd),
                "idle_s": idle}

    # ---- 창 전환 ----
    def is_window(self, hwnd: int) -> bool:
        return bool(self._u.IsWindow(hwnd))

    def is_iconic(self, hwnd: int) -> bool:
        return bool(self._u.IsIconic(hwnd))

    def restore(self, hwnd: int) -> None:
        self._u.ShowWindow(hwnd, 9)  # SW_RESTORE

    def set_foreground(self, hwnd: int) -> bool:
        if self._u.SetForegroundWindow(hwnd):
            return True
        # 백그라운드 프로세스의 전환 요청은 거부될 수 있다. 문서화된 우회: Alt 키 입력 후 재시도.
        VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002
        self._u.keybd_event(VK_MENU, 0, 0, 0)
        try:
            ok = bool(self._u.SetForegroundWindow(hwnd))
        finally:
            self._u.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        return ok


# ============================================================
# 개인정보 판정
# ============================================================
def is_private_window(app: Optional[str], title: Optional[str]) -> bool:
    if not app or not title:
        return False
    return app.lower() in BROWSER_APPS and bool(PRIVATE_TITLE_RE.search(title))


def _day_start(ts: float) -> float:
    return datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


# ============================================================
# 기록기
# ============================================================
class ActivityRecorder:
    def __init__(self, cfg: Optional[dict], base_dir: Path, mock: bool = False, db_path: Optional[Path] = None,
                 probe: Optional[Callable[[], Optional[dict]]] = None, now_fn: Callable[[], float] = time.time,
                 summarize_fn: Optional[Callable[[str], Optional[str]]] = None,
                 finished_fn: Optional[Callable[[float, float], list]] = None, win32: Any = None):
        c = dict(DEFAULTS)
        c.update({k: v for k, v in (cfg or {}).items() if v is not None})
        self.cfg = c
        self.mock = bool(mock)
        self.enabled = bool(c.get("enabled", True))
        self.interval_s = max(1.0, float(c.get("interval_s", 5)))
        self.idle_s = max(5.0, float(c.get("idle_s", 60)))
        self.retention_days = max(1, int(c.get("retention_days", 7)))
        self.away_s_min = max(0.0, float(c.get("away_minutes", 5)) * 60)
        self.lookback_s = max(60.0, float(c.get("lookback_minutes", 30)) * 60)
        self.card_window_s = max(60.0, float(c.get("card_window_minutes", 60)) * 60)
        self.card_enabled = bool(c.get("card", True))
        self.ai_summary = bool(c.get("ai_summary", False))
        self.exclude = {str(a).lower() for a in (c.get("exclude_apps") or [])}
        self.now_fn = now_fn
        self.summarize_fn = summarize_fn
        self.finished_fn = finished_fn

        if self.mock:
            self._win = None
        elif win32 is not None:
            self._win = win32
        elif IS_WINDOWS:
            try:
                self._win = Win32()
            except Exception as e:  # pragma: no cover - 실제 Win32 초기화 실패
                log.warning("Win32 초기화 실패: %s", e)
                self._win = None
        else:
            self._win = None
        if probe is not None:
            self._probe = probe
        elif self._win is not None and hasattr(self._win, "probe"):
            self._probe = self._win.probe
        else:
            self._probe = None

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._summary_thread: Optional[threading.Thread] = None
        self._last: Optional[dict] = None
        self._card: Optional[dict] = None
        self._dismissed: set[str] = set()
        self._cur_id: Optional[int] = None
        self._cur_key: Optional[tuple] = None
        self._last_ts: Optional[float] = None
        self._away_start: Optional[float] = None
        self._last_purge = 0.0

        if self.mock:
            path = ":memory:"
        else:
            p = Path(db_path) if db_path else Path(base_dir) / "data" / "activity.db"
            p.parent.mkdir(parents=True, exist_ok=True)
            path = str(p)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._init_db(path != ":memory:")
        self._paused = self._meta_get("paused") == "1"
        if self.mock:
            self._seed_mock()
        else:
            self._purge(self.now_fn())
            if not self._paused:
                self._resume_from_db()

    # ---------------- DB ----------------
    def _init_db(self, on_disk: bool) -> None:
        with self._lock:
            if on_disk:
                try:
                    self._db.execute("PRAGMA journal_mode=WAL")
                    self._db.execute("PRAGMA synchronous=NORMAL")
                except sqlite3.DatabaseError:
                    pass
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS segments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_ts REAL NOT NULL, end_ts REAL NOT NULL,
                    app TEXT, title TEXT, hwnd INTEGER, pid INTEGER, away INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS ix_seg_end ON segments(end_ts);
                CREATE INDEX IF NOT EXISTS ix_seg_start ON segments(start_ts);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            """)

    def _meta_get(self, key: str) -> Optional[str]:
        with self._lock:
            r = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def _meta_set(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))

    def _purge(self, now: float) -> None:
        with self._lock:
            self._db.execute("DELETE FROM segments WHERE end_ts < ?", (now - self.retention_days * 86400,))
            self._last_purge = now

    def _resume_from_db(self) -> None:
        """재시작 직후 마지막 구간을 이어받는다. 끊긴 시간은 다음 표본에서 자리 비움으로 채운다."""
        with self._lock:
            r = self._db.execute(
                "SELECT id, start_ts, end_ts, app, title, away FROM segments ORDER BY end_ts DESC, id DESC LIMIT 1"
            ).fetchone()
        if not r:
            return
        self._cur_id, self._last_ts = r[0], r[2]
        self._cur_key = (r[3], r[4], bool(r[5]))
        if r[5]:
            self._away_start = r[1]

    # ---------------- 표본 ----------------
    def _clean(self, info: Optional[dict]) -> tuple[tuple, Optional[int], Optional[int]]:
        """probe 결과 → (키(app, title, away), hwnd, pid). 개인정보 규칙을 여기서 적용한다."""
        if not info:
            return (None, None, True), None, None
        app = info.get("app") or None
        if not info.get("hwnd") and not app:
            return (None, None, True), None, None
        if app and app.lower() in LOCK_APPS:
            return (None, None, True), None, None
        try:
            idle = float(info.get("idle_s") or 0)
        except (TypeError, ValueError):
            idle = 0.0
        if idle >= self.idle_s:
            return (None, None, True), None, None
        title = (info.get("title") or "").strip() or None
        if title and app and (app.lower() in self.exclude or is_private_window(app, title)):
            title = None
        if title and len(title) > TITLE_MAX:
            title = title[:TITLE_MAX]
        return (app, title, False), info.get("hwnd"), info.get("pid")

    def _insert(self, start: float, end: float, key: tuple, hwnd, pid) -> int:
        cur = self._db.execute(
            "INSERT INTO segments(start_ts, end_ts, app, title, hwnd, pid, away) VALUES (?,?,?,?,?,?,?)",
            (start, end, key[0], key[1], hwnd, pid, 1 if key[2] else 0))
        return int(cur.lastrowid)

    def _record(self, now: float, key: tuple, hwnd, pid) -> Optional[tuple[float, float]]:
        """한 표본을 저장한다. 자리 비움에서 돌아온 경우 (away_start, away_end)를 돌려준다."""
        returned = None
        with self._lock:
            last = self._last_ts
            if last is not None and now < last:  # 시계가 뒤로 감: 새로 시작
                last = None
                self._cur_id = None
            away_key = (None, None, True)
            if last is not None and now - last > 3 * self.interval_s:
                # 절전·서버 중지: 그 사이를 자리 비움으로
                if self._cur_key == away_key and self._cur_id is not None:
                    self._db.execute("UPDATE segments SET end_ts=? WHERE id=?", (now, self._cur_id))
                else:
                    self._cur_id = self._insert(last, now, away_key, None, None)
                    self._cur_key = away_key
                    self._away_start = last
                last = now
            if self._cur_id is not None and key == self._cur_key and last is not None:
                self._db.execute("UPDATE segments SET end_ts=? WHERE id=?", (now, self._cur_id))
            else:
                start = last if last is not None else now
                self._cur_id = self._insert(start, now, key, hwnd, pid)
                if key[2]:
                    if self._away_start is None:
                        self._away_start = start
                else:
                    if self._away_start is not None:
                        returned = (self._away_start, start)
                    self._away_start = None
                self._cur_key = key
            self._last_ts = now
        return returned

    def sample_once(self) -> None:
        if self.mock or not self.enabled or self._probe is None:
            return
        with self._lock:
            if self._paused:
                return
        now = float(self.now_fn())
        try:
            info = self._probe()
        except Exception as e:
            log.debug("활동 probe 실패: %s", e)
            return
        key, hwnd, pid = self._clean(info)
        with self._lock:
            if self._paused:  # probe 도중 일시정지를 눌렀으면 이 표본(제목 포함)도 버린다
                return
        try:
            returned = self._record(now, key, hwnd, pid)
            if now - self._last_purge >= PURGE_EVERY_S:
                self._purge(now)
        except sqlite3.Error as e:
            log.warning("활동 기록 저장 실패: %s", e)
            return
        self._last = None if key[2] else {"app": key[0], "title": key[1]}
        if returned and returned[1] - returned[0] >= self.away_s_min:
            self._make_card(returned[0], returned[1])

    # ---------------- 스레드 ----------------
    def start(self) -> None:
        if self.mock or not self.enabled or self._probe is None:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="activity-recorder", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception as e:  # pragma: no cover - 방어
                log.warning("활동 기록 오류: %s", e)
            self._stop.wait(self.interval_s)

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=3)
        self._thread = None

    def close(self) -> None:
        self.stop()
        with self._lock:
            try:
                self._db.close()
            except Exception:
                pass

    # ---------------- 상태 ----------------
    def status(self) -> dict:
        available = self.mock or self._probe is not None
        with self._lock:
            paused = self._paused
        running = bool(self._thread and self._thread.is_alive())
        recording = available and self.enabled and not paused and (running or self.mock)
        if self.mock:
            reason = "mock 모드"
        elif not available:
            reason = "Windows에서만 기록할 수 있어요"
        elif not self.enabled:
            reason = "설정에서 기록이 꺼져 있어요"
        elif paused:
            reason = "기록 일시정지됨"
        elif not running:
            reason = "기록기가 실행 중이 아니에요"
        else:
            reason = None
        return {"available": bool(available), "enabled": self.enabled, "recording": bool(recording),
                "paused": paused, "reason": reason, "last": dict(self._last) if self._last else None,
                "ai_summary": self.ai_summary, "retention_days": self.retention_days, "mock": self.mock}

    def set_paused(self, paused: bool) -> dict:
        with self._lock:
            self._paused = bool(paused)
            self._meta_set("paused", "1" if paused else "0")
            # 일시정지 구간은 기록하지 않는다(자리 비움으로 채우지도 않음)
            self._cur_id = None
            self._cur_key = None
            self._last_ts = None
            self._away_start = None
            if paused:
                self._last = None
        return self.status()

    # ---------------- 오늘 요약 ----------------
    def today(self, now: Optional[float] = None) -> dict:
        now = float(self.now_fn() if now is None else now)
        day0 = _day_start(now)
        with self._lock:
            rows = self._db.execute(
                "SELECT start_ts, end_ts, app, title, away FROM segments WHERE end_ts > ? AND start_ts < ? "
                "ORDER BY start_ts, id", (day0, now)).fetchall()

        active_s = away_s = 0.0
        per_app: dict[str, float] = {}
        titles: dict[str, dict[str, float]] = {}
        qualified: list[str] = []  # COLOR_MIN_S에 먼저 도달한 순서
        clipped: list[list] = []
        for s, e, app, title, away in rows:
            s, e = max(s, day0), min(e, now)
            d = e - s
            if d < 0:
                continue
            if away or not app:
                away_s += d
                clipped.append([s, e, None, True])
                continue
            active_s += d
            before = per_app.get(app, 0.0)
            per_app[app] = before + d
            if before < COLOR_MIN_S <= before + d and len(qualified) < COLOR_SLOTS:
                qualified.append(app)
            if title:
                t = titles.setdefault(app, {})
                t[title] = t.get(title, 0.0) + d
            clipped.append([s, e, app, False])
        colors = {a: i for i, a in enumerate(qualified)}

        apps = [{"app": a, "seconds": int(round(sec)), "color": colors.get(a),
                 "top_title": (max(titles[a].items(), key=lambda kv: kv[1])[0] if titles.get(a) else None)}
                for a, sec in sorted(per_app.items(), key=lambda kv: -kv[1]) if sec >= 1]

        segs = self._timeline(clipped)
        return {"day_start": day0, "now": now,
                "segments": [{"start": round(s, 1), "end": round(e, 1), "app": a, "away": aw,
                              "color": None if aw else colors.get(a)} for s, e, a, aw in segs],
                "apps": apps, "active_s": int(round(active_s)), "away_s": int(round(away_s))}

    def _timeline(self, clipped: list[list]) -> list[list]:
        """같은 앱이 이어진 구간을 합치고, 아주 짧은 구간은 앞 구간에 흡수해 항목 수를 줄인다."""
        join_gap = 3 * self.interval_s
        min_s = TIMELINE_MIN_S
        while True:
            out: list[list] = []
            for s, e, app, away in clipped:
                if out and s - out[-1][1] <= join_gap:
                    prev = out[-1]
                    if (prev[2] == app and prev[3] == away) or e - s < min_s:
                        prev[1] = max(prev[1], e)  # 같은 앱이거나 짧은 구간 → 앞 구간에 흡수
                        continue
                    if prev[1] - prev[0] < min_s:
                        prev[1:] = [e, app, away]  # 맨 앞(또는 끊긴 뒤)의 짧은 구간 → 새 구간이 흡수
                        continue
                out.append([s, e, app, away])
            if len(out) <= TIMELINE_MAX or min_s > 3600:
                return out
            min_s *= 2

    # ---------------- 재진입 카드 ----------------
    def _lookback(self, away_start: float) -> tuple[list[dict], Optional[dict], list[tuple]]:
        t0 = away_start - self.lookback_s
        with self._lock:
            rows = self._db.execute(
                "SELECT start_ts, end_ts, app, title FROM segments WHERE away=0 AND app IS NOT NULL "
                "AND end_ts > ? AND start_ts < ? ORDER BY start_ts", (t0, away_start)).fetchall()
            last = self._db.execute(
                "SELECT id, app, title FROM segments WHERE away=0 AND app IS NOT NULL AND start_ts < ? "
                "ORDER BY end_ts DESC, id DESC LIMIT 1", (away_start,)).fetchone()
        acc: dict[tuple, float] = {}
        for s, e, app, title in rows:
            d = min(e, away_start) - max(s, t0)
            if d > 0:
                acc[(app, title)] = acc.get((app, title), 0.0) + d
        ranked = sorted(acc.items(), key=lambda kv: -kv[1])
        top = [{"app": a, "title": t, "seconds": int(round(sec))} for (a, t), sec in ranked[:3]]
        last_d = {"segment_id": last[0], "app": last[1], "title": last[2]} if last else None
        return top, last_d, [k for k, _ in ranked]

    @staticmethod
    def summary_text(pairs: list[tuple], last: Optional[dict]) -> str:
        """AI 요약에 보낼 텍스트. 앱 이름과 창 제목만 담는다(시간·경로 등 다른 정보 없음)."""
        lines = ["자리 비우기 직전에 앞에 있던 창(많이 본 순서, 앱 이름 — 창 제목):"]
        for app, title in pairs[:8]:
            lines.append(f"- {app} — {title}" if title else f"- {app}")
        if last:
            lines.append(f"마지막 창: {last['app']}" + (f" — {last['title']}" if last.get("title") else ""))
        return "\n".join(lines)

    def _make_card(self, away_start: float, away_end: float) -> None:
        try:
            top, last, pairs = self._lookback(away_start)
        except sqlite3.Error as e:
            log.warning("재진입 카드 조회 실패: %s", e)
            return
        done: list = []
        if self.finished_fn:
            try:
                done = list(self.finished_fn(away_start, away_end) or [])
            except Exception as e:
                log.debug("finished_fn 실패: %s", e)
        want_ai = bool(self.ai_summary and self.summarize_fn and (top or last))
        card = {"id": f"{int(away_start)}-{int(away_end)}", "away_start": away_start, "away_end": away_end,
                "away_s": int(round(away_end - away_start)), "top": top, "last": last, "summary": None,
                "summary_pending": want_ai, "claude_done": done}
        with self._lock:
            self._card = card
        if want_ai:
            text = self.summary_text(pairs, last)
            self._summary_thread = threading.Thread(target=self._summarize, args=(card, text),
                                                    name="activity-summary", daemon=True)
            self._summary_thread.start()

    def _summarize(self, card: dict, text: str) -> None:
        result = None
        try:
            out = self.summarize_fn(text) if self.summarize_fn else None
            if isinstance(out, str) and out.strip():
                result = out.strip()[:400]
        except Exception as e:
            log.debug("재진입 AI 요약 실패: %s", e)
        with self._lock:
            card["summary"] = result
            card["summary_pending"] = False

    def pending_card(self, now: Optional[float] = None) -> Optional[dict]:
        if not self.card_enabled:
            return None
        now = float(self.now_fn() if now is None else now)
        with self._lock:
            c = self._card
            if self.mock and c is not None and c["id"] not in self._dismissed:
                c = self._mock_card(now)
            if c is None or c["id"] in self._dismissed or now - c["away_end"] > self.card_window_s:
                return None
            return {k: (list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v))
                    for k, v in c.items()}

    def dismiss(self, card_id: str) -> bool:
        with self._lock:
            if self._card is not None and self._card["id"] == card_id and card_id not in self._dismissed:
                self._dismissed.add(card_id)
                return True
        return False

    # ---------------- 창 전환 ----------------
    def focus(self, segment_id: int) -> dict:
        if self.mock:
            return {"ok": False, "reason": "mock 모드"}
        w = self._win
        if w is None:
            return {"ok": False, "reason": "Windows에서만 창을 전환할 수 있어요"}
        try:
            sid = int(segment_id)
        except (TypeError, ValueError):
            return {"ok": False, "reason": "잘못된 기록 번호"}
        with self._lock:
            r = self._db.execute("SELECT hwnd, pid, app, away FROM segments WHERE id=?", (sid,)).fetchone()
        if not r:
            return {"ok": False, "reason": "기록을 찾을 수 없어요"}
        hwnd, pid, app, away = r
        if away or not hwnd or not pid or not app:
            return {"ok": False, "reason": "전환할 창 정보가 없는 기록이에요"}
        try:
            if not w.is_window(hwnd):
                return {"ok": False, "reason": "창이 이미 닫혔어요"}
            if w.window_pid(hwnd) != pid:
                return {"ok": False, "reason": "창이 닫히고 다른 프로그램이 같은 번호를 쓰고 있어요"}
            name = w.exe_name(pid)
            if not name or name.lower() != str(app).lower():
                return {"ok": False, "reason": "같은 프로그램의 창이 아니에요"}
            if w.is_iconic(hwnd):
                w.restore(hwnd)
            if not w.set_foreground(hwnd):
                return {"ok": False, "reason": "Windows가 창 전환을 막았어요. 작업 표시줄에서 직접 눌러 주세요"}
        except Exception as e:
            log.debug("창 전환 실패: %s", e)
            return {"ok": False, "reason": "창 전환 중 오류가 났어요"}
        return {"ok": True, "reason": None}

    # ---------------- mock ----------------
    MOCK_APPS = [
        ("Code.exe", "activity.py - desk-dashboard - Visual Studio Code", 5),
        ("chrome.exe", "FastAPI 문서 - Google Chrome", 3),
        ("WindowsTerminal.exe", "claude - desk-dashboard", 2),
        ("explorer.exe", "문서", 1),
        ("KakaoTalk.exe", None, 1),
        ("Notion.exe", "캡스톤 회의록", 1),
    ]

    def _seed_mock(self) -> None:
        now = float(self.now_fn())
        day0 = _day_start(now)
        rng = random.Random(int(day0))
        t = max(day0, now - 9 * 3600)
        weights = [w for *_, w in self.MOCK_APPS]
        with self._lock:
            while t < now - 60:
                if rng.random() < 0.12:
                    d = rng.uniform(5, 25) * 60
                    self._insert(t, min(now, t + d), (None, None, True), None, None)
                else:
                    app, title, _ = rng.choices(self.MOCK_APPS, weights)[0]
                    d = rng.uniform(1, 15) * 60
                    self._insert(t, min(now, t + d), (app, title, False), 1000, 1000)
                t += d
            self._card = {"id": "mock-card"}  # 실제 내용은 _mock_card가 시각에 맞춰 만든다
        self._last = {"app": "Code.exe", "title": self.MOCK_APPS[0][1]}

    def _mock_card(self, now: float) -> dict:
        a0, a1 = now - 25 * 60, now - 2 * 60
        return {"id": "mock-card", "away_start": a0, "away_end": a1, "away_s": int(a1 - a0),
                "top": [{"app": "Code.exe", "title": "activity.py - desk-dashboard - Visual Studio Code", "seconds": 1140},
                        {"app": "chrome.exe", "title": "FastAPI 문서 - Google Chrome", "seconds": 420},
                        {"app": "KakaoTalk.exe", "title": None, "seconds": 120}],
                "last": {"segment_id": 1, "app": "Code.exe", "title": "README.md - desk-dashboard - Visual Studio Code"},
                "summary": "desk-dashboard v3 작업 중이었고, 마지막으로 README를 보고 있었어요." if self.ai_summary else None,
                "summary_pending": False,
                "claude_done": [{"session_id": "mock-1", "project": "desk-dashboard", "status": "done",
                                 "title": "재진입 페이지 구현", "ended_at": now - 10 * 60}]}
