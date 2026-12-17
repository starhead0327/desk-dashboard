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


def aggregate_engine_util(values: dict[str, float]) -> dict[str, float]:
    """GPU Engine 카운터 인스턴스별 값 → 어댑터(luid)별 사용률.
    작업 관리자와 같이 엔진 종류(engtype)별로 합산한 뒤 그중 최댓값을 쓴다."""
    import re
    per: dict[str, dict[str, float]] = {}
    for inst, v in values.items():
        m = re.search(r"(luid_0x[0-9A-Fa-f]+_0x[0-9A-Fa-f]+).*engtype_(\w+)", inst)
        if not m:
            continue
        luid, eng = m.group(1).lower(), m.group(2)
        per.setdefault(luid, {}).setdefault(eng, 0.0)
        per[luid][eng] += float(v or 0)
    return {luid: round(min(100.0, max(e.values())), 1) for luid, e in per.items()}


class WindowsGpuCounters:
    def __init__(self):
        import win32pdh  # Windows 전용 (pywin32)
        self.pdh = win32pdh
        self.adapters = [a for a in dxgi_adapters() if a["vendor"] != "microsoft"]
        self.query = win32pdh.OpenQuery()
        path = r"\GPU Engine(*)\Utilization Percentage"
        add = getattr(win32pdh, "AddEnglishCounter", None) or win32pdh.AddCounter  # 지역화된 OS 대응
        self.counter = add(self.query, path)
        win32pdh.CollectQueryData(self.query)  # 기준 샘플

    def read(self) -> list[dict]:
        self.pdh.CollectQueryData(self.query)
        try:
            values = self.pdh.GetFormattedCounterArray(self.counter, self.pdh.PDH_FMT_DOUBLE | self.pdh.PDH_FMT_NOCAP100)
        except self.pdh.error:
            values = {}
        util = aggregate_engine_util(values)
        out = []
        for a in self.adapters:
            key = a["luid"].lower()
            out.append({"vendor": a["vendor"], "name": a["name"], "usage": util.get(key, 0.0 if util else None),
                        "temp": None, "mem_used_mb": None, "mem_total_mb": _r(a["dedicated_mb"], 0) or None,
                        "power_w": None, "fan_pct": None, "clock_mhz": None, "source": "perf-counter"})
        return out


class GpuCollector:
    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self._win: Optional[WindowsGpuCounters] = None
        self._win_failed = False
        self.errors: dict[str, str] = {}

    def _windows(self) -> Optional[WindowsGpuCounters]:
        if self._win is None and not self._win_failed and IS_WINDOWS and self.cfg.get("windows_counters", True):
            try:
                self._win = WindowsGpuCounters()
            except Exception as e:
                self._win_failed = True
                self.errors["perf-counter"] = f"{type(e).__name__}: {e}"
        return self._win

    def read(self, temps: Optional[dict] = None) -> list[dict]:
        gpus: list[dict] = []
        nv: Optional[list[dict]] = None
        if self.cfg.get("nvidia_smi", True):
            try:
                nv = query_nvidia_smi(self.cfg.get("nvidia_smi_path") or None)
                self.errors.pop("nvidia-smi", None)
            except Exception as e:
                self.errors["nvidia-smi"] = f"{type(e).__name__}: {e}"
        gpus.extend(nv or [])

        win = self._windows()
        if win is not None:
            try:
                for g in win.read():
                    # NVIDIA는 nvidia-smi 값이 더 풍부하므로, nvidia-smi가 실패했을 때만 카운터 값을 쓴다.
                    if g["vendor"] == "nvidia" and nv:
                        continue
                    gpus.append(g)
            except Exception as e:
                self.errors["perf-counter"] = f"{type(e).__name__}: {e}"

        gtemps = (temps or {}).get("gpu") or {}
        for g in gpus:
            if g.get("temp") is None and gtemps.get(g["vendor"]) is not None:
                g["temp"] = gtemps[g["vendor"]]
                g["temp_source"] = (temps or {}).get("source")
        # 외장(전용 메모리 큰 쪽/NVIDIA)을 먼저
        gpus.sort(key=lambda g: (g["vendor"] != "nvidia", -(g.get("mem_total_mb") or 0)))
        return gpus


# ============================================================
# 프로세스 샘플러
# ============================================================
def nt_process_snapshot() -> list[tuple[int, str, int, int]]:
    """Windows: NtQuerySystemInformation(SystemProcessInformation) 한 번으로 전체 프로세스의
    (pid, 이름, 누적 CPU 시간[100ns], 개인 작업 집합[bytes])을 읽는다.
    psutil은 권한 없는 프로세스마다 전체 목록을 다시 조회해 수백 개 프로세스에서 수 초가 걸린다."""
    import ctypes
    from ctypes import wintypes

    class UNICODE_STRING(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    class SPI(ctypes.Structure):  # SYSTEM_PROCESS_INFORMATION 앞부분
        _fields_ = [("NextEntryOffset", wintypes.ULONG), ("NumberOfThreads", wintypes.ULONG),
                    ("WorkingSetPrivateSize", ctypes.c_longlong), ("HardFaultCount", wintypes.ULONG),
                    ("NumberOfThreadsHighWatermark", wintypes.ULONG), ("CycleTime", ctypes.c_ulonglong),
                    ("CreateTime", ctypes.c_longlong), ("UserTime", ctypes.c_longlong),
                    ("KernelTime", ctypes.c_longlong), ("ImageName", UNICODE_STRING),
                    ("BasePriority", wintypes.LONG), ("UniqueProcessId", ctypes.c_void_p)]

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
        out.append((pid, name, e.UserTime + e.KernelTime, e.WorkingSetPrivateSize))
        if not e.NextEntryOffset:
            break
        off += e.NextEntryOffset
    return out


class ProcessSampler:
    """직전 샘플과의 CPU 시간 차이로 CPU%를 계산한다(작업 관리자처럼 전체 코어 기준).
    Windows는 nt_process_snapshot, 그 외/실패 시 psutil 경로를 쓴다."""

    def __init__(self):
        self._procs: dict[int, psutil.Process] = {}
        self._ncpu = psutil.cpu_count() or 1
        self._prev: dict[tuple[int, str], int] = {}
        self._prev_t: Optional[float] = None
        self._nt_ok = IS_WINDOWS

    def sample(self) -> list[dict]:
        if self._nt_ok:
            try:
                return self._sample_nt()
            except Exception as e:
                log.warning("NtQuerySystemInformation 실패, psutil로 전환: %s", e)
                self._nt_ok = False
        return self._sample_psutil()

    def _sample_nt(self) -> list[dict]:
        now = time.perf_counter()
        snap = nt_process_snapshot()
        dt = (now - self._prev_t) if self._prev_t else None
        cur: dict[tuple[int, str], int] = {}
        rows = []
        for pid, name, cpu_time, priv in snap:
            if pid == 0:
                continue
            cur[(pid, name)] = cpu_time
            prev = self._prev.get((pid, name))
            cpu = 0.0
            if dt and prev is not None:
                cpu = max(0.0, min(100.0, (cpu_time - prev) / 1e7 / dt / self._ncpu * 100))
            rows.append({"pid": pid, "name": name, "cpu": round(cpu, 1), "mem_mb": round(priv / 2**20, 1)})
        self._prev, self._prev_t = cur, now
        rows.sort(key=lambda r: (r["cpu"], r["mem_mb"]), reverse=True)
        return rows

    def _sample_psutil(self) -> list[dict]:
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
        self._lock = threading.Lock()          # _snap 보호
        self._sample_lock = threading.Lock()   # sample_once 직렬화
        self._stop = threading.Event()
        self._wake = threading.Event()         # 즉시 재수집 요청
        self._first = threading.Event()        # 첫 스냅샷 완료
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

    def _sample_once(self):
        if self.mock:
            snap = mock_snapshot(self.mock_store)
        else:
            if self._proc_sampler is None:
                self._proc_sampler = ProcessSampler()
                sc = self.cfg.get("sampler", {})
                self._temp_provider = TemperatureProvider(sc.get("temp_retry_s", 30),
                                                          sc.get("lhm_http_url", "http://127.0.0.1:8085/data.json"))
                self._gpu_collector = GpuCollector(self.cfg.get("gpu", {}))
            now = time.monotonic()
            if now >= self._next_slow:
                self._next_slow = now + self.slow_s
                self._temps = self._guard("temps", self._temp_provider.read, {"cpu": None, "gpu": {}, "source": None}) or {}
                if self._temps.get("error"):
                    self._errors["temps"] = self._temps["error"]
                self._gpus = self._guard("gpu", lambda: self._gpu_collector.read(self._temps), []) or []
                for k in [k for k in self._errors if k.startswith("gpu.")]:
                    del self._errors[k]
                for k, v in self._gpu_collector.errors.items():
                    self._errors[f"gpu.{k}"] = v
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
        if not self._first.is_set():
            if self._thread and self._thread.is_alive():
                self._first.wait(timeout=8)  # 첫 수집은 샘플러 스레드가 끝내기를 기다린다
            else:  # 스레드 없이 쓰는 경우(테스트 등)만 직접 수집
                self.sample_once()
        with self._lock:
            return copy.deepcopy(self._snap)
