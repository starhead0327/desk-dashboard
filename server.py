"""desk-dashboard: Windows PC ↔ 태블릿 터치 대시보드 서버.

실행:  python server.py            (config.json 기준. 기본은 LAN 모드: 0.0.0.0:8000 + 토큰)
       python server.py --local    (127.0.0.1 전용, USB adb reverse용)
       python server.py --mock     (가짜 데이터)
config.json이 없으면 config.example.json을 복사해 만들고, LAN 모드에서 토큰이 비어 있으면 생성해 저장한다.
"""
from __future__ import annotations

import argparse
import copy
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Callable, Literal, Optional
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from collectors.ai_usage import AiProviders, AiUsageService
from collectors.ai_widget import WidgetUsage
from collectors.activity import DEFAULT_EXCLUDE_APPS, ActivityRecorder
from collectors.app_icons import IS_WINDOWS as ICONS_SUPPORTED, IconCache
from collectors.claude_sessions import ClaudeSessions
from collectors import llm, selfcheck
from collectors.google_workspace import GoogleWorkspace
from collectors.kakao import KakaoService
from collectors.screen import ScreenGrabber
from collectors.process_rank import SORT_KEYS, top_apps
from collectors.system_stats import MockProcessStore, SystemSampler
from collectors.widgets import WidgetService
from controllers.deck import DEFAULT_DECK, Deck
from controllers.pen_input import PenInput
from controllers.media import MediaController, _thumb_version as thumb_version
from controllers.power_guard import PowerCountdown
from controllers.process_control import KillResult, ProcessController
from controllers.quick_actions import DEFAULT_QUICK_ACTIONS, QuickActions
from controllers.windows_audio import AudioController

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_PATH = BASE_DIR / "config.json"            # 로컬 설정(토큰 포함, git 제외)
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"  # 커밋되는 기본 설정
log = logging.getLogger("desk-dashboard")

DEFAULT_CONFIG: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 8000,
    "lan_mode": False,
    "lan_host": "0.0.0.0",
    "api_token": "",
    "mock": False,
    "poll_interval_ms": 1500,
    "sampler": {"fast_interval_s": 1.0, "slow_interval_s": 3.0, "temp_retry_s": 30,
                "lhm_http_url": "http://127.0.0.1:8085/data.json"},
    "gpu": {"nvidia_smi": True, "nvidia_smi_path": "", "windows_counters": True},
    "audio": {"nircmd_path": ""},
    "process": {"top_n": 8, "kill_blocklist": []},
    "disk_path": "",  # 비우면 C:\\(Windows) 또는 /
    "load_score": {"weights": {"cpu": 0.4, "memory": 0.2, "gpu": 0.3, "disk": 0.1}, "smooth_seconds": 5,
                   "disk_ref_mbps": 50},
    "alerts": {"enabled": True, "cpu_temp_c": 85, "gpu_temp_c": 85, "ram_pct": 90, "disk_free_pct": 10,
               "proc_cpu_pct": 50, "proc_cpu_seconds": 30},
    "ai_usage": {"adapter": "file", "path": "ai_usage.json", "fallback_to_sample": True, "stale_after_minutes": 120,
                 "providers": {k: {"enabled": False} for k in ("claude", "chatgpt", "gemini", "antigravity")},
                 # 작업 표시줄 위젯(ai-usage-widget)의 usage.json. path가 비면 %LOCALAPPDATA%\ai-usage-widget\usage.json
                 "widget": {"enabled": True, "path": None, "outdated_minutes": 15}},
    "widgets": {"weather": {"enabled": True, "api_key": "", "city": "", "lat": None, "lon": None, "refresh_minutes": 15},
                "calendar": {"enabled": True, "ics_url": "", "days": 2, "limit": 4, "refresh_minutes": 10},
                # 12시간 예보(Open-Meteo, 키 없음). lat/lon이 없으면 꺼진다. 보내는 값은 위도·경도뿐
                "forecast": {"enabled": True, "place": "", "lat": None, "lon": None, "refresh_minutes": 30}},
    "quick_actions": copy.deepcopy(DEFAULT_QUICK_ACTIONS),
    # v3 가로 페이지: 순서와 표시 여부. 목록에 없는 id는 무시된다.
    # enabled=false는 아예 빼고, hidden=true는 기본으로 숨김(태블릿 화면 위 '페이지'에서 기기마다 다시 켤 수 있음).
    # 예전 id "claude"·"reentry"는 둘을 합친 "work"(작업) 페이지로 읽는다.
    # 설정에 없는 새 페이지(예: 버튼)는 이 기본 순서 자리에 끼워 넣는다(뺄 때는 enabled=false).
    "pages": [{"id": "system", "enabled": True}, {"id": "deck", "enabled": True}, {"id": "schedule", "enabled": True},
              {"id": "work", "enabled": True, "hidden": True},
              {"id": "kakao", "enabled": True}, {"id": "pen", "enabled": True, "hidden": True}],
    # 버튼 페이지(스트림덱처럼 5×3): 이 PC(localhost) 화면에서만 만들고 고친다. 태블릿은 누르기만
    "deck": copy.deepcopy(DEFAULT_DECK),
    # 5번 페이지: 카카오톡 채팅창 2·3·4분할 보기(화면을 따서 보여 줌, 메모리에만). 최근 방 이름은 데이터 폴더에만
    "kakao": {"enabled": True, "keep_minimized_visible": True, "allow_control": True},
    # 6번 페이지: 펜 패드(태블릿 펜 → 이 PC의 펜 입력). 기본 꺼짐: true로 두거나 이 PC(localhost) 화면에서 켤 때만 입력한다
    # 펜 입력: home_only면 집 네트워크(home_networks: 공유기 MAC 해시, 화면에서 등록)에서만 켜진다
    "pen": {"enabled": False, "home_only": True, "home_networks": []},
    # v3 2번 페이지: 구글 캘린더(읽기 전용)·Tasks. 비밀값은 secrets/credentials.json, secrets/token.json(git 제외)
    "google": {"enabled": True, "secrets_dir": "secrets", "calendars": [], "calendar_cache_s": 300, "tasks_cache_s": 60},
    "schedule": {"hours": [8, 24]},
    # v3 3·4번 페이지의 AI 요약(Anthropic). 키는 환경 변수 ANTHROPIC_API_KEY 또는 secrets/anthropic_api_key.txt
    "ai": {"model": "claude-haiku-5-5"},
    # 활동 기록·Claude 세션 DB 폴더. 비우면 저장소 data/, 저장소가 OneDrive 안이면 %LOCALAPPDATA%\\desk-dashboard\\data
    "data_dir": "",
    # v3 4번 페이지: 앞 창 기록(이 PC의 activity.db에만). ai_summary를 켜면 재진입 카드 요약 때만
    # 자리 비우기 전 앱 이름·창 제목을 Claude API로 보낸다(기본 꺼짐).
    "reentry": {"enabled": True, "interval_s": 5, "idle_s": 60, "retention_days": 7, "away_minutes": 5,
                "lookback_minutes": 30, "card_window_minutes": 60, "card": True, "ai_summary": False,
                "exclude_apps": list(DEFAULT_EXCLUDE_APPS)},
}

# LAN 모드에서 조회(GET)에도 토큰을 요구하는 개인 정보 API(창 제목·일정·할 일·Claude 요청문)
PRIVATE_GET_PREFIXES = ("/api/reentry", "/api/schedule", "/api/tasks", "/api/claude/sessions", "/api/kakao", "/api/pen",
                        "/api/deck")

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
ICON_KEY_RE = re.compile(r"^[0-9a-f]{12}$")
THUMB_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"}


def is_local_request(request: Request) -> bool:
    """이 PC 자신(루프백)에서 온 요청인가.

    접속 주소(client)뿐 아니라 Host 머리글도 localhost여야 한다: 악성 웹페이지가 DNS 재바인딩으로
    자기 도메인을 127.0.0.1로 돌려 브라우저를 통해 들어오는 경우(Host=그 도메인)를 막기 위해서다.
    """
    client = request.client.host if request.client else ""
    if client not in LOCAL_HOSTS:
        return False
    hostname = urlsplit("//" + (request.headers.get("host") or "")).hostname or ""
    return hostname.lower() in LOCAL_HOSTS

TRUTHY = {"1", "true", "yes", "on"}


def _under_onedrive(path: Path) -> bool:
    """path가 OneDrive 동기화 폴더 안인가(환경 변수 OneDrive·OneDriveConsumer·OneDriveCommercial 기준)."""
    try:
        rp = Path(path).resolve()
    except OSError:
        return False
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(var)
        if not root:
            continue
        try:
            rp.relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def resolve_data_dir(setting: Any, base_dir: Path) -> Path:
    """활동 기록·Claude 세션 DB 폴더.

    - config `data_dir`가 있으면 그 경로(상대 경로는 저장소 기준).
    - 없고 저장소가 OneDrive 안이면 %LOCALAPPDATA%\\desk-dashboard\\data: 창 제목·요청 문장이 클라우드로
      동기화되지 않게 한다("로컬에만 저장" 원칙). 예전 data/의 DB가 있으면 한 번 옮긴다.
    - 그 밖에는 저장소의 data/.
    """
    if isinstance(setting, str) and setting.strip():
        p = Path(os.path.expandvars(setting.strip()))
        return p if p.is_absolute() else Path(base_dir) / p
    legacy = Path(base_dir) / "data"
    local = os.environ.get("LOCALAPPDATA")
    if not (local and _under_onedrive(base_dir)):
        return legacy
    target = Path(local) / "desk-dashboard" / "data"
    try:
        target.mkdir(parents=True, exist_ok=True)
        for name in ("activity.db", "claude_sessions.db"):
            old = legacy / name
            if old.exists() and not (target / name).exists():
                for suffix in ("", "-wal", "-shm", "-journal"):
                    src = old.with_name(name + suffix)
                    if src.exists():
                        os.replace(src, target / (name + suffix))
                log.info("%s를 OneDrive 밖(%s)으로 옮겼습니다", name, target)
    except OSError as e:
        log.warning("로컬 기록 폴더 준비 실패(%s) → 저장소 data/ 사용", e)
        return legacy
    return target


def load_dotenv(path: Path) -> list[str]:
    """.env의 KEY=VALUE를 환경 변수로 읽는다(이미 있는 값은 덮어쓰지 않음). 의존성 없이 단순 형식만 지원."""
    loaded = []
    if not path.exists():
        return loaded
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: Optional[str | Path] = None) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    p = Path(path or os.environ.get("DASHBOARD_CONFIG") or CONFIG_PATH)
    if not p.exists() and p == CONFIG_PATH and EXAMPLE_CONFIG_PATH.exists():
        p = EXAMPLE_CONFIG_PATH  # 아직 config.json이 없으면 기본 설정으로 읽기
    if p.exists():
        try:
            with p.open(encoding="utf-8-sig") as f:
                _merge(cfg, json.load(f))
        except Exception as e:  # 설정 파일이 깨져도 기본값으로 기동
            log.warning("config 읽기 실패(%s): %s — 기본값 사용", p, e)
    env = os.environ
    if "DASHBOARD_MOCK" in env:
        cfg["mock"] = env["DASHBOARD_MOCK"].strip().lower() in TRUTHY
    if "DASHBOARD_LAN_MODE" in env:
        cfg["lan_mode"] = env["DASHBOARD_LAN_MODE"].strip().lower() in TRUTHY
    if env.get("DASHBOARD_API_TOKEN"):
        cfg["api_token"] = env["DASHBOARD_API_TOKEN"]
    if env.get("DASHBOARD_PORT", "").isdigit():
        cfg["port"] = int(env["DASHBOARD_PORT"])
    return cfg


# ---------------- 요청 본문 ----------------
class VolumeIn(BaseModel):
    level: float = Field(ge=0, le=100)


class MuteIn(BaseModel):
    muted: Optional[bool] = None  # 생략하면 토글


class MediaIn(BaseModel):
    action: str = Field(pattern="^(play_pause|next|prev)$")


class DeckIn(BaseModel):
    pages: list = Field(min_length=1, max_length=6)


class OutputIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)


class TaskIn(BaseModel):
    list_id: Optional[str] = Field(None, max_length=300)
    title: str = Field(..., min_length=1, max_length=500)
    due: Optional[str] = Field(None, max_length=10)


class TaskDoneIn(BaseModel):
    list_id: Optional[str] = Field(None, max_length=300)
    task_id: str = Field(..., min_length=1, max_length=300)
    done: bool = True


class PauseIn(BaseModel):
    paused: bool


class CardIn(BaseModel):
    id: str = Field(..., min_length=1, max_length=100)


class FocusIn(BaseModel):
    segment_id: int = Field(..., ge=1)


class PenHomeIn(BaseModel):
    action: str = Field(pattern="^(add|clear)$")


class KakaoOpenIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class KakaoFocusIn(BaseModel):
    id: int = Field(..., ge=1, lt=2 ** 63)


class KakaoInputIn(BaseModel):
    id: int = Field(..., ge=1, lt=2 ** 63)
    kind: Literal["click", "wheel"]
    u: float = Field(..., ge=0, le=1)
    v: float = Field(..., ge=0, le=1)
    n: int = Field(0, ge=-10, le=10)
    box: Optional[list[int]] = Field(None, min_length=4, max_length=4)   # 누른 기기가 보던 그림의 창 안 위치(X-Shot-Box)


class KakaoKeyboardIn(BaseModel):
    id: int = Field(..., ge=1, lt=2 ** 63)
    on: bool


class PenIn(BaseModel):
    mon: int = Field(0, ge=0, le=15)
    # [x, y, 필압, 기울기X, 기울기Y, 상태 비트] — x·y·필압 0–1, 기울기 -90–90, 상태 비트 0–15
    ev: list[Annotated[list[float], Field(min_length=6, max_length=6)]] = Field(..., min_length=1, max_length=128)


class PenPowerIn(BaseModel):
    on: bool


class TodoIn(BaseModel):
    index: int = Field(..., ge=0, le=200)
    done: bool


class KillIn(BaseModel):
    pid: int = Field(ge=0, le=2**32)
    name: str = ""
    confirm: bool = False


def _safe(fn: Callable, errors: dict, key: str):
    try:
        return fn()
    except Exception as e:
        log.exception("section %s failed", key)
        errors[key] = f"{type(e).__name__}: {e}"
        return None


def create_app(cfg: Optional[dict] = None) -> FastAPI:
    cfg = cfg or load_config()
    mock = bool(cfg.get("mock"))
    if cfg.get("lan_mode") and not cfg.get("api_token"):
        cfg["api_token"] = secrets.token_urlsafe(18)   # 값은 로그에 남기지 않는다(이 PC 화면의 '태블릿 연결' QR로 확인)
        log.warning("LAN 모드인데 api_token이 비어 있어 이번 실행에서만 쓰는 임시 토큰을 만들었습니다")
    tok = {"v": cfg.get("api_token") or ""}   # 토큰 재발급(/api/token/rotate)으로 바뀔 수 있다

    store = MockProcessStore() if mock else None
    procs = ProcessController(cfg["process"].get("kill_blocklist"), mock_store=store)
    sampler = SystemSampler(cfg, mock=mock, mock_store=store, protect_fn=procs.block_reason)
    audio = AudioController(mock=mock, nircmd_path=cfg["audio"].get("nircmd_path"))
    ai = AiUsageService(cfg.get("ai_usage", {}), BASE_DIR, mock=mock)
    ai_cfg = cfg.get("ai_usage", {}) or {}
    providers = AiProviders(ai_cfg.get("providers"), BASE_DIR, mock=mock, stale_after_minutes=ai_cfg.get("stale_after_minutes"))
    widgets = WidgetService(cfg.get("widgets"), mock=mock)
    ai_widget = WidgetUsage(ai_cfg.get("widget"), mock=mock, base_dir=BASE_DIR)
    media = MediaController(mock=mock)
    power = PowerCountdown(mock=mock)   # 전원 끄기 등: 덱·빠른 실행이 같이 쓰는 취소 가능한 카운트다운(한 번에 하나)
    quick = QuickActions(cfg.get("quick_actions"), mock=mock, countdown=power)
    google = GoogleWorkspace(cfg.get("google"), BASE_DIR, mock=mock)
    # mock 모드는 DB를 메모리에 두므로 폴더를 정하지도(옮기지도) 않는다
    data_dir = None if mock else resolve_data_dir(cfg.get("data_dir"), BASE_DIR)
    if data_dir:
        log.info("로컬 기록 위치: %s", data_dir)
    claude = ClaudeSessions(cfg, BASE_DIR, mock=mock, db_path=data_dir / "claude_sessions.db" if data_dir else None)
    re_cfg = cfg.get("reentry") or {}
    ai_model = (cfg.get("ai") or {}).get("model") or "claude-haiku-5-5"

    def reentry_summary(text: str) -> Optional[str]:
        """재진입 카드 AI 요약(reentry.ai_summary가 켜졌을 때만 recorder가 부른다). 앱 이름·창 제목만 담긴 text."""
        return llm.complete(
            "사용자가 자리를 비우기 전 30분 동안 PC에서 본 앱 이름과 창 제목 목록이다. 무슨 작업을 하고 있었는지 "
            "한국어 1–2문장으로, '…작업 중이었고, 마지막으로 …를 보고 있었어요' 같은 말투로 요약하라. 목록에 없는 내용은 지어내지 마라.",
            text, model=ai_model, max_tokens=800, timeout=20, base_dir=BASE_DIR)

    recorder = ActivityRecorder(re_cfg, BASE_DIR, mock=mock, db_path=data_dir / "activity.db" if data_dir else None,
                                summarize_fn=reentry_summary,
                                finished_fn=claude.finished_between)
    kakao = KakaoService(cfg.get("kakao") or {}, mock=mock,
                         recent_path=data_dir / "kakao_recent.json" if data_dir else None,
                         parked_path=data_dir / "kakao_parked.json" if data_dir and not mock else None)
    pen = PenInput(cfg.get("pen") or {}, mock=mock)

    def _media_step(action: str) -> Callable[[], None]:
        def run():
            r = media.command(action)
            if not r.get("ok"):
                raise OSError(r.get("error") or "미디어 제어 실패")
        return run

    def _mic_toggle():
        st = audio.set_mic_mute(None)
        if not st.get("available"):
            raise OSError(st.get("error") or "마이크를 제어하지 못했습니다")

    deck = Deck(cfg.get("deck") or {}, mock=mock, extra_actions={
        "media_play_pause": ("재생/일시정지", _media_step("play_pause"), False),
        "media_next": ("다음 곡", _media_step("next"), False),
        "media_prev": ("이전 곡", _media_step("prev"), False),
        "mic_mute": ("마이크 켜기/끄기", _mic_toggle, False),
    }, countdown=power)
    for e in deck.errors:
        log.warning("deck 설정: %s", e)
    screen = ScreenGrabber(mock=mock)
    # 프로세스 아이콘 캐시(실행 파일에서 추출). mock 모드·비 Windows에서는 끄고 이름 첫 글자 배지로 표시
    icons = IconCache(data_dir / "icons" if data_dir else None, enabled=ICONS_SUPPORTED and not mock)
    for e in quick.errors:
        log.warning("quick_actions 설정: %s", e)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sampler.start()
        widgets.start()
        audio.start()   # 오디오·미디어 상태를 미리 읽어 둔다(첫 요청이 기다리지 않게)
        media.start()
        recorder.start()  # 앞 창 기록(설정에서 끄거나 mock이면 아무것도 안 함)
        pen.start()       # 펜 입력이 끊겼을 때 펜을 떼는 감시
        kakao.start()     # 최소화된 카톡 창을 화면 밖에 둘 때 쓰는 앞 창 감시
        log.info("desk-dashboard 시작 (mock=%s, lan_mode=%s)", mock, cfg.get("lan_mode"))
        yield
        power.close("server")   # 맨 먼저: 정리가 몇 초 걸리는 사이 카운트다운이 끝나 전원이 꺼지지 않게(새로 걸리지도 않게)
        sampler.stop()
        widgets.stop()
        audio.close()
        media.close()
        claude.close()
        recorder.close()
        pen.close()
        kakao.close()     # 숨겨 둔 카톡 창을 원래 자리·스타일로 되돌려 다시 최소화

    app = FastAPI(title="desk-dashboard", lifespan=lifespan)
    app.state.cfg, app.state.sampler, app.state.audio, app.state.ai, app.state.procs = cfg, sampler, audio, ai, procs
    app.state.mock_store = store
    app.state.media, app.state.quick, app.state.icons = media, quick, icons
    app.state.providers, app.state.widgets, app.state.ai_widget = providers, widgets, ai_widget
    app.state.google, app.state.claude, app.state.recorder = google, claude, recorder
    app.state.pen, app.state.deck, app.state.kakao, app.state.power = pen, deck, kakao, power
    app.state.badge_hooks = []  # v3 페이지 모듈이 배지 요약에 값을 더한다(claude_waiting, reentry_card)

    def _token_required(request: Request) -> bool:
        """LAN 모드에서 다른 기기(태블릿 등)가 보낸 요청만 토큰이 필요하다. 이 PC(localhost)에서 연 화면은 면제."""
        return bool(cfg.get("lan_mode")) and not is_local_request(request)

    def _token_ok(request: Request) -> bool:
        """토큰이 필요 없거나(로컬 모드·이 PC) X-API-Token이 맞으면 True."""
        if not _token_required(request):
            return True
        given = request.headers.get("x-api-token", "")
        t = tok["v"]
        return bool(t) and hmac.compare_digest(given.encode(), t.encode())

    # ---- LAN 모드: 모든 변경 요청과 개인 정보 조회(v3)에 토큰 요구 ----
    @app.middleware("http")
    async def token_guard(request: Request, call_next):
        # DNS 재바인딩 차단: 이 PC(루프백)에서 왔는데 Host가 localhost가 아니면 남의 도메인을 127.0.0.1로 돌린 웹페이지다.
        # 로컬 모드(토큰 없음)에서는 이것만으로 버튼·빠른 실행을 누를 수 있으므로 모든 요청을 거절한다.
        client = request.client.host if request.client else ""
        if client in LOCAL_HOSTS and not is_local_request(request):
            return JSONResponse({"ok": False, "error": "이 PC에서는 http://localhost 주소로 열어 주세요."}, status_code=403)
        # 다른 사이트에서 보낸 변경 요청(CSRF) 차단: 브라우저는 교차 출처 POST에 Origin을 붙인다.
        # 로컬 모드(토큰 없음)에서도 PC 브라우저로 연 아무 웹페이지가 대시보드를 조작하지 못하게 한다.
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc.lower() != (request.headers.get("host") or "").lower():
                return JSONResponse({"ok": False, "error": "다른 출처에서 온 요청은 받지 않습니다."}, status_code=403)
        private_get = request.url.path.startswith(PRIVATE_GET_PREFIXES)
        if (request.method not in ("GET", "HEAD", "OPTIONS") or private_get) and not _token_ok(request):
            return JSONResponse({"ok": False, "error": "API 토큰이 없거나 틀렸습니다(X-API-Token)."}, status_code=401)
        return await call_next(request)

    # 정적 파일(페이지 모듈 JS·CSS)을 고치면 새로고침만으로 반영되게 매번 재검증
    @app.middleware("http")
    async def static_revalidate(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"
        # 다른 사이트가 대시보드를 iframe에 넣어 버튼을 누르게 하는 클릭재킹 차단(같은 출처 iframe은 허용)
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        return resp

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status_code=503)

    def _audio_parts(errors: dict) -> dict:
        a = _safe(audio.snapshot, errors, "volume") or {}
        for k in ("volume", "mic", "outputs"):
            v = a.get(k) or {}
            if v.get("error") and k != "volume":
                errors.setdefault(k, v["error"])
        return {"volume": a.get("volume"), "mic": a.get("mic"), "outputs": a.get("outputs")}

    def _reply(st: dict, ok_key: str = "available") -> JSONResponse:
        ok = bool(st.get(ok_key))
        return JSONResponse({**st, "ok": ok}, status_code=200 if ok else 503)

    # ---- API ----
    # ---- v3 페이지 ----
    LEGACY_PAGES = {"claude": "work", "reentry": "work"}  # 두 페이지를 '작업' 한 장으로 합침
    NEW_PAGES = {"deck"}   # 예전 설정 파일에는 없는 페이지

    def _pages() -> list[dict]:
        out, seen = [], {}
        for p in cfg.get("pages") or []:
            if isinstance(p, str):
                p = {"id": p}
            if not (isinstance(p, dict) and isinstance(p.get("id"), str)):
                continue
            pid = LEGACY_PAGES.get(p["id"], p["id"])
            row = {"id": pid, "enabled": bool(p.get("enabled", True)), "hidden": bool(p.get("hidden", False))}
            if pid in seen:  # 옛 설정에 claude·reentry가 둘 다 있으면 하나라도 켜져 있으면 켬
                prev = seen[pid]
                if row["enabled"]:
                    # 숨김은 켜진 줄끼리만 합친다(꺼진 줄의 hidden:false가 숨겨 둔 줄을 보이게 만들지 않게)
                    prev["hidden"] = (prev["hidden"] and row["hidden"]) if prev["enabled"] else row["hidden"]
                    prev["enabled"] = True
                continue
            seen[pid] = row
            out.append(row)
        if not out:
            return [{"id": "system", "enabled": True, "hidden": False}]
        # 설정 목록에 없는 새 페이지는 기본 순서에서 바로 앞 페이지 뒤에 넣는다(업데이트로 생긴 페이지가 안 보이는 일 없게)
        defaults = [d["id"] for d in DEFAULT_CONFIG["pages"]]
        for i, pid in enumerate(defaults):
            if pid in NEW_PAGES and pid not in seen:
                d = DEFAULT_CONFIG["pages"][i]
                row = {"id": pid, "enabled": bool(d.get("enabled", True)), "hidden": bool(d.get("hidden", False))}
                before = [defaults.index(r["id"]) if r["id"] in defaults else -1 for r in out]
                at = max((j + 1 for j, k in enumerate(before) if 0 <= k < i), default=0)
                out.insert(at, row)
                seen[pid] = row
        return out

    @app.get("/api/pages")
    def pages():
        return {"ok": True, "pages": _pages()}

    @app.get("/api/badges")
    def badges(request: Request):
        """다른 페이지에 있어도 점에 빨간 표시를 하기 위한 아주 작은 요약(5초마다 호출)."""
        errors: dict[str, str] = {}
        alerts = _safe(sampler.alerts, errors, "alerts") or []
        out = {"ok": True, "alerts": len(alerts), "claude_waiting": 0, "reentry_card": None}
        # 재진입 카드에는 창 제목이 있어 LAN 모드에서는 토큰이 맞을 때만 넣는다(숫자 배지는 공개)
        out["_private_ok"] = _token_ok(request)
        for hook in app.state.badge_hooks:
            _safe(lambda h=hook: h(out), errors, "badges")
        out.pop("_private_ok", None)
        out["errors"] = errors
        return out

    # ---- v3 2번 페이지: 일정·할 일(구글) ----
    def _hours() -> list[int]:
        h = (cfg.get("schedule") or {}).get("hours") or [8, 24]
        try:
            h0, h1 = int(h[0]), int(h[1])
        except (TypeError, ValueError, IndexError):
            return [8, 24]
        h0, h1 = max(0, min(23, h0)), max(1, min(24, h1))
        return [h0, h1] if h1 > h0 else [8, 24]

    @app.get("/api/schedule")
    def schedule(week: int = Query(0, ge=-52, le=52)):
        errors: dict[str, str] = {}
        wk = _safe(lambda: google.calendar_week(week), errors, "calendar")
        nxt = _safe(google.next_event, errors, "next_event")
        st = _safe(google.status, errors, "google") or {"connected": False, "reason": "error", "message": "상태를 읽지 못했습니다"}
        if wk is None:
            return JSONResponse({"ok": False, "error": errors.get("calendar", "일정을 읽지 못했습니다"), "status": st}, status_code=503)
        return {"ok": True, "week": wk, "next": nxt, "status": st, "hours": _hours(), "errors": errors}

    @app.get("/api/tasks")
    def tasks(list_id: Optional[str] = Query(None, max_length=300)):
        errors: dict[str, str] = {}
        lists = _safe(google.task_lists, errors, "task_lists") or {}
        t = _safe(lambda: google.tasks(list_id or None), errors, "tasks")
        if t is None:
            return JSONResponse({"ok": False, "error": errors.get("tasks", "할 일을 읽지 못했습니다")}, status_code=503)
        return {"ok": True, **t, "lists": lists.get("lists") or [], "errors": errors}

    def _google_write(fn):
        try:
            return fn()
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        except RuntimeError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=503)

    @app.post("/api/tasks")
    def add_task(body: TaskIn):
        return _google_write(lambda: {"ok": True, "task": google.add_task(body.list_id, body.title, body.due or None)})

    @app.post("/api/tasks/done")
    def task_done(body: TaskDoneIn):
        return _google_write(lambda: {**google.set_task_done(body.list_id, body.task_id, body.done), "ok": True})

    # ---- v3 3번 페이지: Claude Code 작업 현황(hooks) ----
    @app.post("/api/claude/events")
    async def claude_event(request: Request):
        """hooks/claude_hook.py가 보내는 이벤트. 이 PC(127.0.0.1)에서 온 요청만 받는다."""
        host = request.client.host if request.client else ""
        if host not in LOCAL_HOSTS:
            return JSONResponse({"ok": False, "error": "이 PC에서 온 요청만 받습니다"}, status_code=403)
        # hook(urllib)은 Origin을 붙이지 않고 application/json으로 보낸다. 브라우저에서 온 단순 POST는 거부.
        if request.headers.get("origin"):
            return JSONResponse({"ok": False, "error": "브라우저 요청은 받지 않습니다"}, status_code=403)
        if (request.headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse({"ok": False, "error": "Content-Type: application/json이 필요합니다"}, status_code=415)
        raw = await request.body()
        if len(raw) > 64 * 1024:
            return JSONResponse({"ok": False, "error": "요청이 너무 큽니다"}, status_code=413)
        try:
            event = json.loads(raw or b"{}")
            if not isinstance(event, dict):
                raise ValueError("JSON 객체가 아닙니다")
            # sqlite commit이 OneDrive 잠금 등으로 늦어져도 이벤트 루프(다른 모든 요청)를 막지 않게 스레드에서
            return await run_in_threadpool(claude.ingest, event)
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    @app.get("/api/claude/sessions")
    def claude_sessions():
        errors: dict[str, str] = {}
        d = _safe(claude.list, errors, "claude")
        if d is None:
            return JSONResponse({"ok": False, "error": errors.get("claude")}, status_code=503)
        return {"ok": True, **d, "errors": errors}

    @app.get("/api/claude/sessions/{session_id}")
    def claude_session(session_id: str):
        s = claude.get(session_id[:200])
        if not s:
            return JSONResponse({"ok": False, "error": "세션을 찾을 수 없습니다"}, status_code=404)
        return {"ok": True, "session": s}

    @app.post("/api/claude/sessions/{session_id}/todo")
    def claude_todo(session_id: str, body: TodoIn):
        try:
            return {"ok": True, **claude.set_todo(session_id[:200], body.index, body.done)}
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    def _claude_badge(out: dict) -> None:
        out["claude_waiting"] = claude.waiting_count()
    app.state.badge_hooks.append(_claude_badge)

    # ---- v3 4번 페이지: 작업 재진입 ----
    @app.get("/api/reentry")
    def reentry():
        errors: dict[str, str] = {}
        st = _safe(recorder.status, errors, "reentry") or {"available": False, "reason": "상태를 읽지 못했습니다"}
        today = _safe(recorder.today, errors, "reentry_today") or {"segments": [], "apps": [], "active_s": 0, "away_s": 0}
        card = _safe(recorder.pending_card, errors, "reentry_card")
        privacy = {"exclude_apps": list(re_cfg.get("exclude_apps") or DEFAULT_EXCLUDE_APPS),
                   "retention_days": re_cfg.get("retention_days", 7), "ai_summary": bool(re_cfg.get("ai_summary"))}
        return {"ok": True, "status": st, "today": today, "card": card, "privacy": privacy, "errors": errors}

    @app.post("/api/reentry/pause")
    def reentry_pause(body: PauseIn):
        return {"ok": True, "status": recorder.set_paused(body.paused)}

    @app.post("/api/reentry/dismiss")
    def reentry_dismiss(body: CardIn):
        return {"ok": True, "dismissed": recorder.dismiss(body.id)}

    @app.post("/api/reentry/focus")
    def reentry_focus(body: FocusIn):
        """기록에 있는 창만 앞으로 가져온다(새 프로그램 실행·임의 창 번호 없음)."""
        r = recorder.focus(body.segment_id)
        return JSONResponse({**r, "ok": bool(r.get("ok"))}, status_code=200 if r.get("ok") else 409)

    def _reentry_badge(out: dict) -> None:
        if out.get("_private_ok"):
            out["reentry_card"] = recorder.pending_card()
    app.state.badge_hooks.append(_reentry_badge)

    quick_icon_src = quick.icon_sources()   # 게임 버튼 아이콘(실행 파일에서 추출, 외부 로고 없음)

    def _quick_list() -> list[dict]:
        out = []
        for q in quick.list():
            src = quick_icon_src.get(q["id"])
            out.append({**q, "app_icon": icons.lookup(src[0], src[1]) if src and src[1] else None})
        return out

    # ---- 5번 페이지: 카카오톡 채팅창 보기 ----
    @app.get("/api/kakao")
    def kakao_list():
        r = kakao.windows()
        return {"ok": True, **r, "recent": kakao.recent()}

    @app.get("/api/kakao/shot/{wid}")
    def kakao_shot(request: Request, wid: int, w: int = Query(0, ge=0, le=2400), since: Optional[int] = Query(None, ge=0),
                   fw: int = Query(0, ge=0, le=4000), fh: int = Query(0, ge=0, le=4000), v: str = Query("", max_length=16)):
        """채팅창 하나의 화면(PNG). since가 지금 화면 서명과 같으면 204(그림 없음). 저장·캐시하지 않는다."""
        if not 0 < wid < 2 ** 63:   # 창 번호 범위 밖(ctypes 변환 오류 방지)
            return JSONResponse({"ok": False, "status": "gone", "error": "창이 닫혔습니다"}, status_code=404)
        viewer = f"{request.client.host if request.client else ''}/{v}"   # 기기(같은 기기의 탭은 v로 구분)
        r = kakao.shot(wid, max_w=w, since=since, fit=(fw, fh) if fw and fh else None, viewer=viewer)   # fw·fh: 칸에 맞는 대화 목록 크기(숨긴 창만)
        st = r.get("status")
        hdr = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        if st == "ok":
            if r.get("box"):
                hdr["X-Shot-Box"] = ",".join(str(int(x)) for x in r["box"])   # 태블릿이 누를 때 돌려보내 그림이 바뀌었는지 확인
            return Response(r["png"], media_type="image/png", headers={**hdr, "X-Shot-Sig": str(r["sig"])})
        if st == "same":
            return Response(status_code=204, headers={**hdr, "X-Shot-Sig": str(r["sig"])})
        code = {"minimized": 409, "gone": 404}.get(st, 503)
        msg = r.get("error") or {"minimized": "최소화되어 있어 화면을 딸 수 없습니다", "gone": "창이 닫혔습니다"}.get(st, "캡처 실패")
        return JSONResponse({"ok": False, "status": st, "error": msg}, status_code=code, headers=hdr)

    @app.post("/api/kakao/open")
    def kakao_open(body: KakaoOpenIn):
        """방 이름으로 PC 카카오톡에서 채팅창 열기(검색 → Enter). 메시지 입력·전송 기능은 없다."""
        r = kakao.open(body.name)
        return JSONResponse({**r, "ok": bool(r.get("ok"))}, status_code=200 if r.get("ok") else 409)

    @app.post("/api/kakao/focus")
    def kakao_focus(body: KakaoFocusIn):
        """열려 있는 카톡 채팅창만 PC 화면 앞으로(최소화돼 있으면 복원)."""
        r = kakao.focus(body.id)
        return JSONResponse({**r, "ok": bool(r.get("ok"))}, status_code=200 if r.get("ok") else 409)

    @app.post("/api/kakao/input")
    def kakao_input(body: KakaoInputIn):
        """태블릿 그림 위 한 점을 그 채팅창에 누르기·휠로 보낸다(화면 밖 창도). 글자 입력은 보내지 않는다."""
        r = kakao.control(body.id, body.kind, body.u, body.v, body.n, body.box)
        return JSONResponse({**r, "ok": bool(r.get("ok"))}, status_code=200 if r.get("ok") else 409)

    @app.post("/api/kakao/restore")
    def kakao_restore(request: Request):
        """모든 카톡 창 보이기(비상용): 숨겨 둔 창을 모두 PC 화면에 원래대로. 이 PC(localhost)에서만."""
        if not is_local_request(request):
            return JSONResponse({"ok": False, "error": "이 PC에서만 할 수 있습니다."}, status_code=403)
        return kakao.restore_all("noact")

    @app.post("/api/kakao/keyboard")
    def kakao_keyboard(body: KakaoKeyboardIn):
        """PC 키보드를 그 채팅창에 연결·끊기(창은 화면 밖에 둔 채로). PC에서 다른 창을 누르면 저절로 끊긴다."""
        r = kakao.keyboard(body.id, body.on)
        return JSONResponse({**r, "ok": bool(r.get("ok"))}, status_code=200 if r.get("ok") else 409)

    # ---- 6번 페이지: 펜 패드(와콤 펜 태블릿처럼) ----
    @app.get("/api/pen")
    def pen_status(request: Request):
        return {"ok": True, **pen.status(), "local": is_local_request(request)}

    @app.post("/api/pen/input")
    def pen_input(body: PenIn):
        """태블릿 펜 움직임 묶음을 이 PC의 펜 입력으로 넣는다(켜져 있을 때만). 좌표는 0–1 비율만 받는다."""
        if not pen.on:
            return JSONResponse({"ok": False, "off": True, "error": "펜 입력이 꺼져 있습니다(PC에서 켜 주세요)"}, status_code=403)
        r = pen.feed(body.mon, body.ev)
        return JSONResponse(r, status_code=200 if r.get("ok") else 503)

    @app.get("/api/pen/screen")
    def pen_screen(mon: int = Query(0, ge=0, le=15), w: int = Query(1600, ge=160, le=7680),
                   since: Optional[int] = Query(None, ge=0), q: int = Query(70, ge=30, le=90), fast: bool = False):
        """펜 패드 배경: 고른 모니터 화면(JPEG). 펜 입력이 켜져 있을 때만. 저장·캐시하지 않는다(no-store).
        since가 지금 그림 서명과 같으면 204(그림 없이)."""
        hdr = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        if not pen.on:
            return JSONResponse({"ok": False, "off": True, "error": "펜 입력이 꺼져 있습니다"}, status_code=403, headers=hdr)
        mons = pen.monitors()
        if not mons:
            return JSONResponse({"ok": False, "error": "모니터를 찾지 못했습니다"}, status_code=503, headers=hdr)
        t0 = time.perf_counter()
        r = screen.grab(mons[mon] if mon < len(mons) else mons[0], w, q, fast)
        hdr["Server-Timing"] = f"grab;dur={(time.perf_counter() - t0) * 1000:.0f}"
        if not r.get("ok"):
            return JSONResponse({"ok": False, "error": r.get("error") or "화면을 따지 못했습니다"}, status_code=503, headers=hdr)
        hdr["X-Shot-Sig"] = str(r["sig"])
        if since is not None and since == r["sig"]:
            return Response(status_code=204, headers=hdr)
        return Response(r["data"], media_type=r["ctype"], headers=hdr)

    @app.post("/api/pen/power")
    def pen_power(request: Request, body: PenPowerIn):
        """펜 입력 켜기·끄기. 다른 기기(태블릿)가 스스로 켜지 못하게 이 PC(localhost)에서 연 화면에서만."""
        if not is_local_request(request):
            return JSONResponse({"ok": False, "error": "이 PC에서 연 화면에서만 켜고 끌 수 있습니다."}, status_code=403)
        err = pen.set_on(body.on)
        if err:
            return JSONResponse({"ok": False, "error": err, **pen.status(), "local": True}, status_code=409)
        return {"ok": True, **pen.status(), "local": True}

    home_lock = threading.Lock()

    @app.post("/api/pen/home")
    def pen_home(request: Request, body: PenHomeIn):
        """지금 네트워크를 집으로 등록(add)하거나 등록을 모두 지운다(clear). 이 PC(localhost)에서만.
        설정 파일 pen.home_networks에 공유기 MAC의 해시만 저장한다(MAC·네트워크 이름은 저장하지 않음)."""
        if not is_local_request(request):
            return JSONResponse({"ok": False, "error": "이 PC에서 연 화면에서만 바꿀 수 있습니다."}, status_code=403)
        with home_lock:   # 등록·지우기를 동시에 눌러도 메모리와 파일이 같은 순서로 바뀌게
            r = pen.add_home() if body.action == "add" else pen.clear_home()
            if not r.get("ok"):
                return JSONResponse({"ok": False, "error": r.get("error"), **pen.status(), "local": True}, status_code=409)
            cfg.setdefault("pen", {})["home_networks"] = r["home_networks"]
            saved = _save_config_key(("pen", "home_networks"), r["home_networks"])
        return {"ok": True, "saved": saved, **pen.status(), "local": True}

    def _save_config_key(keys: tuple, value: Any) -> bool:
        """설정 파일의 값 하나만 바꿔 저장한다(다른 값·토큰은 그대로). 경로를 모르면(mock 실행 등) 저장하지 않는다."""
        path = cfg.get("_config_path")
        if not path:
            return False
        import lan
        try:
            p = Path(path)
            data = json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}
            if not isinstance(data, dict):
                raise ValueError("설정 최상위가 객체가 아님")
            node = data
            for k in keys[:-1]:
                if not isinstance(node.get(k), dict):
                    node[k] = {}
                node = node[k]
            node[keys[-1]] = value
            lan._write_json_atomic(p, data)
            return True
        except Exception as e:
            log.warning("설정 저장 실패(%s): %s", path, e)
            return False

    # ---- 고장 점검 ----
    svc = {"sampler": sampler, "audio": audio, "media": media, "pen": pen, "screen": screen, "kakao": kakao,
           "google": google, "recorder": recorder, "quick": quick, "widgets": widgets}
    if mock:
        svc["claude_settings"] = Path("__mock__/settings.json")   # mock은 실제 사용자 설정을 읽지 않는다

    @app.post("/api/selfcheck")
    def run_selfcheck():
        """대시보드가 기대는 기능을 한 번씩 실제로 돌려 보고 결과만 돌려준다(collectors/selfcheck.py)."""
        t0 = time.perf_counter()
        results = selfcheck.run(selfcheck.build(svc))
        counts = {k: sum(1 for r in results if r["status"] == k) for k in ("ok", "warn", "fail", "skip")}
        return {"ok": True, "results": results, "counts": counts,
                "ms": round((time.perf_counter() - t0) * 1000), "at": datetime.now().astimezone().isoformat(timespec="seconds")}

    @app.get("/api/health")
    def health():
        return {"ok": True, "mock": mock, "time": time.time()}

    @app.get("/api/auth")
    def auth(request: Request):
        """토큰 입력 창의 확인용: 이 요청에 토큰이 필요한지, 보낸 토큰이 맞는지(토큰 값은 돌려주지 않음)."""
        return {"ok": True, "token_required": _token_required(request), "token_ok": _token_ok(request)}

    @app.get("/api/pair")
    def pair(request: Request):
        """태블릿 연결용 QR: 현재 LAN 주소 + 토큰을 담은 URL. 이 PC(localhost)에서 연 화면에만 준다.

        토큰이 들어 있으므로 LAN에서 온 요청은 토큰이 맞아도 거부한다(다른 기기로 토큰이 퍼지지 않게).
        """
        if not is_local_request(request):
            return JSONResponse({"ok": False, "error": "이 PC에서 연 화면에서만 볼 수 있습니다."}, status_code=403)
        token = tok["v"]
        if not cfg.get("lan_mode") or not token:
            return JSONResponse({"ok": False, "error": "LAN 모드가 아니라 태블릿 연결 주소가 없습니다."}, status_code=404)
        import lan
        import qr
        ips = [d["ip"] for d in lan.lan_ipv4s() if d["private"] and not d["virtual"]]
        if not ips:
            return JSONResponse({"ok": False, "error": "이 PC의 LAN 주소를 찾지 못했습니다(네트워크 연결 확인)."},
                                status_code=503)
        port = request.url.port or 80
        base = f"http://{ips[0]}:{port}"
        url = f"{base}/?token={quote(token, safe='')}"  # +·&·# 등이 든 토큰도 태블릿에서 그대로 복원되게
        return JSONResponse({"ok": True, "address": base, "url": url, "svg": qr.svg(url),
                             "others": [f"http://{ip}:{port}" for ip in ips[1:]]},
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/token/rotate")
    def token_rotate(request: Request):
        """토큰 재발급(회전). 이 PC(localhost)에서만. 새 토큰은 돌려주지 않는다: 이 PC 화면의 '태블릿 연결' QR로 다시 연결."""
        if not is_local_request(request):
            return JSONResponse({"ok": False, "error": "이 PC에서만 할 수 있습니다."}, status_code=403)
        if not cfg.get("lan_mode"):
            return JSONResponse({"ok": False, "error": "LAN 모드가 아니라 토큰을 쓰지 않습니다."}, status_code=409)
        import lan
        path = cfg.get("_config_path")
        try:
            new, saved = lan.rotate_api_token(cfg, Path(path) if path else None)
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=409)
        tok["v"] = new
        return {"ok": True, "saved": saved}

    def _media_app_icon(m: Optional[dict]) -> None:
        """썸네일이 없을 때 쓸 앱 아이콘: 미디어 세션 앱 이름(예: Chrome)과 같은 이름의 실행 중 프로세스에서."""
        if not m or not m.get("app"):
            return
        exe = str(m["app"]).lower()
        exe = exe if exe.endswith(".exe") else exe + ".exe"
        row = next((r for r in sampler.rows() if (r.get("name") or "").lower() == exe), None)
        m["app_icon"] = icons.lookup(row["name"], row["pid"]) if row else None

    def _with_icons(items: Optional[list]) -> Optional[list]:
        for it in items or []:
            it["icon"] = icons.lookup(it.get("name"), it.get("pid"))
        return items

    @app.get("/api/state")
    def state(request: Request, proc_sort: str = "load", proc_group: bool = True,
              proc_limit: int = Query(12, ge=1, le=80)):
        errors: dict[str, str] = {}
        snap = _safe(sampler.snapshot, errors, "system") or {}
        errors.update(snap.pop("errors", {}) or {})
        procs_view = _safe(lambda: _with_icons(sampler.process_view(proc_sort, proc_group, proc_limit)), errors, "processes")
        tops = _safe(lambda: top_apps(sampler.rows(), [g.get("luid") for g in snap.get("gpu") or []]), errors, "top_apps") or {}
        for v in [tops.get("cpu"), tops.get("ram"), *(tops.get("gpu") or {}).values()]:
            _with_icons(v)
        media_st = _safe(media.state, errors, "media")
        _safe(lambda: _media_app_icon(media_st), errors, "media_icon")
        now = datetime.now().astimezone()
        return {
            "ok": True,
            "mock": mock,
            "lan_mode": bool(cfg.get("lan_mode")),
            "token_required": _token_required(request),
            "token_ok": _token_ok(request),
            "poll_interval_ms": cfg.get("poll_interval_ms", 1500),
            "server_time": now.isoformat(timespec="seconds"),
            "cpu": snap.get("cpu"),
            "gpu": snap.get("gpu") or [],
            "ram": snap.get("ram"),
            "battery": snap.get("battery"),
            "io": snap.get("io"),
            "disk": snap.get("disk"),
            "disks": snap.get("disks") or [],
            "net": snap.get("net"),
            "processes": procs_view if procs_view is not None else (snap.get("processes") or []),
            "process_sort": proc_sort if proc_sort in SORT_KEYS else "load",
            "process_group": proc_group,
            "process_count": snap.get("process_count"),
            "top_apps": tops,
            "memory_source": snap.get("memory_source"),
            "alerts": snap.get("alerts") or [],
            "history": snap.get("history") or {},
            "sampled_at": snap.get("sampled_at"),
            **_audio_parts(errors),
            "media": media_st,
            "quick_actions": _quick_list(),
            "ai_usage": _safe(ai.get, errors, "ai_usage"),
            "ai_providers": _safe(providers.get, errors, "ai_providers") or [],
            "ai_widget": _safe(ai_widget.get, errors, "ai_widget"),
            "widgets": _safe(widgets.get, errors, "widgets") or {"weather": None, "calendar": None},
            "errors": errors,
        }

    @app.post("/api/volume")
    def set_volume(body: VolumeIn):
        st = audio.set_level(body.level)
        return JSONResponse({"ok": st["available"], **st}, status_code=200 if st["available"] else 503)

    @app.post("/api/mute")
    def set_mute(body: Optional[MuteIn] = None):
        st = audio.set_mute(body.muted if body else None)
        return JSONResponse({"ok": st["available"], **st}, status_code=200 if st["available"] else 503)

    @app.post("/api/mic/mute")
    def mic_mute(body: Optional[MuteIn] = None):
        return _reply(audio.set_mic_mute(body.muted if body else None))

    @app.post("/api/audio/output")
    def audio_output(body: OutputIn):
        return _reply(audio.set_output(body.id))

    @app.post("/api/media")
    def media_cmd(body: MediaIn):
        r = media.command(body.action)
        return JSONResponse(r, status_code=200 if r.get("ok") else 503)

    @app.get("/api/media/thumbnail")
    def media_thumbnail(v: Optional[str] = Query(None, max_length=40)):
        """지금 재생 중인 곡의 앨범 커버(Windows 미디어 세션 썸네일). ?v=는 /api/state의 media.thumb.
        v가 지금 커버와 다르면 404: 곡이 바뀌는 순간 다른 그림이 옛 버전 주소로 브라우저에 캐시되지 않게."""
        t = _safe(media.thumbnail, {}, "thumbnail")
        if not t or (v is not None and v != thumb_version(t[0])):
            return JSONResponse({"ok": False, "error": "썸네일 없음"}, status_code=404)
        data, ctype = t
        ctype = ctype if ctype in THUMB_TYPES else "image/png"
        return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=3600",
                                                         "X-Content-Type-Options": "nosniff"})

    @app.get("/api/icon/{key}")
    def app_icon(key: str):
        """프로세스 실행 파일에서 뽑은 아이콘 PNG. 키는 /api/state가 준 값만(이름 해시 12자리)."""
        png = icons.get_png(key) if ICON_KEY_RE.match(key) else None
        if not png:
            return JSONResponse({"ok": False, "error": "아이콘 없음"}, status_code=404)
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400",
                                                              "X-Content-Type-Options": "nosniff"})

    @app.post("/api/quick/{item_id}")
    def quick_action(item_id: str):
        """config.json quick_actions에 등록된 항목 id만 받는다(명령어·경로는 받지 않음)."""
        r = quick.run(item_id)
        return JSONResponse({k: v for k, v in r.items() if k != "status"}, status_code=r.get("status", 200))

    # ---- 되돌릴 수 없는 동작(전원 끄기) 카운트다운: 태블릿·PC에서 취소 ----
    @app.get("/api/power")
    def power_status():
        """걸려 있는 카운트다운(없으면 pending false). 동작 이름과 남은 초만."""
        return {"ok": True, **power.status()}

    @app.post("/api/power/cancel")
    def power_cancel(request: Request):
        """취소: LAN에서는 토큰이 필요하다(미들웨어). 이 PC 화면에서도 된다."""
        ok = power.cancel("pc" if is_local_request(request) else "tablet")
        return JSONResponse({"ok": ok, **({} if ok else {"error": "취소할 동작이 없습니다(이미 실행됐거나 취소됨)"}),
                             **power.status()}, status_code=200 if ok else 409)

    # ---- 버튼 페이지(스트림덱처럼) ----
    deck_lock = threading.Lock()

    def _deck_view(local: bool) -> dict:
        v = deck.view(local)
        by_id = {b["id"]: b for p in deck.snapshot() for b in p["buttons"]}
        for p in v["pages"]:
            for b in p["buttons"]:
                src = deck.icon_source(by_id[b["id"]]) if b["id"] in by_id else None
                key = icons.lookup(src[0], src[1]) if src and src[1] else None
                b["app_icon"] = key
                if src and src[1] and not key:
                    b["icon_wait"] = True   # 아이콘을 뽑는 중: 화면이 잠시 뒤 한 번 더 묻는다
        return v

    @app.get("/api/deck")
    def deck_get(request: Request):
        """버튼 목록. 단계(경로·URL·단축키·글자)는 이 PC(localhost)에서 연 화면에만 보낸다."""
        local = is_local_request(request)
        return {"ok": True, "local": local, **_deck_view(local)}

    @app.post("/api/deck/run/{button_id}")
    def deck_run(button_id: str):
        """버튼 id만 받는다(명령어·경로·키는 받지 않음)."""
        r = deck.run(button_id[:16])
        return JSONResponse({k: v for k, v in r.items() if k != "status"}, status_code=r.get("status", 200))

    @app.post("/api/deck/save")
    def deck_save(request: Request, body: DeckIn):
        """버튼 만들기·고치기·지우기(페이지 전체를 받아 검사 후 저장). 이 PC(localhost)에서 연 화면에서만."""
        if not is_local_request(request):
            return JSONResponse({"ok": False, "error": "버튼은 이 PC에서 연 화면에서만 고칠 수 있습니다."}, status_code=403)
        with deck_lock:   # 두 창에서 동시에 저장해도 메모리와 파일이 같은 순서로 바뀌게
            ok, errors = deck.replace(body.pages)
            if not ok:
                return JSONResponse({"ok": False, "error": errors[0], "errors": errors[:10]}, status_code=400)
            pages = deck.snapshot()
            cfg.setdefault("deck", {})["pages"] = pages
            saved = _save_config_key(("deck", "pages"), pages)
        return {"ok": True, "saved": saved, "local": True, **_deck_view(True)}

    @app.get("/api/breakdown/{kind}")
    def resource_breakdown(kind: str, group: bool = True, gpu: Optional[str] = None,
                           limit: int = Query(150, ge=1, le=500)):
        """리소스별 전체 프로세스 내림차순. 모달이 열려 있을 때만 폴링된다."""
        if kind not in ("cpu", "gpu", "ram"):
            return JSONResponse({"ok": False, "error": "kind는 cpu, gpu, ram 중 하나"}, status_code=400)
        try:
            return {"ok": True, **sampler.breakdown(kind, group=group, gpu=gpu, limit=limit)}
        except Exception as e:
            log.exception("breakdown %s failed", kind)
            return {"ok": False, "kind": kind, "rows": [], "rest": {"count": 0, "value": 0}, "history": [],
                    "error": f"{type(e).__name__}: {e}"}

    @app.get("/api/process/{pid}")
    def process_detail(pid: int):
        d = procs.details(pid)
        if d is None:
            return JSONResponse({"ok": False, "error": f"PID {pid} 없음"}, status_code=404)
        row = next((r for r in sampler.rows() if r["pid"] == pid), None) or {}
        d["cpu"] = row.get("cpu", d.get("cpu"))
        d["mem_mb"] = row.get("mem_mb", d.get("mem_mb"))  # 개인 작업 집합(작업 관리자 '메모리' 열)
        for k in ("gpu", "vram_mb", "disk_bps", "score", "badges"):
            if k in row:
                d[k] = row[k]
        d["history"] = sampler.process_history(pid)
        return {"ok": True, **d}

    @app.post("/api/process/kill")
    def process_kill(body: KillIn):
        try:
            res = procs.kill(body.pid, body.name, body.confirm)
        except KillResult as e:
            return JSONResponse(e.body, status_code=e.status)
        sampler.request_refresh(drop_pid=body.pid if res.get("terminated") else None)  # 목록 즉시 갱신
        return res

    # ---- 정적 파일 ----
    @app.get("/", include_in_schema=False)
    def index():
        f = STATIC_DIR / "index.html"
        if not f.exists():
            return JSONResponse({"ok": False, "error": "static/index.html 없음"}, status_code=404)
        return FileResponse(f, headers={"Cache-Control": "no-cache"})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app


# ---------------- 종료 처리: 어떻게 꺼지든 숨긴 카톡 창을 되돌린다 ----------------
CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT = 2, 5, 6
_EXIT_GUARD_REFS: list = []   # ctypes 콜백이 가비지 수집되지 않게


def make_exit_guard(cleanup: Callable[[], Any], wait_s: float = 4.5, on_interrupt: Optional[Callable[[], Any]] = None):
    """(run_once, on_console)를 만든다. run_once는 cleanup을 한 번만 돌린다(atexit·콘솔 처리기가 겹쳐도).
    on_console(ctrl)은 Windows 콘솔 처리기: 콘솔 닫기면 cleanup을 끝까지(최대 wait_s초) 돌리고 True.
    로그오프·종료 이벤트도 받게 해 두었지만 user32를 쓰는 프로세스에는 Windows가 보내지 않는다(그때는 카톡도 함께 꺼진다).
    Ctrl+C·Ctrl+Break는 on_interrupt(빨리 끝나는 것만: 전원 끄기 취소)를 바로 부르고 False(다음 처리기 → uvicorn의 정상 종료 → lifespan이 정리).
    uvicorn은 열린 연결을 기다린 뒤에 lifespan을 정리하므로, 그 사이 카운트다운이 끝나지 않게 먼저 취소한다."""
    lock = threading.Lock()
    done: list = []

    def run_once() -> None:
        with lock:
            if done:
                return
            done.append(1)
        try:
            cleanup()
        except Exception as e:
            log.warning("종료 정리 실패: %s", e)

    def on_console(ctrl: int) -> bool:
        if ctrl not in (CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT):
            if on_interrupt is not None:
                try:
                    on_interrupt()
                except Exception as e:
                    log.warning("Ctrl+C 처리 실패: %s", e)
            return False
        # 콘솔 닫기는 처리기가 돌아오면(또는 5초 뒤) Windows가 프로세스를 끝낸다: 그 전에 정리를 마친다
        t = threading.Thread(target=run_once, name="exit-guard", daemon=True)
        t.start()
        t.join(wait_s)
        return True

    return run_once, on_console


def install_exit_guards(cleanup: Callable[[], Any], on_interrupt: Optional[Callable[[], Any]] = None) -> None:
    """정상 종료·예외로 인한 종료(atexit)와 콘솔 창 닫기(SetConsoleCtrlHandler)에서 cleanup을 부른다.
    강제 종료(작업 관리자 '작업 끝내기'·TerminateProcess)는 잡을 수 없다: 다음 서버 시작 때 복구한다."""
    import atexit
    import sys as _sys
    run_once, on_console = make_exit_guard(cleanup, on_interrupt=on_interrupt)
    atexit.register(run_once)
    if _sys.platform == "win32":
        import ctypes
        handler_t = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
        cb = handler_t(lambda ctrl: 1 if on_console(int(ctrl)) else 0)
        if ctypes.windll.kernel32.SetConsoleCtrlHandler(cb, True):
            _EXIT_GUARD_REFS.append(cb)


def _post_local(port: int, path: str, timeout: float = 15.0) -> Optional[dict]:
    """이 PC에서 돌고 있는 서버에 POST(localhost 전용 기능). 서버가 꺼져 있으면 None. 프록시는 쓰지 않는다.
    연결부터 따로 해 본다: 연결이 안 되면 서버 없음(None), 연결은 됐는데 답이 늦으면 서버가 바쁜 것(오류)."""
    import socket
    import urllib.error
    import urllib.request
    try:   # Windows는 닫힌 포트에도 2초쯤 다시 시도한 뒤 거부한다
        socket.create_connection(("127.0.0.1", port), timeout=5.0).close()
    except ConnectionRefusedError:
        return None   # 듣는 서버가 없다
    except TimeoutError:
        return {"ok": False, "error": "서버에 연결하지 못했습니다(5초) · 잠시 후 다시 실행하세요"}
    except OSError:
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"", method="POST")
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return {"ok": False, **json.loads(e.read() or b"{}")}
        except ValueError:
            return {"ok": False, "error": f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, ConnectionRefusedError):
            return None   # 방금 꺼졌다
        return {"ok": False, "error": f"서버가 {int(timeout)}초 안에 답하지 않았습니다 · 잠시 후 다시 실행하세요"
                if isinstance(reason, TimeoutError) else f"서버에 보내지 못했습니다: {reason}"}


def _port_listening(port: int) -> bool:
    """이 PC의 어느 주소에서든 port를 듣고 있는 프로그램이 있는지(--host로 LAN IP만 연 서버 포함)."""
    try:
        import psutil
        return any(c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port
                   for c in psutil.net_connections(kind="tcp"))
    except Exception:
        return False


_BUSY_PORT = ("포트 {port}에서 다른 프로그램(또는 --host로 LAN 주소만 연 서버)이 듣고 있어 이 PC(127.0.0.1)에서 닿지 않습니다. "
              "이 명령에 서버와 같은 --port를 주었는지 확인하고, --host로 LAN 주소만 열었다면 서버를 기본 주소로 다시 켠 뒤 실행하세요.")


def show_kakao_windows(cfg: dict, port: int) -> int:
    """'모든 카톡 창 보이기' 명령: 서버가 켜져 있으면 서버에 맡기고(감시가 다시 숨기지 않게), 꺼져 있으면 직접 되돌린다."""
    r = _post_local(port, "/api/kakao/restore")
    via, later = "실행 중인 서버", "카톡이 다시 응답하면 서버가 되돌립니다"
    if r is None and _port_listening(port):
        print("카톡 창을 되돌리지 않았습니다: " + _BUSY_PORT.format(port=port), flush=True)
        return 1   # 실행 중인 서버와 이 명령이 같은 창·기록 파일을 동시에 건드리지 않게
    if r is None:
        via, later = "이 명령(서버 꺼짐)", "카톡이 응답할 때 이 명령을 다시 실행하거나 서버를 켜면 되돌립니다"
        data_dir = resolve_data_dir(cfg.get("data_dir"), BASE_DIR)
        k = KakaoService(cfg.get("kakao") or {}, parked_path=data_dir / "kakao_parked.json")
        r = k.recover("noact")   # 기록 파일의 창(최소화된 채 숨김 스타일이 남은 창 포함)과 기록 없는 숨긴 창
    if not r.get("ok") and "left" not in r:
        print(f"카톡 창을 되돌리지 못했습니다: {r.get('error') or '알 수 없는 오류'}", flush=True)
        return 1
    print(f"[{via}] 숨겨 둔 카톡 창 {r.get('restored', 0)}개를 PC 화면에 보이게 했습니다."
          + (f" 응답하지 않는 창 {r['left']}개는 {later}." if r.get("left") else ""), flush=True)
    return 0 if r.get("ok") else 1


def rotate_token_command(cfg: dict, config_path: Path, port: int) -> int:
    """토큰 재발급 명령: 서버가 켜져 있으면 서버에서 바로 바꾸고(예전 토큰이 곧바로 막힘), 꺼져 있으면 설정 파일만 바꾼다.
    새 토큰 값은 화면에 출력하지 않는다."""
    import lan
    r = _post_local(port, "/api/token/rotate")
    if r is None and _port_listening(port):
        print("토큰을 바꾸지 않았습니다: " + _BUSY_PORT.format(port=port), flush=True)
        return 1   # 파일만 바꾸면 실행 중인 서버는 예전 토큰을 계속 받아 준다
    if r is None:
        try:
            _, saved = lan.rotate_api_token(cfg, config_path)
        except ValueError as e:
            print(f"토큰을 바꾸지 못했습니다: {e}", flush=True)
            return 1
        if not saved:
            print("토큰을 설정 파일에 저장하지 못했습니다.", flush=True)
            return 1
        print(f"새 토큰을 {config_path.name}에 저장했습니다(서버 꺼짐: 다음에 켤 때부터 적용).", flush=True)
    elif not r.get("ok"):
        print(f"토큰을 바꾸지 못했습니다: {r.get('error') or '알 수 없는 오류'}", flush=True)
        return 1
    else:
        print("실행 중인 서버의 토큰을 바꿨습니다. 예전 토큰을 가진 기기는 이제 조작할 수 없습니다."
              + ("" if r.get("saved") else " (파일 저장 실패: 서버를 다시 켜면 예전 토큰으로 돌아갑니다)"), flush=True)
    print(f"태블릿은 PC에서 http://localhost:{port} 을 열고 위쪽 '태블릿 연결' QR을 다시 찍으세요.", flush=True)
    return 0


def main():
    ap = argparse.ArgumentParser(description="desk-dashboard server")
    ap.add_argument("--mock", action="store_true", help="가짜 데이터로 실행")
    ap.add_argument("--lan", action="store_true", help="LAN 모드 강제(0.0.0.0 바인딩 + 토큰 필수)")
    ap.add_argument("--local", action="store_true", help="LAN 모드 끄기(127.0.0.1 전용, USB adb reverse용)")
    ap.add_argument("--no-firewall-check", action="store_true", help="시작 시 방화벽/네트워크 프로필 점검 생략")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--config")
    ap.add_argument("--google-login", action="store_true",
                    help="구글 로그인 1회(브라우저) → secrets/token.json 저장 후 종료. secrets/credentials.json 필요")
    ap.add_argument("--rotate-token", action="store_true",
                    help="LAN 토큰 재발급(예전 토큰은 바로 막힘). 새 토큰은 출력하지 않음: PC에서 localhost의 '태블릿 연결' QR로 다시 연결")
    ap.add_argument("--show-kakao", action="store_true",
                    help="숨겨 둔 카톡 창을 모두 PC 화면에 보이게 하고 종료(서버가 켜져 있으면 서버에 맡김)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Windows Proactor 루프가 클라이언트가 먼저 끊은 연결을 정리할 때 내는 무해한 WinError 10022 로그를 숨긴다.
    logging.getLogger("asyncio").addFilter(lambda r: "_call_connection_lost" not in r.getMessage())

    import lan

    load_dotenv(BASE_DIR / ".env")  # 날씨 키 등 비밀값(git 제외)
    config_path = Path(args.config or os.environ.get("DASHBOARD_CONFIG") or CONFIG_PATH)
    if config_path == CONFIG_PATH:
        lan.ensure_config_file(CONFIG_PATH, EXAMPLE_CONFIG_PATH)
    cfg = load_config(config_path)
    if args.google_login:
        from collectors.google_workspace import login
        try:
            path = login(BASE_DIR, cfg.get("google"))
        except (FileNotFoundError, RuntimeError) as e:
            print(f"구글 로그인 실패: {e}", flush=True)
            raise SystemExit(1)
        print(f"구글 로그인 완료: {path} 에 저장했습니다(이 파일은 git에 올라가지 않습니다). 이제 서버를 실행하세요.", flush=True)
        return
    if args.show_kakao:
        raise SystemExit(show_kakao_windows(cfg, args.port or int(cfg["port"])))
    if args.rotate_token:
        raise SystemExit(rotate_token_command(cfg, config_path, args.port or int(cfg["port"])))
    if args.mock:
        cfg["mock"] = True
    if args.lan:
        cfg["lan_mode"] = True
    if args.local:
        cfg["lan_mode"] = False
    if not cfg.get("mock"):
        cfg["_config_path"] = str(config_path)   # 화면에서 바꾼 설정(집 네트워크 등)을 저장할 곳. mock은 저장 안 함
    new_token = lan.ensure_api_token(cfg, config_path)  # LAN 모드 + 토큰 없음 → 생성 후 config.json에 저장
    host = args.host or (cfg["lan_host"] if cfg.get("lan_mode") else cfg["host"])
    port = args.port or int(cfg["port"])
    app = create_app(cfg)
    def _exit_cleanup() -> None:   # 콘솔 닫기·예외 종료(Ctrl+C는 lifespan이): 걸린 전원 끄기를 먼저 취소, 그다음 숨긴 카톡 창
        app.state.power.close("server")
        app.state.kakao.close()
    install_exit_guards(_exit_cleanup, on_interrupt=lambda: app.state.power.close("server"))

    import uvicorn
    print(lan.startup_banner(host, port, cfg, config_path, bool(new_token),
                             check_firewall=not args.no_firewall_check), flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
