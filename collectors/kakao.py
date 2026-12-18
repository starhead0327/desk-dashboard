"""카카오톡 PC 채팅창 화면 따기(5번 페이지: 2·3·4분할 보기).

- 열려 있는 KakaoTalk.exe 채팅창(입력칸 RICHEDIT50W가 있는 EVA_Window_Dblclk)만 찾는다. 다른 프로그램 창은 캡처하지 않는다.
- PrintWindow(PW_RENDERFULLCONTENT)로 창 하나만 그리고, 대화 목록 부분(위 방 이름 줄·아래 입력칸·스크롤 막대 제외)만 잘라 보낸다.
  같은 칸에서 글씨가 더 커 보이게. 다른 창에 가려져 있어도 되지만, 최소화된 창은 그릴 화면이 없다.
- 그림은 메모리에만 잠깐 두고 디스크에 저장하지 않는다. PNG는 표준 라이브러리 zlib로 직접 만든다(Pillow 불필요).
- 읽음('1') 처리는 카카오톡이 스스로 정한다. 채팅창을 열면 그 방은 읽음 처리된다.
- 방 열기: 메인 창 채팅 탭 검색창에 이름을 넣고 Enter. 메시지 입력·전송은 하지 않는다.
- 최근 방 이름은 이 PC의 데이터 폴더(kakao_recent.json)에만 둔다.
"""
from __future__ import annotations

import logging
import struct
import sys
import threading
import time
import zlib
from typing import Optional

log = logging.getLogger("desk.kakao")

KAKAO_EXE = "kakaotalk.exe"
CHAT_CLASS = "EVA_Window_Dblclk"
INPUT_CLASS = "RICHEDIT50W"
LIST_CLASS = "EVA_VH_ListControl_Dblclk"   # 채팅창 안의 대화 목록(위 방 이름 줄·아래 입력칸 제외)
SCROLL_CLASS = "_EVA_CustomScrollCtrl"
PW_RENDERFULLCONTENT = 2
MAX_SIDE = 2400          # 이상한 크기의 창은 캡처하지 않는다(메모리 보호)
MIN_INTERVAL_S = 0.8     # 같은 창을 여러 기기가 동시에 요청해도 이보다 자주 그리지 않는다
RECENT_MAX = 30


# ---------------- PNG (표준 라이브러리만) ----------------
def png_rgb(width: int, height: int, rgb: bytes, level: int = 6) -> bytes:
    """RGB 바이트(행 우선, 위→아래) → PNG. 행마다 필터 0."""
    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), level)) + chunk(b"IEND", b"")


def bgra_to_rgb(bgra: bytes) -> bytes:
    n = len(bgra) // 4
    out = bytearray(n * 3)
    out[0::3] = bgra[2::4]
    out[1::3] = bgra[1::4]
    out[2::3] = bgra[0::4]
    return bytes(out)


def crop_bgra(width: int, height: int, bgra: bytes, box: tuple[int, int, int, int]) -> tuple[int, int, bytes]:
    """BGRA 그림에서 (x0, y0, x1, y1) 부분만. 범위를 벗어나면 그림 안으로 줄인다."""
    x0, y0, x1, y1 = box
    x0, y0 = max(0, min(x0, width)), max(0, min(y0, height))
    x1, y1 = max(x0, min(x1, width)), max(y0, min(y1, height))
    if (x0, y0, x1, y1) == (0, 0, width, height) or x1 - x0 < 8 or y1 - y0 < 8:
        return width, height, bgra
    stride = width * 4
    rows = [bgra[y * stride + x0 * 4:y * stride + x1 * 4] for y in range(y0, y1)]
    return x1 - x0, y1 - y0, b"".join(rows)


def downscale_rgb(width: int, height: int, rgb: bytes, max_w: int) -> tuple[int, int, bytes]:
    """정수 배율로 줄이기(가장 가까운 픽셀). 태블릿 칸이 작을 때 전송량을 줄인다.
    결과 폭이 max_w보다 작아지지 않게 내림 배율을 쓴다(글자가 흐려지지 않게): 760→650이면 줄이지 않음."""
    f = width // max_w if max_w > 0 else 1
    if f < 2:
        return width, height, rgb
    nw, nh = width // f, height // f
    stride = width * 3
    rows = []
    for y in range(nh):
        row = rgb[(y * f) * stride:(y * f) * stride + nw * f * 3]
        # 한 행에서 f픽셀마다 하나씩: 채널별 슬라이스로 C 속도
        out = bytearray(nw * 3)
        out[0::3] = row[0::3 * f]
        out[1::3] = row[1::3 * f]
        out[2::3] = row[2::3 * f]
        rows.append(bytes(out))
    return nw, nh, b"".join(rows)


# ---------------- Win32 ----------------
class _Win:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as wt

        self.ct, self.wt = ctypes, wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        g = ctypes.WinDLL("gdi32", use_last_error=True)
        H = wt.HWND
        self.ENUM = ctypes.WINFUNCTYPE(wt.BOOL, H, wt.LPARAM)
        for name, args, res in [
            ("EnumWindows", [self.ENUM, wt.LPARAM], wt.BOOL),
            ("EnumChildWindows", [H, self.ENUM, wt.LPARAM], wt.BOOL),
            ("GetClassNameW", [H, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
            ("GetWindowTextLengthW", [H], ctypes.c_int),
            ("GetWindowTextW", [H, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
            ("GetWindowThreadProcessId", [H, ctypes.POINTER(wt.DWORD)], wt.DWORD),
            ("IsWindowVisible", [H], wt.BOOL),
            ("IsWindow", [H], wt.BOOL),
            ("IsIconic", [H], wt.BOOL),
            ("GetWindowRect", [H, ctypes.POINTER(wt.RECT)], wt.BOOL),
            ("GetDC", [H], wt.HDC),
            ("ReleaseDC", [H, wt.HDC], ctypes.c_int),
            ("PrintWindow", [H, wt.HDC, wt.UINT], wt.BOOL),
            ("ShowWindow", [H, ctypes.c_int], wt.BOOL),
            ("SetForegroundWindow", [H], wt.BOOL),
            ("FindWindowExW", [H, H, wt.LPCWSTR, wt.LPCWSTR], H),
            ("SendMessageW", [H, wt.UINT, wt.WPARAM, ctypes.c_void_p], ctypes.c_ssize_t),
            ("PostMessageW", [H, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL),
            ("GetForegroundWindow", [], H),
            ("IsHungAppWindow", [H], wt.BOOL),
            ("SendMessageTimeoutW", [H, wt.UINT, wt.WPARAM, ctypes.c_void_p, wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t)], ctypes.c_ssize_t),
            ("SetWindowPos", [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT], wt.BOOL),
            ("FlashWindow", [H, wt.BOOL], wt.BOOL),
        ]:
            f = getattr(u, name)
            f.argtypes, f.restype = args, res
        try:  # 이 스레드만 DPI 인식: 배율 125%·150% 화면에서도 실제 픽셀 크기로 캡처
            u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            self.set_dpi = u.SetThreadDpiAwarenessContext
        except AttributeError:
            self.set_dpi = None
        for name, args, res in [
            ("CreateCompatibleDC", [wt.HDC], wt.HDC),
            ("CreateCompatibleBitmap", [wt.HDC, ctypes.c_int, ctypes.c_int], wt.HBITMAP),
            ("SelectObject", [wt.HDC, wt.HGDIOBJ], wt.HGDIOBJ),
            ("DeleteObject", [wt.HGDIOBJ], wt.BOOL),
            ("DeleteDC", [wt.HDC], wt.BOOL),
            ("GetDIBits", [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT], ctypes.c_int),
        ]:
            f = getattr(g, name)
            f.argtypes, f.restype = args, res
        self.u, self.g = u, g

    def cls(self, h) -> str:
        b = self.ct.create_unicode_buffer(128)
        self.u.GetClassNameW(h, b, 128)
        return b.value

    def title(self, h) -> str:
        n = self.u.GetWindowTextLengthW(h)
        if n <= 0:
            return ""
        b = self.ct.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(h, b, n + 1)
        return b.value

    def pid(self, h) -> int:
        p = self.wt.DWORD(0)
        self.u.GetWindowThreadProcessId(h, self.ct.byref(p))
        return int(p.value)

    def has_child_class(self, h, name: str) -> bool:
        found = []

        def cb(c, _):
            if self.cls(c) == name:
                found.append(c)
                return False
            return True

        self.u.EnumChildWindows(h, self.ENUM(cb), 0)
        return bool(found)

    def top_windows(self) -> list[int]:
        out: list[int] = []

        def cb(h, _):
            out.append(int(h))
            return True

        self.u.EnumWindows(self.ENUM(cb), 0)
        return out

    def rect(self, h) -> tuple[int, int]:
        r = self.wt.RECT()
        self.u.GetWindowRect(h, self.ct.byref(r))
        return r.right - r.left, r.bottom - r.top

    def content_box(self, h) -> Optional[tuple[int, int, int, int]]:
        """채팅창 안 대화 목록의 위치(창 왼쪽 위 기준, 오른쪽 스크롤 막대 제외). 못 찾으면 None."""
        lst = self.u.FindWindowExW(h, None, LIST_CLASS, None)
        if not lst or not self.u.IsWindowVisible(lst):
            return None
        wr, lr = self.wt.RECT(), self.wt.RECT()
        self.u.GetWindowRect(h, self.ct.byref(wr))
        self.u.GetWindowRect(lst, self.ct.byref(lr))
        x1 = lr.right
        for parent in (lst, h):   # 목록 안 또는 채팅창 바로 아래의 스크롤 막대 중 목록 오른쪽에 겹치는 것
            sc = None
            for _ in range(8):
                sc = self.u.FindWindowExW(parent, sc, SCROLL_CLASS, None)
                if not sc:
                    break
                if not self.u.IsWindowVisible(sc):
                    continue
                sr = self.wt.RECT()
                self.u.GetWindowRect(sc, self.ct.byref(sr))
                if lr.left < sr.left < lr.right and sr.top < lr.bottom and sr.bottom > lr.top:
                    x1 = min(x1, sr.left)
        return (lr.left - wr.left, lr.top - wr.top, x1 - wr.left, lr.bottom - wr.top)

    def capture(self, h, content_only: bool = True) -> Optional[tuple[int, int, bytes]]:
        """창 하나를 BGRA로 그린다(content_only면 대화 목록 부분만). 실패하면 None."""
        ct, wt = self.ct, self.wt
        old = self.set_dpi(ct.c_void_p(-4)) if self.set_dpi else None  # PER_MONITOR_AWARE_V2
        try:
            w, hgt = self.rect(h)
            if not (0 < w <= MAX_SIDE and 0 < hgt <= MAX_SIDE):
                return None
            sdc = self.u.GetDC(None)
            mdc = self.g.CreateCompatibleDC(sdc)
            bmp = self.g.CreateCompatibleBitmap(sdc, w, hgt)
            prev = self.g.SelectObject(mdc, bmp)
            try:
                if not self.u.PrintWindow(h, mdc, PW_RENDERFULLCONTENT):
                    return None

                class BIH(ct.Structure):
                    _fields_ = [("biSize", wt.DWORD), ("biWidth", ct.c_long), ("biHeight", ct.c_long),
                                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ct.c_long), ("biYPelsPerMeter", ct.c_long),
                                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

                bih = BIH()
                bih.biSize, bih.biWidth, bih.biHeight = ct.sizeof(BIH), w, -hgt  # 음수 = 위→아래
                bih.biPlanes, bih.biBitCount = 1, 32
                buf = ct.create_string_buffer(w * hgt * 4)
                self.g.SelectObject(mdc, prev)
                if self.g.GetDIBits(mdc, bmp, 0, hgt, buf, ct.byref(bih), 0) != hgt:
                    return None
                box = self.content_box(h) if content_only else None   # 같은 DPI 문맥에서 재야 좌표가 맞다
                return crop_bgra(w, hgt, buf.raw, box) if box else (w, hgt, buf.raw)
            finally:
                self.g.SelectObject(mdc, prev)  # 비트맵을 DC에서 빼낸 뒤 지운다(두 번 불러도 무해)
                self.g.DeleteObject(bmp)
                self.g.DeleteDC(mdc)
                self.u.ReleaseDC(None, sdc)
        finally:
            if old:
                self.set_dpi(old)

    def child(self, parent, cls: str, after=None):
        return self.u.FindWindowExW(parent, after, cls, None)

    def set_text(self, h, text: str) -> bool:
        """WM_SETTEXT. 카톡이 응답 없음이면 기다리지 않고(SMTO_ABORTIFHUNG) 1.5초 안에 포기한다."""
        res = self.ct.c_size_t(0)
        return bool(self.u.SendMessageTimeoutW(h, 0x000C, 0, self.ct.c_wchar_p(text), 0x0002, 1500, self.ct.byref(res)))

    def press_enter(self, h) -> None:
        self.u.PostMessageW(h, 0x0100, 0x0D, 0x001C0001)   # WM_KEYDOWN VK_RETURN
        self.u.PostMessageW(h, 0x0101, 0x0D, 0xC01C0001)   # WM_KEYUP

    def bring_front(self, h) -> bool:
        """창을 다른 창들 위로 올린다. 키 입력을 흉내 내지 않는다(다른 앱에 Alt가 가지 않게).
        Windows가 백그라운드 프로그램의 '활성화'를 막으면 위에 보이게만 하고 작업 표시줄에서 깜빡이게 한다."""
        if self.u.IsIconic(h):
            self.u.ShowWindow(h, 9)  # SW_RESTORE
        flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
        self.u.SetWindowPos(h, self.wt.HWND(-1), 0, 0, 0, 0, flags)   # HWND_TOPMOST로 잠깐 올렸다가
        self.u.SetWindowPos(h, self.wt.HWND(-2), 0, 0, 0, 0, flags)   # HWND_NOTOPMOST로 되돌림(맨 위에 고정되지 않게)
        if not self.u.SetForegroundWindow(h):
            self.u.FlashWindow(h, True)
        return not self.u.IsIconic(h)


# ---------------- 서비스 ----------------
class KakaoService:
    def __init__(self, cfg: Optional[dict] = None, mock: bool = False, recent_path=None) -> None:
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.mock = mock
        self._lock = threading.Lock()
        self._open_lock = threading.Lock()
        self._recent_lock = threading.Lock()
        self._pids: tuple[float, set[int]] = (0.0, set())
        self._png: dict[int, tuple[int, int, bytes, int, int]] = {}  # id → (서명, 요청 폭, png, w, h)
        self._mock_open: list[dict] = []
        # 최근 방 이름(열려 있던 채팅창 제목). 이 PC의 데이터 폴더에만 저장한다.
        self._recent_path = recent_path
        self._recent: list[str] = self._load_recent()
        self._cache: dict[int, tuple[float, int, int, int, bytes]] = {}  # id → (시각, 서명, w, h, rgb)
        self._win: Optional[_Win] = None
        self._reason: Optional[str] = None
        if not self.enabled:
            self._reason = "설정에서 꺼져 있습니다(kakao.enabled)"
        elif not mock:
            if sys.platform != "win32":
                self._reason = "Windows에서만 동작합니다"
            else:
                try:
                    self._win = _Win()
                except Exception as e:  # pragma: no cover - Windows API 로드 실패
                    self._reason = f"Windows API를 불러오지 못했습니다: {e}"

    # ---- 최근 방 ----
    def _load_recent(self) -> list[str]:
        if not self._recent_path:
            return []
        try:
            import json
            v = json.loads(open(self._recent_path, encoding="utf-8").read())
            return [x for x in v if isinstance(x, str)][:RECENT_MAX] if isinstance(v, list) else []
        except Exception:
            return []

    def _touch_recent(self, titles: list[str], front: bool = False) -> None:
        """front=True(직접 연 방)는 맨 앞으로, 아니면 처음 보는 이름만 앞에 더한다(폴링마다 순서가 섞이지 않게)."""
        with self._recent_lock:   # 목록·캡처·열기 요청이 동시에 와도 같은 파일을 겹쳐 쓰지 않게
            self._touch_recent_locked(titles, front)

    def _touch_recent_locked(self, titles: list[str], front: bool) -> None:
        titles = [t for t in titles if t]
        if not front:
            titles = [t for t in titles if t not in self._recent]
        new = list(dict.fromkeys(titles + self._recent))[:RECENT_MAX]
        if new == self._recent:
            return
        self._recent = new
        if self._recent_path:
            try:
                import json
                from pathlib import Path
                Path(self._recent_path).parent.mkdir(parents=True, exist_ok=True)
                tmp = str(self._recent_path) + ".tmp"
                open(tmp, "w", encoding="utf-8").write(json.dumps(new, ensure_ascii=False))
                import os
                os.replace(tmp, self._recent_path)
            except Exception as e:
                log.debug("recent save failed: %s", e)

    def recent(self) -> list[str]:
        return list(self._recent)

    # ---- 목록 ----
    def _kakao_pids(self, max_age: float = 5.0) -> set[int]:
        """KakaoTalk.exe 프로세스 번호(5초 캐시: 캡처마다 전체 프로세스를 돌지 않게)."""
        at, pids = self._pids
        if time.monotonic() - at < max_age:
            return pids
        import psutil
        out = set()
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == KAKAO_EXE:
                out.add(p.pid)
        self._pids = (time.monotonic(), out)
        return out

    def windows(self) -> dict:
        if self.mock:
            ws = [{"id": 1001, "title": "Mock 가족방", "minimized": False, "w": 420, "h": 720},
                  {"id": 1002, "title": "Mock 팀 프로젝트", "minimized": False, "w": 420, "h": 720},
                  {"id": 1003, "title": "Mock 친구", "minimized": True, "w": 420, "h": 720}] + self._mock_open
            self._touch_recent([w["title"] for w in ws])
            return {"available": True, "running": True, "windows": ws}
        if not self._win:
            return {"available": False, "running": False, "windows": [], "reason": self._reason}
        pids = self._kakao_pids(max_age=0)
        if not pids:
            return {"available": True, "running": False, "windows": []}
        w = self._win
        out = []
        for h in w.top_windows():
            try:
                if w.pid(h) not in pids or not w.u.IsWindowVisible(h) or w.cls(h) != CHAT_CLASS:
                    continue
                if not w.has_child_class(h, INPUT_CLASS):  # 입력칸이 없으면 메인 창(친구·채팅 목록)
                    continue
                title = w.title(h)
                if not title:
                    continue
                cw, ch = w.rect(h)
                out.append({"id": h, "title": title, "minimized": bool(w.u.IsIconic(h)), "w": cw, "h": ch})
            except Exception:
                continue
        self._touch_recent([x["title"] for x in out])
        return {"available": True, "running": True, "windows": out}

    def _main_window(self) -> Optional[int]:
        """카카오톡 메인 창(친구·채팅 목록). 트레이로 숨겨져 있어도 창은 남아 있다."""
        w = self._win
        pids = self._kakao_pids()
        found = []
        for h in w.top_windows():
            try:
                # 제목 없는 숨은 보조 창(EVA_Window_Dblclk)도 많아서, 제목이 있고 검색창까지 찾히는 창만 메인으로 본다
                if w.pid(h) in pids and w.cls(h) == CHAT_CLASS and w.title(h) \
                        and not w.has_child_class(h, INPUT_CLASS) and self._search_box(h):
                    found.append(h)
            except Exception:
                continue
        found.sort(key=lambda h: not w.u.IsWindowVisible(h))  # 보이는 창(최소화 포함) 우선
        return found[0] if found else None

    def _search_box(self, main: int) -> Optional[int]:
        """메인 창 → EVA_ChildWindow → 두 번째 EVA_Window(채팅 탭) → Edit(검색창)."""
        w = self._win
        cw = w.child(main, "EVA_ChildWindow")
        if not cw:
            return None
        first = w.child(cw, "EVA_Window")
        second = w.child(cw, "EVA_Window", first) if first else None
        return w.child(second, "Edit") if second else None

    def _is_chat(self, h: int) -> bool:
        """그 창 하나만 확인: KakaoTalk.exe의 보이는 채팅창(입력칸 있음)인지. 다른 프로그램 창은 거부."""
        w = self._win
        try:
            return bool(w.u.IsWindow(h)) and w.pid(h) in self._kakao_pids() and bool(w.u.IsWindowVisible(h)) \
                and w.cls(h) == CHAT_CLASS and w.has_child_class(h, INPUT_CLASS) and bool(w.title(h))
        except Exception:
            return False

    # ---- 캡처 ----
    def _mock_shot(self, h: int) -> tuple[int, int, bytes]:
        w, hgt = 210, 360
        base = {1001: (186, 206, 224), 1002: (40, 44, 52)}.get(h, (90, 90, 90))
        tick = int(time.time() // 5) % 4  # 5초마다 바뀌는 가짜 말풍선
        rows = []
        for y in range(hgt):
            bubble = 260 - tick * 30 <= y < 280 - tick * 30
            px = bytes((254, 229, 0)) if bubble else bytes(base)
            rows.append(bytes(base) * 100 + px * 100 + bytes(base) * 10)
        return w, hgt, b"".join(rows)

    def shot(self, h: int, max_w: int = 0, since: Optional[int] = None) -> dict:
        """{status: ok|same|minimized|gone|error, sig, png?}. since가 지금 서명과 같으면 그림 없이 same."""
        if not self.mock and not self._win:
            return {"status": "error", "error": self._reason or "사용할 수 없습니다"}
        # 카톡이 멈춰 캡처가 오래 걸려도 요청이 줄줄이 쌓여 서버 전체가 멈추지 않게 2초만 기다린다
        if not self._lock.acquire(timeout=2):
            return {"status": "error", "error": "다른 화면을 따는 중입니다 · 잠시 후 다시"}
        try:
            now = time.monotonic()
            c = self._cache.get(h)
            if c and now - c[0] < MIN_INTERVAL_S:
                _, sig, w, hgt, rgb = c
            else:
                if self.mock:
                    if h not in (1001, 1002, 1003) and not any(x["id"] == h for x in self._mock_open):
                        return {"status": "gone"}
                    if h == 1003:
                        return {"status": "minimized"}
                    w, hgt, rgb = self._mock_shot(h)
                else:
                    if not self._is_chat(h):
                        self._cache.pop(h, None)
                        self._png.pop(h, None)
                        return {"status": "gone"}
                    if self._win.u.IsIconic(h):
                        return {"status": "minimized"}
                    if self._win.u.IsHungAppWindow(h):
                        return {"status": "error", "error": "카카오톡이 응답하지 않습니다"}
                    got = self._win.capture(h)
                    if not got:
                        return {"status": "error", "error": "화면을 그리지 못했습니다"}
                    w, hgt, bgra = got
                    rgb = bgra_to_rgb(bgra)
                sig = zlib.crc32(rgb) & 0x7FFFFFFF
                self._cache[h] = (now, sig, w, hgt, rgb)
                for k in [k for k, v in self._cache.items() if now - v[0] > 60]:
                    self._cache.pop(k, None)  # 닫힌 창의 그림은 1분 뒤 메모리에서 버린다
                    self._png.pop(k, None)
            if since is not None and since == sig:
                return {"status": "same", "sig": sig}
            p = self._png.get(h)
            if p and p[0] == sig and p[1] == max_w:   # 같은 화면·같은 폭이면 압축을 다시 하지 않음(기기 여러 대)
                return {"status": "ok", "sig": sig, "png": p[2], "w": p[3], "h": p[4]}
            w2, h2, rgb2 = downscale_rgb(w, hgt, rgb, max_w)
            png = png_rgb(w2, h2, rgb2, level=1)
            self._png[h] = (sig, max_w, png, w2, h2)
            return {"status": "ok", "sig": sig, "png": png, "w": w2, "h": h2}
        finally:
            self._lock.release()

    def open(self, name: str) -> dict:
        """방 이름으로 PC 카카오톡에서 채팅창을 연다: 채팅 탭 검색창에 이름을 넣고 Enter(맨 위 결과).
        열리면 그 창 정보를, 못 찾으면 오류를 준다. 메시지 입력·전송은 하지 않는다."""
        name = (name or "").strip()
        if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
            return {"ok": False, "error": "방 이름을 확인해 주세요"}
        if self.mock:
            hit = next((x for x in self.windows()["windows"] if x["title"] == name), None)
            if not hit:
                hit = {"id": 2000 + len(self._mock_open), "title": name, "minimized": False, "w": 420, "h": 720}
                self._mock_open.append(hit)
                self._touch_recent([name], front=True)
            return {"ok": True, "id": hit["id"], "title": hit["title"]}
        if not self._win:
            return {"ok": False, "error": self._reason or "사용할 수 없습니다"}
        with self._open_lock:
            have = {x["title"]: x["id"] for x in self.windows()["windows"]}
            if name in have:  # 이미 열려 있으면 그 창을 쓴다(최소화돼 있으면 복원)
                h = have[name]
                if self._win.u.IsIconic(h):
                    self._win.u.ShowWindow(h, 4)  # SW_SHOWNOACTIVATE
                self._touch_recent([name], front=True)
                return {"ok": True, "id": h, "title": name, "already": True}
            if not self._kakao_pids(max_age=0):
                return {"ok": False, "error": "PC에서 카카오톡이 실행 중이 아닙니다"}
            main = self._main_window()
            box = self._search_box(main) if main else None
            if not box:
                return {"ok": False, "error": "카카오톡 채팅 목록의 검색창을 찾지 못했습니다(로그인·잠금 상태 확인)"}
            if self._win.u.IsHungAppWindow(main):
                return {"ok": False, "error": "카카오톡이 응답하지 않습니다"}
            before = set(have.values())
            fg0 = int(self._win.u.GetForegroundWindow() or 0)
            try:
                if not self._win.set_text(box, name):
                    return {"ok": False, "error": "카카오톡이 응답하지 않습니다"}
                time.sleep(0.5)               # 목록이 걸러질 시간
                self._win.press_enter(box)
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    time.sleep(0.25)
                    now = self.windows()["windows"]
                    new = [x for x in now if x["id"] not in before]
                    if new:
                        exact = next((x for x in new if x["title"] == name), new[0])
                        self._touch_recent([exact["title"]], front=True)
                        return {"ok": True, "id": exact["id"], "title": exact["title"]}
                    # 이름 일부가 이미 열린 방과 맞으면 새 창 없이 그 창이 앞으로 온다
                    fg = int(self._win.u.GetForegroundWindow() or 0)
                    if fg != fg0 and fg in before:
                        hit = next(x for x in now if x["id"] == fg) if any(x["id"] == fg for x in now) else None
                        if hit:
                            return {"ok": True, "id": fg, "title": hit["title"], "already": True}
                return {"ok": False, "error": f"'{name}' 방을 찾지 못했습니다"}
            finally:
                try:
                    self._win.set_text(box, "")   # 검색창 비우기(채팅 목록 원래대로)
                except Exception:
                    pass

    def focus(self, h: int) -> dict:
        """PC에서 그 채팅창을 앞으로(최소화돼 있으면 복원). 카톡 채팅창이 아니면 거부."""
        if self.mock:
            return {"ok": h in (1001, 1002, 1003) or any(x["id"] == h for x in self._mock_open)}
        if not self._win or not self._is_chat(h):
            return {"ok": False, "error": "열려 있는 카카오톡 채팅창이 아닙니다"}
        return {"ok": self._win.bring_front(h)}
