"""Claude API(Anthropic 공식 Python SDK) 호출을 한곳에 모은다.

- 키: 환경 변수 ANTHROPIC_API_KEY → 없으면 <base_dir>/secrets/anthropic_api_key.txt. 키는 로그에 남기지 않는다.
- 어떤 실패(키 없음, SDK 없음, API 오류, 거절)든 예외 대신 None을 돌려준다. 호출자는 None이면 폴백을 쓴다.
- SDK는 실제로 호출할 때만 import한다(서버 시작을 느리게 하지 않도록).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

log = logging.getLogger("desk-dashboard.llm")

DEFAULT_MODEL = "claude-haiku-5-5"
KEY_FILE = Path("secrets") / "anthropic_api_key.txt"


def api_key(base_dir: Path) -> Optional[str]:
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if key:
        return key
    try:
        key = (Path(base_dir) / KEY_FILE).read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    return key or None


def _text_of(response) -> Optional[str]:
    if getattr(response, "stop_reason", None) == "refusal":
        return None
    parts = [b.text for b in (response.content or []) if getattr(b, "type", None) == "text"]
    text = "".join(parts).strip()
    return text or None


def complete(system: str, user: str, *, model: str = DEFAULT_MODEL, max_tokens: int = 1500, timeout: float = 30,
             base_dir: Path) -> Optional[str]:
    """한 번의 Messages API 호출. 성공하면 응답 텍스트, 아니면 None.

    max_tokens는 사고(thinking) 토큰도 포함하므로 짧은 요약에도 여유를 둔다.
    effort는 요약 같은 단순 작업이라 low로 둔다. effort를 받지 않는 구형 모델이면 한 번만 빼고 다시 보낸다.
    """
    key = api_key(base_dir)
    if not key:
        return None
    try:
        import anthropic
    except ImportError:
        log.info("anthropic 패키지가 없어 AI 요약을 건너뜁니다")
        return None
    try:
        client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=1)
        request = dict(model=model or DEFAULT_MODEL, max_tokens=max_tokens, system=system,
                       messages=[{"role": "user", "content": user}])
        try:
            response = client.messages.create(**request, output_config={"effort": "low"})
        except anthropic.BadRequestError:
            response = client.messages.create(**request)
        return _text_of(response)
    except anthropic.AuthenticationError:
        log.warning("Anthropic API 키가 올바르지 않습니다(요약 폴백 사용)")
    except anthropic.NotFoundError:
        log.warning("Anthropic 모델을 찾을 수 없습니다: %s(요약 폴백 사용)", model)
    except anthropic.RateLimitError:
        log.warning("Anthropic API 사용 한도 초과(요약 폴백 사용)")
    except anthropic.APIStatusError as e:
        log.warning("Anthropic API 오류 %s(요약 폴백 사용)", e.status_code)
    except anthropic.APIConnectionError:
        log.warning("Anthropic API 연결 실패(요약 폴백 사용)")
    except Exception as e:  # SDK 내부 예외 등 — 대시보드를 죽이지 않는다
        log.warning("AI 요약 호출 실패: %s", type(e).__name__)
    return None
