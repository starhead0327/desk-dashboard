"""고장 점검: 대시보드가 기대는 Windows 기능·외부 연결을 실제로 한 번씩 돌려 보고 결과만 돌려준다.

Windows·카카오톡 업데이트 뒤 조용히 깨진 기능을 일찍 찾으려는 것. 점검은 읽기와 '만들었다 바로 지우기'만 한다:
- 화면 캡처는 160px로 한 장 따서 크기만 보고 버린다(저장·전송 없음).
- 펜 입력 장치는 만들었다 바로 지운다(입력은 넣지 않음). 펜 입력이 이미 쓰는 중이면 그 장치 상태만 본다.
- 카카오톡은 채팅창 개수만 센다(창 제목은 결과에 넣지 않음).
결과: [{id, name, status: ok|warn|fail|skip, detail, ms}]. detail에는 짧은 설명만(경로·토큰·창 제목 없음).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger(__name__)

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
CHECK_TIMEOUT_S = 5.0   # 화면의 요청 제한(7초) 안에 끝나게

Check = tuple[str, str, Callable[[], tuple[str, str]]]

# 지난 점검에서 시간 초과로 아직 도는 항목(id → Future). 같은 항목을 또 띄워 스레드가 쌓이지 않게 한다.
_running: dict = {}
_running_lock = threading.Lock()
# 경로는 따옴표·줄 끝까지(경로에 공백이 있을 수 있음). 드라이브 문자 앞에 글자가 있으면(http://의 p:/) 경로가 아니다.
_PATH_RE = re.compile(r"""(?<![A-Za-z0-9])[A-Za-z]:[\\/][^'"\n]*"""          # C:\..., D:/...
                      r"""|\\\\[^'"\n\\]+\\[^'"\n]*"""                       # \\서버\공유\...
                      r"""|(?<![\w:/.])~?/(?:Users|home|root|etc|opt|mnt|var|tmp|srv)/[^'"\n]*"""
                      r"""|(?<![\w:/.])~[\\/][^'"\n]*""")


def hide_paths(text: str) -> str:
    out = _PATH_RE.sub("(경로)", text)
    home = os.path.expanduser("~")
    return out.replace(home, "(경로)") if home and len(home) > 3 else out


def run(checks: list[Check], timeout: float = CHECK_TIMEOUT_S) -> list[dict]:
    """점검을 한꺼번에(병렬로) 돌린다. 하나가 멈춰도 timeout 뒤에 '시간 초과'로 끝낸다."""
    out: list[dict] = []
    if not checks:
        return out
    # 항목마다 스레드 하나(모두 바로 시작: 앞 항목이 느려도 뒤 항목이 '시간 초과'로 잘못 나오지 않게)
    ex = ThreadPoolExecutor(max_workers=len(checks), thread_name_prefix="selfcheck")
    try:
        futs = []
        with _running_lock:
            for cid, name, fn in checks:
                prev = _running.get(cid)
                if prev is not None and not prev.done():
                    futs.append((cid, name, prev))          # 앞 점검(다른 탭·멈춘 항목)이 아직 돈다 → 새로 띄우지 않고 그 결과를 기다림
                    continue
                fut = ex.submit(_timed, fn)
                _running[cid] = fut
                futs.append((cid, name, fut))
        deadline = time.monotonic() + timeout
        for cid, name, fut in futs:
            try:
                status, detail, ms = fut.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutTimeout:
                status, detail, ms = FAIL, f"{timeout:.0f}초 안에 끝나지 않았습니다", round(timeout * 1000)
            out.append({"id": cid, "name": name, "status": status, "detail": detail, "ms": ms})
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def _timed(fn: Callable[[], tuple[str, str]]) -> tuple[str, str, int]:
    t0 = time.perf_counter()
    try:
        status, detail = fn()
    except Exception as e:   # 점검이 던진 예외는 '실패'로 보여 준다
        log.info("점검 실패: %s", e, exc_info=True)
        status, detail = FAIL, f"{type(e).__name__}: {hide_paths(str(e))[:120]}"   # 사용자 폴더 경로는 가린다
    return status, detail, round((time.perf_counter() - t0) * 1000)


# ---------------- 점검 항목 ----------------
def check_system(sampler) -> tuple[str, str]:
    snap = sampler.snapshot()
    cpu = (snap.get("cpu") or {}).get("usage")
    if cpu is None:
        return FAIL, "CPU 사용률을 읽지 못했습니다"
    age = time.time() - (snap.get("sampled_at") or 0)
    errs = snap.get("errors") or {}
    if age > 15:
        return WARN, f"측정이 {age:.0f}초째 갱신되지 않았습니다"
    if errs:
        return WARN, "일부 값을 읽지 못함: " + ", ".join(sorted(errs)[:4])
    return OK, f"CPU·메모리·디스크 측정 정상(CPU {cpu:.0f}%)"


def check_gpu(sampler) -> tuple[str, str]:
    gpus = sampler.snapshot().get("gpu") or []
    if not gpus:
        return WARN, "GPU를 찾지 못했습니다(내장 그래픽만 있거나 드라이버·카운터 문제)"
    blank = [g for g in gpus if g.get("usage") is None]
    if blank:
        return WARN, f"GPU {len(gpus)}개 중 {len(blank)}개 사용률을 읽지 못했습니다"
    temps = [g.get("temp") for g in gpus if g.get("temp") is not None]
    return OK, f"GPU {len(gpus)}개 사용률 정상" + ("" if temps else " · 온도는 읽지 못함")


def check_audio(audio) -> tuple[str, str]:
    st = audio.snapshot()
    vol = st.get("volume") or {}
    if not vol.get("available"):
        return FAIL, vol.get("error") or "볼륨을 읽지 못했습니다"
    outs = (st.get("outputs") or {}).get("devices") or []
    mic = st.get("mic") or {}
    return OK, f"볼륨 정상 · 출력 장치 {len(outs)}개 · 마이크 {'정상' if mic.get('available') else '없음'}"


def check_media(media) -> tuple[str, str]:
    st = media.state()
    if not st.get("available"):
        return WARN, st.get("error") or "미디어 정보를 읽을 수 없습니다"
    if st.get("error"):
        return WARN, st["error"]
    return OK, "재생 중인 미디어 정보 읽기 정상" if st.get("has_session") else "정상(지금 재생 중인 미디어 없음)"


def check_screen(pen, screen) -> tuple[str, str]:
    mons = pen.monitors()
    if not mons:
        return FAIL, "모니터를 찾지 못했습니다"
    r = screen.grab(mons[0], 160, 50)
    if not r.get("ok"):
        return FAIL, r.get("error") or "화면을 따지 못했습니다"
    size = len(r.get("data") or b"")
    del r   # 그림은 바로 버린다
    return OK, f"모니터 {len(mons)}개 · 화면 따기 정상({size // 1000 or 1}KB)"


def check_pen(pen) -> tuple[str, str]:
    r = pen.probe()
    return (OK if r.get("ok") else FAIL), r.get("detail") or ""


def check_home(pen) -> tuple[str, str]:
    home = pen.check_network()
    st = pen.status()
    if not st.get("home_only"):
        return SKIP, "집 네트워크 제한이 꺼져 있습니다(home_only: false)"
    if not st.get("network_known"):
        return WARN, "지금 네트워크를 알아내지 못했습니다(공유기 연결·VPN 확인)"
    if not st.get("home_registered"):
        return WARN, "집 네트워크가 등록되지 않았습니다(펜 패드에서 등록)"
    return (OK, "집 네트워크에 연결됨") if home else (WARN, "등록한 집 네트워크가 아닙니다(펜 입력 꺼짐)")


def check_kakao(kakao) -> tuple[str, str]:
    st = kakao.windows()
    if not st.get("available"):
        return FAIL, st.get("reason") or "카카오톡 창을 읽을 수 없습니다"
    if not st.get("running"):
        return SKIP, "카카오톡이 꺼져 있어 점검을 건너뜁니다"
    n = len(st.get("windows") or [])
    return OK, f"카카오톡 실행 중 · 열린 채팅창 {n}개 찾음"


def check_google(google) -> tuple[str, str]:
    st = google.status()
    if st.get("connected"):
        return OK, "구글 캘린더·할 일 연결됨"
    if st.get("reason") in ("disabled", "mock_mode"):
        return SKIP, st.get("message") or "구글 연동이 꺼져 있습니다"
    return FAIL, st.get("message") or "구글에 연결하지 못했습니다"


def check_activity(recorder) -> tuple[str, str]:
    st = recorder.status()
    if st.get("recording"):
        return OK, "앞 창 기록 중"
    if not st.get("enabled") or st.get("paused") or st.get("mock"):
        return SKIP, st.get("reason") or "기록이 꺼져 있습니다"
    return FAIL, st.get("reason") or "기록기가 동작하지 않습니다"


def check_claude_hooks(settings_path: Optional[Path] = None) -> tuple[str, str]:
    """Claude Code 사용자 설정에 이 대시보드의 훅(hooks/claude_hook.py)이 들어 있는지 읽어서만 본다."""
    p = settings_path or Path(os.path.expanduser("~")) / ".claude" / "settings.json"
    if not p.exists():
        return WARN, "Claude Code 설정 파일이 없습니다(훅 미설치)"
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return WARN, "Claude Code 설정 파일을 읽지 못했습니다"
    hooks = data.get("hooks") if isinstance(data, dict) else None
    text = json.dumps(hooks or {}, ensure_ascii=False)
    found = [ev for ev, v in (hooks or {}).items() if "claude_hook.py" in json.dumps(v, ensure_ascii=False)]
    if "claude_hook.py" not in text:
        return WARN, "Claude Code 훅이 설정에 없습니다(README 'Claude Code 연동' 참고)"
    return OK, f"Claude Code 훅 {len(found)}개 이벤트에 설치됨"


def check_quick(quick) -> tuple[str, str]:
    items = quick.list()
    if quick.errors:
        return WARN, f"설정 오류 {len(quick.errors)}건(로그 참고)"
    missing = [i for i, (_name, path) in quick.icon_sources().items() if not path]
    if missing:
        return WARN, f"{len(items)}개 중 {len(missing)}개는 프로그램을 찾지 못했습니다: " + ", ".join(missing[:4])
    return OK, f"빠른 실행 {len(items)}개 등록 정상"


def check_weather(widgets) -> tuple[str, str]:
    data = widgets.get()
    parts = {k: v for k, v in data.items() if v is not None and k in ("weather", "forecast")}
    if not parts:
        return SKIP, "날씨가 설정되어 있지 않습니다"
    bad = [k for k, v in parts.items() if not v.get("available") or v.get("error")]
    if bad:
        v = parts[bad[0]]
        return WARN, v.get("error") or "날씨를 불러오지 못했습니다"
    return OK, "날씨 정상"


def build(svc: dict) -> list[Check]:
    """svc: create_app의 서비스 묶음. 이름은 화면에 그대로 보인다."""
    return [
        ("system", "시스템 측정", lambda: check_system(svc["sampler"])),
        ("gpu", "GPU", lambda: check_gpu(svc["sampler"])),
        ("audio", "오디오", lambda: check_audio(svc["audio"])),
        ("media", "미디어 정보", lambda: check_media(svc["media"])),
        ("screen", "화면 캡처", lambda: check_screen(svc["pen"], svc["screen"])),
        ("pen", "펜 입력 장치", lambda: check_pen(svc["pen"])),
        ("home", "집 네트워크", lambda: check_home(svc["pen"])),
        ("kakao", "카카오톡 창 찾기", lambda: check_kakao(svc["kakao"])),
        ("google", "구글 연결", lambda: check_google(svc["google"])),
        ("activity", "활동 기록", lambda: check_activity(svc["recorder"])),
        ("claude", "Claude Code 훅", lambda: check_claude_hooks(svc.get("claude_settings"))),
        ("quick", "빠른 실행", lambda: check_quick(svc["quick"])),
        ("weather", "날씨", lambda: check_weather(svc["widgets"])),
    ]
