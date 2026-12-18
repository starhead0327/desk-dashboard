"""CPU/GPU/RAM/온도/프로세스 수집기.

무거운 조회(nvidia-smi, WMI, 성능 카운터, 프로세스 순회)는 백그라운드 스레드(SystemSampler)가
주기적으로 수행하고, API는 최신 스냅샷만 읽는다. 어떤 수집기가 실패해도 해당 값만 null이 된다.
"""
from __future__ import annotations

import copy
import logging
import math
import random
import re
import sys
import threading
import time
from collections import deque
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
# 온도: LibreHardwareMonitor WMI → OpenHardwareMonitor WMI → LHM 웹 서버 → None
# ============================================================
CPU_TEMP_PREFERRED = ("cpu package", "core (tctl/tdie)", "core (tdie)", "core (tctl)", "cpu cores",
                      "core average", "core max", "cpu ccd1 (tdie)")
GPU_TEMP_PREFERRED = ("gpu core", "gpu hot spot", "gpu temperature")


def _hw_kind(parent: str) -> Optional[str]:
    """LHM/OHM 하드웨어 식별자(/amdcpu/0, /gpu-nvidia/0, /atigpu/0 …) → cpu / nvidia / amd / intel."""
    p = (parent or "").lower()
    if "cpu" in p and "gpu" not in p:
        return "cpu"
    if "nvidia" in p:
        return "nvidia"
    if "amd" in p or "ati" in p:
        return "amd" if "gpu" in p else None
    if "intel" in p and "gpu" in p:
        return "intel"
    return None


def pick_temps(sensors: list[dict]) -> dict:
    """WMI Sensor 목록(Name, Parent, Value)에서 CPU/GPU 대표 온도를 고른다."""
    groups: dict[str, list[tuple[str, float]]] = {}
    for s in sensors:
        v = _r(s.get("Value"))
        if v is None or v <= 0 or v > 150:
            continue
        kind = _hw_kind(s.get("Parent") or s.get("Identifier") or "")
        if kind:
            groups.setdefault(kind, []).append(((s.get("Name") or "").lower(), v))

    def best(items, preferred):
        for name in preferred:
            for n, v in items:
                if n == name:
                    return v
        return max(v for _, v in items) if items else None

    return {
        "cpu": best(groups.get("cpu", []), CPU_TEMP_PREFERRED),
        "gpu": {k: best(v, GPU_TEMP_PREFERRED) for k, v in groups.items() if k != "cpu"},
    }


def _lhm_value(v) -> Optional[float]:
    """data.json의 값("65.4 °C", "65,4 °C", 65.4)을 숫자로."""
    if isinstance(v, (int, float)):
        return _r(v)
    if not isinstance(v, str):
        return None
    num = "".join(ch for ch in v.replace(",", ".") if ch.isdigit() or ch in ".-")
    return _r(num) if num not in ("", ".", "-") else None


def _lhm_kind_from_image(url: str) -> Optional[str]:
    u = (url or "").lower()
    if "cpu" in u:
        return "/cpu"
    if "nvidia" in u:
        return "/gpu-nvidia"
    if "ati" in u or "amd" in u or "radeon" in u:
        return "/gpu-amd"
    if "intel" in u:
        return "/gpu-intel"
    return None


def parse_lhm_data_json(data: dict) -> list[dict]:
    """LibreHardwareMonitor 웹 서버의 /data.json 트리에서 온도 센서를 뽑아
    WMI Sensor와 같은 모양({Name, Parent, Value})으로 돌려준다.
    최신 버전은 센서마다 SensorId("/amdcpu/0/temperature/2")와 Type이 있고,
    구버전은 없으므로 상위 하드웨어 노드의 아이콘(ImageURL)으로 종류를 추정한다."""
    out: list[dict] = []

    def walk(node: dict, hw: Optional[str], in_temp_group: bool):
        if not isinstance(node, dict):
            return
        kind = _lhm_kind_from_image(node.get("ImageURL", "")) or hw
        text = str(node.get("Text") or "")
        children = node.get("Children") or []
        is_group = text.lower() in ("temperatures", "temperature")
        if not children:
            sid = node.get("SensorId") or ""
            typ = str(node.get("Type") or "")
            raw = node.get("RawValue", node.get("Value"))
            looks_temp = typ.lower() == "temperature" or (not typ and in_temp_group and "°" in str(node.get("Value", "")))
            if looks_temp:
                out.append({"Name": text, "Parent": sid or kind or "", "Value": _lhm_value(raw)})
            return
        for c in children:
            walk(c, kind, in_temp_group or is_group)

    walk(data, None, False)
    return out


def fetch_lhm_http(url: str, timeout: float = 1.5) -> list[dict]:
    import json
    import urllib.request
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # 로컬 LHM 웹 서버
        data = json.loads(r.read().decode("utf-8", "replace"))
    return parse_lhm_data_json(data)


class TemperatureProvider:
    """온도 소스: LHM WMI → OHM WMI → LHM 웹 서버(/data.json) → None.
    최신 LibreHardwareMonitor는 관리자 권한으로 실행해도 WMI 네임스페이스가 생기지 않는 경우가 있어,
    LHM의 'Remote Web Server'를 켜 두면 HTTP로 읽는다."""

    NAMESPACES = (("LibreHardwareMonitor", r"root\LibreHardwareMonitor"),
                  ("OpenHardwareMonitor", r"root\OpenHardwareMonitor"))

    def __init__(self, retry_s: float = 30, http_url: Optional[str] = "http://127.0.0.1:8085/data.json"):
        self.retry_s = float(retry_s)
        self.http_url = http_url or None
        self._conn = None          # WMI 연결
        self._http = False         # HTTP 소스 사용 중
        self._source: Optional[str] = None
        self._next_probe = 0.0
        self._last_error: Optional[str] = None

    def _probe(self) -> None:
        errors = []
        try:
            import wmi  # Windows 전용
        except Exception as e:
            wmi = None
            errors.append(f"wmi 모듈 사용 불가: {e}")
        if wmi is not None:
            for label, ns in self.NAMESPACES:
                try:
                    conn = wmi.WMI(namespace=ns)
                    if conn.query("SELECT Name FROM Sensor WHERE SensorType='Temperature'"):
                        self._conn, self._source = conn, f"{label} (WMI)"
                        self._last_error = None
                        log.info("온도 소스: %s", self._source)
                        return
                    errors.append(f"{label} WMI: 온도 센서 없음")
                except Exception:
                    errors.append(f"{label} WMI: 없음")
        if self.http_url:
            try:
                sensors = fetch_lhm_http(self.http_url)
                if any(s["Value"] is not None for s in sensors):
                    self._http, self._source = True, "LibreHardwareMonitor (웹 서버)"
                    self._last_error = None
                    log.info("온도 소스: %s %s", self._source, self.http_url)
                    return
                errors.append("LHM 웹 서버: 온도 센서 없음(관리자 권한 실행 필요)")
            except Exception:
                errors.append("LHM 웹 서버: 꺼져 있음")
        self._last_error = "온도 센서 없음 (" + ", ".join(errors) + ")"

    def _empty(self, err):
        return {"cpu": None, "gpu": {}, "source": None, "error": err}

    def read(self) -> dict:
        if not IS_WINDOWS:
            return self._empty("Windows 아님")
        if self._conn is None and not self._http:
            now = time.monotonic()
            if now < self._next_probe:
                return self._empty(self._last_error)
            self._next_probe = now + self.retry_s
            self._probe()
            if self._conn is None and not self._http:
                return self._empty(self._last_error)
        try:
            if self._conn is not None:
                rows = self._conn.query("SELECT Name, Identifier, Parent, Value FROM Sensor WHERE SensorType='Temperature'")
                sensors = [{"Name": r.Name, "Identifier": r.Identifier, "Parent": r.Parent, "Value": r.Value} for r in rows]
            else:
                sensors = fetch_lhm_http(self.http_url)
        except Exception as e:  # LHM이 종료됨 → 다음 주기에 재탐색
            src = self._source
            self._conn, self._http, self._next_probe = None, False, 0.0
            return self._empty(f"{src} 조회 실패: {e}")
        out = pick_temps(sensors)
        out.update({"source": self._source, "error": None})
        return out


# ============================================================
# GPU: nvidia-smi + (Windows) DXGI 어댑터 목록 × GPU Engine 성능 카운터
# ============================================================
NVIDIA_FIELDS = "index,name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw,fan.speed,clocks.gr"
VENDORS = {0x10DE: "nvidia", 0x1002: "amd", 0x1022: "amd", 0x8086: "intel", 0x1414: "microsoft"}
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


_GPU_MARKS = re.compile(r"\((?:R|TM|C)\)|[®™]", re.I)
_GPU_VENDOR = re.compile(r"^(?:NVIDIA|GeForce|AMD|ATI|Intel|Qualcomm)\s+", re.I)


def short_gpu_name(name: Optional[str]) -> str:
    """어댑터 실제 이름에서 제조사 접두어만 뗀다(하드코딩 없이).
    'NVIDIA GeForce RTX 5060 Laptop GPU' → 'RTX 5060 Laptop GPU'
    'AMD Ryzen 7 8845HS w/ Radeon 780M Graphics' → 'Radeon 780M Graphics'(CPU 내장 GPU는 w/ 뒤)
    'Intel(R) Arc(TM) Graphics' → 'Arc Graphics'"""
    full = " ".join((name or "").split())
    s = full.split(" w/ ", 1)[1] if " w/ " in full else full
    s = " ".join(_GPU_MARKS.sub(" ", s).split())
    while True:
        t = _GPU_VENDOR.sub("", s)
        if t == s or not t:
            break
        s = t
    return s or full or "GPU"


def _na(v: str) -> Optional[float]:
    v = v.strip()
    if not v or "N/A" in v or "Not Supported" in v or v.startswith("["):
        return None
    return _r(v)


def parse_nvidia_smi(text: str) -> list[dict]:
    gpus = []
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 9:
            continue
        idx, name, util, temp, mu, mt, pw, fan, clk = parts[:9]
        gpus.append({"vendor": "nvidia", "name": name, "index": int(idx) if idx.isdigit() else None,
                     "usage": _na(util), "temp": _na(temp), "mem_used_mb": _na(mu), "mem_total_mb": _na(mt),
                     "power_w": _na(pw), "fan_pct": _na(fan), "clock_mhz": _na(clk), "source": "nvidia-smi"})
    return gpus


def query_nvidia_smi(path: Optional[str] = None) -> Optional[list[dict]]:
    import shutil
    import subprocess
    exe = path or shutil.which("nvidia-smi")
    if not exe:
        return None
    r = subprocess.run([exe, f"--query-gpu={NVIDIA_FIELDS}", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(f"nvidia-smi 종료코드 {r.returncode}: {r.stderr.strip()[:120]}")
    return parse_nvidia_smi(r.stdout)


def dxgi_adapters() -> list[dict]:
    """DXGI로 그래픽 어댑터 이름·벤더·LUID를 얻는다 (성능 카운터 인스턴스 이름의 luid와 매칭용)."""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    class LUID(ctypes.Structure):
        _fields_ = [("Low", wintypes.DWORD), ("High", wintypes.LONG)]

    class DESC1(ctypes.Structure):
        _fields_ = [("Description", wintypes.WCHAR * 128), ("VendorId", wintypes.UINT), ("DeviceId", wintypes.UINT),
                    ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT), ("DedicatedVideoMemory", ctypes.c_size_t),
                    ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                    ("AdapterLuid", LUID), ("Flags", wintypes.UINT)]

    iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))

    def vfn(obj, idx, *argtypes):
        vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vt[idx])

    factory = ctypes.c_void_p()
    if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
        raise OSError("CreateDXGIFactory1 실패")
    out = []
    try:
        i = 0
        while True:
            ad = ctypes.c_void_p()
            if vfn(factory, 12, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(factory, i, ctypes.byref(ad)) != 0:
                break  # DXGI_ERROR_NOT_FOUND
            try:
                d = DESC1()
                if vfn(ad, 10, ctypes.POINTER(DESC1))(ad, ctypes.byref(d)) == 0:
                    out.append({"name": d.Description, "vendor_id": d.VendorId,
                                "vendor": VENDORS.get(d.VendorId, "other"),
                                "luid": "luid_0x%08X_0x%08X" % (d.AdapterLuid.High & 0xFFFFFFFF, d.AdapterLuid.Low),
                                "dedicated_mb": d.DedicatedVideoMemory // 2**20})
            finally:
                vfn(ad, 2)(ad)  # Release
            i += 1
    finally:
        vfn(factory, 2)(factory)
    return out


# ============================================================
# GPU 성능 카운터 집계 (어댑터별 + 프로세스별)
# ============================================================
_LUID_RE = re.compile(r"(luid_0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)")
_PID_RE = re.compile(r"pid_(\d+)_")
_ENG_RE = re.compile(r"(phys_\d+_eng_\d+)_engtype_(.+)$")


def aggregate_engines(values: dict[str, float]) -> tuple[dict[str, float], dict[int, dict[str, float]]]:
    """GPU Engine 카운터(인스턴스: pid_X_luid_Y_phys_0_eng_N_engtype_T) →
    (어댑터별 사용률, 프로세스별 {luid: 사용률}).
    작업 관리자처럼 엔진(phys·eng 번호) 단위로 합산한 뒤 그중 최댓값을 사용률로 쓴다.
    (같은 종류의 엔진이 여러 개여도 서로 더하지 않는다.)"""
    per_adapter: dict[str, dict[str, float]] = {}
    per_proc: dict[tuple[int, str], dict[str, float]] = {}
    for inst, v in values.items():
        lm, em = _LUID_RE.search(inst), _ENG_RE.search(inst)
        if not lm or not em:
            continue
        luid, eng, val = lm.group(1).lower(), em.group(1), float(v or 0)  # eng = phys_P_eng_N
        a = per_adapter.setdefault(luid, {})
        a[eng] = a.get(eng, 0.0) + val
        pm = _PID_RE.search(inst)
        if pm:
            p = per_proc.setdefault((int(pm.group(1)), luid), {})
            p[eng] = p.get(eng, 0.0) + val
    adapters = {luid: round(min(100.0, max(e.values())), 1) for luid, e in per_adapter.items()}
    procs: dict[int, dict[str, float]] = {}
    for (pid, luid), e in per_proc.items():
        u = round(min(100.0, max(e.values())), 1)
        if u > 0:
            procs.setdefault(pid, {})[luid] = u
    return adapters, procs


def aggregate_engine_util(values: dict[str, float]) -> dict[str, float]:
    return aggregate_engines(values)[0]


def aggregate_process_memory(values: dict[str, float]) -> dict[int, dict[str, float]]:
    """GPU Process Memory(pid_X_luid_Y_phys_0) → {pid: {luid: MB}}"""
    out: dict[int, dict[str, float]] = {}
    for inst, v in values.items():
        pm, lm = _PID_RE.search(inst), _LUID_RE.search(inst)
        if pm and lm and v:
            mb = float(v) / 2**20
            if mb >= 0.1:
                d = out.setdefault(int(pm.group(1)), {})
                key = lm.group(1).lower()
                d[key] = round(d.get(key, 0.0) + mb, 1)
    return out


def _per_luid_mb(values: dict[str, float]) -> dict[str, float]:
    out: dict[str, float] = {}
    for inst, v in values.items():
        lm = _LUID_RE.search(inst)
        if lm and v is not None:
            key = lm.group(1).lower()
            out[key] = out.get(key, 0.0) + float(v) / 2**20
    return {k: round(v, 0) for k, v in out.items()}


class WindowsGpuCounters:
    def __init__(self):
        import win32pdh  # Windows 전용 (pywin32)
        self.pdh = win32pdh
        self.adapters = [dict(a, luid=a["luid"].lower()) for a in dxgi_adapters() if a["vendor"] != "microsoft"]
        self.query = win32pdh.OpenQuery()
        add = getattr(win32pdh, "AddEnglishCounter", None) or win32pdh.AddCounter  # 지역화된 OS 대응
        self.c_engine = add(self.query, r"\GPU Engine(*)\Utilization Percentage")
        self.c_pmem = self._try_add(add, r"\GPU Process Memory(*)\Dedicated Usage")
        self.c_amem = self._try_add(add, r"\GPU Adapter Memory(*)\Dedicated Usage")
        self.c_ashared = self._try_add(add, r"\GPU Adapter Memory(*)\Shared Usage")
        win32pdh.CollectQueryData(self.query)  # 기준 샘플

    def _try_add(self, add, path):
        try:
            return add(self.query, path)
        except Exception:
            return None

    def _array(self, counter, fmt) -> dict:
        if counter is None:
            return {}
        try:
            return self.pdh.GetFormattedCounterArray(counter, fmt)
        except self.pdh.error:
            return {}

    def read(self) -> dict:
        pdh = self.pdh
        pdh.CollectQueryData(self.query)
        util, proc_util = aggregate_engines(self._array(self.c_engine, pdh.PDH_FMT_DOUBLE | pdh.PDH_FMT_NOCAP100))
        proc_vram = aggregate_process_memory(self._array(self.c_pmem, pdh.PDH_FMT_LARGE))
        amem = _per_luid_mb(self._array(self.c_amem, pdh.PDH_FMT_LARGE))
        ashared = _per_luid_mb(self._array(self.c_ashared, pdh.PDH_FMT_LARGE))
        gpus = []
        for a in self.adapters:
            luid = a["luid"]
            gpus.append({"vendor": a["vendor"], "name": a["name"], "luid": luid,
                         "usage": util.get(luid, 0.0 if util else None), "temp": None,
                         "mem_used_mb": amem.get(luid), "shared_used_mb": ashared.get(luid),
                         "mem_total_mb": _r(a["dedicated_mb"], 0) or None,
                         "power_w": None, "fan_pct": None, "clock_mhz": None, "source": "perf-counter"})
        # 드라이버 재시작 등으로 LUID가 바뀌면 카운터에는 값이 있는데 어댑터와 하나도 안 맞는다 → 재생성 신호
        stale = bool(util) and bool(self.adapters) and not any(a["luid"] in util for a in self.adapters)
        return {"gpus": gpus, "proc_util": proc_util, "proc_vram": proc_vram, "stale_luids": stale}


class GpuCollector:
    """빠른 주기: Windows GPU 성능 카운터(어댑터·프로세스별 사용률/VRAM, 약 1ms)
    느린 주기: nvidia-smi(온도·전력·클럭, 약 70ms)"""

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self._win: Optional[WindowsGpuCounters] = None
        self._win_failed = False
        self._nv: Optional[list[dict]] = None
        self._counters: dict = {"gpus": [], "proc_util": {}, "proc_vram": {}}
        self.errors: dict[str, str] = {}

    def _windows(self) -> Optional[WindowsGpuCounters]:
        if self._win is None and not self._win_failed and IS_WINDOWS and self.cfg.get("windows_counters", True):
            try:
                self._win = WindowsGpuCounters()
            except Exception as e:
                self._win_failed = True
                self.errors["perf-counter"] = f"{type(e).__name__}: {e}"
        return self._win

    def read_slow(self) -> None:
        if not self.cfg.get("nvidia_smi", True):
            self._nv = None
            return
        try:
            self._nv = query_nvidia_smi(self.cfg.get("nvidia_smi_path") or None)
            self.errors.pop("nvidia-smi", None)
        except Exception as e:
            self._nv = None
            self.errors["nvidia-smi"] = f"{type(e).__name__}: {e}"

    def read_fast(self) -> None:
        win = self._windows()
        if win is None:
            return
        try:
            self._counters = win.read()
            self.errors.pop("perf-counter", None)
            if self._counters.get("stale_luids"):
                log.warning("GPU 어댑터 LUID가 바뀌어 성능 카운터를 다시 만듭니다")
                self._win = None
        except Exception as e:
            self._counters = {"gpus": [], "proc_util": {}, "proc_vram": {}}
            self.errors["perf-counter"] = f"{type(e).__name__}: {e}"

    @property
    def proc_util(self) -> dict[int, dict[str, float]]:
        return self._counters.get("proc_util") or {}

    @property
    def proc_vram(self) -> dict[int, dict[str, float]]:
        return self._counters.get("proc_vram") or {}

    def merged(self, temps: Optional[dict] = None) -> list[dict]:
        """카운터 어댑터 목록에 nvidia-smi 값을 합친다. 사용률은 작업 관리자와 같은 카운터 값을 우선한다."""
        nv = [dict(n) for n in (self._nv or [])]
        gpus: list[dict] = []
        for g in self._counters.get("gpus") or []:
            if g["vendor"] == "nvidia" and nv:
                n = nv.pop(0)
                n["luid"] = g["luid"]
                n["usage_smi"] = n.get("usage")
                if g.get("usage") is not None:
                    n["usage"] = g["usage"]
                n["source"] = "perf-counter + nvidia-smi"
                gpus.append(n)
            else:
                gpus.append(dict(g))
        for n in nv:  # 카운터가 없는 환경(비 Windows 등)
            n["luid"] = f"nvidia-{n.get('index', 0)}"
            gpus.append(n)
        gtemps = (temps or {}).get("gpu") or {}
        for g in gpus:
            if g.get("temp") is None and gtemps.get(g["vendor"]) is not None:
                g["temp"] = gtemps[g["vendor"]]
                g["temp_source"] = (temps or {}).get("source")
        gpus.sort(key=lambda g: (g["vendor"] != "nvidia", -(g.get("mem_total_mb") or 0)))
        return gpus

    def read(self, temps: Optional[dict] = None) -> list[dict]:
        self.read_slow()
        self.read_fast()
        return self.merged(temps)


# ============================================================
# 프로세스 샘플러
# ============================================================
def nt_process_snapshot() -> list[tuple[int, str, int, int, int]]:
    """Windows: NtQuerySystemInformation(SystemProcessInformation) 한 번으로 전체 프로세스의
    (pid, 이름, 누적 CPU 시간[100ns], 개인 작업 집합[bytes], 누적 I/O 읽기+쓰기[bytes])를 읽는다.
    psutil은 권한 없는 프로세스마다 전체 목록을 다시 조회해 수백 개 프로세스에서 수 초가 걸린다."""
    import ctypes
    from ctypes import wintypes

    class UNICODE_STRING(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    class SPI(ctypes.Structure):  # SYSTEM_PROCESS_INFORMATION (x64에서 0x100 바이트)
        _fields_ = [("NextEntryOffset", wintypes.ULONG), ("NumberOfThreads", wintypes.ULONG),
                    ("WorkingSetPrivateSize", ctypes.c_longlong), ("HardFaultCount", wintypes.ULONG),
                    ("NumberOfThreadsHighWatermark", wintypes.ULONG), ("CycleTime", ctypes.c_ulonglong),
                    ("CreateTime", ctypes.c_longlong), ("UserTime", ctypes.c_longlong),
                    ("KernelTime", ctypes.c_longlong), ("ImageName", UNICODE_STRING),
                    ("BasePriority", wintypes.LONG), ("UniqueProcessId", ctypes.c_void_p),
                    ("InheritedFromUniqueProcessId", ctypes.c_void_p), ("HandleCount", wintypes.ULONG),
                    ("SessionId", wintypes.ULONG), ("UniqueProcessKey", ctypes.c_void_p),
                    ("PeakVirtualSize", ctypes.c_size_t), ("VirtualSize", ctypes.c_size_t),
                    ("PageFaultCount", wintypes.ULONG), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t), ("PrivatePageCount", ctypes.c_size_t),
                    ("ReadOperationCount", ctypes.c_longlong), ("WriteOperationCount", ctypes.c_longlong),
                    ("OtherOperationCount", ctypes.c_longlong), ("ReadTransferCount", ctypes.c_longlong),
                    ("WriteTransferCount", ctypes.c_longlong), ("OtherTransferCount", ctypes.c_longlong)]

    ntdll = ctypes.WinDLL("ntdll")
    size = ctypes.c_ulong(1 << 20)
    for _ in range(5):
        buf = ctypes.create_string_buffer(size.value)
        st = ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(size)) & 0xFFFFFFFF
        if st == 0:
            break
        if st != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH 외 오류
            raise OSError(f"NtQuerySystemInformation 0x{st:08X}")
        size = ctypes.c_ulong(size.value + (256 << 10))
    else:
        raise OSError("NtQuerySystemInformation 버퍼 부족")
    base = ctypes.addressof(buf)
    out, off = [], 0
    while True:
        e = SPI.from_address(base + off)
        pid = e.UniqueProcessId or 0
        name = ctypes.wstring_at(e.ImageName.Buffer, e.ImageName.Length // 2) if e.ImageName.Buffer else (
            "System Idle Process" if pid == 0 else "")
        out.append((pid, name, e.UserTime + e.KernelTime, e.WorkingSetPrivateSize,
                    e.ReadTransferCount + e.WriteTransferCount))
        if not e.NextEntryOffset:
            break
        off += e.NextEntryOffset
    return out


class ProcessSampler:
    """직전 샘플과의 차이로 CPU%(전체 논리 코어 대비)와 I/O 속도를 계산한다.
    메모리는 개인 작업 집합(작업 관리자 '메모리' 열). psutil 폴백에서는 RSS(작업 집합)."""

    def __init__(self):
        self._procs: dict[int, psutil.Process] = {}
        self._ncpu = psutil.cpu_count() or 1
        self._prev: dict[tuple[int, str], tuple[int, int]] = {}
        self._prev_t: Optional[float] = None
        self._nt_ok = IS_WINDOWS
        self.memory_source = "private_working_set" if IS_WINDOWS else "rss"

    def sample(self) -> list[dict]:
        if self._nt_ok:
            try:
                return self._sample_nt()
            except Exception as e:
                log.warning("NtQuerySystemInformation 실패, psutil로 전환: %s", e)
                self._nt_ok = False
                self.memory_source = "rss"
        self.memory_source = "rss"
        return self._sample_psutil()

    def _sample_nt(self) -> list[dict]:
        now = time.perf_counter()
        snap = nt_process_snapshot()
        dt = (now - self._prev_t) if self._prev_t else None
        cur: dict[tuple[int, str], tuple[int, int]] = {}
        rows = []
        for pid, name, cpu_time, priv, io in snap:
            if pid == 0:
                continue
            cur[(pid, name)] = (cpu_time, io)
            prev = self._prev.get((pid, name))
            cpu, io_bps = 0.0, 0.0
            if dt and prev is not None:
                cpu = max(0.0, min(100.0, (cpu_time - prev[0]) / 1e7 / dt / self._ncpu * 100))
                io_bps = max(0.0, (io - prev[1]) / dt)
            rows.append({"pid": pid, "name": name, "cpu": round(cpu, 1), "mem_mb": round(priv / 2**20, 1),
                         "disk_bps": round(io_bps)})
        self._prev, self._prev_t = cur, now
        rows.sort(key=lambda r: (r["cpu"], r["mem_mb"]), reverse=True)
        return rows

    def _sample_psutil(self) -> list[dict]:
        now = time.perf_counter()
        dt = (now - self._prev_t) if self._prev_t else None
        seen: dict[int, psutil.Process] = {}
        cur: dict[tuple[int, str], tuple[int, int]] = {}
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
            io_total = 0
            try:
                ioc = proc.io_counters()
                io_total = ioc.read_bytes + ioc.write_bytes
            except (psutil.Error, OSError, AttributeError):
                pass
            prev = self._prev.get((pid, name))
            io_bps = max(0.0, (io_total - prev[1]) / dt) if dt and prev else 0.0
            cur[(pid, name)] = (0, io_total)
            rows.append({"pid": pid, "name": name, "cpu": round(cpu, 1), "mem_mb": round(mem, 1),
                         "disk_bps": round(io_bps)})
        self._procs, self._prev, self._prev_t = seen, cur, now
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


def read_disk_usage(path: str) -> Optional[dict]:
    try:
        u = psutil.disk_usage(path)
    except Exception:
        return None
    gb = 2**30
    return {"path": path.rstrip("\\/") or path, "total_gb": _r(u.total / gb, 1), "free_gb": _r(u.free / gb, 1),
            "used_pct": _r(u.percent), "free_pct": _r(100 - u.percent)}


def _volume_label(path: str) -> Optional[str]:
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(261)
        root = path.rstrip("\\/") + "\\"
        if ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0):
            return buf.value or None
    except Exception:
        pass
    return None


def read_disks(paths: Optional[list] = None, limit: int = 4) -> list[dict]:
    """드라이브별 용량. paths가 없으면 Windows 고정 디스크(C:, D: …)를 모두, 그 밖의 OS는 '/'."""
    keep_order = bool(paths)  # 설정(disk_paths)으로 준 순서는 그대로, 자동 목록은 드라이브 문자 순
    if not paths:
        if IS_WINDOWS:
            try:
                paths = [p.mountpoint for p in psutil.disk_partitions(all=False) if "fixed" in (p.opts or "")]
            except Exception:
                paths = []
            paths = paths or ["C:\\"]
        else:
            paths = ["/"]
    out = []
    uniq = list(dict.fromkeys(str(x) for x in paths))
    for p in (uniq if keep_order else sorted(uniq))[:limit]:
        d = read_disk_usage(p)
        if d:
            d["label"] = _volume_label(p)
            out.append(d)
    return out


class IoSampler:
    """네트워크 업/다운, 디스크 읽기/쓰기 속도(bytes/s). 첫 호출은 기준점이라 null.

    iface를 주면 그 인터페이스(지금 인터넷에 쓰는 연결)만 센다. Hamachi·WSL 같은 가상 어댑터까지
    더하면 같은 트래픽이 두 번 잡힐 수 있어서다. 인터페이스가 바뀌면 그 순간은 기준점이라 null.
    """

    KEYS = ("net_up_bps", "net_down_bps", "disk_read_bps", "disk_write_bps")

    def __init__(self):
        self._net_prev: Optional[tuple] = None   # (시각, 보낸, 받은, 인터페이스)
        self._disk_prev: Optional[tuple] = None  # (시각, 읽은, 쓴)

    @staticmethod
    def _rate(cur, prev, now, t0) -> Optional[float]:
        if cur is None or prev is None or now <= t0:
            return None
        return round(max(0.0, (cur - prev) / (now - t0)))

    def sample(self, iface: Optional[str] = None) -> dict:
        """iface: 지금 쓰는 연결 이름. None이면 모든 인터페이스 합계(정보가 없을 때의 대체).
        이름을 줬는데 그 인터페이스가 사라졌으면 네트워크 속도는 null(가상 어댑터 합계로 대신하지 않음)."""
        now = time.perf_counter()
        out: dict[str, Optional[float]] = {k: None for k in self.KEYS}
        try:
            n = psutil.net_io_counters(pernic=True).get(iface) if iface else psutil.net_io_counters()
        except Exception:
            n = None
        if n is not None:
            p = self._net_prev
            if p and p[3] == iface:  # 연결이 바뀐 순간은 기준점만 잡는다(디스크 기준점은 그대로)
                out["net_up_bps"] = self._rate(n.bytes_sent, p[1], now, p[0])
                out["net_down_bps"] = self._rate(n.bytes_recv, p[2], now, p[0])
            self._net_prev = (now, n.bytes_sent, n.bytes_recv, iface)
        else:
            self._net_prev = None
        try:
            d = psutil.disk_io_counters()
        except Exception:
            d = None
        if d is not None:
            p = self._disk_prev
            if p:
                out["disk_read_bps"] = self._rate(d.read_bytes, p[1], now, p[0])
                out["disk_write_bps"] = self._rate(d.write_bytes, p[2], now, p[0])
            self._disk_prev = (now, d.read_bytes, d.write_bytes)
        return out


class History:
    """최근 N초(기본 60) 추세. 키별 고정 길이 링 버퍼."""

    def __init__(self, size: int = 60):
        self.size = size
        self._d: dict[str, deque] = {}

    def add(self, key: str, value: Optional[float]) -> None:
        dq = self._d.get(key)
        if dq is None:
            dq = self._d[key] = deque(maxlen=self.size)
        dq.append(None if value is None else round(float(value), 1))

    def to_dict(self) -> dict[str, list]:
        return {k: list(v) for k, v in list(self._d.items())}  # 샘플러 스레드가 키를 추가해도 안전


# ============================================================
# Mock
# ============================================================
MOCK_LUID_NV, MOCK_LUID_IGPU = "luid_mock_nvidia", "luid_mock_igpu"


class MockProcessStore:
    """mock 모드용 가짜 프로세스 목록. 종료하면 목록에서 사라진다."""

    BASE = [
        ("chrome.exe", 1200), ("chrome.exe", 480), ("chrome.exe", 260), ("Code.exe", 900), ("python.exe", 180),
        ("Discord.exe", 420), ("notepad.exe", 25), ("Spotify.exe", 310), ("svchost.exe", 60),
        ("explorer.exe", 150), ("dwm.exe", 110), ("MsMpEng.exe", 230), ("steam.exe", 260), ("lsass.exe", 30),
        ("game.exe", 2400),
    ]

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._items = {
                1000 + i * 4: {"pid": 1000 + i * 4, "name": n, "mem_mb": float(m), "status": "running",
                               "exe": f"C:\\Mock\\{n}", "username": "mock", "threads": 8 + i,
                               "ppid": 900, "started_at": "2026-01-01T09:00:00"}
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
            cpu = max(0.0, 6 * math.sin(t / 7 + i) + 4 - i * 0.25)
            gpu_by, vram_by = {}, {}
            if p["name"] in ("game.exe", "chrome.exe", "dwm.exe", "Code.exe"):
                amp = 35 if p["name"] == "game.exe" else 4
                gpu_by[MOCK_LUID_NV] = round(max(0.0, amp * (1 + math.sin(t / 9 + i))), 1)
                vram_by[MOCK_LUID_NV] = 1800.0 if p["name"] == "game.exe" else 120.0
            if p["name"] in ("chrome.exe", "dwm.exe", "explorer.exe"):
                gpu_by[MOCK_LUID_IGPU] = round(max(0.0, 3 * (1 + math.sin(t / 5 + i))), 1)
                vram_by[MOCK_LUID_IGPU] = 40.0
            disk = max(0.0, 4e6 * math.sin(t / 13 + i)) if p["name"] in ("MsMpEng.exe", "steam.exe", "chrome.exe") else 0.0
            rows.append({"pid": p["pid"], "name": p["name"], "cpu": round(cpu, 1),
                         "mem_mb": round(p["mem_mb"] * (1 + 0.05 * math.sin(t / 11 + i)), 1),
                         "disk_bps": round(disk), "gpu_by": gpu_by, "vram_by": vram_by})
        rows.sort(key=lambda r: (r["cpu"], r["mem_mb"]), reverse=True)
        return rows


def mock_snapshot(store: MockProcessStore) -> dict:
    t = time.time()
    wave = lambda period, lo, hi, ph=0.0: round(lo + (hi - lo) * (0.5 + 0.5 * math.sin(t / period + ph)), 1)
    per_core = [round(max(0, min(100, wave(9, 5, 70, i) + random.uniform(-3, 3))), 1) for i in range(16)]
    used = wave(29, 11, 19)
    return {
        "cpu": {"name": "Mock CPU 8C/16T", "usage": round(sum(per_core) / 16, 1), "per_core": per_core,
                "cores": 8, "threads": 16, "freq_mhz": wave(13, 2800, 4900), "temp": wave(17, 45, 78),
                "temp_source": "mock"},
        "gpu": [
            {"vendor": "nvidia", "name": "Mock RTX GPU", "luid": MOCK_LUID_NV, "usage": wave(11, 2, 65),
             "temp": wave(19, 40, 70), "mem_used_mb": wave(23, 800, 5200, 1), "mem_total_mb": 8192.0,
             "power_w": wave(11, 8, 90), "fan_pct": None, "clock_mhz": wave(11, 300, 2400), "source": "mock"},
            {"vendor": "amd", "name": "Mock iGPU", "luid": MOCK_LUID_IGPU, "usage": wave(7, 0, 25), "temp": None,
             "mem_used_mb": 300.0, "shared_used_mb": wave(15, 200, 900), "mem_total_mb": 512.0, "power_w": None,
             "fan_pct": None, "clock_mhz": None, "source": "mock"},
        ],
        "ram": {"total_gb": 32.0, "used_gb": used, "available_gb": round(32 - used, 1),
                "usage": round(used / 32 * 100, 1), "swap_total_gb": 4.0, "swap_used_gb": 0.3, "swap_usage": 7.5},
        "battery": {"percent": 87.0, "plugged": True},
        "io": {"net_up_bps": wave(5, 2e4, 9e5), "net_down_bps": wave(7, 5e4, 6e6),
               "disk_read_bps": wave(9, 0, 4e7), "disk_write_bps": wave(6, 0, 1.5e7)},
        "disk": {"path": "C:", "total_gb": 953.0, "free_gb": 211.4, "used_pct": 77.8, "free_pct": 22.2},
        "disks": [{"path": "C:", "label": None, "total_gb": 953.0, "free_gb": 211.4, "used_pct": 77.8, "free_pct": 22.2},
                  {"path": "D:", "label": "Data", "total_gb": 1863.0, "free_gb": 1204.6, "used_pct": 35.3,
                   "free_pct": 64.7}],
        "net": {"connected": True, "type": "wifi", "name": "Wi-Fi", "adapter": "Mock Wi-Fi 6E Adapter",
                "link_mbps": 1201.0, "iface": "Wi-Fi"},
        "rows": store.rows(),
    }


# ============================================================
# 백그라운드 샘플러
# ============================================================
class SystemSampler:
    def __init__(self, cfg: dict, mock: bool = False, mock_store: Optional[MockProcessStore] = None,
                 protect_fn: Optional[Callable[[int, str], Optional[str]]] = None):
        from collectors.alerts import AlertEngine
        from collectors.process_rank import LoadRanker
        self.cfg = cfg or {}
        s = self.cfg.get("sampler", {})
        self.fast_s = float(s.get("fast_interval_s", 1.0))
        self.slow_s = float(s.get("slow_interval_s", 3.0))
        self.top_n = int(self.cfg.get("process", {}).get("top_n", 8))
        self.disk_path = str(self.cfg.get("disk_path") or ("C:\\" if IS_WINDOWS else "/"))
        self.mock = mock
        self.mock_store = mock_store or MockProcessStore()
        self.protect_fn = protect_fn
        self.ranker = LoadRanker(self.cfg.get("load_score"), self.fast_s)
        self.alert_engine = AlertEngine(self.cfg.get("alerts"))
        self.history = History(int(s.get("history_seconds", 60)))
        self.memory_source = "mock" if mock else ("private_working_set" if IS_WINDOWS else "rss")
        self._snap: dict = {}
        self._rows: list[dict] = []
        self._errors: dict[str, str] = {}
        self._lock = threading.Lock()          # _snap/_rows 보호
        self._sample_lock = threading.Lock()   # sample_once 직렬화
        self._stop = threading.Event()
        self._wake = threading.Event()         # 즉시 재수집 요청
        self._first = threading.Event()        # 첫 스냅샷 완료
        self._thread: Optional[threading.Thread] = None
        self._temps = {"cpu": None, "gpu": {}, "source": None}
        self._disk: Optional[dict] = None
        self._disks: list[dict] = []
        self._net: Optional[dict] = None
        self._next_slow = 0.0
        self._slow_hooks: list[Callable[[], None]] = []
        self._proc_hist: dict[int, deque] = {}  # pid → 최근 60초 (cpu, mem_mb, gpu)
        self._proc_sampler: Optional[ProcessSampler] = None
        self._temp_provider: Optional[TemperatureProvider] = None
        self._gpu_collector: Optional[GpuCollector] = None
        self._io: Optional[IoSampler] = None

    def add_slow_hook(self, fn: Callable[[], None]) -> None:
        """느린 주기(기본 3초)마다 샘플러 스레드에서 실행할 작업(예: 외부 수집기 갱신)."""
        self._slow_hooks.append(fn)

    # ---- 수명 ----
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sampler", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        try:
            import pythoncom  # WMI/COM은 스레드별 초기화 필요
            pythoncom.CoInitialize()
        except Exception:
            pass
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception:  # 어떤 예외도 샘플러 스레드를 죽이지 않게
                log.exception("sampler loop error")
            self._wake.wait(self.fast_s)
            self._wake.clear()

    def request_refresh(self, drop_pid: Optional[int] = None):
        """요청 스레드에서는 직접 수집하지 않고(COM 객체는 샘플러 스레드 소유) 샘플러를 깨운다."""
        if drop_pid is not None:
            with self._lock:
                self._rows = [r for r in self._rows if r["pid"] != drop_pid]
                if self._snap.get("processes"):
                    self._snap["processes"] = [p for p in self._snap["processes"] if p["pid"] != drop_pid]
        if self._thread and self._thread.is_alive():
            self._wake.set()
        else:
            self.sample_once()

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
        with self._sample_lock:
            self._sample_once()
        self._first.set()

    def _run_slow_hooks(self):
        for fn in self._slow_hooks:
            self._guard("hook", fn)

    def _sample_once(self):
        now = time.monotonic()
        slow = now >= self._next_slow
        if slow:
            self._next_slow = now + self.slow_s
        if self.mock:
            m = mock_snapshot(self.mock_store)
            cpu, gpus, ram, battery, io, disk, rows = (m["cpu"], m["gpu"], m["ram"], m["battery"], m["io"],
                                                       m["disk"], m["rows"])
            disks, net = m["disks"], m["net"]
            if slow:
                self._run_slow_hooks()
        else:
            if self._proc_sampler is None:
                self._proc_sampler = ProcessSampler()
                sc = self.cfg.get("sampler", {})
                self._temp_provider = TemperatureProvider(sc.get("temp_retry_s", 30),
                                                          sc.get("lhm_http_url", "http://127.0.0.1:8085/data.json"))
                self._gpu_collector = GpuCollector(self.cfg.get("gpu", {}))
                self._io = IoSampler()
            gc = self._gpu_collector
            if slow:
                self._temps = self._guard("temps", self._temp_provider.read, {"cpu": None, "gpu": {}, "source": None}) or {}
                if self._temps.get("error"):
                    self._errors["temps"] = self._temps["error"]
                self._guard("gpu", gc.read_slow)
                self._disk = self._guard("disk", lambda: read_disk_usage(self.disk_path))
                self._disks = self._guard("disks", lambda: read_disks(self.cfg.get("disk_paths")), []) or []
                from collectors.netinfo import read_network
                self._net = self._guard("net", read_network)
                self._run_slow_hooks()
            self._guard("gpu", gc.read_fast)
            gpus = self._guard("gpu", lambda: gc.merged(self._temps), []) or []
            for k in [k for k in self._errors if k.startswith("gpu.")]:
                del self._errors[k]
            for k, v in gc.errors.items():
                self._errors[f"gpu.{k}"] = v
            cpu = self._guard("cpu", lambda: read_cpu(self._temps))
            ram = self._guard("ram", read_ram)
            battery = self._guard("battery", read_battery)
            io = self._guard("io", lambda: self._io.sample((self._net or {}).get("iface")))
            disk, disks, net = self._disk, self._disks, self._net
            rows = self._guard("processes", self._proc_sampler.sample, []) or []
            self.memory_source = self._proc_sampler.memory_source
            pu, pv = gc.proc_util, gc.proc_vram
            for r in rows:
                r["gpu_by"] = pu.get(r["pid"], {})
                r["vram_by"] = pv.get(r["pid"], {})

        total_ram_mb = ((ram or {}).get("total_gb") or 0) * 1024
        rows = self._guard("rank", lambda: self.ranker.update(rows, total_ram_mb), rows) or rows
        if self.protect_fn:
            for r in rows:
                r["killable"] = self.protect_fn(r["pid"], r["name"]) is None

        ph: dict[int, deque] = {}
        for r in rows:
            dq = self._proc_hist.get(r["pid"]) or deque(maxlen=self.history.size)
            dq.append((r.get("cpu") or 0.0, r.get("mem_mb") or 0.0, r.get("gpu") or 0.0))
            ph[r["pid"]] = dq
        self._proc_hist = ph

        h = self.history
        h.add("cpu", (cpu or {}).get("usage"))
        h.add("ram", (ram or {}).get("usage"))
        for g in gpus or []:
            h.add(f"gpu:{g.get('luid')}", g.get("usage"))
        for k in IoSampler.KEYS:
            h.add(k, (io or {}).get(k))

        for g in gpus or []:
            g["short_name"] = short_gpu_name(g.get("name"))
        alerts = self._guard("alerts", lambda: self.alert_engine.evaluate(
            cpu=cpu, gpus=gpus or [], ram=ram, disk=disk, rows=rows, now=time.monotonic(), disks=disks), []) or []

        from collectors.process_rank import process_view
        snap = {
            "cpu": cpu, "gpu": gpus or [], "ram": ram, "battery": battery, "io": io, "disk": disk,
            "disks": disks, "net": net,
            "process_count": len(rows), "alerts": alerts, "sampled_at": time.time(),
            "processes": process_view(rows, "load", group=False, limit=self.top_n),
            "memory_source": self.memory_source,
        }
        with self._lock:
            self._snap = snap
            self._rows = rows
            self._snap["errors"] = dict(self._errors)

    def _ensure_first(self):
        if not self._first.is_set():
            if self._thread and self._thread.is_alive():
                self._first.wait(timeout=8)  # 첫 수집은 샘플러 스레드가 끝내기를 기다린다
            else:  # 스레드 없이 쓰는 경우(테스트 등)만 직접 수집
                self.sample_once()

    def snapshot(self) -> dict:
        self._ensure_first()
        with self._lock:
            snap = copy.deepcopy(self._snap)
        snap["history"] = self.history.to_dict()
        return snap

    def alerts(self) -> list[dict]:
        """현재 경고 목록만(스냅샷 전체 복사 없이). 다른 페이지의 배지 표시에 쓴다."""
        self._ensure_first()
        with self._lock:
            return [dict(a) for a in (self._snap.get("alerts") or [])]

    def rows(self) -> list[dict]:
        self._ensure_first()
        with self._lock:
            return self._rows  # 매 주기 새 리스트로 교체되므로 참조를 넘겨도 안전(읽기 전용)

    def process_history(self, pid: int) -> dict[str, list]:
        dq = self._proc_hist.get(pid)
        items = list(dq) if dq else []
        return {"cpu": [x[0] for x in items], "mem_mb": [x[1] for x in items], "gpu": [x[2] for x in items]}

    def process_view(self, sort: str = "load", group: bool = True, limit: int = 12) -> list[dict]:
        from collectors.process_rank import process_view
        return process_view(self.rows(), sort, group, limit)

    def breakdown(self, kind: str, group: bool = True, gpu: Optional[str] = None, limit: int = 150) -> dict:
        from collectors.process_rank import breakdown
        rows = self.rows()
        with self._lock:
            snap = self._snap
            cpu, ram, gpus = snap.get("cpu") or {}, snap.get("ram") or {}, snap.get("gpu") or []
        total_mb = (ram.get("total_gb") or 0) * 1024
        used_mb = (ram.get("used_gb") or 0) * 1024 if ram.get("used_gb") is not None else None
        adapters = [{"luid": g.get("luid"), "name": g.get("name"), "short_name": g.get("short_name"),
                     "vendor": g.get("vendor"), "usage": g.get("usage"),
                     "mem_used_mb": g.get("mem_used_mb"), "mem_total_mb": g.get("mem_total_mb")} for g in gpus]
        out = breakdown(kind, rows, group=group, limit=limit, total_ram_mb=total_mb, used_ram_mb=used_mb,
                        cpu_total=cpu.get("usage"), adapters=adapters, gpu=gpu)
        hist = self.history.to_dict()
        out["history"] = hist.get(f"gpu:{out.get('gpu')}", []) if kind == "gpu" else hist.get(kind, [])
        out["memory_source"] = self.memory_source if kind == "ram" else None
        return out
