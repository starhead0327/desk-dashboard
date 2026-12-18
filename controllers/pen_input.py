"""6번 페이지 '펜 패드': 태블릿 펜 움직임을 이 PC의 펜 입력으로 넣는다(와콤 펜 태블릿처럼).

- Windows 10(1809)+ 합성 펜 입력(CreateSyntheticPointerDevice / InjectSyntheticPointerInput). 드라이버 설치 없음.
  Windows Ink를 쓰는 프로그램(그림·필기·PDF 서명)에는 필압·기울기까지 펜 입력으로 들어간다.
- 태블릿 좌표는 0–1 비율로만 받고, 고른 모니터의 화면 좌표(실제 픽셀)로 바꾼다.
- 기본 꺼짐: config pen.enabled가 true이거나 이 PC(localhost) 화면에서 켰을 때만 입력한다.
- 펜이 닿은 채로 입력이 끊기면(와이파이 끊김·탭 닫힘) CONTACT_TIMEOUT_S 뒤 스스로 펜을 뗀다(끌기가 끝없이 이어지지 않게).
- 관리자 권한으로 실행된 창에는 Windows가 입력을 막는다(UIPI).
- 집 네트워크에서만(home_only, 기본 켬): 공유기(기본 게이트웨이) MAC의 해시가 등록한 집 네트워크와 같을 때만 켠다.
  NET_CHECK_S마다 확인해, 집이 아니면 즉시 끄고 집으로 돌아오면(설정 enabled이고 사용자가 끄지 않았으면) 다시 켠다.
"""
from __future__ import annotations

import logging
import math
import sys
import threading
import time
from contextlib import contextmanager
from typing import Callable, Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

# 태블릿이 보내는 상태 비트
F_RANGE, F_CONTACT, F_BARREL, F_ERASER = 1, 2, 4, 8

# Windows 상수(winuser.h)
PT_PEN = 3
POINTER_FEEDBACK_DEFAULT = 1
PF_INRANGE, PF_INCONTACT, PF_FIRSTBUTTON, PF_SECONDBUTTON = 0x2, 0x4, 0x10, 0x20
PF_DOWN, PF_UPDATE, PF_UP = 0x10000, 0x20000, 0x40000
PEN_FLAG_BARREL, PEN_FLAG_INVERTED, PEN_FLAG_ERASER = 0x1, 0x2, 0x4
PEN_MASK_PRESSURE, PEN_MASK_TILT_X, PEN_MASK_TILT_Y = 0x1, 0x4, 0x8
CHANGE_NONE, FIRST_DOWN, FIRST_UP, SECOND_DOWN, SECOND_UP = 0, 1, 2, 3, 4

MOCK_MONITORS = [
    {"left": 0, "top": 0, "width": 1920, "height": 1080, "primary": True},
    {"left": 1920, "top": 0, "width": 2560, "height": 1440, "primary": False},
]


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


class _Win:
    """user32 합성 포인터 API와 모니터 목록(ctypes)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class POINTER_INFO(ctypes.Structure):
            _fields_ = [("pointerType", ctypes.c_uint32), ("pointerId", ctypes.c_uint32), ("frameId", ctypes.c_uint32),
                        ("pointerFlags", ctypes.c_uint32), ("sourceDevice", ctypes.c_void_p), ("hwndTarget", ctypes.c_void_p),
                        ("ptPixelLocation", POINT), ("ptHimetricLocation", POINT),
                        ("ptPixelLocationRaw", POINT), ("ptHimetricLocationRaw", POINT),
                        ("dwTime", ctypes.c_uint32), ("historyCount", ctypes.c_uint32), ("InputData", ctypes.c_int32),
                        ("dwKeyStates", ctypes.c_uint32), ("PerformanceCount", ctypes.c_uint64),
                        ("ButtonChangeType", ctypes.c_int)]

        class POINTER_PEN_INFO(ctypes.Structure):
            _fields_ = [("pointerInfo", POINTER_INFO), ("penFlags", ctypes.c_uint32), ("penMask", ctypes.c_uint32),
                        ("pressure", ctypes.c_uint32), ("rotation", ctypes.c_uint32),
                        ("tiltX", ctypes.c_int32), ("tiltY", ctypes.c_int32)]

        class POINTER_TOUCH_INFO(ctypes.Structure):   # 공용체 크기를 맞추려고만 둔다
            _fields_ = [("pointerInfo", POINTER_INFO), ("touchFlags", ctypes.c_uint32), ("touchMask", ctypes.c_uint32),
                        ("rcContact", RECT), ("rcContactRaw", RECT), ("orientation", ctypes.c_uint32),
                        ("pressure", ctypes.c_uint32)]

        class _U(ctypes.Union):
            _fields_ = [("touchInfo", POINTER_TOUCH_INFO), ("penInfo", POINTER_PEN_INFO)]

        class POINTER_TYPE_INFO(ctypes.Structure):
            _fields_ = [("type", ctypes.c_uint32), ("u", _U)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wt.DWORD)]

        self.ct, self.POINT, self.RECT, self.MONITORINFO = ctypes, POINT, RECT, MONITORINFO
        self.POINTER_TYPE_INFO = POINTER_TYPE_INFO
        u = ctypes.WinDLL("user32", use_last_error=True)
        self.u = u
        u.CreateSyntheticPointerDevice.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        u.CreateSyntheticPointerDevice.restype = ctypes.c_void_p
        u.InjectSyntheticPointerInput.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINTER_TYPE_INFO), ctypes.c_uint32]
        u.InjectSyntheticPointerInput.restype = wt.BOOL
        u.DestroySyntheticPointerDevice.argtypes = [ctypes.c_void_p]
        u.DestroySyntheticPointerDevice.restype = None
        self.MONENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)
        u.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p, self.MONENUM, wt.LPARAM]
        u.EnumDisplayMonitors.restype = wt.BOOL
        u.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]
        u.GetMonitorInfoW.restype = wt.BOOL
        try:
            u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            self.set_dpi = u.SetThreadDpiAwarenessContext
        except AttributeError:
            self.set_dpi = None

    @contextmanager
    def dpi_aware(self):
        """이 스레드만 모니터별 DPI 인식: 배율 125%·150% 화면에서도 실제 픽셀 좌표로 다룬다(끝나면 되돌림)."""
        old = self.set_dpi(self.ct.c_void_p(-4)) if self.set_dpi else None
        try:
            yield
        finally:
            if old:
                self.set_dpi(self.ct.c_void_p(old))

    def monitors(self) -> list[dict]:
        out: list[dict] = []

        def cb(hmon, _hdc, _rc, _lp):
            mi = self.MONITORINFO()
            mi.cbSize = self.ct.sizeof(self.MONITORINFO)
            if self.u.GetMonitorInfoW(hmon, self.ct.byref(mi)):
                r = mi.rcMonitor
                out.append({"left": r.left, "top": r.top, "width": r.right - r.left, "height": r.bottom - r.top,
                            "primary": bool(mi.dwFlags & 1)})
            return True

        self.u.EnumDisplayMonitors(None, None, self.MONENUM(cb), 0)
        return out

    def create(self) -> int:
        h = self.u.CreateSyntheticPointerDevice(PT_PEN, 1, POINTER_FEEDBACK_DEFAULT)
        if not h:
            raise OSError(self.ct.get_last_error(), "CreateSyntheticPointerDevice 실패")
        return h

    def destroy(self, h: int) -> None:
        self.u.DestroySyntheticPointerDevice(h)

    def inject(self, dev: int, flags: int, x: int, y: int, pressure: int, tilt_x: int, tilt_y: int,
               pen_flags: int, change: int) -> int:
        """성공하면 0, 실패하면 Windows 오류 번호. x·y는 화면 좌표(실제 픽셀)."""
        info = self.POINTER_TYPE_INFO()
        info.type = PT_PEN
        pen = info.u.penInfo
        pi = pen.pointerInfo
        pi.pointerType = PT_PEN
        pi.pointerFlags = flags
        # 합성 포인터 좌표는 '가상 화면 왼쪽 위' 기준이다(InjectTouchInput과 다름). 주 모니터 왼쪽·위에
        # 다른 모니터가 있으면 화면 좌표와 어긋나므로 가상 화면 원점을 뺀다(이 PC에서 확인).
        vx, vy = self.u.GetSystemMetrics(76), self.u.GetSystemMetrics(77)   # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
        pi.ptPixelLocation.x, pi.ptPixelLocation.y = x - vx, y - vy
        pi.ButtonChangeType = change
        pen.penFlags = pen_flags
        pen.penMask = PEN_MASK_PRESSURE | PEN_MASK_TILT_X | PEN_MASK_TILT_Y
        pen.pressure, pen.tiltX, pen.tiltY = pressure, tilt_x, tilt_y
        if self.u.InjectSyntheticPointerInput(dev, self.ct.byref(info), 1):
            return 0
        return self.ct.get_last_error() or -1


class PenInput:
    CONTACT_TIMEOUT_S = 0.6   # 펜이 닿은 채 이만큼 소식이 없으면 뗀다(태블릿은 닿아 있는 동안 0.12초마다 신호를 보냄)
    RANGE_TIMEOUT_S = 2.0     # 펜을 띄운 채(호버) 소식이 없으면 범위 밖으로
    MON_CACHE_S = 5.0
    NET_CHECK_S = 15.0        # 집 네트워크인지 다시 보는 간격
    UNKNOWN_GRACE = 3         # 집에 있다가 네트워크를 못 읽은 것이 이만큼 이어져야 끈다(ARP 한두 번 실패로 획이 끊기지 않게)

    def __init__(self, cfg: Optional[dict] = None, mock: bool = False,
                 net_fn: Optional[Callable[[], Optional[str]]] = None):
        cfg = cfg or {}
        self.mock = mock
        self.config_enabled = bool(cfg.get("enabled", False))
        self.home_only = bool(cfg.get("home_only", True))
        self.home_networks: list[str] = [str(x) for x in (cfg.get("home_networks") or []) if x and isinstance(x, str)]
        if net_fn is None:
            if mock:
                net_fn = lambda: "gw-mock-home"   # noqa: E731 (mock: 늘 같은 네트워크)
            else:
                from collectors.netinfo import network_signature as net_fn
        self._net_fn = net_fn
        self.network: Optional[str] = None   # 지금 네트워크 서명(밖으로 내보내지 않음)
        self.at_home: Optional[bool] = None  # None: 아직 모름
        # 켜 두기를 바라는지(설정 enabled 또는 PC에서 켬). 네트워크 때문에 꺼져도 남아 있어 집으로 돌아오면 다시 켠다.
        # PC에서 직접 끄면 False → 집에 돌아와도 저절로 켜지 않는다.
        self._want = self.config_enabled
        self._misses = 0
        self._net_seq = 0                    # 늦게 끝난 옛 확인 결과가 새 결과를 덮지 않게
        self.on = self.config_enabled and not self.home_only   # 집 네트워크 확인 뒤에 켠다(check_network)
        self.supported = mock or IS_WINDOWS
        self.error = "" if self.supported else "Windows에서만 쓸 수 있습니다"
        self._win: Optional[_Win] = None
        self._dev: Optional[int] = None
        self._lock = threading.RLock()
        self._range = self._contact = False
        self._pos = (0, 0)
        self._pen_flags = 0
        self._last = 0.0
        self._mons: list[dict] = []
        self._mons_at = 0.0
        self.stats = {"batches": 0, "events": 0, "failed": 0, "last_at": None}
        self.frames: list[tuple] = []   # mock: 넣은 입력 기록(테스트용)
        self._closed = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._net_thread: Optional[threading.Thread] = None
        if not mock and IS_WINDOWS:
            try:
                self._win = _Win()
            except Exception as e:   # 아주 오래된 Windows(1809 이전)에는 함수가 없다
                self.supported, self.error = False, f"이 Windows에서는 펜 입력을 넣을 수 없습니다({e})"
        if self.home_only and self.supported:
            self.check_network()   # 첫 확인은 바로(공유기 MAC은 보통 ARP 캐시에 있어 수 ms)

    # ---------- 수명 ----------
    def start(self) -> None:
        if self._thread or not self.supported:
            return
        self._thread = threading.Thread(target=self._watchdog, name="pen-watchdog", daemon=True)
        self._thread.start()
        if self.home_only:
            # 네트워크 확인은 따로 돈다(ARP가 늦어도 펜 떼기 감시가 밀리지 않게)
            self._net_thread = threading.Thread(target=self._net_watch, name="pen-net", daemon=True)
            self._net_thread.start()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self.on = False          # 종료 중에 들어온 요청이 장치를 다시 만들지 않게
            self._closed = True
            self._release_aware()
            if self._dev and self._win:
                try:
                    self._win.destroy(self._dev)
                except Exception:
                    pass
            self._dev = None

    def _watchdog(self) -> None:
        while not self._stop.wait(0.1):
            self.tick()

    def _net_watch(self) -> None:
        while not self._stop.wait(self.NET_CHECK_S):
            self.check_network()

    # ---------- 집 네트워크 ----------
    def check_network(self) -> Optional[bool]:
        """지금 네트워크가 집인지 확인하고, 집 전용이면 켜고 끈다. 반환: 집이면 True."""
        with self._lock:
            self._net_seq += 1
            seq = self._net_seq
        sig = self._read_sig()
        with self._lock:
            if self._closed:
                return None
            if seq != self._net_seq:        # 그사이 더 새 확인이 시작됐다 → 이 결과는 버린다
                return self.at_home
            if sig is None and self.at_home and self.network in self.home_networks:   # 등록을 지웠으면 유예 없음
                self._misses += 1
                if self._misses < self.UNKNOWN_GRACE:
                    return True             # 잠깐 못 읽은 것은 집에 그대로 있는 것으로 본다
            else:
                self._misses = 0
            home = bool(sig) and sig in self.home_networks
            self.network, self.at_home = sig, home
            if not self.home_only:
                return home
            if not home and self.on:
                log.info("집 네트워크가 아니어서 펜 입력을 껐습니다")
                self._release_aware()
                self.on = False
            elif home and self._want and not self.on:
                log.info("집 네트워크라 펜 입력을 켰습니다")
                self.on = True
            return home

    def _read_sig(self) -> Optional[str]:
        try:
            return self._net_fn()
        except Exception as e:
            log.debug("네트워크 확인 실패: %s", e)
            return None

    def add_home(self) -> dict:
        """지금 네트워크를 집으로 등록한다. 반환: {ok, home_networks 또는 error}.
        이 호출이 직접 읽은 서명을 쓴다(같은 때 도는 다른 확인의 옛 값을 등록하지 않게)."""
        sig = self._read_sig()
        with self._lock:
            if not sig:
                return {"ok": False, "error": "지금 네트워크를 알아내지 못했습니다(공유기에 연결되어 있는지 확인하세요)"}
            if sig in self.home_networks:
                self.home_networks.remove(sig)   # 다시 등록하면 맨 뒤로(8개를 넘길 때 지금 집이 빠지지 않게)
            self.home_networks.append(sig)
            self.home_networks = self.home_networks[-8:]
            nets = list(self.home_networks)
        self.check_network()   # 등록했으니 집 → 설정대로 켠다
        return {"ok": True, "home_networks": nets}

    def clear_home(self) -> dict:
        with self._lock:
            self.home_networks = []
        self.check_network()   # 집 전용이면 꺼진다
        return {"ok": True, "home_networks": []}

    def probe(self) -> dict:
        """고장 점검: 합성 펜 장치를 만들었다 바로 지워 본다(입력은 넣지 않음). 쓰는 중인 장치가 있으면 그대로 둔다."""
        if not self.supported:
            return {"ok": False, "detail": self.error or "지원하지 않습니다"}
        if self.mock:
            return {"ok": True, "detail": "mock 장치"}
        with self._lock:
            if self._closed:
                return {"ok": False, "detail": "서버가 끝나는 중입니다"}
            if self._dev:
                return {"ok": True, "detail": "펜 입력 장치 사용 중(정상)"}
            try:
                h = self._win.create()
            except OSError as e:
                return {"ok": False, "detail": f"펜 장치를 만들지 못했습니다({e})"}
            try:
                self._win.destroy(h)
            except Exception:
                pass
        return {"ok": True, "detail": "펜 장치 만들기·지우기 정상"}

    def tick(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            idle = now - self._last
            stale = (self._contact and idle > self.CONTACT_TIMEOUT_S) or \
                    (self._range and not self._contact and idle > self.RANGE_TIMEOUT_S)
            if not stale:
                return
            if self._contact:
                log.info("펜 입력이 끊겨 펜을 뗐습니다")
            self._release_aware()

    # ---------- 상태 ----------
    def monitors(self) -> list[dict]:
        now = time.monotonic()
        if self._mons and now - self._mons_at < self.MON_CACHE_S:
            return self._mons
        if self.mock:
            mons = [dict(m) for m in MOCK_MONITORS]
        elif self._win:
            try:
                with self._win.dpi_aware():
                    mons = self._win.monitors()
            except Exception as e:
                log.warning("모니터 목록 실패: %s", e)
                mons = []
        else:
            mons = []
        mons.sort(key=lambda m: (not m["primary"], m["left"], m["top"]))   # 주 모니터가 1번
        self._mons, self._mons_at = mons, now
        return mons

    def status(self) -> dict:
        last = self.stats["last_at"]
        return {"supported": self.supported, "on": bool(self.on and self.supported), "config_enabled": self.config_enabled,
                "home_only": self.home_only, "at_home": self.at_home, "home_registered": bool(self.home_networks),
                "network_known": bool(self.network),
                "monitors": [{"i": i, "width": m["width"], "height": m["height"], "primary": m["primary"]}
                             for i, m in enumerate(self.monitors())],
                "receiving": bool(last and time.time() - last < 2),
                "contact": self._contact, "error": self.error,
                "stats": {k: self.stats[k] for k in ("batches", "events", "failed")}}

    def set_on(self, on: bool) -> Optional[str]:
        """PC에서 직접 켜고 끈다. 집 전용인데 집 네트워크가 아니면 켜지 않고 이유를 돌려준다."""
        sig = self._read_sig() if on and self.home_only else None   # 이 호출이 직접 읽은 값으로 판단
        with self._lock:
            if self._closed:
                return "서버가 끝나는 중입니다" if on else None
            if on and self.home_only and not (sig and sig in self.home_networks):
                return ("집 네트워크로 등록되지 않은 네트워크라 켤 수 없습니다. 지금 네트워크가 집이면 '이 네트워크를 집으로 등록'을 누르세요."
                        if sig else "지금 네트워크를 알아내지 못해 켤 수 없습니다(공유기에 연결되어 있는지 확인하세요).")
            if on and self.home_only:
                self._net_seq += 1                        # 이보다 먼저 시작한 확인 결과는 버린다
                self.network, self.at_home, self._misses = sig, True, 0
            if not on:
                self._release_aware()
            self.on = bool(on)
            self._want = bool(on)
            return None

    # ---------- 입력 ----------
    def feed(self, mon: int, events: list) -> dict:
        """events: [x, y, 필압, 기울기X, 기울기Y, 상태 비트] 목록. x·y·필압은 0–1, 기울기는 도(-90–90)."""
        if not self.supported:
            return {"ok": False, "error": self.error or "지원하지 않습니다"}
        if not self.on:
            return {"ok": False, "error": "펜 입력이 꺼져 있습니다"}
        mons = self.monitors()
        if not mons:
            return {"ok": False, "error": "모니터를 찾지 못했습니다"}
        m = mons[mon] if 0 <= mon < len(mons) else mons[0]
        failed = 0
        with self._lock:
            if not self.on:   # 확인 뒤 잠금을 잡기 전에 꺼졌으면(set_on(False)과 겹침) 넣지 않는다
                return {"ok": False, "error": "펜 입력이 꺼져 있습니다"}
            ctx = self._win.dpi_aware() if self._win else _nullctx()
            with ctx:
                for ev in events:
                    failed += self._one(m, ev)
            self._last = time.monotonic()
            self.stats["batches"] += 1
            self.stats["events"] += len(events)
            self.stats["failed"] += failed
            self.stats["last_at"] = time.time()
        return {"ok": True, "failed": failed, "error": self.error if failed else ""}

    def _one(self, m: dict, ev) -> int:
        x, y, p, tx, ty, f = (float(v) for v in ev)
        if not all(math.isfinite(v) for v in (x, y, p, tx, ty, f)):
            return 0   # 잘못된 값은 버린다
        f = int(f) & 15
        px = m["left"] + round(_clamp(x, 0, 1) * (m["width"] - 1))
        py = m["top"] + round(_clamp(y, 0, 1) * (m["height"] - 1))
        con = bool(f & F_CONTACT)
        rng = con or bool(f & F_RANGE)
        pf = (PEN_FLAG_BARREL if f & F_BARREL else 0) | (PEN_FLAG_ERASER | PEN_FLAG_INVERTED if f & F_ERASER else 0)
        pres = max(1, round(_clamp(p, 0, 1) * 1024)) if con else 0
        tx, ty = round(_clamp(tx, -90, 90)), round(_clamp(ty, -90, 90))
        bad = 0
        if not rng:
            self._release()
            return 0
        if con and not self._contact:
            if not self._range:   # 먼저 펜을 가져다 대고(호버) 누른다
                bad += self._send(PF_INRANGE | PF_UPDATE, px, py, 0, tx, ty, pf, CHANGE_NONE)
            self._pen_flags = pf   # 누를 때 옆 버튼이 눌려 있었으면 오른쪽 버튼(Windows가 바꿔 줌)
            bad += self._send(PF_INRANGE | PF_INCONTACT | PF_DOWN | PF_FIRSTBUTTON, px, py, pres, tx, ty, pf,
                              SECOND_DOWN if pf & PEN_FLAG_BARREL else FIRST_DOWN)
        elif con:
            bad += self._send(PF_INRANGE | PF_INCONTACT | PF_UPDATE | PF_FIRSTBUTTON, px, py, pres, tx, ty, pf, CHANGE_NONE)
        elif self._contact:
            bad += self._send(PF_INRANGE | PF_UP, px, py, 0, tx, ty, pf, self._up_change())
        else:   # 띄운 채 움직임(호버)
            self._pen_flags = pf
            bad += self._send(PF_INRANGE | PF_UPDATE, px, py, 0, tx, ty, pf, CHANGE_NONE)
        self._contact, self._range, self._pos = con, True, (px, py)
        return bad

    def _up_change(self) -> int:
        return SECOND_UP if self._pen_flags & PEN_FLAG_BARREL else FIRST_UP

    def _release_aware(self) -> None:
        """_release를 실제 픽셀 좌표 기준(DPI 인식)으로: 끝 위치가 배율 화면에서 어긋나지 않게."""
        with (self._win.dpi_aware() if self._win else _nullctx()):
            self._release()

    def _release(self) -> None:
        """펜을 떼고(닿아 있었다면) 범위 밖으로."""
        x, y = self._pos
        if self._contact:
            self._send(PF_INRANGE | PF_UP, x, y, 0, 0, 0, self._pen_flags, self._up_change())
        if self._range or self._contact:
            self._send(PF_UPDATE, x, y, 0, 0, 0, 0, CHANGE_NONE)
        self._contact = self._range = False

    def _send(self, flags: int, x: int, y: int, pres: int, tx: int, ty: int, pf: int, change: int) -> int:
        if self.mock:
            self.frames.append((flags, x, y, pres, tx, ty, pf, change))
            return 0
        if not self._win or self._closed:
            return 1
        try:
            if not self._dev:
                self._dev = self._win.create()
            err = self._win.inject(self._dev, flags, x, y, pres, tx, ty, pf, change)
        except OSError as e:
            err = e.errno or -1
        if err:
            self.error = ("관리자 권한으로 실행된 창에는 입력할 수 없습니다" if err == 5
                          else f"펜 입력을 넣지 못했습니다(Windows 오류 {err})")
            return 1
        self.error = ""
        return 0


@contextmanager
def _nullctx():
    yield
