"""Claude Code command hook: stdin의 hook JSON을 대시보드(/api/claude/events)로 넘긴다.

규칙(어기면 Claude Code 작업을 방해한다):
- stdout/stderr에 아무것도 쓰지 않는다. SessionStart·UserPromptSubmit의 stdout은 Claude 컨텍스트에 들어간다.
- 2초 안에 끝낸다(HTTP 1.5초 타임아웃, 재시도 없음).
- 대시보드가 꺼져 있든, 입력이 깨졌든, 무슨 일이 있어도 exit 0.
- 표준 라이브러리만 쓴다(빠른 시작, 프로젝트 모듈 import 금지).

설정: 이 파일의 상위 폴더(저장소 루트)의 config.json에서 port·api_token을 읽는다.
테스트용으로 DESK_DASHBOARD_CONFIG 환경 변수로 다른 설정 파일을 줄 수 있다.
"""

import os
import sys

HTTP_TIMEOUT_S = 1.5
MAX_STDIN_BYTES = 32_000_000  # 아주 긴 프롬프트도 JSON이 잘리지 않게(필드는 아래에서 자름)
TEXT_LIMITS = {"prompt": 2000, "message": 2000, "title": 200, "last_assistant_message": 8000}
# 대시보드로 넘기는 필드(그 외 필드는 버린다)
FORWARD_KEYS = ("session_id", "transcript_path", "cwd", "hook_event_name", "prompt", "message", "title",
                "notification_type", "source", "reason", "stop_hook_active", "last_assistant_message")


def _config_path():
    override = os.environ.get("DESK_DASHBOARD_CONFIG")
    if override:
        return override
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")


def _load_config():
    import json
    try:
        with open(_config_path(), encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_payload(event):
    out = {}
    for k in FORWARD_KEYS:
        v = event.get(k)
        if v is None:
            continue
        if k == "stop_hook_active":
            out[k] = bool(v)
            continue
        if not isinstance(v, str):
            continue
        limit = TEXT_LIMITS.get(k, 1000)
        out[k] = v[:limit]
    return out


def main():
    import json
    import urllib.request

    raw = sys.stdin.buffer.read(MAX_STDIN_BYTES)
    event = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(event, dict):
        return
    payload = build_payload(event)
    if not payload.get("session_id") or not payload.get("hook_event_name"):
        return

    cfg = _load_config()
    try:
        port = int(cfg.get("port") or 8000)
    except (TypeError, ValueError):
        port = 8000
    token = cfg.get("api_token") or ""
    headers = {"Content-Type": "application/json"}
    if isinstance(token, str) and token:
        headers["X-API-Token"] = token

    req = urllib.request.Request(
        "http://127.0.0.1:%d/api/claude/events" % port,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST")
    # 시스템 프록시 설정을 타지 않도록 프록시 없이 연다(127.0.0.1 전용)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=HTTP_TIMEOUT_S) as resp:
        resp.read(1024)


if __name__ == "__main__":
    # 소켓 타임아웃은 연결·읽기에 따로 걸리므로, 전체 시간은 감시 타이머로 한 번 더 자른다
    try:
        import threading
        _watchdog = threading.Timer(1.7, os._exit, (0,))
        _watchdog.daemon = True
        _watchdog.start()
    except Exception:
        pass
    # 어떤 출력도 Claude Code로 새지 않게 stdout/stderr를 막는다
    try:
        _null = open(os.devnull, "w")
        sys.stdout = _null
        sys.stderr = _null
    except Exception:
        pass
    try:
        main()
    except BaseException:
        pass
    os._exit(0)
