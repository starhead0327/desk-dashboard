"""구글 캘린더·할 일 연동(collectors/google_workspace.py). 전부 오프라인, 가짜 서비스로 확인한다."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from collectors import google_workspace as gw
from collectors.google_workspace import ALLOWED_METHODS, SCOPES, GoogleWorkspace

KST = timezone(timedelta(hours=9))
FRI_NOON = datetime(2026, 12, 18, 12, 0, tzinfo=KST)  # 금요일


# ---------------------------------------------------------------- 가짜 구글 서비스

class FakeRequest:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeService:
    """svc.resource().method(**kw).execute() 호출을 기록하고 handlers[이름](**kw)로 응답한다."""

    def __init__(self, handlers, calls):
        self._handlers = handlers
        self._calls = calls

    def __getattr__(self, resource):
        handlers, calls = self._handlers, self._calls

        class Resource:
            def __getattr__(self, method):
                name = f"{resource}.{method}"

                def call(**kw):
                    calls.append((name, kw))
                    if name not in handlers:
                        raise AssertionError(f"허용되지 않은 구글 API 호출: {name}")
                    return FakeRequest(lambda: handlers[name](**kw))
                return call
        return lambda: Resource()


class RefreshError(Exception):
    """google.auth.exceptions.RefreshError 흉내(이름으로 판별)."""


class HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.resp = type("Resp", (), {"status": status})()


def make_google(tmp_path, cfg=None, handlers=None):
    calls = []
    state = {"tasks": {
        "L1": [
            {"id": "t1", "title": "나중 일", "due": "2026-12-25T00:00:00.000Z", "position": "00000000000000000002", "status": "needsAction"},
            {"id": "t2", "title": "지난 일", "due": "2026-12-17T00:00:00.000Z", "position": "00000000000000000005", "status": "needsAction"},
            {"id": "t3", "title": "마감 없음", "position": "00000000000000000000", "status": "needsAction", "notes": "메모"},
            {"id": "t4", "title": "같은 날 앞", "due": "2026-12-25T00:00:00.000Z", "position": "00000000000000000001", "status": "needsAction"},
            {"id": "t5", "title": "끝난 일", "status": "completed"},
        ],
        "L2": [],
    }}

    def tasks_list(tasklist, **kw):
        assert kw["showCompleted"] is False and kw["showHidden"] is False and kw["maxResults"] == 100
        return {"items": [dict(t) for t in state["tasks"][tasklist]]}

    def tasks_insert(tasklist, body):
        item = {"id": f"new{len(calls)}", "status": "needsAction", "position": "00000000000000000009", **body}
        state["tasks"][tasklist].append(item)
        return item

    def tasks_patch(tasklist, task, body):
        for t in state["tasks"][tasklist]:
            if t["id"] == task:
                t.update(body)
                return t
        raise HttpError(404)

    def events_list(calendarId, **kw):
        assert kw["singleEvents"] is True and kw["orderBy"] == "startTime" and kw["maxResults"] == 250
        if calendarId == "work":
            if kw.get("pageToken") is None:
                return {"items": [
                    {"id": "e1", "summary": "회의", "start": {"dateTime": "2026-12-18T05:00:00Z"},
                     "end": {"dateTime": "2026-12-18T06:00:00Z"}, "location": "3층", "description": "주간 회의"},
                    {"id": "e2", "summary": "취소됨", "status": "cancelled",
                     "start": {"dateTime": "2026-12-18T07:00:00Z"}, "end": {"dateTime": "2026-12-18T08:00:00Z"}},
                ], "nextPageToken": "p2"}
            return {"items": [
                {"id": "e3", "summary": "색 지정", "colorId": "11", "start": {"dateTime": "2026-12-19T10:00:00+09:00"},
                 "end": {"dateTime": "2026-12-19T11:00:00+09:00"}},
            ]}
        if calendarId == "home":
            return {"items": [
                {"id": "e4", "summary": "여행", "start": {"date": "2026-12-19"}, "end": {"date": "2026-12-21"}},
            ]}
        return {"items": []}

    h = {
        "calendarList.list": lambda **kw: {"items": [
            {"id": "work", "summary": "업무", "backgroundColor": "#0b8043"},
            {"id": "home", "summary": "집", "summaryOverride": "우리 집", "backgroundColor": "#d50000"},
            {"id": "holidays", "summary": "대한민국의 휴일", "backgroundColor": "#999999"},
        ]},
        "colors.get": lambda **kw: {"event": {"11": {"background": "#dc2127", "foreground": "#1d1d1d"}}},
        "events.list": events_list,
        "tasklists.list": lambda **kw: {"items": [{"id": "L1", "title": "내 할 일"}, {"id": "L2", "title": "업무"}]},
        "tasks.list": tasks_list,
        "tasks.insert": tasks_insert,
        "tasks.patch": tasks_patch,
    }
    h.update(handlers or {})
    ws = GoogleWorkspace(cfg or {}, tmp_path, service_factory=lambda kind: FakeService(h, calls))
    clock = [1000.0]
    ws._clock = lambda: clock[0]
    return ws, calls, clock, h, state


def names(calls):
    return [c[0] for c in calls]


# ---------------------------------------------------------------- mock 모드

def test_mock_calendar_shape(tmp_path):
    ws = GoogleWorkspace(None, tmp_path, mock=True)
    st = ws.status()
    assert st == {"connected": False, "mock": True, "reason": "mock_mode", "message": st["message"]} and st["message"]
    d = ws.calendar_week(0, FRI_NOON)
    assert d["source"] == "mock" and d["error"] is None and d["week_offset"] == 0
    assert d["week_start"] == "2026-12-14" and len(d["days"]) == 7 and d["days"][-1] == "2026-12-20"
    assert {c["id"] for c in d["calendars"]} == {e["calendar_id"] for e in d["events"]}
    assert len(d["calendars"]) == 3 and all(c["color"].startswith("#") for c in d["calendars"])
    keys = {"id", "calendar_id", "title", "start", "end", "all_day", "location", "description", "color"}
    assert all(keys <= set(e) for e in d["events"])
    all_day = [e for e in d["events"] if e["all_day"]]
    assert len(all_day) >= 2 and all(len(e["start"]) == 10 for e in all_day)
    timed = [e for e in d["events"] if not e["all_day"]]
    assert all(datetime.fromisoformat(e["start"]).utcoffset() == timedelta(hours=9) for e in timed)
    assert all(d["days"][0] <= e["start"][:10] <= d["days"][-1] for e in d["events"])


def test_week_math_offsets_and_clamp(tmp_path):
    ws = GoogleWorkspace(None, tmp_path, mock=True)
    assert ws.calendar_week(1, FRI_NOON)["week_start"] == "2026-12-21"
    assert ws.calendar_week(-1, FRI_NOON)["week_start"] == "2026-12-07"
    sunday = datetime(2026, 12, 20, 23, 59, tzinfo=KST)
    monday = datetime(2026, 12, 21, 0, 0, tzinfo=KST)
    assert ws.calendar_week(0, sunday)["week_start"] == "2026-12-14"
    assert ws.calendar_week(0, monday)["week_start"] == "2026-12-21"
    far = ws.calendar_week(999, FRI_NOON)
    assert far["week_offset"] == 52 and far["week_start"] == "2027-12-13"
    assert ws.calendar_week(-999, FRI_NOON)["week_offset"] == -52
    assert ws.calendar_week("abc", FRI_NOON)["week_offset"] == 0


def test_mock_next_event_and_next_week(tmp_path):
    ws = GoogleWorkspace(None, tmp_path, mock=True)
    n = ws.next_event(FRI_NOON)
    assert n["title"] == "저녁 모임" and n["minutes_until"] == 390 and n["calendar_id"] == "mock-personal"
    assert n["color"].startswith("#")
    # 일요일 밤 → 다음 주 월요일 첫 일정
    n = ws.next_event(datetime(2026, 12, 20, 22, 0, tzinfo=KST))
    assert n["title"] == "캡스톤디자인 수업" and n["start"].startswith("2026-12-21T09:00") and n["minutes_until"] == 660


def test_mock_tasks_sort_overdue_add_and_undo(tmp_path):
    ws = GoogleWorkspace(None, tmp_path, mock=True)
    lists = ws.task_lists()
    assert lists["source"] == "mock" and len(lists["lists"]) == 2
    total = sum(len(ws.tasks(l["id"])["tasks"]) for l in lists["lists"])
    assert total == 6
    d = ws.tasks(None)
    assert d["list_id"] == lists["lists"][0]["id"] and d["list_title"] == "내 할 일"
    items = d["tasks"]
    assert set(items[0]) == {"id", "title", "due", "overdue", "notes"}
    assert items[0]["overdue"] is True and sum(t["overdue"] for t in items) == 1
    assert items[-1]["due"] is None  # 마감 없는 항목은 맨 뒤
    dues = [t["due"] for t in items if t["due"]]
    assert dues == sorted(dues)

    new = ws.add_task(None, "  새 할 일  ", "2030-01-02")
    assert new["title"] == "새 할 일" and new["due"] == "2030-01-02" and new["overdue"] is False
    assert any(t["id"] == new["id"] for t in ws.tasks(None)["tasks"])
    assert ws.set_task_done(None, new["id"]) == {"ok": True, "id": new["id"], "done": True}
    assert all(t["id"] != new["id"] for t in ws.tasks(None)["tasks"])
    assert ws.set_task_done(None, new["id"], done=False)["done"] is False  # 되돌리기
    assert any(t["id"] == new["id"] for t in ws.tasks(None)["tasks"])
    with pytest.raises(ValueError):
        ws.set_task_done(None, "없는-id")
    with pytest.raises(ValueError):
        ws.add_task("mock-없는목록", "제목")


@pytest.mark.parametrize("title,due", [
    ("", None), ("   ", None), (None, None), ("x" * 501, None),
    ("ok", "2026-13-01"), ("ok", "2026/12/01"), ("ok", "내일"), ("ok", 20261201),
])
def test_add_task_validation(tmp_path, title, due):
    ws = GoogleWorkspace(None, tmp_path, mock=True)
    with pytest.raises(ValueError):
        ws.add_task(None, title, due)


def test_add_task_accepts_limits(tmp_path):
    ws = GoogleWorkspace(None, tmp_path, mock=True)
    assert ws.add_task(None, "x" * 500, "")["due"] is None


# ---------------------------------------------------------------- 연결 상태

def test_missing_credentials_then_token(tmp_path):
    ws = GoogleWorkspace({}, tmp_path)
    st = ws.status()
    assert st["reason"] == "no_credentials" and st["connected"] is False and "credentials.json" in st["message"]
    d = ws.calendar_week(0, FRI_NOON)
    assert d["source"] == "mock" and d["status"]["reason"] == "no_credentials" and d["events"]
    assert ws.tasks()["source"] == "mock"
    # 쓰기도 mock 목록에서 동작(화면 끝까지 확인 가능)
    assert ws.add_task(None, "연결 전 추가")["title"] == "연결 전 추가"
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "credentials.json").write_text("{}", encoding="utf-8")
    assert ws.status()["reason"] == "no_token"


def test_disabled_and_custom_secrets_dir(tmp_path):
    assert GoogleWorkspace({"enabled": False}, tmp_path).status()["reason"] == "disabled"
    ws = GoogleWorkspace({"secrets_dir": "keys"}, tmp_path)
    assert ws.credentials_path == tmp_path / "keys" / "credentials.json"
    assert "keys/credentials.json" in ws.status()["message"]


def test_library_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(gw, "_libraries_ok", lambda: False)
    ws = GoogleWorkspace({}, tmp_path)
    assert ws.status()["reason"] == "library_missing"
    assert ws.calendar_week(0, FRI_NOON)["source"] == "mock"


def _write_secrets(tmp_path, token):
    d = tmp_path / "secrets"
    d.mkdir(exist_ok=True)
    (d / "credentials.json").write_text("{}", encoding="utf-8")
    (d / "token.json").write_text(token, encoding="utf-8")


def test_real_token_file_connects_offline(tmp_path):
    """유효한 token.json이면 네트워크 없이 연결 상태가 되고, 서비스 객체도 오프라인으로 만들어진다."""
    _write_secrets(tmp_path, json.dumps({
        "token": "fake-access", "refresh_token": "fake-refresh", "client_id": "cid", "client_secret": "cs",
        "token_uri": "https://oauth2.googleapis.com/token", "scopes": SCOPES,
        "expiry": "2099-01-01T00:00:00Z"}))
    ws = GoogleWorkspace({}, tmp_path)
    assert ws.status() == {"connected": True, "mock": False, "reason": None, "message": "구글 계정에 연결됨"}
    svc = ws._service("calendar")
    assert hasattr(svc, "events") and hasattr(ws._service("tasks"), "tasklists")


def test_broken_token_is_auth_error(tmp_path):
    _write_secrets(tmp_path, "{깨진 json")
    ws = GoogleWorkspace({}, tmp_path)
    st = ws.status()
    assert st["reason"] == "auth_error" and "--google-login" in st["message"]
    assert ws.tasks()["source"] == "mock"


def test_login_requires_credentials(tmp_path):
    with pytest.raises(FileNotFoundError, match="credentials.json"):
        gw.login(tmp_path, {})


def test_login_saves_token_with_mocked_flow(tmp_path, monkeypatch):
    import google_auth_oauthlib.flow as flow_mod
    seen = {}

    class FakeCreds:
        def to_json(self):
            return '{"token": "secret"}'

    class FakeFlow:
        @classmethod
        def from_client_secrets_file(cls, path, scopes):
            seen["path"], seen["scopes"] = path, scopes
            return cls()

        def run_local_server(self, port):
            seen["port"] = port
            return FakeCreds()

    monkeypatch.setattr(flow_mod, "InstalledAppFlow", FakeFlow)
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "credentials.json").write_text("{}", encoding="utf-8")
    path = gw.login(tmp_path)
    assert path == tmp_path / "secrets" / "token.json" and path.read_text(encoding="utf-8") == '{"token": "secret"}'
    assert seen["scopes"] == SCOPES and seen["port"] == 0


# ---------------------------------------------------------------- 가짜 서비스(실제 구글 경로)

def test_google_calendar_mapping_colors_all_day_and_paging(tmp_path):
    ws, calls, *_ = make_google(tmp_path)
    d = ws.calendar_week(0, FRI_NOON)
    assert d["source"] == "google" and d["error"] is None and d["status"]["connected"] is True
    assert [c["name"] for c in d["calendars"]] == ["업무", "우리 집", "대한민국의 휴일"]
    ev = {e["id"]: e for e in d["events"]}
    assert "e2" not in ev  # 취소된 일정 제외
    assert ev["e1"]["start"] == "2026-12-18T14:00:00+09:00" and ev["e1"]["end"] == "2026-12-18T15:00:00+09:00"
    assert ev["e1"]["color"] == "#0b8043" and ev["e1"]["location"] == "3층" and ev["e1"]["description"] == "주간 회의"
    assert ev["e3"]["color"] == "#dc2127"  # colorId → colors.get()['event']
    # 종일: 구글 end(12-21, 미포함) → 마지막 날 12-20(포함)
    assert ev["e4"]["all_day"] is True and ev["e4"]["start"] == "2026-12-19" and ev["e4"]["end"] == "2026-12-20"
    assert d["events"][0]["id"] == "e4"  # 종일 일정이 먼저
    ev_calls = [kw for n, kw in calls if n == "events.list"]
    assert {kw.get("pageToken") for kw in ev_calls if kw["calendarId"] == "work"} == {None, "p2"}
    assert ev_calls[0]["timeMin"] == "2026-12-14T00:00:00+09:00" and ev_calls[0]["timeMax"] == "2026-12-21T00:00:00+09:00"
    n = ws.next_event(FRI_NOON)
    assert n["title"] == "회의" and n["minutes_until"] == 120 and n["calendar_id"] == "work"


def test_calendar_filter_by_id_or_name(tmp_path):
    ws, calls, *_ = make_google(tmp_path, {"calendars": ["work", "우리 집"]})
    d = ws.calendar_week(0, FRI_NOON)
    assert [c["id"] for c in d["calendars"]] == ["work", "home"]
    assert all(kw["calendarId"] != "holidays" for n, kw in calls if n == "events.list")


def test_one_calendar_failing_is_partial_error(tmp_path):
    def events_list(calendarId, **kw):
        if calendarId == "holidays":
            raise HttpError(404)
        return {"items": []}
    ws, *_ = make_google(tmp_path, handlers={"events.list": events_list})
    d = ws.calendar_week(0, FRI_NOON)
    assert d["source"] == "google" and "대한민국의 휴일" in d["error"]


def test_google_tasks_due_overdue_and_sort(tmp_path):
    ws, *_ = make_google(tmp_path)
    d = ws.tasks(None, FRI_NOON)
    assert d["source"] == "google" and d["list_id"] == "L1" and d["list_title"] == "내 할 일"
    assert [t["id"] for t in d["tasks"]] == ["t2", "t4", "t1", "t3"]  # 마감순 → position, 마감 없음 맨 뒤, 완료 제외
    t2 = d["tasks"][0]
    assert t2["due"] == "2026-12-17" and t2["overdue"] is True
    assert d["tasks"][1]["due"] == "2026-12-25" and d["tasks"][1]["overdue"] is False
    assert d["tasks"][-1] == {"id": "t3", "title": "마감 없음", "due": None, "overdue": False, "notes": "메모"}
    assert ws.tasks("L2", FRI_NOON)["tasks"] == []
    bad = ws.tasks("없는목록", FRI_NOON)
    assert bad["tasks"] == [] and bad["error"]


def test_google_add_complete_undo_bodies(tmp_path):
    ws, calls, *_ = make_google(tmp_path)
    item = ws.add_task(None, " 보고서 ", "2026-12-24")
    ins = [kw for n, kw in calls if n == "tasks.insert"][-1]
    assert ins == {"tasklist": "L1", "body": {"title": "보고서", "due": "2026-12-24T00:00:00.000Z"}}
    assert item["title"] == "보고서" and item["due"] == "2026-12-24"
    ws.add_task("L2", "마감 없이")
    assert [kw for n, kw in calls if n == "tasks.insert"][-1]["body"] == {"title": "마감 없이"}

    assert ws.set_task_done("L1", "t1") == {"ok": True, "id": "t1", "done": True}
    p = [kw for n, kw in calls if n == "tasks.patch"][-1]
    assert p == {"tasklist": "L1", "task": "t1", "body": {"status": "completed"}}
    assert "t1" not in [t["id"] for t in ws.tasks("L1", FRI_NOON)["tasks"]]
    ws.set_task_done("L1", "t1", done=False)
    p = [kw for n, kw in calls if n == "tasks.patch"][-1]
    assert p["body"] == {"status": "needsAction", "completed": None}
    assert "t1" in [t["id"] for t in ws.tasks("L1", FRI_NOON)["tasks"]]


def test_google_write_failure_is_runtime_error(tmp_path):
    def boom(**kw):
        raise HttpError(500)
    ws, *_ = make_google(tmp_path, handlers={"tasks.insert": boom, "tasks.patch": boom})
    with pytest.raises(RuntimeError, match="할 일 추가 실패"):
        ws.add_task("L1", "제목")
    with pytest.raises(RuntimeError, match="실패"):
        ws.set_task_done("L1", "t1")
    with pytest.raises(ValueError):
        ws.set_task_done("L1", "")


# ---------------------------------------------------------------- 캐시

def test_tasks_cache_ttl_and_write_invalidation(tmp_path):
    ws, calls, clock, *_ = make_google(tmp_path)
    count = lambda: names(calls).count("tasks.list")
    ws.tasks("L1", FRI_NOON)
    ws.tasks("L1", FRI_NOON)
    assert count() == 1
    clock[0] += 59
    ws.tasks("L1", FRI_NOON)
    assert count() == 1
    clock[0] += 2  # 60초 지남
    ws.tasks("L1", FRI_NOON)
    assert count() == 2
    ws.add_task("L1", "새 일")  # 추가하면 즉시 무효화
    assert any(t["title"] == "새 일" for t in ws.tasks("L1", FRI_NOON)["tasks"])
    assert count() == 3
    ws.set_task_done("L1", "t2")
    ws.tasks("L1", FRI_NOON)
    assert count() == 4


def test_calendar_cache_ttl_and_invalidate(tmp_path):
    ws, calls, clock, *_ = make_google(tmp_path, {"calendar_cache_s": 300})
    count = lambda: names(calls).count("calendarList.list")
    ws.calendar_week(0, FRI_NOON)
    ws.calendar_week(0, FRI_NOON)
    ws.next_event(FRI_NOON)
    assert count() == 1
    ws.calendar_week(1, FRI_NOON)  # 다른 주는 따로 캐시
    assert count() == 2
    clock[0] += 299
    ws.calendar_week(0, FRI_NOON)
    assert count() == 2
    clock[0] += 2
    ws.calendar_week(0, FRI_NOON)
    assert count() == 3
    ws.invalidate()
    ws.calendar_week(0, FRI_NOON)
    assert count() == 4
    assert names(calls).count("colors.get") == 1  # 색 표는 한 번만


def test_read_error_serves_stale_cache_then_mock(tmp_path):
    ws, calls, clock, h, _ = make_google(tmp_path)
    good = ws.calendar_week(0, FRI_NOON)
    h["calendarList.list"] = lambda **kw: (_ for _ in ()).throw(HttpError(503))
    clock[0] += 400
    stale = ws.calendar_week(0, FRI_NOON)
    assert stale["source"] == "google" and stale["events"] == good["events"] and "503" in stale["error"]
    other = ws.calendar_week(3, FRI_NOON)  # 캐시가 없는 주 → mock + error
    assert other["source"] == "mock" and other["error"] and other["status"]["reason"] == "api_error"
    assert ws.status()["connected"] is True  # 일시 오류는 연결을 끊지 않는다


def test_auth_error_switches_to_mock(tmp_path):
    def refresh_fail(**kw):
        raise RefreshError("invalid_grant")
    ws, calls, clock, *_ = make_google(tmp_path, handlers={"tasklists.list": refresh_fail})
    d = ws.tasks(None, FRI_NOON)
    assert d["source"] == "mock" and d["status"]["reason"] == "auth_error" and d["error"]
    assert ws.status()["reason"] == "auth_error"
    clock[0] += gw.AUTH_RETRY_S + 1
    assert ws.status()["connected"] is True  # 잠시 뒤 다시 연결을 시도한다


# ---------------------------------------------------------------- 안전

FORBIDDEN = {"events.insert", "events.update", "events.patch", "events.delete", "events.quickAdd", "events.move",
             "events.import_", "tasks.delete", "tasks.clear", "tasks.move", "tasks.update",
             "tasklists.insert", "tasklists.delete", "tasklists.update", "tasklists.patch",
             "calendars.delete", "calendars.clear", "calendarList.delete", "calendarList.insert"}


def test_only_allowed_google_methods_are_called(tmp_path):
    ws, calls, clock, *_ = make_google(tmp_path)
    ws.calendar_week(0, FRI_NOON)
    ws.calendar_week(-1, FRI_NOON)
    ws.next_event(FRI_NOON)
    ws.task_lists()
    ws.tasks(None, FRI_NOON)
    ws.tasks("L2", FRI_NOON)
    ws.add_task(None, "a", "2026-12-30")
    ws.set_task_done("L1", "t1")
    ws.set_task_done("L1", "t1", done=False)
    ws.invalidate()
    ws.tasks("L1", FRI_NOON)
    used = set(names(calls))
    assert used <= ALLOWED_METHODS and not used & FORBIDDEN
    assert used == ALLOWED_METHODS  # 전 경로를 실제로 거쳤는지
    # patch는 status(되돌리기 때 completed 비우기)만 바꾼다
    for n, kw in calls:
        if n == "tasks.patch":
            assert set(kw["body"]) <= {"status", "completed"}


def test_source_has_no_destructive_calls():
    src = Path(gw.__file__).read_text(encoding="utf-8")
    # 구글 리소스 호출 형태(svc.xxx().method()) 중 파괴적인 것이 없어야 한다
    for pat in [r"\(\)\.(delete|clear|move|update|quickAdd|import_)\(",
                r"events\(\)\.(insert|patch)\(", r"tasklists\(\)\.(insert|patch)\("]:
        assert not re.search(pat, src), pat
    assert SCOPES == ["https://www.googleapis.com/auth/calendar.readonly", "https://www.googleapis.com/auth/tasks"]


def test_connected_ignores_saved_mock_list_id(tmp_path):
    """mock일 때 화면에 저장된 예시 목록 id가 남아 있어도, 연결된 뒤에는 첫 구글 목록을 돌려준다."""
    ws, calls, clock, h, state = make_google(tmp_path)
    d = ws.tasks("mock-list-1")
    assert d["source"] == "google" and d["list_id"] == "L1"
    with pytest.raises(ValueError):
        ws.add_task("mock-list-1", "가짜 목록에 추가")
    with pytest.raises(ValueError):
        ws.set_task_done("mock-list-1", "t1")
    assert not any(n.startswith("tasks.insert") or n.startswith("tasks.patch") for n in names(calls))
