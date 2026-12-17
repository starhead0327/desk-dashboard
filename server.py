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
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from collectors.ai_usage import AiUsageService
from collectors.process_rank import SORT_KEYS
from collectors.system_stats import MockProcessStore, SystemSampler
from controllers.process_control import KillResult, ProcessController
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
    "ai_usage": {"adapter": "file", "path": "ai_usage.json", "fallback_to_sample": True, "stale_after_minutes": 120},
}

TRUTHY = {"1", "true", "yes", "on"}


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
        cfg["api_token"] = secrets.token_urlsafe(18)
        log.warning("LAN 모드인데 api_token이 비어 있어 임시 토큰을 생성했습니다: %s", cfg["api_token"])
    token: str = cfg.get("api_token") or ""

    store = MockProcessStore() if mock else None
    procs = ProcessController(cfg["process"].get("kill_blocklist"), mock_store=store)
    sampler = SystemSampler(cfg, mock=mock, mock_store=store, protect_fn=procs.block_reason)
    audio = AudioController(mock=mock, nircmd_path=cfg["audio"].get("nircmd_path"))
    ai = AiUsageService(cfg.get("ai_usage", {}), BASE_DIR, mock=mock)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sampler.start()
        log.info("desk-dashboard 시작 (mock=%s, lan_mode=%s)", mock, cfg.get("lan_mode"))
        yield
        sampler.stop()
        audio.close()

    app = FastAPI(title="desk-dashboard", lifespan=lifespan)
    app.state.cfg, app.state.sampler, app.state.audio, app.state.ai, app.state.procs = cfg, sampler, audio, ai, procs
    app.state.mock_store = store

    # ---- LAN 모드: 모든 변경 요청에 토큰 요구 ----
    @app.middleware("http")
    async def token_guard(request: Request, call_next):
        if cfg.get("lan_mode") and request.method not in ("GET", "HEAD", "OPTIONS"):
            given = request.headers.get("x-api-token", "")
            if not (token and hmac.compare_digest(given.encode(), token.encode())):
                return JSONResponse({"ok": False, "error": "API 토큰이 없거나 틀렸습니다(X-API-Token)."}, status_code=401)
        return await call_next(request)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status_code=503)

    # ---- API ----
    @app.get("/api/health")
    def health():
        return {"ok": True, "mock": mock, "time": time.time()}

    @app.get("/api/state")
    def state(proc_sort: str = "load", proc_group: bool = True, proc_limit: int = Query(12, ge=1, le=80)):
        errors: dict[str, str] = {}
        snap = _safe(sampler.snapshot, errors, "system") or {}
        errors.update(snap.pop("errors", {}) or {})
        procs_view = _safe(lambda: sampler.process_view(proc_sort, proc_group, proc_limit), errors, "processes")
        now = datetime.now().astimezone()
        return {
            "ok": True,
            "mock": mock,
            "lan_mode": bool(cfg.get("lan_mode")),
            "poll_interval_ms": cfg.get("poll_interval_ms", 1500),
            "server_time": now.isoformat(timespec="seconds"),
            "cpu": snap.get("cpu"),
            "gpu": snap.get("gpu") or [],
            "ram": snap.get("ram"),
            "battery": snap.get("battery"),
            "io": snap.get("io"),
            "disk": snap.get("disk"),
            "processes": procs_view if procs_view is not None else (snap.get("processes") or []),
            "process_sort": proc_sort if proc_sort in SORT_KEYS else "load",
            "process_group": proc_group,
            "process_count": snap.get("process_count"),
            "memory_source": snap.get("memory_source"),
            "alerts": snap.get("alerts") or [],
            "history": snap.get("history") or {},
            "sampled_at": snap.get("sampled_at"),
            "volume": _safe(audio.get_state, errors, "volume"),
            "ai_usage": _safe(ai.get, errors, "ai_usage"),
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


def main():
    ap = argparse.ArgumentParser(description="desk-dashboard server")
    ap.add_argument("--mock", action="store_true", help="가짜 데이터로 실행")
    ap.add_argument("--lan", action="store_true", help="LAN 모드 강제(0.0.0.0 바인딩 + 토큰 필수)")
    ap.add_argument("--local", action="store_true", help="LAN 모드 끄기(127.0.0.1 전용, USB adb reverse용)")
    ap.add_argument("--no-firewall-check", action="store_true", help="시작 시 방화벽/네트워크 프로필 점검 생략")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--config")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Windows Proactor 루프가 클라이언트가 먼저 끊은 연결을 정리할 때 내는 무해한 WinError 10022 로그를 숨긴다.
    logging.getLogger("asyncio").addFilter(lambda r: "_call_connection_lost" not in r.getMessage())

    import lan

    config_path = Path(args.config or os.environ.get("DASHBOARD_CONFIG") or CONFIG_PATH)
    if config_path == CONFIG_PATH:
        lan.ensure_config_file(CONFIG_PATH, EXAMPLE_CONFIG_PATH)
    cfg = load_config(config_path)
    if args.mock:
        cfg["mock"] = True
    if args.lan:
        cfg["lan_mode"] = True
    if args.local:
        cfg["lan_mode"] = False
    new_token = lan.ensure_api_token(cfg, config_path)  # LAN 모드 + 토큰 없음 → 생성 후 config.json에 저장
    host = args.host or (cfg["lan_host"] if cfg.get("lan_mode") else cfg["host"])
    port = args.port or int(cfg["port"])
    app = create_app(cfg)

    import uvicorn
    print(lan.startup_banner(host, port, cfg, config_path, bool(new_token),
                             check_firewall=not args.no_firewall_check), flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
