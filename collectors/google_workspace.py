"""구글 캘린더(읽기 전용)와 구글 할 일(읽기·추가·완료) 연동.

- 공식 google-api-python-client만 쓴다. 라이브러리는 함수 안에서 늦게 불러오므로 설치가 안 돼 있어도 이 모듈은 import된다.
- 비밀값: <프로젝트>/<google.secrets_dir 또는 secrets>/credentials.json(데스크톱 앱 OAuth 클라이언트)과
  token.json(python server.py --google-login 후 저장). 토큰 내용은 절대 출력하지 않는다.
- mock 모드이거나, credentials/token/라이브러리가 없거나, 인증 오류가 나면 가짜 데이터를 보여 준다(status()에 이유).
- 안전: 캘린더는 읽기만, 할 일은 읽기·추가·완료/되돌리기만 한다. 일정 수정·삭제, 할 일 삭제·비우기,
  목록 생성·삭제는 구현하지 않는다(ALLOWED_METHODS 밖의 API는 호출하지 않는다).
- 읽기 메서드는 예외를 내지 않는다. 쓰기 메서드는 ValueError(입력 오류) 또는 RuntimeError(구글 실패)를 낸다.
"""

from __future__ import annotations

import copy
import math
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any, Callable, Optional

SCOPES: list[str] = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/tasks",
]

# 이 모듈이 호출하는 구글 API 전부. 테스트에서 이 밖의 호출이 없는지 확인한다.
ALLOWED_METHODS = frozenset({
    "calendarList.list", "colors.get", "events.list",
    "tasklists.list", "tasks.list", "tasks.insert", "tasks.patch",
})

DEFAULTS = {
    "enabled": True,
    "secrets_dir": "secrets",
    "calendars": [],
    "calendar_cache_s": 300,
    "tasks_cache_s": 60,
}

MAX_WEEK_OFFSET = 52
MAX_TITLE = 500
MAX_PAGES = 20          # 페이지 넘김 상한(무한 반복 방지)
HTTP_TIMEOUT_S = 15     # 구글 API 한 번 호출의 소켓 타임아웃
AUTH_RETRY_S = 60       # 인증 오류 뒤 다시 연결을 시도하기까지 기다리는 시간
_DUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- 설정·경로

def _cfg(cfg: Optional[dict]) -> dict:
    out = dict(DEFAULTS)
    if isinstance(cfg, dict):
        out.update({k: v for k, v in cfg.items() if v is not None})
    if not isinstance(out.get("calendars"), list):
        out["calendars"] = []
    return out


def _num(v: Any, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if f >= 0 else default


def secrets_dir(base_dir: Path, cfg: Optional[dict] = None) -> Path:
    p = Path(str(_cfg(cfg)["secrets_dir"] or "secrets"))
    return p if p.is_absolute() else Path(base_dir) / p


def _paths(base_dir: Path, cfg: Optional[dict]) -> tuple[Path, Path]:
    d = secrets_dir(base_dir, cfg)
    return d / "credentials.json", d / "token.json"


def _save_token(path: Path, creds: Any) -> None:
    """token.json을 원자적으로 저장한다(내용은 출력하지 않는다)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(creds.to_json(), encoding="utf-8")
    os.replace(tmp, path)


def login(base_dir: Path, cfg: Optional[dict] = None) -> Path:
    """브라우저로 구글 로그인을 한 번 하고 token.json을 저장한다. 저장한 경로를 돌려준다."""
    cred, token = _paths(Path(base_dir), cfg)
    if not cred.exists():
        raise FileNotFoundError(
            f"구글 OAuth 클라이언트 파일이 없습니다: {cred}\n"
            "README의 'Google Cloud 설정' 절차대로 '데스크톱 앱' OAuth 클라이언트의 JSON을 내려받아 "
            "이 위치에 credentials.json이라는 이름으로 두세요.")
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as e:
        raise RuntimeError("google-auth-oauthlib가 설치되지 않았습니다: pip install -r requirements.txt") from e
    flow = InstalledAppFlow.from_client_secrets_file(str(cred), SCOPES)
    creds = flow.run_local_server(port=0)
    _save_token(token, creds)
    return token


def _libraries_ok() -> bool:
    try:
        import google.auth.transport.requests  # noqa: F401
        import google.oauth2.credentials  # noqa: F401
        import googleapiclient.discovery  # noqa: F401
    except ImportError:
        return False
    return True


# ---------------------------------------------------------------- 공용 도우미

def _local(now: Optional[datetime]) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo else now.astimezone()


def _clamp_offset(v: Any) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return max(-MAX_WEEK_OFFSET, min(MAX_WEEK_OFFSET, n))


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _due_date(v: Any) -> Optional[str]:
    """구글 due(RFC3339, 날짜의 UTC 자정)에서 날짜 부분만 'YYYY-MM-DD'로."""
    if not isinstance(v, str) or len(v) < 10:
        return None
    d = v[:10]
    try:
        date.fromisoformat(d)
    except ValueError:
        return None
    return d


def _clean_title(title: Any) -> str:
    t = title.strip() if isinstance(title, str) else ""
    if not t:
        raise ValueError("할 일 제목을 입력하세요")
    if len(t) > MAX_TITLE:
        raise ValueError(f"할 일 제목은 {MAX_TITLE}자 이하여야 합니다")
    return t


def _clean_due(due: Any) -> Optional[str]:
    if due is None or (isinstance(due, str) and not due.strip()):
        return None
    d = due.strip() if isinstance(due, str) else ""
    if not _DUE_RE.match(d):
        raise ValueError("마감일은 YYYY-MM-DD 형식이어야 합니다")
    try:
        date.fromisoformat(d)
    except ValueError as e:
        raise ValueError("마감일이 올바른 날짜가 아닙니다") from e
    return d


def _clean_task_id(task_id: Any) -> str:
    if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 256:
        raise ValueError("할 일 id가 올바르지 않습니다")
    return task_id.strip()


def _is_mock_id(list_id: Any) -> bool:
    return isinstance(list_id, str) and list_id.startswith("mock-")


def _paginate(call: Callable[[Optional[str]], dict]) -> list:
    items: list = []
    token: Optional[str] = None
    for _ in range(MAX_PAGES):
        res = call(token) or {}
        items.extend(res.get("items") or [])
        token = res.get("nextPageToken")
        if not token:
            break
    return items


def _describe(exc: BaseException) -> tuple[str, str]:
    """예외 → (reason, 한국어 메시지). 예외 문자열은 그대로 내보내지 않는다."""
    name = type(exc).__name__
    status = getattr(getattr(exc, "resp", None), "status", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if name == "RefreshError" or status == 401 or isinstance(exc, _AuthProblem):
        return "auth_error", "구글 인증이 만료되었거나 취소되었습니다. python server.py --google-login으로 다시 로그인하세요"
    if status == 403:
        return "api_error", "구글 API 권한 오류(403): Calendar API·Tasks API 사용 설정과 테스트 사용자 등록을 확인하세요"
    if status == 404:
        return "api_error", "구글에서 항목을 찾을 수 없습니다(404)"
    if status:
        return "api_error", f"구글 API 오류({status})"
    if name in ("TransportError", "ServerNotFoundError") or isinstance(exc, (OSError, TimeoutError)):
        return "api_error", "구글 서버에 연결할 수 없습니다(네트워크 확인)"
    return "api_error", f"구글 API 오류: {name}"


class _AuthProblem(Exception):
    """토큰이 유효하지 않고 갱신할 수도 없을 때."""


# ---------------------------------------------------------------- mock 데이터

MOCK_CALENDARS = [
    {"id": "mock-personal", "name": "개인", "color": "#7986cb"},
    {"id": "mock-school", "name": "학교", "color": "#33b679"},
    {"id": "mock-club", "name": "동아리·모임", "color": "#f4511e"},
]

# (요일 0=월, 시, 분, 길이(분), 제목, 캘린더, 장소, 설명)
_MOCK_TIMED = [
    (0, 9, 0, 90, "캡스톤디자인 수업", "mock-school", "공학관 301호", "주간 진행 상황 공유"),
    (0, 13, 0, 60, "점심 약속", "mock-personal", "학생회관", ""),
    (1, 10, 30, 75, "자료구조 강의", "mock-school", "공학관 204호", ""),
    (1, 19, 0, 120, "헬스", "mock-personal", "", ""),
    (2, 9, 0, 90, "캡스톤디자인 수업", "mock-school", "공학관 301호", "중간 발표 리허설"),
    (2, 15, 0, 60, "팀 회의", "mock-club", "온라인(Meet)", "발표 자료 역할 분담"),
    (3, 10, 30, 75, "자료구조 강의", "mock-school", "공학관 204호", ""),
    (3, 20, 0, 60, "동아리 정기 모임", "mock-club", "동아리방", ""),
    (4, 11, 0, 30, "교수님 면담", "mock-school", "연구실 512호", "졸업 프로젝트 주제 상담"),
    (4, 18, 30, 150, "저녁 모임", "mock-personal", "강남역", ""),
    (5, 14, 0, 120, "스터디", "mock-club", "카페", "알고리즘 문제 풀이"),
    (6, 10, 0, 60, "가족 영상 통화", "mock-personal", "", ""),
    (6, 21, 0, 30, "주간 계획 정리", "mock-personal", "", ""),
]
# (시작 요일, 끝 요일(포함), 제목, 캘린더)
_MOCK_ALL_DAY = [
    (0, 2, "기말고사 기간", "mock-school"),
    (5, 5, "친구 생일", "mock-personal"),
]


def _mock_events(monday: date, tz) -> list[dict]:
    colors = {c["id"]: c["color"] for c in MOCK_CALENDARS}
    out = []
    for i, (d0, d1, title, cal) in enumerate(_MOCK_ALL_DAY):
        out.append({"id": f"mock-{monday.isoformat()}-a{i}", "calendar_id": cal, "title": title,
                    "start": (monday + timedelta(days=d0)).isoformat(),
                    "end": (monday + timedelta(days=d1)).isoformat(),
                    "all_day": True, "location": "", "description": "", "color": colors[cal]})
    for i, (wd, h, m, dur, title, cal, loc, desc) in enumerate(_MOCK_TIMED):
        st = datetime.combine(monday + timedelta(days=wd), dtime(h, m), tzinfo=tz)
        out.append({"id": f"mock-{monday.isoformat()}-{i}", "calendar_id": cal, "title": title,
                    "start": st.isoformat(timespec="seconds"),
                    "end": (st + timedelta(minutes=dur)).isoformat(timespec="seconds"),
                    "all_day": False, "location": loc, "description": desc, "color": colors[cal]})
    return out


def _mock_task_store(today: date) -> dict:
    def due(days: Optional[int]) -> Optional[str]:
        return None if days is None else (today + timedelta(days=days)).isoformat()
    rows = [
        ("mock-list-1", "내 할 일", [
            ("보고서 초안 제출", -1, "캡스톤 중간 보고서"),
            ("장보기", 0, "우유, 달걀, 커피"),
            ("캡스톤 발표 자료 만들기", 3, ""),
            ("도서관 책 반납", None, ""),
        ]),
        ("mock-list-2", "프로젝트", [
            ("desk-dashboard README 정리", 1, "구글 연결 절차 추가"),
            ("서버 백업 확인", None, ""),
        ]),
    ]
    store: dict = {}
    n = 0
    for lid, title, tasks in rows:
        items = []
        for t, d, notes in tasks:
            n += 1
            items.append({"id": f"mock-t{n}", "title": t, "due": due(d), "notes": notes,
                          "position": f"{n:020d}", "status": "needsAction"})
        store[lid] = {"title": title, "tasks": items}
    return store


# ---------------------------------------------------------------- 본체

class GoogleWorkspace:
    """구글 캘린더·할 일. 핸들러 스레드풀에서 동시에 불려도 안전하다."""

    def __init__(self, cfg: Optional[dict], base_dir: Path, mock: bool = False, service_factory=None):
        self.cfg = _cfg(cfg)
        self.base_dir = Path(base_dir)
        self.mock = bool(mock)
        self.enabled = bool(self.cfg.get("enabled", True))
        self.credentials_path, self.token_path = _paths(self.base_dir, self.cfg)
        self.calendar_ttl = _num(self.cfg.get("calendar_cache_s"), 300.0)
        self.tasks_ttl = _num(self.cfg.get("tasks_cache_s"), 60.0)
        self.calendar_filter = [str(c) for c in self.cfg["calendars"] if c]
        self._factory = service_factory
        self._clock: Callable[[], float] = time.monotonic   # 테스트에서 바꿔 끼운다
        self._lock = threading.RLock()                       # 상태·캐시용(짧게만 잡는다)
        self._token_lock = threading.Lock()
        self._fetch_locks = {"calendar": threading.Lock(), "tasks": threading.Lock()}
        self._cache: dict = {}
        self._gen = 0
        self._services: dict = {}
        self._creds: Any = None
        self._connected = False
        self._failure: Optional[tuple] = None  # (reason, message, retry_at, token_stamp)
        self._event_colors: Optional[dict] = None
        self._mock_store: Optional[dict] = None
        self._mock_seq = 100

    # ---------------- 연결 상태

    def _msg(self, reason: Optional[str]) -> str:
        sd = str(self.cfg.get("secrets_dir") or "secrets").replace("\\", "/")
        return {
            None: "구글 계정에 연결됨",
            "mock_mode": "mock 모드: 가짜 일정과 할 일을 표시합니다",
            "disabled": "구글 연동이 꺼져 있습니다(config.json의 google.enabled)",
            "no_credentials": f"구글 연결 필요: {sd}/credentials.json이 없습니다",
            "no_token": "구글 연결 필요: python server.py --google-login으로 한 번 로그인하세요",
            "library_missing": "구글 라이브러리가 없습니다: pip install -r requirements.txt",
            "auth_error": "구글 인증 오류: python server.py --google-login으로 다시 로그인하세요",
            "api_error": "구글 서버 응답 오류",
        }.get(reason, "구글 연결 필요")

    def _st(self, connected: bool, reason: Optional[str], message: Optional[str] = None) -> dict:
        return {"connected": connected, "mock": not connected, "reason": reason,
                "message": message or self._msg(reason)}

    def _token_stamp(self) -> Optional[tuple]:
        try:
            s = self.token_path.stat()
            return (s.st_mtime_ns, s.st_size)
        except OSError:
            return None

    def _resolve(self) -> dict:
        if self.mock:
            return self._st(False, "mock_mode")
        if not self.enabled:
            return self._st(False, "disabled")
        with self._lock:
            if self._connected:
                return self._st(True, None)
            f = self._failure
            if f and self._clock() < f[2] and self._token_stamp() == f[3]:
                return self._st(False, f[0], f[1])
            if self._factory is not None:
                self._connected, self._failure = True, None
                return self._st(True, None)
            if not _libraries_ok():
                return self._st(False, "library_missing")
            if not self.credentials_path.exists():
                return self._st(False, "no_credentials")
            if not self.token_path.exists():
                return self._st(False, "no_token")
            try:
                self._connect()
            except Exception as e:  # 토큰 손상·갱신 실패·네트워크
                reason, msg = _describe(e)
                if isinstance(e, (ValueError, KeyError)):
                    reason, msg = "auth_error", "token.json을 읽을 수 없습니다. python server.py --google-login으로 다시 로그인하세요"
                self._failure = (reason, msg, self._clock() + AUTH_RETRY_S, self._token_stamp())
                return self._st(False, reason, msg)
            self._connected, self._failure = True, None
            return self._st(True, None)

    def _connect(self) -> None:
        from google.oauth2.credentials import Credentials
        creds = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
        self._refresh_if_needed(creds)
        self._creds = creds
        self._services = {}

    def _refresh_if_needed(self, creds: Any) -> None:
        if creds.valid:
            return
        if not creds.refresh_token:
            raise _AuthProblem("refresh_token 없음")
        from google.auth.transport.requests import Request
        with self._token_lock:
            if creds.valid:
                return
            creds.refresh(Request())
            _save_token(self.token_path, creds)

    def _service(self, kind: str) -> Any:
        with self._lock:
            svc = self._services.get(kind)
        if self._factory is not None:
            if svc is None:
                svc = self._factory(kind)
                with self._lock:
                    self._services[kind] = svc
            return svc
        creds = self._creds
        if creds is None:
            raise _AuthProblem("연결되지 않음")
        self._refresh_if_needed(creds)  # 갱신된 토큰을 token.json에 다시 저장
        if svc is None:
            from googleapiclient.discovery import build
            name, ver = ("calendar", "v3") if kind == "calendar" else ("tasks", "v1")
            try:
                import google_auth_httplib2
                import httplib2
                http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=HTTP_TIMEOUT_S))
                svc = build(name, ver, http=http, cache_discovery=False)
            except ImportError:
                svc = build(name, ver, credentials=creds, cache_discovery=False)
            with self._lock:
                self._services[kind] = svc
        return svc

    def _on_error(self, exc: BaseException) -> tuple[str, str]:
        reason, msg = _describe(exc)
        if reason == "auth_error":
            with self._lock:
                self._connected = False
                self._services = {}
                self._creds = None
                self._failure = (reason, msg, self._clock() + AUTH_RETRY_S, self._token_stamp())
        return reason, msg

    def status(self) -> dict:
        return dict(self._resolve())

    # ---------------- 캐시

    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()
            self._gen += 1

    def _invalidate_tasks(self) -> None:
        with self._lock:
            for k in [k for k in self._cache if k[0] == "tasks"]:
                del self._cache[k]
            self._gen += 1

    def _read(self, kind: str, key: tuple, ttl: float, fetch: Callable[[dict], dict],
              fallback: Callable[[dict, Optional[str]], dict]) -> dict:
        """캐시 → 없거나 만료면 가져오기. 실패하면 오래된 캐시(error 표시) 또는 mock. 예외를 내지 않는다."""
        try:
            st = self._resolve()
            if not st["connected"]:
                return fallback(st, None)
            with self._lock:
                hit = self._cache.get(key)
                if hit and self._clock() - hit[0] < ttl:
                    return copy.deepcopy(hit[1])
            with self._fetch_locks[kind]:
                with self._lock:
                    hit = self._cache.get(key)
                    if hit and self._clock() - hit[0] < ttl:
                        return copy.deepcopy(hit[1])
                    gen = self._gen
                try:
                    value = fetch(st)
                except Exception as e:
                    reason, msg = self._on_error(e)
                    if hit:
                        return {**copy.deepcopy(hit[1]), "error": msg}
                    return fallback(self._st(False, reason, msg), msg)
                with self._lock:
                    if gen == self._gen:  # 가져오는 사이 무효화됐으면 저장하지 않는다
                        self._cache[key] = (self._clock(), value)
                return copy.deepcopy(value)
        except Exception as e:  # 최후의 안전망
            return fallback(self._st(False, "api_error", f"구글 연동 내부 오류: {type(e).__name__}"),
                            f"구글 연동 내부 오류: {type(e).__name__}")

    # ---------------- 캘린더

    def calendar_week(self, week_offset: int = 0, now: Optional[datetime] = None) -> dict:
        now = _local(now)
        off = _clamp_offset(week_offset)
        tz = now.tzinfo
        monday = now.date() - timedelta(days=now.weekday()) + timedelta(weeks=off)
        days = [(monday + timedelta(days=i)).isoformat() for i in range(7)]
        start = datetime.combine(monday, dtime(0), tzinfo=tz)
        end = start + timedelta(days=7)

        def base(source: str, st: dict, error: Optional[str]) -> dict:
            return {"source": source, "status": st, "week_offset": off, "week_start": monday.isoformat(),
                    "days": days, "calendars": [], "events": [], "fetched_at": _iso_now(), "error": error}

        def fallback(st: dict, error: Optional[str]) -> dict:
            out = base("mock", st, error)
            out["calendars"] = copy.deepcopy(MOCK_CALENDARS)
            out["events"] = _mock_events(monday, tz)
            return out

        def fetch(st: dict) -> dict:
            out = base("google", st, None)
            out["calendars"], out["events"], out["error"] = self._fetch_calendar(start, end, tz)
            return out

        out = self._read("calendar", ("calendar", monday.isoformat(), tz.utcoffset(now) if tz else None),
                         self.calendar_ttl, fetch, fallback)
        out["week_offset"] = off
        return out

    def _event_color_map(self, svc: Any) -> dict:
        if self._event_colors is not None:
            return self._event_colors
        try:
            res = svc.colors().get().execute() or {}
        except Exception as e:
            if _describe(e)[0] == "auth_error":
                raise
            return {}  # 색 정보는 없어도 된다(다음에 다시 시도)
        ev = res.get("event") if isinstance(res.get("event"), dict) else {}
        self._event_colors = {str(k): v for k, v in ev.items() if isinstance(v, dict)}
        return self._event_colors

    def _fetch_calendar(self, start: datetime, end: datetime, tz) -> tuple[list, list, Optional[str]]:
        svc = self._service("calendar")
        items = _paginate(lambda tok: svc.calendarList().list(maxResults=250, pageToken=tok).execute())
        filt = set(self.calendar_filter)
        cals = [c for c in items if isinstance(c, dict) and c.get("id") and (
            not filt or c.get("id") in filt or c.get("summary") in filt or c.get("summaryOverride") in filt)]
        colors = self._event_color_map(svc)
        calendars, events, failed = [], [], []
        first_exc: Optional[BaseException] = None
        for c in cals:
            cal = {"id": c["id"], "name": c.get("summaryOverride") or c.get("summary") or c["id"],
                   "color": c.get("backgroundColor") or "#4285f4"}
            calendars.append(cal)
            try:
                raw = _paginate(lambda tok, cid=c["id"]: svc.events().list(
                    calendarId=cid, timeMin=start.isoformat(), timeMax=end.isoformat(),
                    singleEvents=True, orderBy="startTime", maxResults=250, pageToken=tok).execute())
            except Exception as e:
                if _describe(e)[0] == "auth_error":
                    raise
                first_exc = first_exc or e
                failed.append(cal["name"])
                continue
            for ev in raw:
                m = _map_event(ev, cal, colors, tz)
                if m:
                    events.append(m)
        if cals and len(failed) == len(cals) and first_exc is not None:
            raise first_exc
        events.sort(key=lambda e: (0 if e["all_day"] else 1, e["start"], e["title"]))
        error = f"일부 캘린더를 읽지 못했습니다: {', '.join(failed)}" if failed else None
        return calendars, events, error

    def next_event(self, now: Optional[datetime] = None) -> Optional[dict]:
        """지금 이후 7일 안에 시작하는 첫 시간 지정 일정(종일 일정 제외). 없으면 None."""
        try:
            now = _local(now)
            limit = now + timedelta(days=7)
            found: list = []
            for off in (0, 1):
                for e in self.calendar_week(off, now)["events"]:
                    if e.get("all_day"):
                        continue
                    try:
                        st = datetime.fromisoformat(e["start"])
                    except (KeyError, ValueError):
                        continue
                    if now <= st <= limit:
                        found.append((st, e))
                if found:
                    break
            if not found:
                return None
            st, e = min(found, key=lambda x: x[0])
            return {"title": e["title"], "start": e["start"], "end": e.get("end"),
                    "minutes_until": int(math.ceil((st - now).total_seconds() / 60)),
                    "calendar_id": e["calendar_id"], "color": e["color"]}
        except Exception:
            return None

    # ---------------- 할 일

    def _mock_tasks_store(self) -> dict:
        with self._lock:
            if self._mock_store is None:
                self._mock_store = _mock_task_store(datetime.now().astimezone().date())
            return self._mock_store

    def task_lists(self) -> dict:
        def fallback(st: dict, error: Optional[str]) -> dict:
            store = self._mock_tasks_store()
            with self._lock:
                lists = [{"id": k, "title": v["title"]} for k, v in store.items()]
            return {"source": "mock", "status": st, "lists": lists, "error": error}

        def fetch(st: dict) -> dict:
            svc = self._service("tasks")
            items = _paginate(lambda tok: svc.tasklists().list(maxResults=100, pageToken=tok).execute())
            lists = [{"id": i["id"], "title": i.get("title") or "(이름 없음)"}
                     for i in items if isinstance(i, dict) and i.get("id")]
            return {"source": "google", "status": st, "lists": lists, "error": None}

        return self._read("tasks", ("tasks", "__lists__"), self.tasks_ttl, fetch, fallback)

    def _mock_tasks_result(self, list_id: Optional[str], st: dict, error: Optional[str]) -> dict:
        store = self._mock_tasks_store()
        with self._lock:
            lid = list_id if list_id in store else next(iter(store))
            items = [dict(t) for t in store[lid]["tasks"] if t["status"] != "completed"]
            title = store[lid]["title"]
        return {"source": "mock", "status": st, "list_id": lid, "list_title": title, "tasks": items,
                "fetched_at": _iso_now(), "error": error}

    @staticmethod
    def _finish(out: dict, today: date) -> dict:
        items = out.get("tasks") or []
        items.sort(key=lambda t: (t.get("due") is None, t.get("due") or "", t.get("position") or "", t.get("title") or ""))
        out["tasks"] = [{"id": t["id"], "title": t["title"], "due": t.get("due"),
                         "overdue": bool(t.get("due") and t["due"] < today.isoformat()),
                         "notes": t.get("notes") or ""} for t in items]
        return out

    def tasks(self, list_id: Optional[str] = None, now: Optional[datetime] = None) -> dict:
        today = _local(now).date()
        try:
            st = self._resolve()
            if not st["connected"]:
                return self._finish(self._mock_tasks_result(list_id, st, None), today)
            if _is_mock_id(list_id):
                list_id = None  # mock일 때 저장된 예시 목록 id → 연결 후에는 첫 구글 목록으로(화면이 list_id를 새로 저장)
            lists = self.task_lists()
            if lists["source"] != "google":
                return self._finish(self._mock_tasks_result(list_id, lists["status"], lists["error"]), today)
            titles = {l["id"]: l["title"] for l in lists["lists"]}
            if not titles:
                return {"source": "google", "status": st, "list_id": None, "list_title": None, "tasks": [],
                        "fetched_at": _iso_now(), "error": "구글 할 일 목록이 없습니다"}
            lid = list_id or next(iter(titles))
            if lid not in titles:
                return {"source": "google", "status": st, "list_id": lid, "list_title": None, "tasks": [],
                        "fetched_at": _iso_now(), "error": "할 일 목록을 찾을 수 없습니다"}

            def fetch(st2: dict) -> dict:
                svc = self._service("tasks")
                raw = _paginate(lambda tok: svc.tasks().list(
                    tasklist=lid, showCompleted=False, showHidden=False, maxResults=100, pageToken=tok).execute())
                items = [_map_task(t) for t in raw
                         if isinstance(t, dict) and t.get("id") and t.get("status") != "completed"
                         and not t.get("deleted") and not t.get("hidden")]
                return {"source": "google", "status": st2, "list_id": lid, "list_title": titles[lid],
                        "tasks": items, "fetched_at": _iso_now(), "error": None}

            out = self._read("tasks", ("tasks", lid), self.tasks_ttl, fetch,
                             lambda st2, err: self._mock_tasks_result(None, st2, err))
            return self._finish(out, today)
        except Exception as e:
            msg = f"구글 연동 내부 오류: {type(e).__name__}"
            return self._finish(self._mock_tasks_result(None, self._st(False, "api_error", msg), msg), today)

    def _write_list_id(self, list_id: Optional[str]) -> str:
        if list_id:
            if not isinstance(list_id, str) or len(list_id) > 256:
                raise ValueError("할 일 목록 id가 올바르지 않습니다")
            return list_id
        lists = self.task_lists()
        if lists["source"] != "google":
            raise RuntimeError(lists.get("error") or "구글 할 일 목록을 불러오지 못했습니다")
        if not lists["lists"]:
            raise RuntimeError("구글 할 일 목록이 없습니다")
        return lists["lists"][0]["id"]

    def add_task(self, list_id: Optional[str], title: str, due: Optional[str] = None) -> dict:
        title = _clean_title(title)
        due = _clean_due(due)
        today = datetime.now().astimezone().date()
        st = self._resolve()
        if st["connected"] and _is_mock_id(list_id):
            raise ValueError("예시 목록입니다. 화면을 새로고침해 구글 목록을 다시 고르세요")
        if not st["connected"]:
            item = self._mock_add(list_id, title, due)
        else:
            lid = self._write_list_id(list_id)
            body: dict = {"title": title}
            if due:
                body["due"] = f"{due}T00:00:00.000Z"
            try:
                with self._fetch_locks["tasks"]:
                    res = self._service("tasks").tasks().insert(tasklist=lid, body=body).execute()
            except Exception as e:
                _, msg = self._on_error(e)
                raise RuntimeError(f"할 일 추가 실패: {msg}") from e
            finally:
                self._invalidate_tasks()
            item = _map_task(res or {"id": "", "title": title, "due": body.get("due")})
        self._invalidate_tasks()
        return self._finish({"tasks": [item]}, today)["tasks"][0]

    def set_task_done(self, list_id: Optional[str], task_id: str, done: bool = True) -> dict:
        task_id = _clean_task_id(task_id)
        done = bool(done)
        st = self._resolve()
        if st["connected"] and _is_mock_id(list_id):
            raise ValueError("예시 목록입니다. 화면을 새로고침해 구글 목록을 다시 고르세요")
        if not st["connected"]:
            self._mock_set_done(list_id, task_id, done)
        else:
            lid = self._write_list_id(list_id)
            body: dict = {"status": "completed"} if done else {"status": "needsAction", "completed": None}
            try:
                with self._fetch_locks["tasks"]:
                    self._service("tasks").tasks().patch(tasklist=lid, task=task_id, body=body).execute()
            except Exception as e:
                _, msg = self._on_error(e)
                raise RuntimeError(f"할 일 {'완료' if done else '되돌리기'} 실패: {msg}") from e
            finally:
                self._invalidate_tasks()
        self._invalidate_tasks()
        return {"ok": True, "id": task_id, "done": done}

    # ---------------- mock 쓰기

    def _mock_list(self, list_id: Optional[str]) -> dict:
        store = self._mock_tasks_store()
        if list_id is None:
            return store[next(iter(store))]
        if list_id not in store:
            raise ValueError("할 일 목록을 찾을 수 없습니다")
        return store[list_id]

    def _mock_add(self, list_id: Optional[str], title: str, due: Optional[str]) -> dict:
        with self._lock:
            lst = self._mock_list(list_id)
            self._mock_seq += 1
            item = {"id": f"mock-t{self._mock_seq}", "title": title, "due": due, "notes": "",
                    "position": f"{self._mock_seq:020d}", "status": "needsAction"}
            lst["tasks"].append(item)
            return dict(item)

    def _mock_set_done(self, list_id: Optional[str], task_id: str, done: bool) -> None:
        with self._lock:
            lst = self._mock_list(list_id)
            for t in lst["tasks"]:
                if t["id"] == task_id:
                    t["status"] = "completed" if done else "needsAction"
                    return
        raise ValueError("할 일을 찾을 수 없습니다")


# ---------------------------------------------------------------- 매핑

def _parse_dt(v: Any, tz) -> Optional[datetime]:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=tz)
    return d.astimezone(tz)


def _map_event(ev: Any, cal: dict, colors: dict, tz) -> Optional[dict]:
    """구글 이벤트 → 화면용 dict. 종일 일정의 end는 '마지막 날(포함)'로 바꾼다(구글은 다음 날, 미포함)."""
    if not isinstance(ev, dict) or ev.get("status") == "cancelled":
        return None
    s, e = ev.get("start") or {}, ev.get("end") or {}
    color = cal["color"]
    cid = ev.get("colorId")
    if cid is not None and str(cid) in colors:
        color = colors[str(cid)].get("background") or color
    base = {"id": str(ev.get("id") or ""), "calendar_id": cal["id"],
            "title": (ev.get("summary") or "").strip() or "(제목 없음)",
            "location": ev.get("location") or "", "description": (ev.get("description") or "")[:4000],
            "color": color}
    if s.get("date") and not s.get("dateTime"):
        try:
            sd = date.fromisoformat(s["date"])
            ed_ex = date.fromisoformat(e["date"]) if e.get("date") else sd + timedelta(days=1)
        except (ValueError, TypeError):
            return None
        return {**base, "start": sd.isoformat(), "end": max(sd, ed_ex - timedelta(days=1)).isoformat(), "all_day": True}
    st = _parse_dt(s.get("dateTime"), tz)
    if st is None:
        return None
    en = _parse_dt(e.get("dateTime"), tz) or st
    return {**base, "start": st.isoformat(timespec="seconds"), "end": en.isoformat(timespec="seconds"), "all_day": False}


def _map_task(t: dict) -> dict:
    return {"id": str(t.get("id") or ""), "title": (t.get("title") or "").strip() or "(제목 없음)",
            "due": _due_date(t.get("due")), "notes": t.get("notes") or "", "position": t.get("position") or ""}
