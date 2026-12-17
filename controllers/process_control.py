"""프로세스 상세 조회 / 안전한 종료.

종료 조건(모두 만족해야 함):
  1) confirm == True  (UI의 2단계 확인 절차를 거쳤다는 표시)
  2) name 이 현재 PID의 실제 이름과 일치 (PID 재사용 방지)
  3) 차단 리스트(이름) 및 보호 PID(0, 4, 서버 자신, 서버를 띄운 python 런처)에 해당하지 않음
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Optional

import psutil

log = logging.getLogger(__name__)

DEFAULT_BLOCKLIST = [
    "System", "Idle", "System Idle Process", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "smss.exe", "svchost.exe", "dwm.exe", "explorer.exe",
]


def _protected_pids() -> set[int]:
    pids = {0, 4, os.getpid()}
    # Windows venv의 python.exe / py.exe는 런처 → 실제 인터프리터(자식) 구조라 조상 런처도 서버의 일부다.
    try:
        for parent in psutil.Process(os.getpid()).parents():
            n = parent.name().lower()
            if not (n.startswith("python") or n in ("py.exe", "pyw.exe", "uvicorn.exe")):
                break
            pids.add(parent.pid)
    except (psutil.Error, OSError):
        pass
    return pids


class KillResult(Exception):
    def __init__(self, status: int, body: dict):
        super().__init__(body.get("error") or "")
        self.status = status
        self.body = body


class ProcessController:
    def __init__(self, blocklist: Optional[list[str]] = None, mock_store: Any = None):
        names = blocklist if blocklist else DEFAULT_BLOCKLIST
        # 설정 파일에서 항목이 빠져도 필수 차단 항목은 항상 유지
        self.blocklist = {n.lower() for n in set(names) | set(DEFAULT_BLOCKLIST)}
        self.protected_pids = _protected_pids()
        self.mock = mock_store

    # ---- 판정 ----
    def block_reason(self, pid: int, name: Optional[str]) -> Optional[str]:
        if pid in self.protected_pids:
            return "보호된 PID(시스템 또는 대시보드 서버 자신)"
        if name and name.lower() in self.blocklist:
            return f"차단 리스트에 있는 프로세스({name})"
        return None

    # ---- 상세 ----
    def details(self, pid: int) -> Optional[dict]:
        if self.mock is not None:
            p = self.mock.get(pid)
            if not p:
                return None
            d = dict(p)
        else:
            try:
                proc = psutil.Process(pid)
                with proc.oneshot():
                    d = {"pid": pid, "name": proc.name()}
                    d["status"] = _safe(proc.status)
                    d["exe"] = _safe(proc.exe)
                    d["username"] = _safe(proc.username)
                    d["ppid"] = _safe(proc.ppid)
                    d["threads"] = _safe(proc.num_threads)
                    mem = _safe(proc.memory_info)
                    d["working_set_mb"] = round(mem.rss / 2**20, 1) if mem else None
                    ct = _safe(proc.create_time)
                    d["started_at"] = datetime.fromtimestamp(ct).isoformat(timespec="seconds") if ct else None
            except (psutil.NoSuchProcess, ValueError, OverflowError):
                return None
            except (psutil.Error, OSError) as e:
                return {"pid": pid, "name": None, "error": str(e)}
        reason = self.block_reason(pid, d.get("name"))
        d["killable"] = reason is None
        d["block_reason"] = reason
        return d

    # ---- 종료 ----
    def kill(self, pid: int, name: Optional[str], confirm: bool) -> dict:
        if not confirm:
            raise KillResult(400, {"ok": False, "error": "확인 절차(confirm=true)가 필요합니다."})
        if not name:
            raise KillResult(400, {"ok": False, "error": "프로세스 이름(name)이 필요합니다."})
        if pid in self.protected_pids:
            raise KillResult(403, {"ok": False, "error": self.block_reason(pid, None)})

        if self.mock is not None:
            p = self.mock.get(pid)
            if not p:
                raise KillResult(404, {"ok": False, "error": f"PID {pid} 없음"})
            actual = p["name"]
        else:
            try:
                proc = psutil.Process(pid)
                actual = proc.name()
            except (psutil.NoSuchProcess, ValueError, OverflowError):
                raise KillResult(404, {"ok": False, "error": f"PID {pid} 없음"})
            except (psutil.Error, OSError) as e:
                raise KillResult(403, {"ok": False, "error": f"조회 실패: {e}"})

        if actual.lower() != name.lower():
            raise KillResult(409, {"ok": False, "error": f"PID {pid}의 이름이 '{actual}'(으)로 바뀌었습니다. 목록을 새로고침하세요."})
        reason = self.block_reason(pid, actual)
        if reason:
            raise KillResult(403, {"ok": False, "error": reason})

        if self.mock is not None:
            self.mock.remove(pid)
            return {"ok": True, "pid": pid, "name": actual, "terminated": True, "mock": True}

        try:
            proc.terminate()
            gone, alive = psutil.wait_procs([proc], timeout=3)
        except psutil.NoSuchProcess:
            gone, alive = [proc], []
        except psutil.AccessDenied:
            raise KillResult(403, {"ok": False, "error": "권한 부족(관리자 권한 프로세스일 수 있음)"})
        except (psutil.Error, OSError) as e:
            raise KillResult(403, {"ok": False, "error": f"종료 실패: {e}"})
        log.info("process kill pid=%s name=%s terminated=%s", pid, actual, not alive)
        return {"ok": True, "pid": pid, "name": actual, "terminated": not alive}


def _safe(fn):
    try:
        return fn()
    except (psutil.Error, OSError):
        return None
