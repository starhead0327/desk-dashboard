"""되돌릴 수 없는 내장 동작(전원 끄기 등)을 바로 실행하지 않고, 취소할 수 있는 카운트다운을 거친다.

- 버튼(덱·빠른 실행)이나 묶음 동작의 그 단계에 이르면 COUNTDOWN_S초 뒤에 실행하도록 걸어 두기만 한다.
- 그동안 태블릿(POST /api/power/cancel, 토큰 필요)이나 PC(이 PC 화면에 뜨는 확인 창의 [취소], 또는 localhost 대시보드)에서 취소할 수 있다.
- 한 번에 하나만 걸린다. 서버가 그 사이 꺼지면 실행하지 않는다(스레드와 함께 사라짐).
- LAN 토큰을 가진 누군가가 API를 불러도 PC 앞 사람이 볼 수 있고 취소할 수 있는 시간이 생긴다.
"""
from __future__ import annotations

import logging
import secrets
import sys
import threading
import time
from typing import Callable, Optional

log = logging.getLogger("desk.power")

COUNTDOWN_S = 10.0
# 되돌릴 수 없는 내장 동작. 재시작·로그오프 같은 동작을 BUILTINS에 새로 넣으면 여기에도 넣는다(tests/test_power_guard.py가 확인).
IRREVERSIBLE = frozenset({"power_off"})


class _MessageBoxNotice:
    """이 PC 화면 맨 위에 뜨는 확인 창(MessageBoxW). [취소]나 창 닫기(X)를 누르면 on_cancel. 서버가 창을 닫을 수 있다.
    서버가 숨김 창으로 실행돼도 보이는 것을 실측했다(창을 닫으면 IDCANCEL로 돌아옴)."""
    TITLE = "desk-dashboard"

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
        u.MessageBoxW.restype = ctypes.c_int
        u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
        u.FindWindowW.restype = wt.HWND
        u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
        self.u = u

    def show(self, label: str, seconds: float, on_cancel: Callable[[], None]):
        state = {"closing": False, "hwnd": None}
        done = threading.Event()   # MessageBox가 돌아옴(창이 닫힘)
        title = f"{self.TITLE} · {label} 예정 {secrets.token_hex(2)}"   # 이번 창만 찾을 수 있게
        text = (f"{int(seconds)}초 뒤에 '{label}'을(를) 실행합니다.\n\n"
                "취소하려면 [취소]를 누르세요(태블릿에서도 취소할 수 있습니다).\n[확인]은 이 창만 닫고 그대로 진행합니다.")
        # OKCANCEL | ICONWARNING | DEFBUTTON2([취소]가 기본: 치던 Enter·Space가 [확인]을 누르지 않게) | SYSTEMMODAL | SETFOREGROUND | TOPMOST
        MB = 0x1 | 0x30 | 0x100 | 0x1000 | 0x10000 | 0x40000

        def run():
            try:
                r = self.u.MessageBoxW(None, text, title, MB)
            except Exception as e:   # pragma: no cover - 창을 못 띄우면 태블릿 취소만
                log.warning("확인 창을 띄우지 못했습니다: %s", e)
                return
            finally:
                done.set()
            if r == 2 and not state["closing"]:   # IDCANCEL(사용자가 [취소]·X)
                on_cancel()

        threading.Thread(target=run, name="power-notice", daemon=True).start()

        class Handle:
            def tick(_, left: float) -> None:   # 제목에 남은 초
                h = state["hwnd"] or self.u.FindWindowW("#32770", title)
                if h:
                    state["hwnd"] = h
                    self.u.SetWindowTextW(h, f"{self.TITLE} · {label} {max(0, int(left + 0.99))}초 전")

            def close(_) -> None:
                state["closing"] = True

                def post() -> None:   # 창이 아직 안 떴을 수 있다(막 걸자마자 취소): 잠깐 기다리며 찾는다
                    deadline = time.monotonic() + 3.0
                    while True:
                        h = state["hwnd"] or self.u.FindWindowW("#32770", title)
                        if h:
                            self.u.PostMessageW(h, 0x0010, 0, 0)   # WM_CLOSE
                            return
                        if not done.is_set() and time.monotonic() < deadline:
                            time.sleep(0.05)
                            continue
                        return

                if not done.is_set():
                    threading.Thread(target=post, name="power-notice-close", daemon=True).start()

        return Handle()


class PowerCountdown:
    def __init__(self, seconds: float = COUNTDOWN_S, notice=None, mock: bool = False) -> None:
        self.seconds = float(seconds)
        self._lock = threading.Lock()
        self._p: Optional[dict] = None   # 걸려 있는 것: {id, label, until(monotonic), at(벽시계), ev, notice}
        self._last: Optional[dict] = None   # 마지막 결과 {label, result: done|cancelled|failed, by, at}
        self.history: list[tuple[float, str, str]] = []   # (시각, label, 결과) 시험용
        self._closed = False   # 서버 종료 중: 새로 걸지 않는다
        if notice is None and not mock and sys.platform == "win32":
            try:
                notice = _MessageBoxNotice()
            except Exception as e:   # pragma: no cover
                log.warning("PC 확인 창을 쓸 수 없습니다: %s", e)
        self._notice = notice

    def start(self, label: str, fn: Callable[[], None]) -> dict:
        """seconds초 뒤에 fn을 실행하도록 건다. 이미 걸려 있으면 새로 걸지 않는다(started False)."""
        with self._lock:
            if self._closed:
                return {"started": False, "error": "서버를 끄는 중이라 실행하지 않습니다", **self._status_locked()}
            if self._p:
                return {"started": False, **self._status_locked()}
            p = {"id": secrets.token_hex(4), "label": label, "until": time.monotonic() + self.seconds,
                 "at": time.time(), "ev": threading.Event(), "notice": None}
            self._p = p
        log.warning("%s: %d초 뒤 실행 예정(취소 가능)", label, int(self.seconds))
        if self._notice:
            try:
                n = self._notice.show(label, self.seconds, lambda: self.cancel("pc_notice", p["id"]))
            except Exception as e:
                log.warning("확인 창 실패: %s", e)
                n = None
            with self._lock:   # 창을 띄우는 사이 취소됐으면 cancel은 창을 못 봤다: 여기서 닫는다
                p["notice"] = n
                gone = p["ev"].is_set()
            if n and gone:
                try:
                    n.close()
                except Exception:
                    pass
            if gone:
                return {"started": False, **self.status()}   # 창을 띄우는 사이 취소됨
        threading.Thread(target=self._run, args=(p, fn), name="power-countdown", daemon=True).start()
        return {"started": True, **self.status()}

    def _run(self, p: dict, fn: Callable[[], None]) -> None:
        while not p["ev"].wait(min(1.0, max(0.0, p["until"] - time.monotonic()))):
            left = p["until"] - time.monotonic()
            if left <= 0:
                break
            n = p["notice"]
            if n:
                try:
                    n.tick(left)
                except Exception:
                    pass
        with self._lock:
            if p["ev"].is_set() or self._p is not p:
                return   # 취소됨(cancel이 정리)
            self._p = None   # 이제부터는 취소할 수 없다
        n = p["notice"]
        if n:
            try:
                n.close()
            except Exception:
                pass
        try:
            fn()
            self._finish(p, "done", "")
        except Exception as e:
            log.warning("%s 실패: %s", p["label"], e)
            self._finish(p, "failed", str(e)[:120])

    def _finish(self, p: dict, result: str, by: str) -> None:
        with self._lock:
            self._last = {"label": p["label"], "result": result, "by": by, "at": time.time()}
        self.history.append((time.time(), p["label"], result))

    def cancel(self, by: str = "tablet", pid: Optional[str] = None) -> bool:
        """걸려 있는 것을 취소. pid를 주면 그것일 때만(PC 확인 창이 늦게 닫혀 다음 것을 취소하지 않게). 없거나 이미 실행 중이면 False."""
        with self._lock:
            p = self._p
            if not p or (pid is not None and p["id"] != pid):
                return False
            p["ev"].set()
            self._p = None
            n = p["notice"]   # 아직 None이면 start가 창을 띄운 뒤 닫는다
        if n and by != "pc_notice":
            try:
                n.close()   # 태블릿에서 취소하면 PC 확인 창도 닫는다
            except Exception:
                pass
        log.warning("%s 취소됨(%s)", p["label"], by)
        self._finish(p, "cancelled", by)
        return True

    def close(self, by: str = "server") -> bool:
        """서버 종료: 걸려 있던 것을 취소하고 이후로는 새로 걸지 않는다. 취소한 것이 있으면 True."""
        with self._lock:
            self._closed = True
        return self.cancel(by)

    def _status_locked(self) -> dict:
        p = self._p
        if not p:
            return {"pending": False, "seconds": self.seconds, "last": self._last}
        return {"pending": True, "id": p["id"], "label": p["label"], "seconds": self.seconds,
                "left": round(max(0.0, p["until"] - time.monotonic()), 1), "last": self._last}

    def status(self) -> dict:
        with self._lock:
            return self._status_locked()
