"""CPU/GPU/RAM/온도/프로세스 수집기.

무거운 조회(nvidia-smi, WMI, 성능 카운터, 프로세스 순회)는 백그라운드 스레드(SystemSampler)가
주기적으로 수행하고, API는 최신 스냅샷만 읽는다. 어떤 수집기가 실패해도 해당 값만 null이 된다.
"""
from __future__ import annotations

import copy
import logging
import math
import random
import sys
import threading
import time
from typing import Any, Callable, Optional

import psutil

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"


def _r(v: Any, n: int = 1) -> Optional[float]:
    try:
        f = float(v)
        return round(f, n) if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


# ============================================================
# CPU 이름
# ============================================================
def cpu_name() -> Optional[str]:
    if IS_WINDOWS:
        try:
            import winreg  # 읽기 전용 조회
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except Exception:
            pass
    try:
        import platform
        return platform.processor() or None
    except Exception:
        return None


# ============================================================
# 온도 / GPU (2단계에서 구현)
# ============================================================
class TemperatureProvider:
    def __init__(self, retry_s: float = 30):
        self.retry_s = retry_s

    def read(self) -> dict:
        return {"cpu": None, "gpu": {}, "source": None, "error": "미구현"}


class GpuCollector:
    def __init__(self, cfg: dict):
        self.cfg = cfg or {}

    def read(self, temps: Optional[dict] = None) -> list[dict]:
        return []


# ============================================================
# 프로세스 샘플러
# ============================================================
class ProcessSampler:
    """psutil.Process 객체를 유지해 cpu_percent(interval=None)가 직전 샘플 대비 값을 내게 한다."""

    def __init__(self):
        self._procs: dict[int, psutil.Process] = {}
        self._ncpu = psutil.cpu_count() or 1

    def sample(self) -> list[dict]:
        seen: dict[int, psutil.Process] = {}
        rows = []
        for p in psutil.process_iter(["name"]):
            pid = p.pid
            if pid == 0:  # System Idle Process
                continue
            proc = self._procs.get(pid, p)
            seen[pid] = proc
            try:
                cpu = proc.cpu_percent(None) / self._ncpu  # 작업 관리자처럼 전체 코어 기준 %
                mem = proc.memory_info().rss / 2**20
                name = p.info.get("name") or proc.name()
            except (psutil.Error, OSError):
                continue
            rows.append({"pid": pid, "name": name, "cpu": round(cpu, 1), "mem_mb": round(mem, 1)})
        self._procs = seen
        rows.sort(key=lambda r: (r["cpu"], r["mem_mb"]), reverse=True)
        return rows


# ============================================================
# 실제 수집
# ============================================================
def read_cpu(temps: dict) -> dict:
    freq = None
    try:
        f = psutil.cpu_freq()
        freq = _r(f.current, 0) if f else None
    except Exception:
        pass
    return {
        "name": cpu_name(),
        "usage": _r(psutil.cpu_percent(None)),
        "per_core": [_r(v) for v in psutil.cpu_percent(None, percpu=True)],
        "cores": psutil.cpu_count(logical=False),
        "threads": psutil.cpu_count(),
        "freq_mhz": freq,
        "temp": _r(temps.get("cpu")),
        "temp_source": temps.get("source"),
    }


def read_ram() -> dict:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    gb = 2**30
    return {
        "total_gb": _r(vm.total / gb, 1), "used_gb": _r((vm.total - vm.available) / gb, 1),
        "available_gb": _r(vm.available / gb, 1), "usage": _r(vm.percent),
        "swap_total_gb": _r(sw.total / gb, 1), "swap_used_gb": _r(sw.used / gb, 1), "swap_usage": _r(sw.percent),
    }


def read_battery() -> Optional[dict]:
    try:
        b = psutil.sensors_battery()
    except Exception:
        return None
    if b is None:
        return None
    return {"percent": _r(b.percent, 0), "plugged": b.power_plugged}


# ============================================================
# Mock
# ============================================================
class MockProcessStore:
    """mock 모드용 가짜 프로세스 목록. 종료하면 목록에서 사라진다."""

    BASE = [
        ("chrome.exe", 1200), ("Code.exe", 900), ("python.exe", 180), ("Discord.exe", 420),
        ("notepad.exe", 25), ("Spotify.exe", 310), ("svchost.exe", 60), ("explorer.exe", 150),
        ("dwm.exe", 110), ("MsMpEng.exe", 230), ("steam.exe", 260), ("lsass.exe", 30),
    ]

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._items = {
                1000 + i * 4: {"pid": 1000 + i * 4, "name": n, "mem_mb": float(m), "status": "running",
                               "exe": f"C:\\Mock\\{n}", "username": "mock", "threads": 8 + i,
                               "ppid": 900, "started_at": "2026-01-01T09:00:00", "cmdline": f"C:\\Mock\\{n}"}
                for i, (n, m) in enumerate(self.BASE)
            }

    def get(self, pid: int) -> Optional[dict]:
        with self._lock:
            p = self._items.get(pid)
            return dict(p) if p else None

    def remove(self, pid: int) -> None:
        with self._lock:
            self._items.pop(pid, None)

    def rows(self) -> list[dict]:
        t = time.time()
        with self._lock:
            items = list(self._items.values())
        rows = []
        for i, p in enumerate(items):
            cpu = max(0.0, 6 * math.sin(t / 7 + i) + 4 - i * 0.4)
            rows.append({"pid": p["pid"], "name": p["name"], "cpu": round(cpu, 1),
                         "mem_mb": round(p["mem_mb"] * (1 + 0.05 * math.sin(t / 11 + i)), 1)})
        rows.sort(key=lambda r: (r["cpu"], r["mem_mb"]), reverse=True)
        return rows


def mock_snapshot(store: MockProcessStore) -> dict:
    t = time.time()
    wave = lambda period, lo, hi, ph=0.0: round(lo + (hi - lo) * (0.5 + 0.5 * math.sin(t / period + ph)), 1)
    per_core = [round(max(0, min(100, wave(9, 5, 70, i) + random.uniform(-3, 3))), 1) for i in range(16)]
    return {
        "cpu": {"name": "Mock CPU 8C/16T", "usage": round(sum(per_core) / 16, 1), "per_core": per_core,
                "cores": 8, "threads": 16, "freq_mhz": wave(13, 2800, 4900), "temp": wave(17, 45, 78),
                "temp_source": "mock"},
        "gpu": [
            {"vendor": "nvidia", "name": "Mock RTX GPU", "usage": wave(11, 2, 65), "temp": wave(19, 40, 70),
             "mem_used_mb": wave(23, 800, 5200, 1), "mem_total_mb": 8192.0, "power_w": wave(11, 8, 90),
             "fan_pct": None, "clock_mhz": wave(11, 300, 2400), "source": "mock"},
            {"vendor": "amd", "name": "Mock iGPU", "usage": wave(7, 0, 25), "temp": None, "mem_used_mb": None,
             "mem_total_mb": None, "power_w": None, "fan_pct": None, "clock_mhz": None, "source": "mock"},
        ],
        "ram": {"total_gb": 32.0, "used_gb": (used := wave(29, 11, 19)), "available_gb": round(32 - used, 1),
                "usage": round(used / 32 * 100, 1),
                "swap_total_gb": 4.0, "swap_used_gb": 0.3, "swap_usage": 7.5},
        "battery": {"percent": 87.0, "plugged": True},
        "processes": store.rows(),
    }


# ============================================================
# 백그라운드 샘플러
# ============================================================
class SystemSampler:
    def __init__(self, cfg: dict, mock: bool = False, mock_store: Optional[MockProcessStore] = None,
                 protect_fn: Optional[Callable[[int, str], Optional[str]]] = None):
        self.cfg = cfg or {}
        s = self.cfg.get("sampler", {})
        self.fast_s = float(s.get("fast_interval_s", 1.0))
        self.slow_s = float(s.get("slow_interval_s", 3.0))
        self.top_n = int(self.cfg.get("process", {}).get("top_n", 8))
        self.mock = mock
        self.mock_store = mock_store or MockProcessStore()
        self.protect_fn = protect_fn
        self._snap: dict = {}
        self._errors: dict[str, str] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._temps = {"cpu": None, "gpu": {}, "source": None}
        self._gpus: list[dict] = []
        self._next_slow = 0.0
        self._proc_sampler: Optional[ProcessSampler] = None
        self._temp_provider: Optional[TemperatureProvider] = None
        self._gpu_collector: Optional[GpuCollector] = None

    # ---- 수명 ----
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sampler", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        try:
            import pythoncom  # WMI/COM은 스레드별 초기화 필요
            pythoncom.CoInitialize()
        except Exception:
            pass
        while not self._stop.is_set():
            self.sample_once()
            self._stop.wait(self.fast_s)

    # ---- 샘플 ----
    def _guard(self, key: str, fn: Callable, default=None):
        try:
            v = fn()
            self._errors.pop(key, None)
            return v
        except Exception as e:
            log.debug("collector %s failed: %s", key, e, exc_info=True)
            self._errors[key] = f"{type(e).__name__}: {e}"
            return default

    def sample_once(self):
        if self.mock:
            snap = mock_snapshot(self.mock_store)
        else:
            if self._proc_sampler is None:
                self._proc_sampler = ProcessSampler()
                self._temp_provider = TemperatureProvider(self.cfg.get("sampler", {}).get("temp_retry_s", 30))
                self._gpu_collector = GpuCollector(self.cfg.get("gpu", {}))
            now = time.monotonic()
            if now >= self._next_slow:
                self._next_slow = now + self.slow_s
                self._temps = self._guard("temps", self._temp_provider.read, {"cpu": None, "gpu": {}, "source": None}) or {}
                if self._temps.get("error"):
                    self._errors["temps"] = self._temps["error"]
                self._gpus = self._guard("gpu", lambda: self._gpu_collector.read(self._temps), []) or []
            snap = {
                "cpu": self._guard("cpu", lambda: read_cpu(self._temps)),
                "gpu": self._gpus,
                "ram": self._guard("ram", read_ram),
                "battery": self._guard("battery", read_battery),
                "processes": self._guard("processes", self._proc_sampler.sample, []) or [],
            }
        procs = snap.get("processes") or []
        snap["process_count"] = len(procs)
        top = procs[: self.top_n]
        if self.protect_fn:
            for p in top:
                p["killable"] = self.protect_fn(p["pid"], p["name"]) is None
        snap["processes"] = top
        snap["sampled_at"] = time.time()
        with self._lock:
            self._snap = snap
            self._snap["errors"] = dict(self._errors)

    def snapshot(self) -> dict:
        with self._lock:
            empty = not self._snap
        if empty:  # 스레드가 아직 안 돌았으면 즉시 1회 수집
            self.sample_once()
        with self._lock:
            return copy.deepcopy(self._snap)
