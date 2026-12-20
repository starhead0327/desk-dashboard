"""카카오톡 PC 채팅창 화면 따기(5번 페이지: 2·3·4분할 보기).

- 열려 있는 KakaoTalk.exe 채팅창(입력칸 RICHEDIT50W가 있는 EVA_Window_Dblclk)만 찾는다. 다른 프로그램 창은 캡처하지 않는다.
- PrintWindow(PW_RENDERFULLCONTENT)로 창 하나만 그리고, 대화 목록 부분(위 방 이름 줄·아래 입력칸·스크롤 막대 제외)만 잘라 보낸다.
  같은 칸에서 글씨가 더 커 보이게. 다른 창에 가려져 있어도 된다.
- 최소화된 창은 Windows가 그리지 않으므로, 태블릿이 그 방을 보여 줄 때 '투명하게 숨기기'를 한다(kakao.keep_minimized_visible, 기본 켬):
  먼저 창을 완전히 투명(알파 0)하고 마우스가 통과하게 만든 뒤 활성화하지 않고 제자리에 복원한다. PC 화면에는 안 보이고
  클릭은 뒤 창으로 가지만, 화면 안에 있으므로 카톡이 계속 그려서 스크롤·누르기 결과가 바로 보인다
  (예전 방식인 '모든 모니터 바깥으로 옮기기'는 카톡이 다시 그리지 않아 늦었다: NOTES §25. 이미 층 창인 경우에만 그 방식을 쓴다).
  원래 위치·스타일은 기억해 두고, 사용자가 작업 표시줄·Alt+Tab으로 그 창을 고르면(앞 창이 되면) 곧바로 원래대로 보이게 한다.
  서버를 끌 때는 다시 최소화한 뒤 원래 스타일로 되돌린다. 서버가 강제로 꺼져도 되찾을 수 있게 데이터 폴더(kakao_parked.json)에 적어 둔다.
- 그림은 메모리에만 잠깐 두고 디스크에 저장하지 않는다. PNG는 표준 라이브러리 zlib로 직접 만든다(Pillow 불필요).
- 읽음('1') 처리는 카카오톡이 스스로 정한다. 채팅창을 열면 그 방은 읽음 처리된다.
- 방 열기: 메인 창 채팅 탭 검색창에 이름을 넣고 Enter. 메시지 입력·전송은 하지 않는다.
- 최근 방 이름은 이 PC의 데이터 폴더(kakao_recent.json)에만 둔다.
"""
from __future__ import annotations

import json
import logging
import os
import struct
import sys
import threading
import time
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

log = logging.getLogger("desk.kakao")

KAKAO_EXE = "kakaotalk.exe"
CHAT_CLASS = "EVA_Window_Dblclk"
INPUT_CLASS = "RICHEDIT50W"
LIST_CLASS = "EVA_VH_ListControl_Dblclk"   # 채팅창 안의 대화 목록(위 방 이름 줄·아래 입력칸 제외)
SCROLL_CLASS = "_EVA_CustomScrollCtrl"
PW_RENDERFULLCONTENT = 2
MAX_SIDE = 2400          # 이상한 크기의 창은 캡처하지 않는다(메모리 보호)
MIN_INTERVAL_S = 0.25    # 같은 창을 여러 기기가 동시에 요청해도 이보다 자주 그리지 않는다(한 번 그리기 약 25ms)
                         # 조작 중인 칸은 태블릿이 0.4초마다 받으므로 그보다 짧게(길면 옛 화면을 다시 받아 늦어 보임)
RECENT_MAX = 30
KB_IDLE_S = 30.0         # 태블릿이 이만큼 그 방을 보지 않으면 PC 키보드 연결을 저절로 끊는다
KB_GRACE_S = 1.5         # 연결 직후 앞 창이 바뀌는 중이라 끊긴 것으로 오판하지 않게
# 화면 밖 주차(최소화된 창도 보이게)
SW_SHOWNORMAL, SW_SHOWMAXIMIZED, SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE = 1, 3, 4, 7
WPF_RESTORETOMAXIMIZED, WPF_ASYNCWINDOWPLACEMENT = 0x2, 0x4
PARK_GAP = 600           # (예전 방식) 모든 모니터 오른쪽 끝에서 이만큼 더 바깥(작업 표시줄 두께만큼의 좌표 차이도 넉넉히 넘게)
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_LAYERED = 0x20, 0x80000
GHOST_BITS = WS_EX_LAYERED | WS_EX_TRANSPARENT   # 투명하게 숨긴 창: 층 창 + 마우스 통과(알파 0)
LWA_ALPHA = 0x2
WHEEL_LINES = 4.5        # 태블릿 휠 한 칸 = 대화 목록 몇 줄(실측: 카톡 휠 한 칸 약 90픽셀, 스크롤 한 줄 20픽셀)
WATCH_S = 0.1            # 화면 밖에 둔 창이 있을 때 앞 창 감시 주기(Windows가 그 창을 활성화하면 바로 되돌리게)
WATCH_IDLE_S = 0.5       # 없을 때(주인 없는 화면 밖 카톡 창만 살핌)
PARK_IDLE_S = 20.0       # 태블릿이 이만큼 그 방을 요청하지 않으면 원래대로 최소화
PARK_RETRY_S = 10.0      # 옮기기에 실패한 창은 이만큼 다시 시도하지 않는다(복원·최소화가 되풀이되지 않게)
NARROW_MIN_W = 320       # 숨긴 창을 칸에 맞춰 좁힐 때 이보다 좁게는 하지 않는다(카톡도 더 좁게는 안 줄어든다)
FIT_MIN_H = 300          # 칸에 맞춰 창 높이를 바꿀 때 최소
FIT_EXTRA_W, FIT_EXTRA_H = 24, 200   # 대화 목록 밖(테두리·방 이름 줄·입력칸) 어림값: 한 번 찍으면 실제 값으로
FIT_SLACK = 6            # 이만큼 차이는 크기를 다시 바꾸지 않는다(크기가 오락가락하지 않게)
FIT_HOLD_S = 15.0        # 다른 기기가 같은 방을 보고 있으면 그 기기가 이만큼 쉬기 전에는 창 크기를 바꾸지 않는다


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


# ---------------- 태블릿 누르기 → 창 좌표 ----------------
def tap_point(u: float, v: float, box: tuple[int, int, int, int]) -> tuple[int, int]:
    """보낸 그림(창 안 box = x0, y0, x1, y1, 실제 픽셀) 위 (u, v)(0–1) → 창 왼쪽 위 기준 픽셀. 오른쪽·아래 끝은 그림 안 마지막 픽셀."""
    x0, y0, x1, y1 = box
    return x0 + min(int(u * (x1 - x0)), x1 - x0 - 1), y0 + min(int(v * (y1 - y0)), y1 - y0 - 1)


def in_box(box: Optional[tuple[int, int, int, int]], x: int, y: int) -> bool:
    return bool(box) and box[0] <= x < box[2] and box[1] <= y < box[3]


CLICK_OUTSIDE = "대화 목록 안만 누를 수 있습니다 · 입력칸·전송·파일·통화 버튼은 PC에서 눌러 주세요"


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
            ("ShowWindowAsync", [H, ctypes.c_int], wt.BOOL),
            ("ScreenToClient", [H, ctypes.POINTER(wt.POINT)], wt.BOOL),
            ("ChildWindowFromPointEx", [H, wt.POINT, wt.UINT], H),
            ("IsChild", [H, H], wt.BOOL),
            ("AttachThreadInput", [wt.DWORD, wt.DWORD, wt.BOOL], wt.BOOL),
            ("SetFocus", [H], H),
            ("BringWindowToTop", [H], wt.BOOL),
            ("SetLayeredWindowAttributes", [H, wt.DWORD, ctypes.c_ubyte, wt.DWORD], wt.BOOL),
            ("GetLayeredWindowAttributes", [H, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_ubyte),
                                            ctypes.POINTER(wt.DWORD)], wt.BOOL),
            ("RedrawWindow", [H, ctypes.c_void_p, ctypes.c_void_p, wt.UINT], wt.BOOL),
        ]:
            f = getattr(u, name)
            f.argtypes, f.restype = args, res

        class WP(ctypes.Structure):   # WINDOWPLACEMENT
            _fields_ = [("length", wt.UINT), ("flags", wt.UINT), ("showCmd", wt.UINT),
                        ("ptMinPosition", wt.POINT), ("ptMaxPosition", wt.POINT), ("rcNormalPosition", wt.RECT)]

        self.WP = WP
        # 64비트는 GetWindowLongPtrW, 32비트 파이썬에는 그 이름이 없어 GetWindowLongW
        get = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        set_ = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
        get.argtypes, get.restype = [H, ctypes.c_int], ctypes.c_ssize_t
        set_.argtypes, set_.restype = [H, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
        self._get_long, self._set_long = get, set_
        for name, args, res in [
            ("GetWindowPlacement", [H, ctypes.POINTER(WP)], wt.BOOL),
            ("SetWindowPlacement", [H, ctypes.POINTER(WP)], wt.BOOL),
            ("GetSystemMetrics", [ctypes.c_int], ctypes.c_int),
            ("SystemParametersInfoW", [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT], wt.BOOL),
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
        """창 크기(실제 픽셀). 화면 배율이 100%가 아니어도 캡처·대화 목록 위치·창 옮기기와 같은 기준이 되게 늘 DPI 인식 상태로 잰다."""
        r = self.wt.RECT()
        with self.aware():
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

    def capture(self, h, content_only: bool = True, with_input: bool = False) -> Optional[tuple[int, int, bytes]]:
        """창 하나를 BGRA로 그린다(content_only면 대화 목록 부분만, with_input이면 아래 입력칸까지). 실패하면 None.
        잘라 낸 부분의 창 안 위치는 self.last_box(x0, y0, x1, y1)에 남긴다(태블릿 누르기 → 창 좌표)."""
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
                lst_box = self.content_box(h) if content_only else None   # 같은 DPI 문맥에서 재야 좌표가 맞다
                box = lst_box
                if box and with_input:
                    box = (0, box[1], w, hgt)   # 방 이름 줄만 빼고 입력칸까지(키보드 연결 중 친 글자가 보이게)
                # 태블릿 누르기를 받는 곳: 대화 목록만(입력칸·전송·파일·통화 버튼 등은 그림에 보여도 누르지 않음)
                self.last_list = (max(0, lst_box[0]), max(0, lst_box[1]), min(w, lst_box[2]), min(hgt, lst_box[3])) \
                    if lst_box else None
                out = crop_bgra(w, hgt, buf.raw, box) if box else (w, hgt, buf.raw)
                if box and (out[0], out[1]) != (w, hgt):
                    x0, y0 = max(0, min(box[0], w)), max(0, min(box[1], hgt))
                    self.last_box = (x0, y0, x0 + out[0], y0 + out[1])
                else:
                    self.last_box = (0, 0, w, hgt)
                return out
            finally:
                self.g.SelectObject(mdc, prev)  # 비트맵을 DC에서 빼낸 뒤 지운다(두 번 불러도 무해)
                self.g.DeleteObject(bmp)
                self.g.DeleteDC(mdc)
                self.u.ReleaseDC(None, sdc)
        finally:
            if old:
                self.set_dpi(old)

    # ---- 화면 밖 주차용: 모두 실제 픽셀 좌표(이 스레드만 DPI 인식)로 읽고 쓴다 ----
    @contextmanager
    def aware(self):
        old = self.set_dpi(self.ct.c_void_p(-4)) if self.set_dpi else None
        try:
            yield
        finally:
            if old:
                self.set_dpi(old)

    def placement(self, h) -> Optional[dict]:
        """GetWindowPlacement → {flags, normal:[l,t,r,b], min, max}. normal은 작업 영역 기준 좌표."""
        p = self.WP()
        p.length = self.ct.sizeof(self.WP)
        with self.aware():
            if not self.u.GetWindowPlacement(h, self.ct.byref(p)):
                return None
        r = p.rcNormalPosition
        return {"flags": int(p.flags), "normal": [r.left, r.top, r.right, r.bottom],
                "min": [p.ptMinPosition.x, p.ptMinPosition.y], "max": [p.ptMaxPosition.x, p.ptMaxPosition.y]}

    def set_placement(self, h, pl: dict, show: int, wait: bool = True) -> bool:
        """SetWindowPlacement. wait=False면 카톡이 처리할 때까지 기다리지 않는다(요청이 멈추지 않게)."""
        p = self.WP()
        p.length = self.ct.sizeof(self.WP)
        p.flags = (int(pl.get("flags", 0)) & WPF_RESTORETOMAXIMIZED) | (0 if wait else WPF_ASYNCWINDOWPLACEMENT)
        p.showCmd = show
        p.ptMinPosition = self.wt.POINT(*pl.get("min", [0, 0]))
        p.ptMaxPosition = self.wt.POINT(*pl.get("max", [0, 0]))
        p.rcNormalPosition = self.wt.RECT(*pl["normal"])
        with self.aware():
            return bool(self.u.SetWindowPlacement(h, self.ct.byref(p)))

    def screen_rect(self, h) -> tuple[int, int, int, int]:
        r = self.wt.RECT()
        with self.aware():
            self.u.GetWindowRect(h, self.ct.byref(r))
        return r.left, r.top, r.right, r.bottom

    def virtual_screen(self) -> tuple[int, int, int, int]:
        """모든 모니터를 합친 영역."""
        with self.aware():
            m = self.u.GetSystemMetrics
            x, y = m(76), m(77)   # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
            return x, y, x + m(78), y + m(79)

    def work_area(self) -> tuple[int, int, int, int]:
        """주 모니터에서 작업 표시줄을 뺀 영역."""
        r = self.wt.RECT()
        with self.aware():
            if not self.u.SystemParametersInfoW(0x0030, 0, self.ct.byref(r), 0):   # SPI_GETWORKAREA
                return 0, 0, 1280, 720
        return r.left, r.top, r.right, r.bottom

    def foreground(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def move(self, h, x: int, y: int) -> bool:
        """화면 좌표로 옮기기(SetWindowPos는 SetWindowPlacement와 달리 화면 밖 좌표를 화면 안으로 당기지 않는다)."""
        flags = 0x0001 | 0x0010 | 0x4000   # SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS(카톡이 멈춰도 기다리지 않음)
        with self.aware():   # z 순서 맨 아래(HWND_BOTTOM): 앞 창을 닫았을 때 Windows가 이 창을 활성화할 가능성을 줄인다
            return bool(self.u.SetWindowPos(h, self.wt.HWND(1), x, y, 0, 0, flags))

    def to_bottom(self, h) -> bool:
        """z 순서 맨 아래로(활성화·이동 없이, 기다리지 않음): 앞 창을 닫았을 때 Windows가 이 창을 활성화할 가능성을 줄인다."""
        flags = 0x0001 | 0x0002 | 0x0010 | 0x4000   # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
        return bool(self.u.SetWindowPos(h, self.wt.HWND(1), 0, 0, 0, 0, flags))

    def exstyle(self, h) -> int:
        return int(self._get_long(h, GWL_EXSTYLE)) & 0xFFFFFFFF

    def is_ghost(self, h) -> bool:
        return self.exstyle(h) & GHOST_BITS == GHOST_BITS

    def alpha(self, h) -> int:
        """층 창의 투명도(0 = 완전히 투명). 층 창이 아니거나 투명도를 쓰지 않으면 255."""
        a, fl = self.ct.c_ubyte(255), self.wt.DWORD(0)
        if not self.u.GetLayeredWindowAttributes(h, None, self.ct.byref(a), self.ct.byref(fl)):
            return 255
        return int(a.value) if fl.value & LWA_ALPHA else 255

    def responsive(self, h, ms: int = 200) -> bool:
        """그 창이 지금 메시지를 받는지(WM_NULL, SMTO_ABORTIFHUNG). IsHungAppWindow는 5초쯤 멈춰야 참이 되므로
        막 바빠진 창은 이것으로 거른다: 스타일 변경은 그 창이 처리할 때까지 돌아오지 않는다."""
        res = self.ct.c_size_t(0)
        return bool(self.u.SendMessageTimeoutW(h, 0x0000, 0, None, 0x0002, ms, self.ct.byref(res)))

    def ghost(self, h, on: bool, orig: int) -> bool:
        """투명하게 숨기기: 창을 완전히 투명(알파 0)하고 마우스가 그대로 통과하게(WS_EX_LAYERED | WS_EX_TRANSPARENT).
        on=False면 숨기기 비트만 원래(orig) 값으로 되돌리고 다시 그리게 한다(숨긴 동안 카톡이 바꾼 다른 비트는 그대로).
        그 창이 바로 응답하지 않으면 건드리지 않고 False(다른 프로그램 창의 스타일 변경은 그 창에 메시지를 보내 기다린다).
        바뀐 값을 다시 읽어 확인한다."""
        if not self.responsive(h):
            return False
        cur = self.exstyle(h)
        want = (cur | GHOST_BITS) if on else ((cur & ~GHOST_BITS) | (orig & GHOST_BITS))
        if not on and cur & WS_EX_LAYERED:
            self.u.SetLayeredWindowAttributes(h, 0, 255, LWA_ALPHA)   # 층 창으로 남더라도 완전히 보이게(투명도 255)
        self._set_long(h, GWL_EXSTYLE, want)
        if on and not self.u.SetLayeredWindowAttributes(h, 0, 0, LWA_ALPHA):
            self._set_long(h, GWL_EXSTYLE, cur)   # 투명도를 못 정했으면 되돌린다(안 보이는 반쪽 상태로 두지 않게)
            return False
        if not on:   # 층 창 비트를 뺀 뒤 다시 그리게(RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_FRAME)
            self.u.RedrawWindow(h, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0400)
        return self.exstyle(h) & GHOST_BITS == want & GHOST_BITS

    def vscroll(self, lst, lines: int) -> bool:
        """대화 목록에 WM_VSCROLL 한 줄씩(+ 위로, - 아래로). 휠 메시지는 커서 위치가 그 창 위가 아니면 카톡이 무시하지만
        (투명하게 숨긴 창은 마우스가 통과하므로 늘 무시됨) 스크롤 메시지는 위치와 상관없이 된다(실측 35ms 안에 다시 그림)."""
        code = 0 if lines > 0 else 1   # SB_LINEUP : SB_LINEDOWN
        ok = True
        for _ in range(min(abs(int(lines)), 60)):
            ok = bool(self.u.PostMessageW(lst, 0x0115, code, 0)) and ok
        return ok

    def no_transitions(self, h, on: bool) -> None:
        """DWMWA_TRANSITIONS_FORCEDISABLED: 복원·최소화 애니메이션을 그 창만 잠시 끈다(실패해도 무시)."""
        try:
            v = self.ct.c_int(1 if on else 0)
            self.ct.WinDLL("dwmapi").DwmSetWindowAttribute(self.wt.HWND(h), 3, self.ct.byref(v), 4)
        except Exception:
            pass

    # ---- 태블릿에서 조작: 화면 밖 창도 되도록 실제 마우스 대신 창에 메시지를 보낸다 ----
    def child_at(self, h, sx: int, sy: int) -> int:
        """화면 좌표(sx, sy) 아래의 가장 안쪽 자식 창(h 안에서만). 없으면 h."""
        cur = int(h)
        with self.aware():
            for _ in range(10):
                pt = self.wt.POINT(sx, sy)
                self.u.ScreenToClient(cur, self.ct.byref(pt))
                c = self.u.ChildWindowFromPointEx(cur, pt, 0x0001 | 0x0002)   # CWP_SKIPINVISIBLE | CWP_SKIPDISABLED
                c = int(c or 0)
                if not c or c == cur or not self.u.IsChild(h, c):
                    break
                cur = c
        return cur

    def _logical(self, target, sx: int, sy: int):
        """실제 픽셀 화면 좌표 → 그 창이 보는 좌표(카톡은 시스템 DPI 인식이라 배율이 다른 모니터에서는 값이 다르다).
        보낸 마우스 메시지 좌표는 Windows가 바꿔 주지 않으므로 직접 환산한다. 반환: (POINT, 창의 DPI 문맥)."""
        pt = self.wt.POINT(sx, sy)
        ctx = None
        try:
            u = self.u
            if not getattr(self, "_dpi_fns", False):
                u.GetWindowDpiAwarenessContext.argtypes = [self.wt.HWND]
                u.GetWindowDpiAwarenessContext.restype = self.ct.c_void_p
                u.PhysicalToLogicalPointForPerMonitorDPI.argtypes = [self.wt.HWND, self.ct.POINTER(self.wt.POINT)]
                u.PhysicalToLogicalPointForPerMonitorDPI.restype = self.wt.BOOL
                self._dpi_fns = True
            ctx = u.GetWindowDpiAwarenessContext(target)
            with self.aware():
                u.PhysicalToLogicalPointForPerMonitorDPI(target, self.ct.byref(pt))   # per-monitor 인식 창이면 그대로
        except Exception:
            pt = self.wt.POINT(sx, sy)
        return pt, ctx

    def _client_lparam(self, target, sx: int, sy: int) -> int:
        pt, ctx = self._logical(target, sx, sy)
        old = self.set_dpi(self.ct.c_void_p(ctx)) if self.set_dpi and ctx else None   # 그 창과 같은 DPI 문맥에서 환산
        try:
            self.u.ScreenToClient(target, self.ct.byref(pt))
        finally:
            if old:
                self.set_dpi(old)
        return ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)

    def post_click(self, target, sx: int, sy: int) -> bool:
        lp = self._client_lparam(target, sx, sy)
        ok = self.u.PostMessageW(target, 0x0200, 0, lp)                 # WM_MOUSEMOVE
        ok = ok and self.u.PostMessageW(target, 0x0201, 0x0001, lp)     # WM_LBUTTONDOWN (MK_LBUTTON)
        return bool(ok and self.u.PostMessageW(target, 0x0202, 0, lp))  # WM_LBUTTONUP

    def post_wheel(self, target, sx: int, sy: int, notches: int) -> bool:
        """WM_MOUSEWHEEL: 위(+)·아래(-) 한 칸 = 120. 좌표는 화면 좌표(화면 밖 창도 됨, 실측 확인)."""
        pt, _ = self._logical(target, sx, sy)
        lp = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        return bool(self.u.PostMessageW(target, 0x020A, ((notches * 120) & 0xFFFF) << 16, lp))

    def force_foreground(self, h, focus=None) -> bool:
        """키보드를 그 창으로: 앞 창 스레드·대상 스레드와 입력을 잠깐 묶어 SetForegroundWindow(백그라운드 프로그램 제한 우회).
        키 입력을 흉내 내지 않는다. focus가 있으면 그 자식(입력칸)에 초점."""
        k32 = self.ct.WinDLL("kernel32")
        me = k32.GetCurrentThreadId()
        fg = self.u.GetForegroundWindow()
        # 멈춘 프로그램의 스레드와 묶으면 초점 메시지를 기다리다 같이 멈추므로 묶지 않는다
        tids = {int(self.u.GetWindowThreadProcessId(x, None)) for x in (fg, h) if x and not self.u.IsHungAppWindow(x)}
        attached = [t for t in tids if t and t != me and self.u.AttachThreadInput(me, t, True)]
        try:
            self.u.BringWindowToTop(h)
            self.u.SetForegroundWindow(h)
            if focus:
                self.u.SetFocus(focus)
        finally:
            for t in attached:
                self.u.AttachThreadInput(me, t, False)
        return int(self.u.GetForegroundWindow() or 0) == int(h)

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
    def __init__(self, cfg: Optional[dict] = None, mock: bool = False, recent_path=None,
                 parked_path=None, win=None) -> None:
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.keep_visible = bool(cfg.get("keep_minimized_visible", True))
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
        # 화면 밖에 옮겨 둔 창: 창 번호 → 옮기기 전 위치(GetWindowPlacement)
        self._park_lock = threading.Lock()
        self._parked: dict[int, dict] = {}
        self._parked_at: dict[int, float] = {}   # 옮긴 시각: 막 옮겨 아직 복원 중인 창을 정리에서 건드리지 않게
        self._parked_seen: dict[int, float] = {} # 태블릿이 마지막으로 그 창을 요청한 시각
        self._parked_done: dict[int, float] = {} # 화면 밖으로 옮기기를 마친 시각(직후 초점이 넘어갔는지 판단용)
        self._park_fail: dict[int, float] = {}   # 옮기기에 실패한 창: 이 시각까지 다시 시도하지 않음
        self._returning: dict[int, float] = {}   # 막 원래 자리로 보낸 창(비동기로 옮겨지는 중)
        self.allow_control = bool(cfg.get("allow_control", True))   # 태블릿에서 누르기·스크롤·PC 키보드 연결
        self._geom: dict[int, tuple[int, int, int, int]] = {}      # 창 → 마지막 그림이 창 안 어디였는지(x0, y0, x1, y1)
        self._list_box: dict[int, Optional[tuple]] = {}            # 창 → 대화 목록 위치(누르기는 이 안만 받는다)
        self._fit_owner: dict[int, tuple[str, float]] = {}         # 창 → (크기를 맞추는 기기, 마지막 요청 시각)
        self._wheel_carry: dict[int, float] = {}                   # 창 → 휠을 줄 수로 바꾸고 남은 소수(4.5줄씩이라 두 칸에 9줄)
        self._kb: Optional[int] = None        # PC 키보드를 연결한 창
        self._kb_prev = 0                     # 연결 전 앞 창(끊을 때 돌려줌)
        self._kb_at = 0.0                     # 연결한 시각(직후 오판 방지)
        self._kb_seen = 0.0                   # 태블릿이 그 방을 마지막으로 본 시각(안 보면 연결을 끊음)
        self._mock_kb: Optional[int] = None
        self._move_locks: dict[int, threading.RLock] = {}   # 창마다 하나: 같은 창을 동시에 옮기지 않되, 한 창을 옮기는 동안 다른 창 되돌리기는 막지 않게
        self._parked_path = parked_path
        self._mock_parked: set[int] = set()
        self._watch_stop = threading.Event()
        self._watch_thread: Optional[threading.Thread] = None
        if not self.enabled:
            self._reason = "설정에서 꺼져 있습니다(kakao.enabled)"
        elif win is not None:   # 테스트용 창 API
            self._win = win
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
            parked = 1003 in self._mock_parked
            ws = [{"id": 1001, "title": "Mock 가족방", "minimized": False, "w": 420, "h": 720},
                  {"id": 1002, "title": "Mock 팀 프로젝트", "minimized": False, "w": 420, "h": 720},
                  {"id": 1003, "title": "Mock 친구", "minimized": not parked, "parked": parked, "w": 420, "h": 720}] + self._mock_open
            for x in ws:
                x["keyboard"] = x["id"] == self._mock_kb
            self._touch_recent([w["title"] for w in ws])
            return {"available": True, "running": True, "windows": ws, "keep_visible": self.keep_visible, "control": self.allow_control}
        if not self._win:
            return {"available": False, "running": False, "windows": [], "reason": self._reason}
        pids = self._kakao_pids(max_age=0)
        if not pids:
            return {"available": True, "running": False, "windows": [], "keep_visible": self.keep_visible}
        w = self._win
        out = []
        kb_fg = bool(self._kb) and w.foreground() == self._kb
        if self._kb and not kb_fg and time.monotonic() - self._kb_at > KB_GRACE_S:
            self._kb = None   # PC에서 다른 창을 눌러 키보드 연결이 끊겼다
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
                iconic = bool(w.u.IsIconic(h))
                if self.keep_visible and not iconic and h not in self._parked and self._hidden(h):
                    self._adopt(h)   # 서버가 강제로 꺼져 숨긴 채 남은 창: 다시 맡아서 고르면 보이게(막 되돌리는 중인 창은 _adopt가 건너뜀)
                out.append({"id": h, "title": title, "minimized": iconic, "parked": h in self._parked, "w": cw, "h": ch,
                            "keyboard": self._kb == h and kb_fg})
            except Exception:
                continue
        self._touch_recent([x["title"] for x in out])
        return {"available": True, "running": True, "windows": out, "keep_visible": self.keep_visible, "control": self.allow_control}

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

    def shot(self, h: int, max_w: int = 0, since: Optional[int] = None, fit: Optional[tuple[int, int]] = None,
             viewer: str = "") -> dict:
        """{status: ok|same|minimized|gone|error, sig, png?}. since가 지금 서명과 같으면 그림 없이 same.
        fit=(폭, 높이): 태블릿 칸에 맞는 대화 목록 크기(PC 픽셀). PC에서 숨겨 둔 창이면 창 크기를 거기에 맞춘다(PC에 보이는 창은 그대로)."""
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
                    if h == 1003 and not self.keep_visible:
                        return {"status": "minimized"}
                    if h == 1003:
                        self._mock_parked.add(h)
                    w, hgt, rgb = self._mock_shot(h)
                else:
                    if not self._is_chat(h):
                        self._cache.pop(h, None)
                        self._png.pop(h, None)
                        return {"status": "gone"}
                    if self._win.u.IsHungAppWindow(h):
                        return {"status": "error", "error": "카카오톡이 응답하지 않습니다"}
                    if self._win.u.IsIconic(h):
                        if not self.keep_visible:
                            return {"status": "minimized"}
                        err = self._park(h)
                        if err:
                            return {"status": "minimized", "error": err}
                    elif h in self._parked:
                        self._parked_seen[h] = now   # 태블릿이 아직 보고 있음(안 보면 PARK_IDLE_S 뒤 원래대로 최소화)
                    if fit and h in self._parked and self._fit_turn(h, viewer, now):
                        self._fit_hidden(h, *fit)
                    if h == self._kb:
                        self._kb_seen = now
                    got = self._win.capture(h, with_input=self._kb == h)
                    if not got:
                        return {"status": "error", "error": "화면을 그리지 못했습니다"}
                    self._geom[h] = getattr(self._win, "last_box", (0, 0, got[0], got[1]))
                    self._list_box[h] = getattr(self._win, "last_list", None)   # 대화 목록을 못 찾았으면 누르기를 받지 않는다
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
                return {"status": "ok", "sig": sig, "png": p[2], "w": p[3], "h": p[4], "box": self._geom.get(h)}
            w2, h2, rgb2 = downscale_rgb(w, hgt, rgb, max_w)
            png = png_rgb(w2, h2, rgb2, level=1)
            self._png[h] = (sig, max_w, png, w2, h2)
            return {"status": "ok", "sig": sig, "png": png, "w": w2, "h": h2, "box": self._geom.get(h)}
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
            listed = self.windows()["windows"]
            have = {x["title"]: x["id"] for x in listed}
            hidden = {x["id"] for x in listed if x["minimized"] or x.get("parked")}   # PC 화면에 안 보이던 창
            if name in have:  # 이미 열려 있으면 그 창을 쓴다
                h = have[name]
                if self._win.u.IsIconic(h):
                    if self.keep_visible:
                        self._park(h)   # PC 화면에는 띄우지 않는다(못 옮기면 태블릿에 안내가 뜨고 다시 시도)
                    else:
                        self._win.u.ShowWindow(h, 4)  # SW_SHOWNOACTIVATE(설정을 끄면 예전처럼 PC 화면에 복원)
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
                        if self.keep_visible:
                            self._hide_from_pc(exact["id"])   # 카톡이 PC 화면 앞에 띄운 새 창을 태블릿에만 보이게
                        return {"ok": True, "id": exact["id"], "title": exact["title"]}
                    # 이름 일부가 이미 열린 방과 맞으면 새 창 없이 그 창이 앞으로 온다
                    fg = int(self._win.u.GetForegroundWindow() or 0)
                    if fg != fg0 and fg in before:
                        hit = next(x for x in now if x["id"] == fg) if any(x["id"] == fg for x in now) else None
                        if hit:
                            if self.keep_visible and fg in hidden:
                                self._hide_from_pc(fg)   # 안 보이던 창이 앞으로 왔으면 다시 PC 화면에서 내린다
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
        if self._unpark(h, "noact"):   # 숨겨 둔 창이면 원래대로 먼저(화면 밖에 옮긴 창은 비동기라 돌아온 것을 보고 앞으로)
            deadline = time.monotonic() + 0.5
            while self._hidden(h) and time.monotonic() < deadline:
                time.sleep(0.03)
        return {"ok": self._win.bring_front(h)}

    # ---- 태블릿에서 조작: 누르기·스크롤·PC 키보드 연결 ----
    def _control_target(self, h: int) -> Optional[str]:
        if not self.allow_control:
            return "설정에서 조작이 꺼져 있습니다(kakao.allow_control)"
        if not self._win or not self._is_chat(h):
            return "열려 있는 카카오톡 채팅창이 아닙니다"
        if self._win.u.IsIconic(h):
            return "PC에서 최소화되어 있습니다 · 잠시 후 다시"
        if self._win.u.IsHungAppWindow(h):
            return "카카오톡이 응답하지 않습니다"
        return None

    def control(self, h: int, kind: str, u: float, v: float, notches: int = 0, box: Optional[list] = None) -> dict:
        """태블릿 그림 위 (u, v)(0–1, 지금 보내는 그림 기준)를 그 창 안 좌표로 바꿔 누르기(click) 또는 휠(wheel).
        그림에 보이는 부분(대화 목록, 키보드 연결 중엔 입력칸까지) 안에서만. 키보드 입력은 보내지 않는다."""
        if kind not in ("click", "wheel") or not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0) or abs(notches) > 10:
            return {"ok": False, "error": "잘못된 요청입니다"}
        if self.mock:
            return {"ok": self.allow_control and (h in (1001, 1002, 1003) or any(x["id"] == h for x in self._mock_open))}
        err = self._control_target(h)
        if err:
            return {"ok": False, "error": err}
        g = self._geom.get(h)
        if not g:
            return {"ok": False, "error": "화면을 받은 뒤에 다시 눌러 주세요"}
        if kind == "click" and box is not None and list(box) != list(g):
            # 누른 기기가 보던 그림과 지금 그림의 위치가 다름(키보드 연결로 입력칸이 붙었거나 창 크기가 바뀜): 엉뚱한 곳을 누르지 않게
            return {"ok": False, "error": "화면이 바뀌었습니다 · 새 화면에서 다시 눌러 주세요", "stale": True}
        w = self._win
        px, py = tap_point(u, v, g)
        if kind == "click" and not in_box(self._list_box.get(h), px, py):
            # 키보드 연결 중에는 그림에 입력칸·버튼까지 보이지만 누르기는 대화 목록 안만(실수로 전송·통화가 눌리지 않게)
            return {"ok": False, "error": CLICK_OUTSIDE, "outside": True}
        l, t, r, b = w.screen_rect(h)
        sx, sy = l + px, t + py
        if kind == "wheel":
            lst = w.child(h, LIST_CLASS)
            if lst:   # 휠 메시지는 투명하게 숨긴 창에서 무시되므로 대화 목록에 스크롤 메시지로(보이는 창도 같은 방식)
                total = self._wheel_carry.get(h, 0.0) + (notches or 1) * WHEEL_LINES
                lines = int(total)   # 0 쪽으로 버림: 남은 반 줄은 다음 휠에
                self._wheel_carry[h] = total - lines
                ok = w.vscroll(lst, lines) if lines else True
            else:
                ok = w.post_wheel(w.child_at(h, sx, sy), sx, sy, notches or 1)
        else:
            lst, target = w.child(h, LIST_CLASS), w.child_at(h, sx, sy)
            if not lst or not (int(target) == int(lst) or w.u.IsChild(lst, target)):
                return {"ok": False, "error": CLICK_OUTSIDE, "outside": True}   # 그 자리 창이 대화 목록(또는 그 안)이 아님
            ok = w.post_click(target, sx, sy)
        with self._park_lock:
            if h in self._parked:
                self._parked_seen[h] = time.monotonic()
        if h == self._kb:
            self._kb_seen = time.monotonic()
        self._cache.pop(h, None)   # 다음 화면 요청은 새로 그린다
        return {"ok": bool(ok)}

    def _kb_end(self) -> None:
        """키보드 연결 끊기: 연결 전에 쓰던 창으로 키보드를 돌려준다. 못 돌려주면 그 방을 PC 화면에 보이게 해
        (보이지 않는 창에 키보드가 남지 않게) 사용자가 알 수 있게 한다."""
        h, prev, w = self._kb, self._kb_prev, self._win
        self._kb = None
        if not h or not w or w.foreground() != h:
            return
        if prev and w.u.IsWindow(prev) and not w.u.IsHungAppWindow(prev) and w.force_foreground(prev):
            if h in self._parked:
                w.to_bottom(h)   # 앞 창이 되며 맨 위로 올라온 숨긴 창을 다시 맨 아래로(다음에 Windows가 활성화하지 않게)
            return
        if h in self._parked:
            self._unpark(h, "show")

    def keyboard(self, h: int, on: bool) -> dict:
        """PC 키보드를 그 방에 연결(on) / 끊기. 연결하면 그 창이 앞 창이 되고 입력칸에 초점(화면 밖에 둔 창은 그대로 화면 밖).
        PC에서 다른 창을 누르면 저절로 끊긴다. 글자는 사용자가 PC 키보드로 친다(이 서버가 입력하지 않음)."""
        if self.mock:
            if not self.allow_control:
                return {"ok": False, "error": "설정에서 조작이 꺼져 있습니다(kakao.allow_control)"}
            self._mock_kb = h if on else None
            return {"ok": True, "keyboard": bool(on)}
        if not on:
            if self._kb == h:
                self._kb_end()
            return {"ok": True, "keyboard": False}
        err = self._control_target(h)
        if err:
            return {"ok": False, "error": err}
        w = self._win
        prev = w.foreground()
        rich = w.child(h, INPUT_CLASS)
        if not rich:   # 입력칸이 바로 아래가 아니면 자식들 중에서
            found = []
            def cb(c, _):
                if w.cls(c) == INPUT_CLASS:
                    found.append(c)
                    return False
                return True
            w.u.EnumChildWindows(h, w.ENUM(cb), 0)
            rich = found[0] if found else None
        self._kb_at = self._kb_seen = time.monotonic()
        self._kb, self._kb_prev = h, (prev if prev != h else self._kb_prev)
        if not w.force_foreground(h, rich):
            self._kb = None
            return {"ok": False, "error": "Windows가 키보드를 넘겨주지 않았습니다 · PC에서 작업 표시줄의 카톡 창을 눌러 주세요"}
        with self._park_lock:
            if h in self._parked:
                self._parked_seen[h] = time.monotonic()
        self._cache.pop(h, None)
        return {"ok": True, "keyboard": True}

    # ---- 투명하게 숨기기(또는 예전 방식인 화면 밖 주차): 최소화된 창도 태블릿에 보이게 ----
    def _hidden(self, h: int) -> bool:
        """PC 화면에 안 보이게 숨겨 둔 상태인지: 투명하게 숨겼거나 모든 모니터 바깥(최소화된 창은 아님)."""
        w = self._win
        if w.u.IsIconic(h):
            return False
        return w.is_ghost(h) or self._offscreen(h)

    def _offscreen(self, h: int) -> bool:
        """창이 모든 모니터 바깥에 있는지(최소화된 창은 아님)."""
        w = self._win
        if w.u.IsIconic(h):
            return False
        l, t, r, b = w.screen_rect(h)
        vl, vt, vr, vb = w.virtual_screen()
        return r <= vl or l >= vr or b <= vt or t >= vb

    def _still_kakao(self, h: int) -> bool:
        """옮기기 직전 확인: 아직 카톡 창인지(닫힌 창 번호가 다른 프로그램 창에 다시 쓰인 경우 대비)."""
        w = self._win
        try:
            return bool(w.u.IsWindow(h)) and w.cls(h) == CHAT_CLASS and w.pid(h) in self._kakao_pids()
        except Exception:
            return False

    def _save_parked(self) -> None:
        """_park_lock을 잡은 채로 부른다. 서버가 강제로 꺼져도 원래 위치를 되찾을 수 있게 파일에도 적는다."""
        if not self._parked_path:
            return
        try:
            p = Path(self._parked_path)
            if not self._parked:
                p.unlink(missing_ok=True)
                return
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = str(p) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps({str(k): v for k, v in self._parked.items()}))
            os.replace(tmp, p)
        except Exception as e:
            log.debug("parked save failed: %s", e)

    def _load_parked(self) -> dict[int, dict]:
        if not self._parked_path:
            return {}
        try:
            v = json.loads(Path(self._parked_path).read_text(encoding="utf-8"))
            out = {}
            for k, pl in (v.items() if isinstance(v, dict) else []):
                n = pl.get("normal") if isinstance(pl, dict) else None
                if isinstance(n, list) and len(n) == 4 and all(isinstance(x, int) for x in n) and int(k) > 0:
                    out[int(k)] = {"flags": int(pl.get("flags", 0)), "normal": n,
                                   "min": list(pl.get("min", [0, 0]))[:2], "max": list(pl.get("max", [0, 0]))[:2]}
                    if isinstance(pl.get("ex"), int):   # 투명하게 숨긴 창: 원래 확장 스타일
                        out[int(k)]["ex"] = pl["ex"] & 0xFFFFFFFF & ~GHOST_BITS
            return out
        except Exception:
            return {}

    def _move_lock(self, h: int) -> threading.RLock:
        with self._park_lock:
            lk = self._move_locks.get(h)
            if lk is None:   # 옮겨 본 창 수만큼만 생긴다(작아서 지우지 않음: 잡혀 있는 잠금을 지우면 같은 창을 동시에 옮길 수 있다)
                lk = self._move_locks[h] = threading.RLock()
            return lk

    def _forget(self, h: int) -> None:
        with self._park_lock:
            self._parked.pop(h, None)
            self._parked_at.pop(h, None)
            self._parked_seen.pop(h, None)
            self._parked_done.pop(h, None)
            self._save_parked()

    def _returning_now(self) -> set[int]:
        """막 원래 자리로 보낸 창(비동기로 옮겨지는 중이라 아직 화면 밖으로 보일 수 있음)."""
        now = time.monotonic()
        with self._park_lock:
            for k in [k for k, until in self._returning.items() if until < now]:
                self._returning.pop(k, None)
            return set(self._returning)

    def _home(self, h: int) -> Optional[dict]:
        """원래 위치를 모르는 창의 돌아갈 자리: 주 모니터 작업 영역 가운데(크기는 그대로)."""
        w = self._win
        pl = w.placement(h)
        if not pl:
            return None
        l, t, r, b = w.screen_rect(h)
        wl, wt, wr, wb = w.work_area()
        cw, ch = min(r - l, wr - wl), min(b - t, wb - wt)
        x, y = max(0, (wr - wl - cw) // 2), max(0, (wb - wt - ch) // 2)   # 작업 영역 기준 좌표(WINDOWPLACEMENT)
        return {**pl, "flags": pl["flags"] & ~WPF_RESTORETOMAXIMIZED, "normal": [x, y, x + cw, y + ch]}

    def _adopt(self, h: int, home: Optional[dict] = None) -> None:
        """주인 없는 화면 밖 카톡 창을 맡는다. 태블릿이 보지 않으면 정리 때 원래대로 최소화된다."""
        with self._move_lock(h):
            if h in self._parked or h in self._returning_now():
                return
            w = self._win
            if home is None and w.is_ghost(h):
                pl = w.placement(h)   # 투명하게 숨긴 창은 이미 제자리에 있다(최소화돼 있어도): 스타일만 원래대로 되돌리면 된다
                home = {**pl, "ex": w.exstyle(h) & ~GHOST_BITS} if pl else None
            home = home or self._home(h)
            if not home:
                return
            with self._park_lock:
                self._parked[h] = home
                self._parked_at[h] = time.monotonic()
                self._parked_seen.setdefault(h, 0.0)
                self._save_parked()

    def _kakao_chat_fg(self, fg: int) -> bool:
        """앞 창이 카톡 채팅창(입력칸 있음)인지: 그때 다른 채팅창을 복원하면 같은 카톡 스레드 안에서 입력이 넘어갈 수 있다."""
        w = self._win
        try:
            return bool(fg) and w.cls(fg) == CHAT_CLASS and w.pid(fg) in self._kakao_pids() and w.has_child_class(fg, INPUT_CLASS)
        except Exception:
            return False

    def _park(self, h: int, allow_kakao_fg: bool = False) -> Optional[str]:
        """최소화된 카톡 채팅창(_is_chat·응답 확인 뒤)을 PC 화면에는 안 보이게 숨긴 채 복원한다. 성공하면 None, 아니면 안내 문구.

        투명하게 숨기기: 최소화된 상태에서 먼저 완전히 투명·마우스 통과로 만든 뒤, 활성화하지 않고 애니메이션 없이
        제자리(최대화였으면 보통 크기)에 복원해 z 순서 맨 아래에 둔다. 화면 안이라 카톡이 계속 그린다.
        이미 층 창(WS_EX_LAYERED)인 창만 예전 방식: 오른쪽 아래 구석에 복원한 뒤 SetWindowPos로 모든 모니터 바깥에 옮긴다
        (SetWindowPlacement는 화면 밖 위치를 화면 안으로 당기므로). 키보드가 그 창에 있으면 숨기지 않는다: 입력이 보이지 않는 창으로 갈 수 있다.
        숨긴 직후 그 창이 앞 창이 되면(카톡이 복원하면서 초점을 가져간 경우) 감시가 PC 화면에 띄우지 않고 다시 최소화한다."""
        w = self._win
        if self._watch_stop.is_set():
            return "서버를 끄는 중이라 숨기지 않습니다"   # 종료 정리가 되돌린 창을 다시 숨긴 채 꺼지지 않게
        with self._move_lock(h):
            if self._watch_stop.is_set():
                return "서버를 끄는 중이라 숨기지 않습니다"
            now = time.monotonic()
            if now < self._park_fail.get(h, 0.0):
                return "최소화된 창을 화면 밖으로 옮기지 못했습니다 · 잠시 후 다시"
            if h in self._parked and not w.u.IsIconic(h):
                self._parked_seen[h] = now
                return None
            fg = w.foreground()
            if fg == h:
                return "PC에서 다른 창을 한 번 누르면 보입니다(최소화한 창에 아직 키보드가 가 있음)"
            if not allow_kakao_fg and self._kakao_chat_fg(fg):
                return "PC에서 카톡 채팅창을 쓰는 중이라 기다립니다 · 다른 창을 누르면 보입니다"
            with self._park_lock:
                pl = self._parked.get(h)   # 맡아 둔 창이 다시 최소화된 경우: 처음 기억한 원래 자리를 지킨다
            if pl is None:
                pl = w.placement(h)
                if not pl:
                    return "창 위치를 읽지 못했습니다"
                ex = w.exstyle(h)
                if ex & GHOST_BITS == GHOST_BITS:
                    ex &= ~GHOST_BITS   # 지난번에 숨긴 채 강제로 꺼져 기록이 없는 창: 숨기기 비트만 뺀 것이 원래 스타일
                if not ex & WS_EX_LAYERED:
                    pl["ex"] = ex       # 투명하게 숨기기(원래 스타일을 기억해 되돌린다)
            ghost = "ex" in pl
            normal = {**pl, "flags": pl["flags"] & ~WPF_RESTORETOMAXIMIZED}   # 최대화로 복원되면 화면을 덮으므로 보통 크기로
            if not ghost:
                vl, vt, vr, vb = w.virtual_screen()
                l, t, r, b = pl["normal"]
                normal["normal"] = [vr + PARK_GAP, vb + PARK_GAP, vr + PARK_GAP + (r - l), vb + PARK_GAP + (b - t)]
            with self._park_lock:
                self._parked[h] = pl
                self._parked_at[h] = now
                self._parked_seen[h] = now
                self._save_parked()
            w.no_transitions(h, True)
            # 투명하게 만든 뒤 복원해야 PC 화면에 한 번도 보이지 않는다. 복원·옮기기는 기다리지 않는 호출:
            # 카톡이 막 멈췄어도 서버 요청이 붙잡히지 않는다
            ok = w.ghost(h, True, pl["ex"]) if ghost else True
            ok = ok and w.set_placement(h, normal, SW_SHOWNOACTIVATE, wait=False)
            deadline = time.monotonic() + 1.0
            while ok and w.u.IsIconic(h) and time.monotonic() < deadline:
                time.sleep(0.03)
            ok = ok and not w.u.IsIconic(h)
            if ghost:
                ok = ok and w.to_bottom(h) and w.is_ghost(h)
            else:
                vl, vt, vr, vb = w.virtual_screen()
                ok = ok and w.move(h, vr + PARK_GAP, vt)
                deadline = time.monotonic() + 0.5
                while ok and not self._offscreen(h) and time.monotonic() < deadline:
                    time.sleep(0.03)
                ok = ok and self._offscreen(h)
            if not ok or w.foreground() == h:   # 실패했거나 앞 창이 돼 버렸으면 원래대로 최소화
                self._park_fail[h] = time.monotonic() + PARK_RETRY_S
                self._unpark(h, "min")
                return "최소화된 창을 PC 화면에서 숨기지 못했습니다"
            self._parked_done[h] = time.monotonic()
        time.sleep(0.15)   # 복원된 창이 한 번 그려질 시간
        self._ensure_watch()
        return None

    def _fit_turn(self, h: int, viewer: str, now: float) -> bool:
        """창 크기를 맞출 기기: 먼저 보던 기기. 그 기기가 FIT_HOLD_S초 동안 요청하지 않으면 다음 기기로(두 기기가 번갈아 크기를 바꾸지 않게)."""
        own = self._fit_owner.get(h)
        if own and own[0] != viewer and now - own[1] < FIT_HOLD_S:
            return False
        self._fit_owner[h] = (viewer, now)
        return True

    def _fit_hidden(self, h: int, fw: int, fh: int) -> None:
        """투명하게 숨긴 창의 크기를 태블릿 칸에 맞춘다: 대화 목록이 fw×fh(PC 픽셀)가 되게. PC 창 크기와 상관없이 태블릿 글씨가 같아진다.
        PC에 안 보이는 창만 건드리고, 원래 크기는 기록(_parked)에 그대로 있어 되돌릴 때 돌아간다."""
        w = self._win
        with self._move_lock(h):
            with self._park_lock:
                rec = self._parked.get(h)
            if not rec or "ex" not in rec or w.u.IsIconic(h) or not w.is_ghost(h):
                return
            cw, ch = w.rect(h)
            lb = self._list_box.get(h)
            ow, oh = (cw - (lb[2] - lb[0]), ch - (lb[3] - lb[1])) if lb else (FIT_EXTRA_W, FIT_EXTRA_H)   # 창 테두리·방 이름 줄·입력칸
            l0, t0, r0, b0 = w.work_area()
            tw = max(NARROW_MIN_W, min(r0 - l0, int(fw) + max(0, ow)))
            th = max(FIT_MIN_H, min(b0 - t0, int(fh) + max(0, oh)))
            if abs(tw - cw) <= FIT_SLACK and abs(th - ch) <= FIT_SLACK:
                return
            pl = w.placement(h)
            if not pl:
                return
            l, t = pl["normal"][:2]
            w.set_placement(h, {**pl, "flags": pl["flags"] & ~WPF_RESTORETOMAXIMIZED, "normal": [l, t, l + tw, t + th]},
                            SW_SHOWNOACTIVATE, wait=False)
            deadline = time.monotonic() + 0.4
            while time.monotonic() < deadline:
                x, y = w.rect(h)
                if abs(x - tw) <= 2 and abs(y - th) <= 2:
                    break
                time.sleep(0.03)
            self._cache.pop(h, None)

    def _hide_from_pc(self, h: int) -> None:
        """태블릿에서 연 방: 카톡이 PC 화면 앞에 띄운 창을 최소화해(초점은 Windows가 다음 창으로 넘김) 화면 밖으로 옮긴다.
        새 창이 뜨는 순간은 카톡이 그리므로 PC 화면에 잠깐 보일 수 있다."""
        w = self._win
        with self._move_lock(h):   # 감시 스레드가 같은 창을 동시에 되돌리지 않게
            if not self._still_kakao(h):
                return
            w.no_transitions(h, True)
            # 앞 창이면 SW_MINIMIZE(초점을 다음 창으로), 아니면 SW_SHOWMINNOACTIVE(엉뚱한 창을 활성화하지 않게)
            w.u.ShowWindowAsync(h, 6 if w.foreground() == h else SW_SHOWMINNOACTIVE)
            deadline = time.monotonic() + 1.0
            while (not w.u.IsIconic(h) or w.foreground() == h) and time.monotonic() < deadline:
                time.sleep(0.03)
            # 앞 창은 이제 그 방을 띄웠던 카톡 창일 수 있어 카톡 앞 창 거부는 건너뛴다(옮긴 직후 초점이 오면 감시가 다시 최소화)
            if w.u.IsIconic(h) and w.foreground() != h and self._park(h, allow_kakao_fg=True) is None:
                return
            w.no_transitions(h, False)   # 못 옮겼으면 최소화된 채로 둔다(태블릿이 다음 요청 때 다시 시도)

    def _unghost(self, h: int, pl: dict, how: str) -> bool:
        """투명하게 숨긴 창을 원래 스타일로. min이면 먼저 (안 보이는 채로) 최소화한 뒤 되돌려 PC 화면에 비치지 않게 한다."""
        w = self._win
        if w.u.IsHungAppWindow(h):
            return False   # 스타일을 바꾸면 그 창이 응답할 때까지 같이 멈추므로 다음 감시 때 다시
        if how == "min" and not w.u.IsIconic(h):
            w.u.ShowWindowAsync(h, SW_SHOWMINNOACTIVE)
            deadline = time.monotonic() + 1.0
            while not w.u.IsIconic(h) and time.monotonic() < deadline:
                time.sleep(0.03)
            # 최소화가 늦어도 스타일은 되돌린다: 안 보이는데 자리만 차지하는 창을 남기지 않게(그 사이 잠깐 보일 수 있음)
        if how != "min" and not w.u.IsIconic(h):
            # PC 화면에 보이게 되돌리기 전에(아직 투명할 때) 원래 크기로: 좁게 숨겼던 창이 좁은 채 보이지 않게
            want = pl["normal"][2] - pl["normal"][0]
            w.set_placement(h, {**pl, "flags": pl.get("flags", 0) & ~WPF_RESTORETOMAXIMIZED}, SW_SHOWNOACTIVATE, wait=False)
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline:
                l, _, r, _ = w.screen_rect(h)
                if abs((r - l) - want) <= 2:
                    break
                time.sleep(0.03)
        ok = w.ghost(h, False, pl["ex"])
        if how == "min" or w.u.IsIconic(h):   # 최소화된 채 되돌리는 창도 복원 위치·크기는 원래대로(좁게 숨겼던 크기가 남지 않게)
            w.set_placement(h, pl, SW_SHOWMINNOACTIVE, wait=False)   # 복원 위치를 원래대로(최소화가 늦었다면 한 번 더 최소화)
        elif ok and how == "show" and pl.get("flags", 0) & WPF_RESTORETOMAXIMIZED:
            w.u.ShowWindowAsync(h, SW_SHOWMAXIMIZED)   # 원래 최대화였던 창은 다시 최대화
        return ok

    def _unpark(self, h: int, how: str) -> bool:
        """숨겨 둔 창을 원래대로. how: show(사용자가 고름) | noact(활성화 없이) | min(다시 최소화)
        | pick(감시: 앞 창이 됨 → 잠금을 잡은 뒤 다시 보고 show 또는 min). 실패하면 기록을 남겨 다음 감시 때 다시 시도한다."""
        with self._move_lock(h):
            with self._park_lock:
                pl = self._parked.get(h)
            if pl is None:
                return False
            if how == "pick":
                if self._win.foreground() != h:
                    return False   # 그 사이 앞 창에서 벗어났다(다시 옮겨졌거나 사용자가 다른 창을 누름)
                done = self._parked_done.get(h)
                if done is not None and time.monotonic() - done < 1.0:
                    # 막 옮긴 창이 앞 창이 됨 = 사용자가 고른 게 아니라 카톡이 초점을 가져감: PC 화면에 띄우지 않고 다시 최소화, 잠시 쉼
                    self._park_fail[h] = time.monotonic() + PARK_RETRY_S
                    how = "min"
                else:
                    how = "show"
            if not self._still_kakao(h):   # 닫혔거나 다른 프로그램 창이 됨: 건드리지 않고 기록만 지운다
                self._forget(h)
                return False
            w = self._win
            ghost = "ex" in pl
            show = SW_SHOWMINNOACTIVE if how == "min" else SW_SHOWNORMAL if how == "show" else SW_SHOWNOACTIVATE
            try:
                if ghost:
                    ok = self._unghost(h, pl, how)
                else:
                    ok = w.set_placement(h, pl, show, wait=False)
                    if ok and how == "show" and pl.get("flags", 0) & WPF_RESTORETOMAXIMIZED:
                        w.u.ShowWindowAsync(h, SW_SHOWMAXIMIZED)   # 원래 최대화였던 창은 제자리로 옮긴 뒤 최대화
                # 다시 최소화(min)·noact일 때 최대화 정보는 되살리지 않는다: 그러려면 창을 활성화해야 해서(SW_SHOWMINIMIZED) 보통 크기로 둔다
                if ok or not ghost:
                    w.no_transitions(h, False)   # 애니메이션을 다시 켠다(숨긴 창을 못 되돌렸으면 다시 시도할 때까지 꺼 둔 채)
            except Exception as e:
                log.debug("unpark failed: %s", e)
                ok = False
            # 되돌리기가 막혀도(권한 등) 이미 최소화된 창은 화면에 남을 일이 없다: 기록만 지운다.
            # 투명하게 숨긴 창은 예외: 스타일을 못 되돌린 채 잊으면 나중에 복원했을 때 안 보이는 창이 된다(다음 감시 때 다시)
            if not ok and not ghost and w.u.IsIconic(h):
                self._forget(h)
            if ok:
                self._forget(h)
                with self._park_lock:
                    self._returning[h] = time.monotonic() + 5.0   # 카톡이 바빠 늦게 옮겨져도 다시 맡지 않게
            return ok

    def _watch_tick(self, clean: bool = False) -> None:
        """앞 창이 화면 밖에 둔 카톡 창이면 원래 자리로(작업 표시줄·Alt+Tab, 또는 Windows가 스스로 활성화한 경우)."""
        w = self._win
        fg = w.foreground()
        with self._park_lock:
            parked = set(self._parked)
        now = time.monotonic()
        if self._kb and fg != self._kb and now - self._kb_at > KB_GRACE_S:
            old, self._kb = self._kb, None   # 다른 창을 눌러 키보드 연결이 끊겼다
            if old in parked:
                w.to_bottom(old)     # 연결하며 맨 위로 올라온 숨긴 창을 다시 맨 아래로(앞 창을 닫았을 때 활성화되지 않게)
        if self._kb and fg == self._kb and now - self._kb_seen > KB_IDLE_S:
            self._kb_end()           # 태블릿이 그 방을 보지 않음: 보이지 않는 창에 키보드가 계속 붙어 있지 않게 끊는다
            fg = w.foreground()
        if self._kb and (fg == self._kb or now - self._kb_at <= KB_GRACE_S):
            pass                     # 태블릿에서 PC 키보드를 연결한 창: 화면 밖에 둔 채로 입력받는다
        elif fg and fg in parked:
            self._unpark(fg, "pick")
        elif fg and fg not in self._returning_now() and w.cls(fg) == CHAT_CLASS and self._hidden(fg) and self._is_chat(fg):
            self._adopt(fg)          # 주인 없는 숨긴 카톡 창이 앞으로 왔다(서버가 강제로 꺼졌던 경우 등)
            self._unpark(fg, "show")
        if not clean:
            return
        now = time.monotonic()       # 정리: 닫힌 창, 누가 화면 안으로 옮긴 창, 다시 최소화된 창, 태블릿이 더 보지 않는 창
        for h in parked - {fg}:
            if now - self._parked_at.get(h, 0.0) < 3.0:   # 막 옮겨 아직 복원 중일 수 있다
                continue
            try:
                with self._move_lock(h):   # 그 사이 다시 숨겨졌을 수 있어 잠금 안에서 기록을 다시 본다
                    with self._park_lock:
                        rec = self._parked.get(h)
                    if rec is None:
                        continue
                    ghost = "ex" in rec
                    if not w.u.IsWindow(h):
                        self._forget(h)
                    elif w.u.IsIconic(h):
                        self._unpark(h, "min")   # 최소화 상태 그대로 복원 위치(투명하게 숨긴 창은 스타일도)만 원래대로
                    elif ghost and not w.is_ghost(h):
                        self._unpark(h, "min")   # 숨기기 비트 일부가 풀림: 안 보이는데 클릭을 막는 반쪽 상태가 남지 않게 원래대로
                    elif not ghost and not self._offscreen(h):
                        self._forget(h)
                    elif now - self._parked_seen.get(h, 0.0) > PARK_IDLE_S:
                        self._unpark(h, "min")   # 태블릿이 그 방을 더 보지 않음 → 원래대로 최소화
            except Exception:
                continue

    def _watch(self) -> None:
        last_clean = 0.0
        while not self._watch_stop.wait(WATCH_S if self._parked else WATCH_IDLE_S):
            try:
                now = time.monotonic()
                clean = now - last_clean >= 2.0
                if clean:
                    last_clean = now
                self._watch_tick(clean)
            except Exception as e:
                log.debug("kakao watch: %s", e)

    def _ensure_watch(self) -> None:
        if self.mock or not self._win or self._watch_stop.is_set():
            return
        if self._watch_thread and self._watch_thread.is_alive():
            return
        self._watch_thread = threading.Thread(target=self._watch, name="kakao-park", daemon=True)
        self._watch_thread.start()

    def _orphans(self) -> list[int]:
        """기록 없이 숨김 상태로 남은 카톡 채팅창: 투명하게 숨긴 채(층 창 + 마우스 통과 + 투명도 0, 최소화돼 있어도)이거나
        최소화되지 않은 채 모든 모니터 바깥. 서버가 강제로 꺼졌거나 기록 파일이 지워진 경우. 다른 프로그램 창은 보지 않는다."""
        w = self._win
        pids = self._kakao_pids(max_age=0)
        out = []
        if not pids:
            return out
        for h in w.top_windows():
            try:
                if h in self._parked or w.pid(h) not in pids or w.cls(h) != CHAT_CLASS or not w.u.IsWindowVisible(h):
                    continue
                if not w.has_child_class(h, INPUT_CLASS):
                    continue
                if w.is_ghost(h) and w.alpha(h) == 0:
                    out.append(h)   # 최소화돼 있어도: 그대로 두면 작업 표시줄에서 복원했을 때 안 보이고 클릭이 통과하는 창
                elif not w.u.IsIconic(h) and self._offscreen(h):
                    out.append(h)
            except Exception:
                continue
        return out

    def restore_all(self, how: str = "min") -> dict:
        """숨겨 둔 카톡 창을 모두 원래대로: 기록이 있는 창과 기록 없이 숨김 상태로 남은 창(_orphans) 모두.
        how: min(다시 최소화 · 서버 시작·종료) | noact(PC 화면에 보이게, 활성화 없이 · 수동 '모든 카톡 창 보이기').
        응답하지 않는 창은 기록을 남겨 감시가 다시 시도한다. 반환: {ok, restored, left}."""
        if self.mock or not self._win:
            return {"ok": True, "restored": 0, "left": 0}
        for h in self._orphans():
            self._adopt(h)   # 투명하게 숨긴 창은 지금 스타일에서 숨기기 비트만 뺀 것, 화면 밖 창은 작업 영역 가운데로
        with self._park_lock:
            hs = list(self._parked)
        done = 0
        for h in hs:
            try:
                if self._unpark(h, how):
                    done += 1
            except Exception as e:
                log.debug("restore %s failed: %s", h, e)
        with self._park_lock:
            left = len(self._parked)
        if left:
            log.warning("숨긴 카톡 창 %d개를 아직 되돌리지 못했습니다(카톡 응답 없음 등) · 감시가 다시 시도합니다", left)
        return {"ok": left == 0, "restored": done, "left": left}

    def start(self) -> None:
        """서버 시작: 지난번에 숨겨 둔 채 꺼졌던 창(기록이 있든 없든)을 먼저 모두 원래대로 최소화하고, 앞 창 감시를 시작한다.
        태블릿이 그 방을 다시 보면 그때 새로 숨긴다. 응답하지 않아 못 되돌린 창은 설정과 상관없이 감시가 다시 시도한다."""
        if self.mock or not self._win:
            return
        self.recover("min")
        if self.keep_visible or self._parked:
            self._ensure_watch()

    def _reclaim_records(self) -> None:
        """기록 파일의 창 가운데 아직 카톡 채팅창인 것을 다시 맡는다(최소화된 창도: 숨김 스타일이나 화면 밖 복원 위치가 남아 있을 수 있음).
        더는 없는 창은 파일에서 지운다. 이미 맡고 있는 창의 기록은 덮어쓰지 않는다."""
        for h, pl in self._load_parked().items():
            try:
                if not self._still_kakao(h):
                    continue
                with self._park_lock:
                    if h in self._parked:
                        continue
                    self._parked[h] = pl
                    self._parked_at[h] = 0.0
                    self._parked_seen[h] = 0.0
            except Exception:
                continue
        with self._park_lock:
            self._save_parked()

    def recover(self, how: str = "min") -> dict:
        """지난번에 숨겨 둔 채 꺼졌던 창(기록이 있든 없든)을 모두 원래대로. 서버 시작과, 서버가 꺼져 있을 때의 --show-kakao."""
        if self.mock or not self._win:
            return {"ok": True, "restored": 0, "left": 0}
        self._reclaim_records()
        return self.restore_all(how)

    def close(self) -> None:
        """서버 종료(정상 종료·Ctrl+C·콘솔 닫기·종료 처리기): 숨겨 둔 창을 다시 최소화하고 원래 자리·스타일로 되돌린다.
        여러 번 불러도 된다(두 번째부터는 되돌릴 창이 없음)."""
        self._watch_stop.set()
        if self._watch_thread and self._watch_thread is not threading.current_thread():
            self._watch_thread.join(timeout=2)
        if self.mock or not self._win:
            return
        self.restore_all("min")
        with self._park_lock:
            again = bool(self._parked)
        if again:   # 막 숨기던 요청이 첫 정리와 엇갈렸으면(멈춤 확인을 막 지난 경우) 한 번 더
            self.restore_all("min")
