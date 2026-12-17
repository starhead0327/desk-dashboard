"""Claude Code hooks 설정 조각을 출력한다. 어떤 파일도 쓰지 않는다.

    python -m hooks.install --print                 # ~/.claude/settings.json에 붙여 넣을 JSON
    python -m hooks.install --print --with-tool-events   # 승인 후 '작업 중' 복귀를 위해 PostToolUse도 포함

사용자가 출력된 JSON을 확인한 뒤 직접 settings.json의 "hooks"에 합친다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK_SCRIPT = ROOT / "hooks" / "claude_hook.py"
TIMEOUT_S = 5  # 스크립트 자체는 2초 안에 끝난다. SessionEnd 예산(기본 1.5초)도 이 값까지 늘어난다.

# 이벤트별 matcher. None이면 matcher 없이 모든 발생에 실행(UserPromptSubmit·Stop은 matcher를 지원하지 않음).
EVENTS: dict[str, str | None] = {
    "SessionStart": None,
    "UserPromptSubmit": None,
    "Notification": "permission_prompt|idle_prompt|elicitation_dialog",  # notification_type 기준
    "Stop": None,
    "SessionEnd": None,
}


def python_exe() -> Path:
    """대시보드 venv의 python.exe(없으면 지금 실행 중인 파이썬)."""
    for cand in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if cand.exists():
            return cand
    return Path(sys.executable)


def _handler() -> dict:
    # exec form(command + args): 셸을 거치지 않아 공백·한글이 든 경로도 인용 없이 그대로 넘어간다.
    # -I: 환경 변수·현재 폴더의 모듈을 무시하는 격리 모드(표준 라이브러리만 쓰는 스크립트라 문제없음)
    return {"type": "command", "command": python_exe().as_posix(),
            "args": ["-I", HOOK_SCRIPT.as_posix()], "timeout": TIMEOUT_S}


def build_snippet(with_tool_events: bool = False) -> dict:
    hooks: dict[str, list] = {}
    for event, matcher in EVENTS.items():
        group: dict = {}
        if matcher:
            group["matcher"] = matcher
        group["hooks"] = [_handler()]
        hooks[event] = [group]
    if with_tool_events:
        # 승인 뒤 도구가 실행되면 '승인 대기' → '작업 중'으로 되돌린다. 백그라운드(async)라 작업을 늦추지 않는다.
        h = _handler()
        h["async"] = True
        hooks["PostToolUse"] = [{"matcher": "*", "hooks": [h]}]
    return {"hooks": hooks}


USAGE = """\
desk-dashboard Claude Code hooks 설정 도우미

  python -m hooks.install --print
      ~/.claude/settings.json에 합칠 "hooks" JSON 조각을 화면에 출력합니다.
  python -m hooks.install --print --with-tool-events
      PostToolUse(백그라운드)도 넣어, 승인한 뒤 카드가 바로 '작업 중'으로 돌아오게 합니다.

이 도구는 어떤 파일도 쓰거나 고치지 않습니다. 출력된 내용을 확인한 뒤
settings.json의 "hooks" 항목에 직접 붙여 넣으세요(이미 hooks가 있으면 이벤트별 배열에 추가).
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(add_help=True, description="Claude Code hooks 설정 조각 출력(파일을 쓰지 않음)")
    ap.add_argument("--print", dest="do_print", action="store_true", help="settings.json에 붙여 넣을 JSON 출력")
    ap.add_argument("--with-tool-events", action="store_true", help="PostToolUse(async) 포함")
    args = ap.parse_args(argv)
    if not args.do_print:
        sys.stdout.write(USAGE)
        return 0
    sys.stdout.write(json.dumps(build_snippet(args.with_tool_events), ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
