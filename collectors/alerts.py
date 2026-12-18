"""경고 판정 (순수 로직). 기준값은 config.json의 alerts에서 바꾼다."""
from __future__ import annotations

import ntpath
from typing import Any, Optional

DEFAULT_ALERTS = {
    "enabled": True,
    "cpu_temp_c": 85,
    "gpu_temp_c": 85,
    "ram_pct": 90,
    "disk_free_pct": 10,
    "proc_cpu_pct": 50,
    "proc_cpu_seconds": 30,
}


def _num(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) else None


class AlertEngine:
    def __init__(self, cfg: Optional[dict] = None):
        self.cfg = {**DEFAULT_ALERTS, **(cfg or {})}
        self._since: dict[tuple[int, str], float] = {}

    def evaluate(self, *, cpu: Optional[dict], gpus: list[dict], ram: Optional[dict], disk: Optional[dict],
                 rows: list[dict], now: float, disks: Optional[list[dict]] = None) -> list[dict[str, Any]]:
        c = self.cfg
        if not c.get("enabled", True):
            return []
        alerts: list[dict[str, Any]] = []
        t = _num((cpu or {}).get("temp"))
        if t is not None and t >= c["cpu_temp_c"]:
            alerts.append({"id": "cpu_temp", "card": "cpu", "title": "CPU 온도 높음",
                           "detail": f"{t:.0f}℃ (기준 {c['cpu_temp_c']}℃)",
                           "target": {"type": "breakdown", "kind": "cpu"}})
        for g in gpus or []:
            gt = _num(g.get("temp"))
            if gt is not None and gt >= c["gpu_temp_c"]:
                alerts.append({"id": f"gpu_temp:{g.get('luid')}", "card": "gpu", "title": "GPU 온도 높음",
                               "detail": f"{g.get('name', 'GPU')} {gt:.0f}℃ (기준 {c['gpu_temp_c']}℃)",
                               "target": {"type": "breakdown", "kind": "gpu", "gpu": g.get("luid")}})
        ru = _num((ram or {}).get("usage"))
        if ru is not None and ru >= c["ram_pct"]:
            alerts.append({"id": "ram", "card": "ram", "title": "메모리 부족",
                           "detail": f"사용률 {ru:.0f}% (기준 {c['ram_pct']}%)",
                           "target": {"type": "breakdown", "kind": "ram"}})
        # 기본 드라이브(disk_path)는 id "disk_free", 그 밖의 드라이브(D: 등)는 "disk_free:D:"
        def drive(p):  # "D:\\data" → "D:" (같은 드라이브면 경고 한 번만)
            p = str(p or "")
            return (ntpath.splitdrive(p)[0] or p).upper()
        main = drive((disk or {}).get("path")) if disk else None
        drives = ([disk] if disk else []) + [d for d in (disks or []) if d and drive(d.get("path")) != main]
        for i, d in enumerate(drives):
            fp = _num(d.get("free_pct"))
            if fp is not None and fp < c["disk_free_pct"]:
                path = d.get("path") or "C:"
                alerts.append({"id": "disk_free" if (i == 0 and disk) else f"disk_free:{path}", "card": "disk",
                               "path": drive(path), "title": f"{path} 공간 부족",
                               "detail": f"남은 공간 {fp:.0f}% (기준 {c['disk_free_pct']}% 미만)", "target": None})

        # 단일 프로세스 CPU 지속 과부하 (이동평균 기준이라 잠깐 내려가도 바로 끊기지 않음)
        hot = set()
        for r in rows or []:
            v = _num(r.get("cpu_avg", r.get("cpu")))
            if v is None or v < c["proc_cpu_pct"]:
                continue
            key = (r["pid"], r.get("name") or "")
            hot.add(key)
            start = self._since.setdefault(key, now)
            dur = now - start
            if dur >= c["proc_cpu_seconds"]:
                alerts.append({"id": f"proc_cpu:{r['pid']}", "card": "proc", "title": "프로세스 CPU 과부하",
                               "detail": f"{r.get('name')} CPU {v:.0f}% · {int(dur)}초째",
                               "target": {"type": "process", "pid": r["pid"], "name": r.get("name")}})
        self._since = {k: v for k, v in self._since.items() if k in hot}
        return alerts
