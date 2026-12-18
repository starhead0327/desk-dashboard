"""Claude Code 작업 현황 수집기(collectors/claude_sessions.py) — 네트워크 없이."""
import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from collectors import claude_sessions as cs
from collectors import llm
from collectors.claude_sessions import ClaudeSessions

T0 = datetime(2026, 12, 18, 14, 0).timestamp()  # 로컬 시각 오후 2시


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class FakeSummarizer:
    def __init__(self, reply='{"lines": ["가", "나", "다"], "todos": ["푸시하기"]}'):
        self.reply = reply
        self.calls = []

    def __call__(self, system, user):
        self.calls.append(user)
        return self.reply


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make(tmp_path, clock):
    made = []

    def _make(summarize_fn=None, db="s.db", **kw):
        svc = ClaudeSessions({"ai": {"model": "claude-haiku-5-5"}}, tmp_path, db_path=tmp_path / db,
                             summarize_fn=summarize_fn or FakeSummarizer(), now_fn=clock, **kw)
        made.append(svc)
        return svc

    yield _make
    for s in made:
        s.close()


def ev(name, sid="s1", **kw):
    return {"session_id": sid, "hook_event_name": name, "cwd": r"C:\work\desk-dashboard", **kw}


def state_of(svc, sid="s1"):
    return svc.get(sid)["state"]


def test_state_transitions(make, clock):
    svc = make()
    assert svc.ingest(ev("SessionStart", source="startup"))["state"] == "input"
    s = svc.get("s1")
    assert s["project"] == "desk-dashboard" and s["started_at"] == T0
    clock.t += 10
    svc.ingest(ev("UserPromptSubmit", prompt="\n  첫 줄 요청입니다\n둘째 줄"))
    s = svc.get("s1")
    assert s["state"] == "working" and s["last_prompt"] == "첫 줄 요청입니다" and s["task_started_at"] == T0 + 10
    svc.ingest(ev("Notification", notification_type="permission_prompt", message="Claude needs your permission"))
    assert state_of(svc) == "approval" and svc.get("s1")["notification"].startswith("Claude needs")
    assert svc.waiting_count() == 1
    svc.ingest(ev("PostToolUse"))
    assert state_of(svc) == "working"
    svc.ingest(ev("Notification", notification_type="auth_success", message="ok"))
    assert state_of(svc) == "working"  # 다른 알림은 상태를 바꾸지 않는다
    clock.t += 50
    svc.ingest(ev("Stop", last_assistant_message="작업을 끝냈습니다."))
    s = svc.get("s1")
    assert s["state"] == "done" and s["task_s"] == 50
    svc.ingest(ev("Notification", notification_type="idle_prompt", message="waiting"))
    assert state_of(svc) == "done"  # 완료 뒤 idle 알림으로 입력 대기가 되지 않는다
    svc.ingest(ev("UserPromptSubmit", prompt="다음"))
    svc.ingest(ev("Notification", notification_type="idle_prompt"))
    assert state_of(svc) == "input"
    svc.ingest(ev("SessionEnd", reason="prompt_input_exit"))
    assert state_of(svc) == "ended"
    svc.wait_summaries()


def test_invalid_events(make):
    svc = make()
    for bad in ({}, {"hook_event_name": "Stop"}, {"session_id": "a b", "hook_event_name": "Stop"},
                {"session_id": "s", "hook_event_name": "PreToolUse"}, "nope"):
        with pytest.raises(ValueError):
            svc.ingest(bad)


def test_ingest_is_fast(make):
    def slow(system, user):
        time.sleep(0.5)
        return None
    svc = make(summarize_fn=slow)
    svc.ingest(ev("UserPromptSubmit", prompt="x"))
    t = time.perf_counter()
    svc.ingest(ev("Stop", last_assistant_message="결과"))
    assert time.perf_counter() - t < 0.05
    assert svc.get("s1")["summary"]["pending"] is True
    svc.wait_summaries()


def test_sort_order_and_hiding(make, clock):
    svc = make()
    for sid, events in [("w", ["UserPromptSubmit"]), ("a", ["UserPromptSubmit", "Notification"]),
                        ("d", ["UserPromptSubmit", "Stop"]), ("e", ["SessionEnd"]), ("i", ["SessionStart"]),
                        ("a2", ["UserPromptSubmit", "Notification"])]:
        for name in events:
            clock.t += 1
            kw = {"notification_type": "permission_prompt"} if name == "Notification" else {}
            svc.ingest(ev(name, sid=sid, **kw))
    svc.wait_summaries()
    ids = [s["id"] for s in svc.list()["sessions"]]
    assert ids == ["a2", "a", "i", "w", "d", "e"]
    assert svc.list()["waiting"] == 2  # 승인 대기 2개. SessionStart만 받은 "i"는 입력 대기지만 '대기'로 세지 않음
    assert svc.waiting_count() == 2
    clock.t += 13 * 3600  # 완료는 12시간 뒤 숨김, 종료는 아직
    ids = [s["id"] for s in svc.list()["sessions"]]
    assert "d" not in ids and "e" in ids
    clock.t += 12 * 3600
    assert svc.list()["sessions"] == []
    assert svc.waiting_count() == 0


def test_today_stats(make, clock):
    svc = make()
    svc.ingest(ev("UserPromptSubmit", sid="a"))
    clock.t += 60
    svc.ingest(ev("Stop", sid="a"))
    svc.ingest(ev("UserPromptSubmit", sid="b"))
    clock.t += 120
    svc.ingest(ev("Stop", sid="b"))
    svc.ingest(ev("UserPromptSubmit", sid="b"))  # 진행 중
    svc.wait_summaries()
    today = svc.list()["today"]
    assert today == {"tasks": 3, "done": 2, "avg_s": 90.0}
    clock.t += 24 * 3600  # 다음 날
    assert svc.list()["today"] == {"tasks": 0, "done": 0, "avg_s": None}


def test_summary_called_once_per_turn(make):
    fake = FakeSummarizer()
    svc = make(summarize_fn=fake)
    svc.ingest(ev("UserPromptSubmit", prompt="일"))
    svc.ingest(ev("Stop", last_assistant_message="첫 번째 결과"))
    svc.ingest(ev("Stop", last_assistant_message="첫 번째 결과", stop_hook_active=True))  # 진행 중 반복
    svc.wait_summaries()
    svc.ingest(ev("Stop", last_assistant_message="첫 번째 결과"))  # 끝난 뒤 반복
    svc.wait_summaries()
    assert len(fake.calls) == 1 and fake.calls[0] == "첫 번째 결과"
    s = svc.get("s1")["summary"]
    assert s == {"lines": ["가", "나", "다"], "todos": ["푸시하기"], "source": "ai", "pending": False}
    # 새 요청(turn)에는 새 요약
    svc.ingest(ev("UserPromptSubmit", prompt="또"))
    assert svc.get("s1")["summary"] is None
    svc.ingest(ev("Stop", last_assistant_message="두 번째 결과"))
    svc.wait_summaries()
    assert len(fake.calls) == 2


def test_summary_cache_survives_restart(make):
    fake = FakeSummarizer()
    svc = make(summarize_fn=fake)
    svc.ingest(ev("UserPromptSubmit"))
    svc.ingest(ev("Stop", last_assistant_message="결과"))
    svc.close()
    fake2 = FakeSummarizer()
    svc2 = make(summarize_fn=fake2)
    svc2.ingest(ev("Stop", last_assistant_message="결과"))
    svc2.wait_summaries()
    assert fake2.calls == [] and svc2.get("s1")["summary"]["source"] == "ai"


@pytest.mark.parametrize("reply", [None, "", "JSON이 아님", '{"lines": [], "todos": []}'])
def test_fallback_when_summarizer_fails(make, reply):
    svc = make(summarize_fn=FakeSummarizer(reply))
    svc.ingest(ev("UserPromptSubmit"))
    long = "x" * 300
    svc.ingest(ev("Stop", last_assistant_message=f"## 완료했습니다\n\n- {long}\n셋째 줄\n넷째 줄"))
    svc.wait_summaries()
    s = svc.get("s1")["summary"]
    assert s["source"] == "fallback" and s["todos"] == []
    assert s["lines"][0] == "완료했습니다" and len(s["lines"]) == 3
    assert len(s["lines"][1]) == 121 and s["lines"][1].endswith("…")


def test_parse_summary_tolerates_wrapping():
    raw = '좋아요.\n```json\n{"lines": ["a", "b", "c", "d"], "todos": ["t1", 2, ""]}\n```'
    assert cs.parse_summary(raw) == {"lines": ["a", "b", "c"], "todos": ["t1", "2"], "source": "ai"}


def _write_transcript(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"type": "user", "message": {"role": "user", "content": "해줘"}},
        {"type": "assistant", "message": {"id": "m1", "role": "assistant",
                                          "content": [{"type": "text", "text": "이전 응답"}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
        {"type": "assistant", "message": {"id": "m2", "role": "assistant",
                                          "content": [{"type": "thinking", "thinking": "..."}]}},
        {"type": "assistant", "message": {"id": "m2", "role": "assistant",
                                          "content": [{"type": "text", "text": "마지막 응답 1부"}]}},
        {"type": "assistant", "message": {"id": "m2", "role": "assistant",
                                          "content": [{"type": "tool_use", "name": "Bash", "input": {}},
                                                      {"type": "text", "text": "마지막 응답 2부"}]}},
        {"type": "system", "content": "hook 출력"},
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n{깨진 줄\n", encoding="utf-8")


def test_transcript_tail_parsing(tmp_path):
    p = tmp_path / "t.jsonl"
    _write_transcript(p)
    assert cs.last_assistant_text(p) == "마지막 응답 1부\n\n마지막 응답 2부"
    # 꼬리만 읽어도 잘린 첫 줄을 버리고 동작
    assert cs.last_assistant_text(p, tail_bytes=600).endswith("마지막 응답 2부")


def test_transcript_used_when_no_last_message(make, tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    tp = home / ".claude" / "projects" / "x" / "abc.jsonl"
    _write_transcript(tp)
    fake = FakeSummarizer()
    svc = make(summarize_fn=fake)
    svc.ingest(ev("UserPromptSubmit"))
    svc.ingest(ev("Stop", transcript_path=str(tp)))
    svc.wait_summaries()
    assert fake.calls == ["마지막 응답 1부\n\n마지막 응답 2부"]


def test_transcript_outside_claude_dir_rejected(make, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    outside = tmp_path / "elsewhere" / "t.jsonl"
    _write_transcript(outside)
    notjsonl = home / ".claude" / "secret.txt"
    notjsonl.write_text("비밀", encoding="utf-8")
    assert cs.safe_transcript_path(str(outside)) is None
    assert cs.safe_transcript_path(str(notjsonl)) is None
    assert cs.safe_transcript_path(str(home / ".claude" / ".." / "elsewhere" / "t.jsonl")) is None
    fake = FakeSummarizer()
    svc = make(summarize_fn=fake)
    svc.ingest(ev("UserPromptSubmit"))
    svc.ingest(ev("Stop", transcript_path=str(outside)))
    svc.wait_summaries()
    assert fake.calls == []
    assert svc.get("s1")["summary"]["lines"] == [cs.UNREADABLE]


def test_set_todo_persists(make):
    svc = make(summarize_fn=FakeSummarizer('{"lines": ["a"], "todos": ["하나", "둘"]}'))
    svc.ingest(ev("UserPromptSubmit"))
    svc.ingest(ev("Stop", last_assistant_message="r"))
    svc.wait_summaries()
    assert svc.get("s1")["todos_done"] == [False, False]
    assert svc.set_todo("s1", 1, True)["todos_done"] == [False, True]
    with pytest.raises(ValueError):
        svc.set_todo("s1", 2, True)
    with pytest.raises(ValueError):
        svc.set_todo("nope", 0, True)
    svc.close()
    svc2 = make()
    assert svc2.get("s1")["todos_done"] == [False, True]


def test_finished_between(make, clock):
    svc = make()
    svc.ingest(ev("UserPromptSubmit", sid="a"))
    clock.t += 100
    svc.ingest(ev("Stop", sid="a"))          # T0+100
    svc.ingest(ev("UserPromptSubmit", sid="b"))
    clock.t += 100
    svc.ingest(ev("Stop", sid="b"))          # T0+200
    svc.ingest(ev("UserPromptSubmit", sid="c"))  # 아직 진행 중
    svc.wait_summaries()
    got = svc.finished_between(T0 + 150, T0 + 300)
    assert [s["id"] for s in got] == ["b"] and got[0]["finished_at"] == T0 + 200
    assert [s["id"] for s in svc.finished_between(T0, T0 + 300)] == ["b", "a"]


def test_mock_mode(tmp_path, clock):
    svc = ClaudeSessions(None, tmp_path, mock=True, now_fn=clock)
    try:
        data = svc.list()
        assert data["mock"] is True
        states = [s["state"] for s in data["sessions"]]
        assert states == ["approval", "working", "done", "ended"]
        done = data["sessions"][2]
        assert done["summary"]["source"] == "ai" and len(done["summary"]["lines"]) == 3 and done["summary"]["todos"]
        assert data["waiting"] == 1 and data["today"]["done"] >= 1
        svc.ingest(ev("SessionStart", sid="new"))
        assert svc.get("new")["state"] == "input"
        assert not (tmp_path / "data").exists()  # mock은 DB 파일을 만들지 않는다
    finally:
        svc.close()


def test_llm_api_key_sources(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert llm.api_key(tmp_path) is None
    assert llm.complete("s", "u", model="m", base_dir=tmp_path) is None  # 키 없으면 호출하지 않는다
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "anthropic_api_key.txt").write_text("  sk-file \n", encoding="utf-8")
    assert llm.api_key(tmp_path) == "sk-file"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    assert llm.api_key(tmp_path) == "sk-env"
