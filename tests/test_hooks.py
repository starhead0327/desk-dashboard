"""Claude Code hook 스크립트(hooks/claude_hook.py)와 설정 조각 도구(hooks/install.py)."""
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from hooks import install

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hooks" / "claude_hook.py"


class _Recorder(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).received.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(body)})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Recorder.received = []
    httpd = HTTPServer(("127.0.0.1", 0), _Recorder)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def run_hook(stdin: bytes, config: Path | None):
    env = {k: v for k, v in os.environ.items() if k != "DESK_DASHBOARD_CONFIG"}
    if config is not None:
        env["DESK_DASHBOARD_CONFIG"] = str(config)
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-I", str(HOOK)], input=stdin, capture_output=True, env=env, timeout=10)
    return p, time.monotonic() - t0


def write_cfg(tmp_path, port, token="tok-123"):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"port": port, "api_token": token}), encoding="utf-8")
    return p


def test_forwards_whitelisted_fields(server, tmp_path):
    cfg = write_cfg(tmp_path, server.server_address[1])
    event = {"session_id": "abc-1", "transcript_path": "C:/x/t.jsonl", "cwd": "C:/work/proj",
             "hook_event_name": "UserPromptSubmit", "prompt": "가" * 5000, "permission_mode": "default",
             "secret_extra": "버려야 함"}
    p, elapsed = run_hook(json.dumps(event).encode("utf-8"), cfg)
    assert p.returncode == 0 and p.stdout == b"" and p.stderr == b""
    assert elapsed < 2.0
    (req,) = _Recorder.received
    assert req["path"] == "/api/claude/events"
    assert req["headers"]["x-api-token"] == "tok-123"
    body = req["body"]
    assert body["session_id"] == "abc-1" and body["hook_event_name"] == "UserPromptSubmit"
    assert body["cwd"] == "C:/work/proj" and body["transcript_path"] == "C:/x/t.jsonl"
    assert len(body["prompt"]) == 2000
    assert "secret_extra" not in body and "permission_mode" not in body


def test_notification_and_stop_fields(server, tmp_path):
    cfg = write_cfg(tmp_path, server.server_address[1], token="")
    for ev in ({"session_id": "s", "hook_event_name": "Notification", "message": "Claude needs your permission",
                "notification_type": "permission_prompt", "title": "t"},
               {"session_id": "s", "hook_event_name": "Stop", "stop_hook_active": False,
                "last_assistant_message": "끝"}):
        p, _ = run_hook(json.dumps(ev).encode(), cfg)
        assert p.returncode == 0 and p.stdout == b""
    n, s = [r["body"] for r in _Recorder.received]
    assert n["notification_type"] == "permission_prompt" and n["message"].startswith("Claude needs")
    assert s["stop_hook_active"] is False and s["last_assistant_message"] == "끝"
    assert "x-api-token" not in _Recorder.received[0]["headers"]  # 토큰이 비면 헤더를 보내지 않는다


@pytest.mark.parametrize("stdin", [b"", b"not json", b"[1,2]", b"\xff\xfe\x00", b'{"hook_event_name": "Stop"}'])
def test_garbage_input_is_silent(stdin, tmp_path):
    p, elapsed = run_hook(stdin, write_cfg(tmp_path, 1))
    assert p.returncode == 0 and p.stdout == b"" and p.stderr == b"" and elapsed < 2.0


def test_dashboard_down_is_silent(tmp_path):
    # 아무도 듣지 않는 포트
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    ev = {"session_id": "abc", "hook_event_name": "SessionStart", "source": "startup", "cwd": "C:/w"}
    p, elapsed = run_hook(json.dumps(ev).encode(), write_cfg(tmp_path, port))
    assert p.returncode == 0 and p.stdout == b"" and p.stderr == b"" and elapsed < 2.0


def test_missing_config_is_silent(tmp_path):
    ev = {"session_id": "abc", "hook_event_name": "SessionEnd", "reason": "other"}
    p, elapsed = run_hook(json.dumps(ev).encode(), tmp_path / "nope.json")
    assert p.returncode == 0 and p.stdout == b"" and elapsed < 2.0


def test_slow_dashboard_is_cut_off(tmp_path):
    # 연결은 받지만 응답하지 않는 서버 → 2초 안에 조용히 끝나야 한다
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)
    try:
        ev = {"session_id": "abc", "hook_event_name": "Stop"}
        p, elapsed = run_hook(json.dumps(ev).encode(), write_cfg(tmp_path, s.getsockname()[1]))
        assert p.returncode == 0 and p.stdout == b"" and elapsed < 2.0
    finally:
        s.close()


def test_install_print_snippet(capsys):
    assert install.main(["--print"]) == 0
    data = json.loads(capsys.readouterr().out)
    hooks = data["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd"}
    assert "permission_prompt" in hooks["Notification"][0]["matcher"]
    assert "idle_prompt" in hooks["Notification"][0]["matcher"]
    assert "matcher" not in hooks["Stop"][0] and "matcher" not in hooks["UserPromptSubmit"][0]
    for groups in hooks.values():
        (h,) = groups[0]["hooks"]
        assert h["type"] == "command" and h["timeout"] == 5
        assert h["args"][-1].endswith("hooks/claude_hook.py") and "\\" not in h["args"][-1]
        assert Path(h["args"][-1]).exists()


def test_install_with_tool_events(capsys):
    install.main(["--print", "--with-tool-events"])
    hooks = json.loads(capsys.readouterr().out)["hooks"]
    assert hooks["PostToolUse"][0]["hooks"][0]["async"] is True


def test_install_without_print_writes_nothing(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert install.main([]) == 0
    out = capsys.readouterr().out
    assert "--print" in out and "쓰거나 고치지 않습니다" in out
    assert list(tmp_path.iterdir()) == []
