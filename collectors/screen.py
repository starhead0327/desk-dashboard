"""펜 패드 배경용 모니터 화면 따기(JPEG). 저장하지 않고 메모리에서만 만들어 보낸다.

- 화면 DC에서 고른 모니터 영역을 BitBlt/StretchBlt(HALFTONE)로 원하는 크기에 바로 그려 받는다(축소도 Windows가 한다).
- JPEG는 Windows에 들어 있는 GDI+ 인코더로 만든다(새 패키지 없음). GDI+를 못 쓰면 PNG로.
- 마우스 커서·펜 커서는 찍히지 않는다(태블릿이 펜 위치를 직접 그린다).
- 잠금 화면 등 보안 데스크톱에서는 딸 수 없다.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
import uuid
import zlib
from typing import Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

JPEG_CLSID = "557CF401-1A04-11D3-9A73-0000F81EF32E"
QUALITY_GUID = "1D5BE4B5-FA4A-452D-9CDD-5DB35105E7EB"
SRCCOPY, CAPTUREBLT, HALFTONE, COLORONCOLOR = 0x00CC0020, 0x40000000, 4, 3


class _Gdi:
    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                        ("Data4", ctypes.c_ubyte * 8)]

        class EncoderParameter(ctypes.Structure):
            _fields_ = [("Guid", GUID), ("NumberOfValues", ctypes.c_ulong), ("Type", ctypes.c_ulong),
                        ("Value", ctypes.c_void_p)]

        class EncoderParameters(ctypes.Structure):
            _fields_ = [("Count", ctypes.c_uint), ("Parameter", EncoderParameter * 1)]

        class StartupInput(ctypes.Structure):
            _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                        ("SuppressBackgroundThread", wt.BOOL), ("SuppressExternalCodecs", wt.BOOL)]

        self.ct, self.wt = ctypes, wt
        self.GUID, self.EncoderParameters = GUID, EncoderParameters
        u = ctypes.WinDLL("user32", use_last_error=True)
        g = ctypes.WinDLL("gdi32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        ole = ctypes.WinDLL("ole32")
        gp = ctypes.WinDLL("gdiplus")
        H, P = wt.HANDLE, ctypes.c_void_p
        for lib, name, args, res in [
            (u, "GetDC", [wt.HWND], wt.HDC), (u, "ReleaseDC", [wt.HWND, wt.HDC], ctypes.c_int),
            (g, "CreateCompatibleDC", [wt.HDC], wt.HDC), (g, "DeleteDC", [wt.HDC], wt.BOOL),
            (g, "CreateCompatibleBitmap", [wt.HDC, ctypes.c_int, ctypes.c_int], wt.HBITMAP),
            (g, "SelectObject", [wt.HDC, H], H), (g, "DeleteObject", [H], wt.BOOL),
            (g, "BitBlt", [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int,
                           ctypes.c_int, wt.DWORD], wt.BOOL),
            (g, "StretchBlt", [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD], wt.BOOL),
            (g, "SetStretchBltMode", [wt.HDC, ctypes.c_int], ctypes.c_int),
            (g, "SetBrushOrgEx", [wt.HDC, ctypes.c_int, ctypes.c_int, P], wt.BOOL),
            (k, "GlobalLock", [H], P), (k, "GlobalUnlock", [H], wt.BOOL),
            (ole, "CreateStreamOnHGlobal", [H, wt.BOOL, ctypes.POINTER(P)], ctypes.c_long),
            (ole, "GetHGlobalFromStream", [P, ctypes.POINTER(H)], ctypes.c_long),
            (gp, "GdiplusStartup", [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(StartupInput), P], ctypes.c_int),
            (gp, "GdipCreateBitmapFromHBITMAP", [wt.HBITMAP, H, ctypes.POINTER(P)], ctypes.c_int),
            (gp, "GdipSaveImageToStream", [P, P, ctypes.POINTER(GUID), ctypes.POINTER(EncoderParameters)], ctypes.c_int),
            (gp, "GdipDisposeImage", [P], ctypes.c_int),
        ]:
            f = getattr(lib, name)
            f.argtypes, f.restype = args, res
        self.u, self.g, self.k, self.ole, self.gp = u, g, k, ole, gp
        token = ctypes.c_size_t()
        si = StartupInput(GdiplusVersion=1)
        st = gp.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None)
        if st != 0:
            raise OSError(f"GdiplusStartup 실패({st})")
        self.jpeg_clsid = self._guid(JPEG_CLSID)
        self.quality_guid = self._guid(QUALITY_GUID)
        try:
            u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            self.set_dpi = u.SetThreadDpiAwarenessContext
        except AttributeError:
            self.set_dpi = None

    def _guid(self, s: str):
        return self.GUID.from_buffer_copy(uuid.UUID(s).bytes_le)

    def grab_jpeg(self, left: int, top: int, w: int, h: int, ow: int, oh: int, quality: int, fast: bool = False) -> bytes:
        ct = self.ct
        old_dpi = self.set_dpi(ct.c_void_p(-4)) if self.set_dpi else None   # 실제 픽셀 좌표로
        scr = mem = hbm = old = None
        try:
            scr = self.u.GetDC(None)
            if not scr:
                raise OSError("화면 DC를 얻지 못했습니다")
            mem = self.g.CreateCompatibleDC(scr)
            hbm = self.g.CreateCompatibleBitmap(scr, ow, oh)
            if not mem or not hbm:
                raise OSError("비트맵을 만들지 못했습니다")
            old = self.g.SelectObject(mem, hbm)
            if (ow, oh) == (w, h):
                ok = self.g.BitBlt(mem, 0, 0, ow, oh, scr, left, top, SRCCOPY | CAPTUREBLT)
            else:
                # HALFTONE: 글씨가 부드럽지만 느림(2560→1360에 약 50ms). COLORONCOLOR: 약 30% 빠르고 조금 거침('빠름' 모드)
                self.g.SetStretchBltMode(mem, COLORONCOLOR if fast else HALFTONE)
                self.g.SetBrushOrgEx(mem, 0, 0, None)
                ok = self.g.StretchBlt(mem, 0, 0, ow, oh, scr, left, top, w, h, SRCCOPY | CAPTUREBLT)
            self.g.SelectObject(mem, old)
            old = None
            if not ok:
                raise OSError(f"화면을 따지 못했습니다(Windows 오류 {ct.get_last_error()})")
            return self._encode(hbm, quality)
        finally:
            if old and mem:
                self.g.SelectObject(mem, old)
            if hbm:
                self.g.DeleteObject(hbm)
            if mem:
                self.g.DeleteDC(mem)
            if scr:
                self.u.ReleaseDC(None, scr)
            if old_dpi:
                self.set_dpi(ct.c_void_p(old_dpi))

    def _encode(self, hbm, quality: int) -> bytes:
        ct = self.ct
        img = ct.c_void_p()
        st = self.gp.GdipCreateBitmapFromHBITMAP(hbm, None, ct.byref(img))
        if st != 0:
            raise OSError(f"GDI+ 비트맵 실패({st})")
        stream = ct.c_void_p()
        try:
            if self.ole.CreateStreamOnHGlobal(None, True, ct.byref(stream)) != 0:
                raise OSError("메모리 스트림을 만들지 못했습니다")
            q = ct.c_ulong(max(10, min(95, int(quality))))
            params = self.EncoderParameters(Count=1)
            params.Parameter[0].Guid = self.quality_guid
            params.Parameter[0].NumberOfValues = 1
            params.Parameter[0].Type = 4   # EncoderParameterValueTypeLong
            params.Parameter[0].Value = ct.cast(ct.byref(q), ct.c_void_p)
            st = self.gp.GdipSaveImageToStream(img, stream, ct.byref(self.jpeg_clsid), ct.byref(params))
            if st != 0:
                raise OSError(f"JPEG 저장 실패({st})")
            size = self._stream_pos(stream)
            hg = self.wt.HANDLE()
            if self.ole.GetHGlobalFromStream(stream, ct.byref(hg)) != 0:
                raise OSError("스트림 메모리를 읽지 못했습니다")
            ptr = self.k.GlobalLock(hg)
            if not ptr or not size:
                if ptr:
                    self.k.GlobalUnlock(hg)
                raise OSError("JPEG 결과가 비어 있습니다")
            try:
                return ct.string_at(ptr, size)
            finally:
                self.k.GlobalUnlock(hg)
        finally:
            if stream:
                self._release(stream)
            self.gp.GdipDisposeImage(img)

    def _vtbl(self, obj, i: int):
        ct = self.ct
        vt = ct.cast(obj, ct.POINTER(ct.c_void_p))[0]
        return ct.cast(vt, ct.POINTER(ct.c_void_p))[i]

    def _stream_pos(self, stream) -> int:
        ct = self.ct
        seek = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, ct.c_longlong, ct.c_ulong, ct.POINTER(ct.c_ulonglong))(
            self._vtbl(stream, 5))   # IStream::Seek
        pos = ct.c_ulonglong()
        if seek(stream, 0, 1, ct.byref(pos)) != 0:   # STREAM_SEEK_CUR: 지금 위치 = 쓴 크기
            raise OSError("스트림 크기를 읽지 못했습니다")
        return pos.value

    def _release(self, obj) -> None:
        ct = self.ct
        ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(self._vtbl(obj, 2))(obj)   # IUnknown::Release


class ScreenGrabber:
    CACHE_S = 0.04   # 거의 동시에 온 같은 요청만 같은 그림으로(연속으로 받는 태블릿에는 매번 새 그림)

    def __init__(self, mock: bool = False):
        self.mock = mock
        self._gdi: Optional[_Gdi] = None
        self.error = ""
        self._lock = threading.Lock()
        self._last: Optional[tuple] = None   # (key, at, data, ctype, sig)
        if not mock and IS_WINDOWS:
            try:
                self._gdi = _Gdi()
            except Exception as e:
                self.error = f"화면을 딸 수 없습니다({e})"
                log.warning("화면 따기 준비 실패: %s", e)
        elif not mock:
            self.error = "Windows에서만 쓸 수 있습니다"

    def grab(self, mon: dict, max_w: int, quality: int = 70, fast: bool = False) -> dict:
        """mon: {left, top, width, height}. 돌려줌: {ok, data, ctype, sig, width, height} 또는 {ok: False, error}."""
        w, h = int(mon["width"]), int(mon["height"])
        ow = max(160, min(w, int(max_w or w)))
        oh = max(90, round(ow * h / w))
        key = (mon["left"], mon["top"], w, h, ow, quality, fast)
        if not self._lock.acquire(timeout=2):
            return {"ok": False, "error": "화면 따기가 밀려 있습니다"}
        try:
            now = time.monotonic()
            if self._last and self._last[0] == key and now - self._last[1] < self.CACHE_S:
                _, _, data, ctype, sig = self._last
            else:
                if self.mock:
                    data, ctype = _mock_png(), "image/png"
                elif self._gdi:
                    data, ctype = self._gdi.grab_jpeg(mon["left"], mon["top"], w, h, ow, oh, quality, fast), "image/jpeg"
                else:
                    return {"ok": False, "error": self.error or "화면을 딸 수 없습니다"}
                sig = zlib.crc32(data)
                self._last = (key, now, data, ctype, sig)
            return {"ok": True, "data": data, "ctype": ctype, "sig": sig, "width": ow, "height": oh}
        except OSError as e:
            return {"ok": False, "error": str(e)}
        finally:
            self._lock.release()


_MOCK: Optional[bytes] = None


def _mock_png() -> bytes:
    """mock: 작은 회색 격자 그림(320×180)."""
    global _MOCK
    if _MOCK is None:
        from collectors.kakao import png_rgb
        w, h = 320, 180
        rows = []
        for y in range(h):
            row = bytearray()
            for x in range(w):
                v = 70 if (x // 40 + y // 45) % 2 else 40
                row += bytes((v, v + 10, v + 25))
            rows.append(bytes(row))
        _MOCK = png_rgb(w, h, b"".join(rows))
    return _MOCK
