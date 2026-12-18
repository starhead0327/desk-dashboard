"""Claude Code 작업 현황: hook 이벤트를 받아 세션 상태·오늘 통계·완료 요약을 SQLite에 보관한다.

상태(state): "working"(작업 중) / "approval"(승인 대기) / "input"(입력 대기) / "done"(완료) / "ended"(종료)

- SessionStart → "input"(이미 있는 세션의 compact 재시작은 상태 유지). 단, 알림 없이 새로 연 세션은 "대기"로 세지 않는다
  (waiting = 승인 대기, 또는 Notification으로 들어온 입력 대기. 새 창·/clear 직후 빨간 점·깜빡임 방지)
- UserPromptSubmit → "working", 요청 첫 줄 저장, turn +1, 오늘 작업 수 +1
- Notification: permission_prompt → "approval", idle_prompt·elicitation_dialog → "input"
  (단 이미 "done"이면 idle_prompt로 바꾸지 않는다: 완료 카드가 1분 뒤 입력 대기로 바뀌어 깜빡이지 않도록)
  그 밖의 알림은 상태를 두고 문구만 저장
- PostToolUse(선택) → "approval"이었으면 "working"으로 복귀
- Stop → "done", 소요 시간 기록, 백그라운드에서 요약 1회
- SessionEnd → "ended"

요약은 (session_id, turn)마다 한 번만 만든다. 같은 turn에 Stop이 반복돼도 다시 호출하지 않는다.
외부로 나가는 것은 AI 요약을 켰을 때(API 키가 있을 때) 마지막 어시스턴트 메시지 본문뿐이다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from collectors import llm

log = logging.getLogger("desk-dashboard.claude")

STATES = ("working", "approval", "input", "done", "ended")
def _is_waiting(state: str, notification: Optional[str]) -> bool:
    """사용자 응답이 필요한 세션인가: 승인 대기, 또는 알림으로 들어온 입력 대기(새로 연 세션은 제외)."""
    return state == "approval" or (state == "input" and bool(notification))


STATE_ORDER = {"approval": 0, "input": 1, "working": 2, "done": 3, "ended": 4}
EVENTS = ("SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd", "PostToolUse")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")

HIDE_ENDED_S = 24 * 3600       # 종료 세션은 24시간 뒤 숨김
HIDE_DONE_S = 12 * 3600        # 완료 후 12시간 움직임이 없으면 숨김
HIDE_STALE_S = 24 * 3600       # SessionEnd 없이 멈춘 세션(크래시 등)도 24시간 뒤 숨김
TRANSCRIPT_TAIL_BYTES = 4 * 1024 * 1024
MAX_SUMMARY_INPUT = 30_000     # 요약에 보낼 최대 글자 수(앞 1만 + 뒤 2만)
UNREADABLE = "기록 파일을 읽을 수 없음"

SUMMARY_SYSTEM = (
    "너는 개발자의 작업 대시보드에 들어갈 요약을 쓴다. 입력은 Claude Code가 작업을 마치고 남긴 마지막 메시지다.\n"
    "반드시 아래 JSON 한 개만 출력한다. 코드 블록이나 다른 설명은 쓰지 않는다.\n"
    '{"lines": ["한국어 문장 1", "한국어 문장 2", "한국어 문장 3"], "todos": ["사용자가 직접 해야 할 일", ...]}\n'
    "- lines: 무엇을 했고 결과가 어떤지 정확히 3문장. 각 문장은 80자 이내.\n"
    "- todos: 메시지에 적힌, 사용자가 직접 해야 하는 일(확인·설정·키 등록·푸시·결정 등)만. 없으면 빈 배열.\n"
    "  Claude가 이미 한 일은 넣지 않는다. 각 항목은 60자 이내, 최대 8개."
)


def _first_line(text: str, limit: int = 200) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def _local_midnight(ts: float) -> float:
    d = datetime.fromtimestamp(ts)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


# ---------------------------------------------------------------- transcript

def safe_transcript_path(path: Any) -> Optional[Path]:
    """~/.claude 아래의 .jsonl 파일일 때만 경로를 돌려준다(다른 파일은 읽지 않는다)."""
    if not isinstance(path, str) or not path:
        return None
    try:
        root = (Path.home() / ".claude").resolve()
        p = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if p.suffix.lower() != ".jsonl":
        return None
    try:
        p.relative_to(root)
    except ValueError:
        return None
    return p if p.is_file() else None


def _text_blocks(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts = [b.get("text", "") for b in content
             if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
    return "\n".join(p for p in parts if p.strip()).strip()


def last_assistant_text(path: Path, tail_bytes: int = TRANSCRIPT_TAIL_BYTES) -> Optional[str]:
    """transcript(JSONL) 끝에서부터 마지막 어시스턴트 메시지의 text 블록을 모은다.

    한 응답이 여러 줄(블록마다 한 줄, 같은 message.id)로 나뉘어 있을 수 있어, 마지막 텍스트 줄과
    바로 앞의 같은 id 줄들을 이어 붙인다. tool_use·thinking만 있는 줄은 건너뛴다.
    """
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read()
    except OSError:
        return None
    lines = data.decode("utf-8", errors="replace").splitlines()
    if size > tail_bytes and lines:
        lines = lines[1:]  # 잘린 첫 줄은 버린다
    chunks: list[str] = []
    msg_id: Optional[str] = None
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        message = entry.get("message")
        if entry.get("type") != "assistant" or not isinstance(message, dict):
            if chunks:
                break  # 마지막 응답의 시작을 지났다
            continue
        text = _text_blocks(message)
        if not chunks:
            if text:
                chunks.append(text)
                msg_id = message.get("id")
                if msg_id is None:
                    break
            continue
        if message.get("id") != msg_id:
            break  # 다른(이전) 응답
        if text:
            chunks.append(text)
    if not chunks:
        return None
    return "\n\n".join(reversed(chunks))


# ---------------------------------------------------------------- summary

def fallback_summary(text: Optional[str]) -> dict:
    if not text:
        return {"lines": [UNREADABLE], "todos": [], "source": "fallback"}
    lines = []
    for line in text.splitlines():
        line = line.strip().lstrip("#>*-• ").strip()
        if line:
            lines.append(line[:120] + ("…" if len(line) > 120 else ""))
        if len(lines) == 3:
            break
    return {"lines": lines or [UNREADABLE], "todos": [], "source": "fallback"}


def parse_summary(raw: Optional[str]) -> Optional[dict]:
    """모델 응답에서 {"lines": [...], "todos": [...]}를 꺼낸다. 형식이 틀리면 None."""
    if not raw:
        return None
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    lines = [str(x).strip()[:200] for x in (data.get("lines") or []) if isinstance(x, (str, int, float)) and str(x).strip()]
    todos = [str(x).strip()[:160] for x in (data.get("todos") or []) if isinstance(x, (str, int, float)) and str(x).strip()]
    if not lines:
        return None
    return {"lines": lines[:3], "todos": todos[:10], "source": "ai"}


def _clip_for_summary(text: str) -> str:
    if len(text) <= MAX_SUMMARY_INPUT:
        return text
    head, tail = 10_000, MAX_SUMMARY_INPUT - 10_000
    return text[:head] + "\n\n…(중략)…\n\n" + text[-tail:]


# ---------------------------------------------------------------- service

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, cwd TEXT, project TEXT, state TEXT NOT NULL,
    started_at REAL NOT NULL, updated_at REAL NOT NULL,
    last_prompt TEXT, task_started_at REAL, task_s REAL, turn INTEGER NOT NULL DEFAULT 0,
    notification TEXT, transcript_path TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    session_id TEXT NOT NULL, turn INTEGER NOT NULL, started_at REAL NOT NULL,
    ended_at REAL, duration_s REAL, PRIMARY KEY (session_id, turn)
);
CREATE TABLE IF NOT EXISTS summaries (
    session_id TEXT NOT NULL, turn INTEGER NOT NULL, lines TEXT NOT NULL, todos TEXT NOT NULL,
    source TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (session_id, turn)
);
CREATE TABLE IF NOT EXISTS todo_checks (
    session_id TEXT NOT NULL, turn INTEGER NOT NULL, idx INTEGER NOT NULL, done INTEGER NOT NULL,
    PRIMARY KEY (session_id, turn, idx)
);
CREATE INDEX IF NOT EXISTS idx_tasks_ended ON tasks(ended_at);
"""


class ClaudeSessions:
    def __init__(self, cfg: Optional[dict], base_dir: Path, mock: bool = False, db_path: Optional[Path] = None,
                 summarize_fn: Optional[Callable[[str, str], Optional[str]]] = None,
                 now_fn: Callable[[], float] = time.time):
        cfg = cfg or {}
        self.base_dir = Path(base_dir)
        self.mock = bool(mock)
        self.now_fn = now_fn
        ai_cfg = cfg.get("ai") if isinstance(cfg.get("ai"), dict) else {}
        self.model = ai_cfg.get("model") or llm.DEFAULT_MODEL
        self._summarize = summarize_fn or self._default_summarize
        self._lock = threading.RLock()
        self._pending: set[tuple[str, int]] = set()
        self._threads: list[threading.Thread] = []
        self._closed = False
        if self.mock:
            target = ":memory:"
        else:
            path = Path(db_path) if db_path else self.base_dir / "data" / "claude_sessions.db"
            path.parent.mkdir(parents=True, exist_ok=True)
            target = str(path)
        self._db = sqlite3.connect(target, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()
        if self.mock:
            self._seed_mock()

    # ---- 요약 호출 기본값
    def _default_summarize(self, system: str, user: str) -> Optional[str]:
        return llm.complete(system, user, model=self.model, base_dir=self.base_dir)

    # ---- 이벤트 수신
    def ingest(self, event: dict) -> dict:
        if not isinstance(event, dict):
            raise ValueError("이벤트는 JSON 객체여야 합니다")
        sid = event.get("session_id")
        name = event.get("hook_event_name")
        if not isinstance(sid, str) or not SESSION_ID_RE.match(sid):
            raise ValueError("session_id가 없거나 형식이 틀렸습니다")
        if name not in EVENTS:
            raise ValueError(f"지원하지 않는 이벤트: {name!r}")
        now = self.now_fn()
        cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else None
        cwd = cwd[:1000] if cwd else None
        tpath = event.get("transcript_path") if isinstance(event.get("transcript_path"), str) else None
        kick: Optional[tuple[str, int, Optional[str], Optional[str]]] = None

        with self._lock:
            if self._closed:
                raise ValueError("서비스가 닫혔습니다")
            row = self._db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is None:
                self._db.execute(
                    "INSERT INTO sessions (id, cwd, project, state, started_at, updated_at, turn) VALUES (?,?,?,?,?,?,0)",
                    (sid, cwd, _project(cwd), "input", now, now))
                row = self._db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
                is_new = True
            else:
                is_new = False
            state = row["state"]
            turn = int(row["turn"] or 0)
            upd: dict[str, Any] = {"updated_at": now}
            if cwd and cwd != row["cwd"]:
                upd["cwd"], upd["project"] = cwd, _project(cwd)
            if tpath:
                upd["transcript_path"] = tpath[:1000]

            if name == "SessionStart":
                if is_new or event.get("source") != "compact":
                    state = "input"
                    upd["notification"] = None
            elif name == "UserPromptSubmit":
                turn += 1
                state = "working"
                prompt = event.get("prompt") if isinstance(event.get("prompt"), str) else ""
                upd.update(turn=turn, last_prompt=_first_line(prompt) or None, task_started_at=now,
                           task_s=None, notification=None)
                self._db.execute("INSERT OR REPLACE INTO tasks (session_id, turn, started_at) VALUES (?,?,?)",
                                 (sid, turn, now))
            elif name == "Notification":
                ntype = event.get("notification_type")
                msg = event.get("message") if isinstance(event.get("message"), str) else None
                if ntype in ("permission_prompt", "idle_prompt", "elicitation_dialog"):
                    # 대기 알림만 notification에 남긴다(다른 알림이 새 세션을 '대기'로 만들지 않게).
                    # notification이 있는 입력 대기만 '대기'로 센다 → 메시지가 비어도 기본 문구를 둔다.
                    upd["notification"] = (msg[:500] if msg else None) or (
                        None if ntype == "permission_prompt" else "입력을 기다립니다")
                if ntype == "permission_prompt":
                    state = "approval"
                elif ntype in ("idle_prompt", "elicitation_dialog"):
                    if not (ntype == "idle_prompt" and state == "done"):
                        state = "input"
            elif name == "PostToolUse":
                if state == "approval":
                    state = "working"
                    upd["notification"] = None
            elif name == "Stop":
                state = "done"
                upd["notification"] = None
                started = row["task_started_at"]
                if started is not None:
                    dur = max(0.0, now - float(started))
                    upd["task_s"] = dur
                    self._db.execute(
                        "INSERT INTO tasks (session_id, turn, started_at, ended_at, duration_s) VALUES (?,?,?,?,?) "
                        "ON CONFLICT(session_id, turn) DO UPDATE SET ended_at=excluded.ended_at, "
                        "duration_s=excluded.duration_s", (sid, turn, float(started), now, dur))
                key = (sid, turn)
                has = self._db.execute("SELECT 1 FROM summaries WHERE session_id=? AND turn=?", key).fetchone()
                if not has and key not in self._pending:
                    self._pending.add(key)
                    last = event.get("last_assistant_message")
                    kick = (sid, turn, last if isinstance(last, str) else None, tpath or row["transcript_path"])
            elif name == "SessionEnd":
                state = "ended"
                upd["notification"] = None

            upd["state"] = state
            cols = ", ".join(f"{k}=?" for k in upd)
            self._db.execute(f"UPDATE sessions SET {cols} WHERE id=?", (*upd.values(), sid))
            self._db.commit()

        if kick:
            t = threading.Thread(target=self._summarize_job, args=kick, name=f"claude-summary-{sid[:8]}",
                                 daemon=True)
            with self._lock:
                self._threads = [x for x in self._threads if x.is_alive()] + [t]
            t.start()
        return {"ok": True, "session_id": sid, "state": state}

    def _summarize_job(self, sid: str, turn: int, last_message: Optional[str], tpath: Optional[str]) -> None:
        try:
            # Stop 입력의 last_assistant_message를 먼저 쓴다(transcript는 비동기로 기록돼 늦을 수 있다)
            text = (last_message or "").strip() or None
            if text is None:
                p = safe_transcript_path(tpath)
                text = last_assistant_text(p) if p else None
            summary = None
            if text:
                try:
                    summary = parse_summary(self._summarize(SUMMARY_SYSTEM, _clip_for_summary(text)))
                except Exception as e:
                    log.warning("요약 실패: %s", type(e).__name__)
            summary = summary or fallback_summary(text)
            with self._lock:
                if self._closed:
                    return
                self._db.execute(
                    "INSERT OR IGNORE INTO summaries (session_id, turn, lines, todos, source, created_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (sid, turn, json.dumps(summary["lines"], ensure_ascii=False),
                     json.dumps(summary["todos"], ensure_ascii=False), summary["source"], self.now_fn()))
                self._db.commit()
        except Exception as e:
            log.warning("요약 저장 실패: %s", e)
        finally:
            with self._lock:
                self._pending.discard((sid, turn))

    def wait_summaries(self, timeout: float = 5.0) -> None:
        """진행 중인 요약 스레드가 끝날 때까지 기다린다(테스트·종료용)."""
        deadline = time.monotonic() + timeout
        with self._lock:
            threads = list(self._threads)
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))

    # ---- 조회
    def _summary(self, sid: str, turn: int) -> tuple[Optional[dict], list[bool]]:
        row = self._db.execute("SELECT * FROM summaries WHERE session_id=? AND turn=?", (sid, turn)).fetchone()
        if row is None:
            if (sid, turn) in self._pending:
                return {"lines": [], "todos": [], "source": None, "pending": True}, []
            return None, []
        todos = json.loads(row["todos"])
        checks = {r["idx"]: bool(r["done"]) for r in self._db.execute(
            "SELECT idx, done FROM todo_checks WHERE session_id=? AND turn=?", (sid, turn))}
        summary = {"lines": json.loads(row["lines"]), "todos": todos, "source": row["source"], "pending": False}
        return summary, [checks.get(i, False) for i in range(len(todos))]

    def _session_dict(self, row: sqlite3.Row, now: float) -> dict:
        state = row["state"]
        started, updated = float(row["started_at"]), float(row["updated_at"])
        task_started = row["task_started_at"]
        if state == "working" or state == "approval" or (state == "input" and row["task_s"] is None and task_started):
            task_s = max(0.0, now - float(task_started)) if task_started is not None else None
        else:
            task_s = row["task_s"]
        summary, todos_done = self._summary(row["id"], int(row["turn"] or 0))
        end = updated if state == "ended" else now
        return {
            "id": row["id"], "project": row["project"] or "(알 수 없음)", "cwd": row["cwd"], "state": state,
            "started_at": started, "updated_at": updated, "elapsed_s": max(0.0, end - started),
            "last_prompt": row["last_prompt"], "task_started_at": task_started, "task_s": task_s,
            "turn": int(row["turn"] or 0), "summary": summary, "todos_done": todos_done,
            "notification": row["notification"], "waiting": _is_waiting(state, row["notification"]),
        }

    def _visible(self, row: sqlite3.Row, now: float) -> bool:
        idle = now - float(row["updated_at"])
        if row["state"] == "ended":
            return idle <= HIDE_ENDED_S
        if row["state"] == "done":
            return idle <= HIDE_DONE_S
        return idle <= HIDE_STALE_S

    def list(self, now: Optional[float] = None) -> dict:
        now = self.now_fn() if now is None else now
        with self._lock:
            rows = [r for r in self._db.execute("SELECT * FROM sessions") if self._visible(r, now)]
            rows.sort(key=lambda r: (STATE_ORDER.get(r["state"], 9), -float(r["updated_at"])))
            sessions = [self._session_dict(r, now) for r in rows]
            today = self._today(now)
        waiting = sum(1 for s in sessions if s["waiting"])
        return {"sessions": sessions, "today": today, "waiting": waiting, "mock": self.mock}

    def _today(self, now: float) -> dict:
        t0 = _local_midnight(now)
        tasks = self._db.execute("SELECT COUNT(*) FROM tasks WHERE started_at>=?", (t0,)).fetchone()[0]
        done_row = self._db.execute(
            "SELECT COUNT(*), AVG(duration_s) FROM tasks WHERE ended_at IS NOT NULL AND ended_at>=?", (t0,)).fetchone()
        avg = done_row[1]
        return {"tasks": int(tasks), "done": int(done_row[0]), "avg_s": round(float(avg), 1) if avg is not None else None}

    def get(self, session_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            return self._session_dict(row, self.now_fn()) if row else None

    def set_todo(self, session_id: str, index: int, done: bool) -> dict:
        with self._lock:
            row = self._db.execute("SELECT turn FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                raise ValueError("세션을 찾을 수 없습니다")
            turn = int(row["turn"] or 0)
            summary, _ = self._summary(session_id, turn)
            if not summary or summary.get("pending"):
                raise ValueError("아직 요약이 없습니다")
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(summary["todos"]):
                raise ValueError("할 일 번호가 범위를 벗어났습니다")
            self._db.execute("INSERT OR REPLACE INTO todo_checks (session_id, turn, idx, done) VALUES (?,?,?,?)",
                             (session_id, turn, index, 1 if done else 0))
            self._db.commit()
            _, todos_done = self._summary(session_id, turn)
        return {"ok": True, "session_id": session_id, "todos_done": todos_done}

    def finished_between(self, t0: float, t1: float) -> list[dict]:
        """[t0, t1] 사이에 작업이 끝난(Stop) 세션. 세션마다 가장 최근 완료 한 건. 재진입 카드용."""
        now = self.now_fn()
        with self._lock:
            rows = self._db.execute(
                "SELECT s.*, MAX(t.ended_at) AS finished_at FROM tasks t JOIN sessions s ON s.id=t.session_id "
                "WHERE t.ended_at IS NOT NULL AND t.ended_at>=? AND t.ended_at<=? "
                "GROUP BY s.id ORDER BY finished_at DESC", (t0, t1)).fetchall()
            out = []
            for r in rows:
                d = self._session_dict(r, now)
                d["finished_at"] = float(r["finished_at"])
                out.append(d)
        return out

    def waiting_count(self) -> int:
        now = self.now_fn()
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) FROM sessions WHERE (state='approval' OR (state='input' AND notification IS NOT NULL)) "
                "AND updated_at>=?",
                (now - HIDE_STALE_S,)).fetchone()
        return int(row[0])

    def close(self) -> None:
        self.wait_summaries(1.0)
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    # ---- mock
    def _seed_mock(self) -> None:
        now = self.now_fn()
        m = 60.0
        sessions = [
            # id, cwd, state, started, updated, prompt, task_started, task_s, turn, notification
            ("mock-approval", r"C:\work\desk-dashboard", "approval", now - 40 * m, now - 1 * m,
             "재진입 카드에 Claude 작업 결과도 같이 보여줘", now - 6 * m, None, 3,
             "Claude needs your permission to use Bash"),
            ("mock-working", r"C:\work\capstone-report", "working", now - 25 * m, now - 0.5 * m,
             "보고서 AI 표 렌더링 버그 고쳐줘", now - 4 * m, None, 2, None),
            ("mock-done", r"C:\work\haean-math", "done", now - 90 * m, now - 12 * m,
             "모의고사 4회 해설 PDF 다시 컴파일해줘", now - 31 * m, 19 * m, 1, None),
            ("mock-ended", r"C:\work\ai-usage-widget", "ended", now - 5 * 3600, now - 3 * 3600,
             "위젯 설정 화면 정리", now - 4 * 3600, 22 * m, 4, None),
        ]
        with self._lock:
            for sid, cwd, state, st, up, prompt, tst, ts, turn, note in sessions:
                self._db.execute(
                    "INSERT INTO sessions (id, cwd, project, state, started_at, updated_at, last_prompt, "
                    "task_started_at, task_s, turn, notification) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, cwd, _project(cwd), state, st, up, prompt, tst, ts, turn, note))
                ended = (tst + ts) if ts else None
                self._db.execute("INSERT INTO tasks (session_id, turn, started_at, ended_at, duration_s) VALUES (?,?,?,?,?)",
                                 (sid, turn, tst, ended, ts))
            self._db.execute(
                "INSERT INTO summaries (session_id, turn, lines, todos, source, created_at) VALUES (?,?,?,?,?,?)",
                ("mock-done", 1, json.dumps([
                    "모의고사 4회 해설 원고의 수식 오류 3곳을 고치고 PDF를 다시 컴파일했습니다.",
                    "22번 풀이의 그림 번호가 본문과 어긋나 있어 함께 맞췄습니다.",
                    "빌드는 경고 없이 끝났고 결과 파일은 output 폴더에 있습니다."], ensure_ascii=False),
                 json.dumps(["완성된 PDF의 22번 그림 위치 직접 확인", "검수자에게 새 PDF 전달"], ensure_ascii=False),
                 "ai", now - 12 * m))
            self._db.commit()


def _project(cwd: Optional[str]) -> Optional[str]:
    if not cwd:
        return None
    name = re.split(r"[\\/]", cwd.rstrip("\\/"))[-1]
    return name or cwd
