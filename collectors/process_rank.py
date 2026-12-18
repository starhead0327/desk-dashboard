"""프로세스 순위·묶기·리소스별 상세(breakdown) 계산. 하드웨어와 무관한 순수 로직이라 mock/실제 모드가 공유한다.

행(row) 형식 (SystemSampler가 1초마다 만든다):
    {pid, name, cpu, mem_mb, disk_bps, gpu_by: {luid: util%}, vram_by: {luid: MB}}
"""
from __future__ import annotations

from collections import deque
from typing import Any, Callable, Iterable, Optional

DEFAULT_WEIGHTS = {"cpu": 0.4, "memory": 0.2, "gpu": 0.3, "disk": 0.1}
DEFAULT_BADGES = {"cpu_pct": 10.0, "gpu_pct": 10.0, "mem_pct": 5.0, "disk_mbps": 5.0}
SORT_KEYS = ("load", "cpu", "memory", "gpu", "disk")


class LoadRanker:
    """최근 N개 샘플 이동평균 + 정규화 가중합으로 '종합 부하' 점수를 매긴다."""

    def __init__(self, cfg: Optional[dict] = None, fast_interval_s: float = 1.0):
        cfg = cfg or {}
        w = {**DEFAULT_WEIGHTS, **(cfg.get("weights") or {})}
        total = sum(max(0.0, float(v)) for v in w.values()) or 1.0
        self.weights = {k: max(0.0, float(v)) / total for k, v in w.items()}  # 합이 1이 되게
        self.window = max(1, int(round(float(cfg.get("smooth_seconds", 5)) / max(0.1, fast_interval_s))))
        self.disk_ref_bps = float(cfg.get("disk_ref_mbps", 50)) * 2**20
        self.badges = {**DEFAULT_BADGES, **(cfg.get("badges") or {})}
        self._hist: dict[tuple[int, str], deque] = {}

    def update(self, rows: list[dict], total_ram_mb: float) -> list[dict]:
        """rows에 cpu_avg, gpu, gpu_avg, disk_avg, mem_pct, score, badges를 채워 돌려준다."""
        seen = {}
        total_ram_mb = total_ram_mb or 1.0
        for r in rows:
            key = (r["pid"], r["name"])
            gpu_now = max((r.get("gpu_by") or {}).values(), default=0.0)
            h = self._hist.get(key) or deque(maxlen=self.window)
            h.append((r.get("cpu") or 0.0, gpu_now, r.get("disk_bps") or 0.0))
            seen[key] = h
            n = len(h)
            cpu_avg = sum(x[0] for x in h) / n
            gpu_avg = sum(x[1] for x in h) / n
            disk_avg = sum(x[2] for x in h) / n
            mem_pct = (r.get("mem_mb") or 0.0) / total_ram_mb * 100
            r["gpu"] = round(gpu_now, 1)
            r["vram_mb"] = round(sum((r.get("vram_by") or {}).values()), 1)
            r["cpu_avg"], r["gpu_avg"], r["disk_avg"] = round(cpu_avg, 1), round(gpu_avg, 1), round(disk_avg)
            r["mem_pct"] = round(mem_pct, 2)
            parts = {
                "cpu": min(1.0, cpu_avg / 100),
                "memory": min(1.0, mem_pct / 100),
                "gpu": min(1.0, gpu_avg / 100),
                "disk": min(1.0, disk_avg / self.disk_ref_bps) if self.disk_ref_bps else 0.0,
            }
            r["score"] = round(100 * sum(self.weights.get(k, 0) * v for k, v in parts.items()), 2)
            r["badges"] = self._badges(cpu_avg, gpu_avg, mem_pct, disk_avg)
        self._hist = seen
        return rows

    def _badges(self, cpu, gpu, mem_pct, disk_bps) -> list[str]:
        b = self.badges
        out = []
        if cpu >= b["cpu_pct"]:
            out.append("CPU")
        if gpu >= b["gpu_pct"]:
            out.append("GPU")
        if mem_pct >= b["mem_pct"]:
            out.append("RAM")
        if disk_bps >= b["disk_mbps"] * 2**20:
            out.append("DISK")
        return out


def _sort_value(r: dict, sort: str) -> tuple:
    if sort == "cpu":
        return (r.get("cpu_avg", r.get("cpu", 0)), r.get("mem_mb", 0))
    if sort == "memory":
        return (r.get("mem_mb", 0), r.get("cpu_avg", 0))
    if sort == "gpu":
        return (r.get("gpu_avg", 0), r.get("vram_mb", 0))
    if sort == "disk":
        return (r.get("disk_avg", 0), r.get("cpu_avg", 0))
    return (r.get("score", 0), r.get("cpu_avg", 0))


def group_by_app(rows: Iterable[dict], protect_fn: Optional[Callable[[int, str], Optional[str]]] = None) -> list[dict]:
    """같은 이름의 프로세스를 앱 하나로 합친다(값은 합계, GPU%는 100 상한)."""
    groups: dict[str, dict] = {}
    for r in rows:
        k = (r.get("name") or "?").lower()
        g = groups.get(k)
        if g is None:
            g = groups[k] = {"name": r.get("name") or "?", "pid": r["pid"], "pids": [], "count": 0,
                             "cpu": 0.0, "cpu_avg": 0.0, "mem_mb": 0.0, "mem_pct": 0.0, "gpu": 0.0, "gpu_avg": 0.0,
                             "vram_mb": 0.0, "disk_bps": 0.0, "disk_avg": 0.0, "score": 0.0, "badges": [],
                             "gpu_by": {}, "vram_by": {}, "killable": True, "_top": -1.0}
        g["count"] += 1
        g["pids"].append(r["pid"])
        for f in ("cpu", "cpu_avg", "mem_mb", "mem_pct", "gpu", "gpu_avg", "vram_mb", "disk_bps", "disk_avg", "score"):
            g[f] += r.get(f) or 0.0
        for luid, v in (r.get("gpu_by") or {}).items():
            g["gpu_by"][luid] = g["gpu_by"].get(luid, 0.0) + v
        for luid, v in (r.get("vram_by") or {}).items():
            g["vram_by"][luid] = g["vram_by"].get(luid, 0.0) + v
        for b in r.get("badges") or []:
            if b not in g["badges"]:
                g["badges"].append(b)
        if r.get("killable") is False:
            g["killable"] = False
        weight = (r.get("score") or 0) + (r.get("mem_mb") or 0) / 1e6
        if weight > g["_top"]:  # 대표 PID = 가장 무거운 프로세스
            g["_top"], g["pid"] = weight, r["pid"]
    out = []
    for g in groups.values():
        g.pop("_top", None)
        for f in ("gpu", "gpu_avg"):
            g[f] = min(100.0, g[f])
        g["gpu_by"] = {k: min(100.0, v) for k, v in g["gpu_by"].items()}
        for f in ("cpu", "cpu_avg", "mem_mb", "gpu", "gpu_avg", "vram_mb", "score"):
            g[f] = round(g[f], 2 if f == "score" else 1)
        g["mem_pct"] = round(g["mem_pct"], 2)
        g["disk_bps"], g["disk_avg"] = round(g["disk_bps"]), round(g["disk_avg"])
        g["pids"].sort()
        out.append(g)
    return out


def process_view(rows: list[dict], sort: str = "load", group: bool = True, limit: int = 12,
                 protect_fn: Optional[Callable] = None) -> list[dict]:
    """프로세스 패널용: 정렬·묶기·개수 제한. 행은 가벼운 사본으로 돌려준다."""
    sort = sort if sort in SORT_KEYS else "load"
    items = group_by_app(rows, protect_fn) if group else [dict(r) for r in rows]
    items.sort(key=lambda r: _sort_value(r, sort), reverse=True)
    out = []
    for r in items[: max(1, min(int(limit), 80))]:
        r.pop("gpu_by", None)
        r.pop("vram_by", None)
        r.setdefault("count", 1)
        out.append(r)
    return out


def breakdown(kind: str, rows: list[dict], *, group: bool = True, limit: int = 150, total_ram_mb: float = 0.0,
              used_ram_mb: Optional[float] = None, cpu_total: Optional[float] = None,
              adapters: Optional[list[dict]] = None, gpu: Optional[str] = None) -> dict[str, Any]:
    """리소스별 상세. kind: cpu | ram | gpu. 값 내림차순 + '나머지 합계'."""
    items = group_by_app(rows) if group else [dict(r) for r in rows]
    out: dict[str, Any] = {"kind": kind, "group": group}
    if kind == "cpu":
        for r in items:
            r["value"] = r.get("cpu") or 0.0
        items = [r for r in items if r["value"] > 0]
        out.update(unit="%", total=cpu_total, scale=100.0)
    elif kind == "ram":
        for r in items:
            r["value"] = r.get("mem_mb") or 0.0
            r["pct"] = round(r["value"] / total_ram_mb * 100, 2) if total_ram_mb else None
        items = [r for r in items if r["value"] > 0]
        out.update(unit="MB", total=used_ram_mb, scale=total_ram_mb or None, total_mb=total_ram_mb)
        if used_ram_mb is not None:
            other = used_ram_mb - sum(r["value"] for r in items)
            out["non_process_mb"] = round(max(0.0, other), 1)  # 커널·드라이버·캐시 등 프로세스 밖 사용량
    elif kind == "gpu":
        adapters = adapters or []
        luid = gpu or (adapters[0]["luid"] if adapters else None)
        for r in items:
            r["value"] = round((r.get("gpu_by") or {}).get(luid, 0.0), 1) if luid else 0.0
            r["vram"] = round((r.get("vram_by") or {}).get(luid, 0.0), 1) if luid else 0.0
        items = [r for r in items if r["value"] > 0 or r["vram"] > 0]
        out.update(unit="%", scale=100.0, gpu=luid, adapters=adapters,
                   total=next((a.get("usage") for a in adapters if a.get("luid") == luid), None))
    else:
        raise ValueError(f"알 수 없는 리소스: {kind}")

    key = (lambda r: (r["value"], r.get("vram", 0))) if kind == "gpu" else (lambda r: r["value"])
    items.sort(key=key, reverse=True)
    shown, rest = items[:limit], items[limit:]
    for r in shown:
        r.pop("gpu_by", None)
        r.pop("vram_by", None)
        r.setdefault("count", 1)
    out["rows"] = [{k: r.get(k) for k in ("pid", "name", "count", "pids", "value", "pct", "vram", "cpu", "mem_mb",
                                          "killable", "badges")} for r in shown]
    out["rest"] = {"count": sum(r.get("count", 1) for r in rest), "value": round(sum(r["value"] for r in rest), 1)}
    out["sum"] = round(sum(r["value"] for r in items), 1)
    out["process_count"] = sum(r.get("count", 1) for r in items)
    return out


def top_apps(rows: list[dict], luids: Optional[Iterable[str]] = None, n_cpu: int = 2, n_ram: int = 3,
             n_gpu: int = 2) -> dict[str, Any]:
    """1번 페이지 카드용 상위 사용 앱(앱별로 묶은 값).

    cpu: 최근 평균 CPU% 상위 n_cpu, ram: 메모리 상위 n_ram, gpu: 어댑터(luid)별 사용률 상위 n_gpu.
    사용량이 0인 앱은 넣지 않는다(쉬는 GPU에 '0%' 앱 두 줄이 보이지 않게).
    """
    groups = group_by_app(rows)

    def pick(key: Callable[[dict], float], n: int, digits: int = 1) -> list[dict]:
        items = [(key(g), g) for g in groups]
        items = [x for x in items if x[0] > 0]
        items.sort(key=lambda x: x[0], reverse=True)
        return [{"name": g["name"], "pid": g["pid"], "count": g["count"], "value": round(v, digits)}
                for v, g in items[:n]]

    out: dict[str, Any] = {
        "cpu": pick(lambda g: g.get("cpu_avg") or 0.0, n_cpu),
        "ram": pick(lambda g: g.get("mem_mb") or 0.0, n_ram, 0),
        "gpu": {},
    }
    for luid in luids or []:
        if luid:
            out["gpu"][luid] = pick(lambda g, l=luid: (g.get("gpu_by") or {}).get(l, 0.0), n_gpu)
    return out
