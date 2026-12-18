"""프로세스 실행 파일의 아이콘을 PNG로 뽑아 캐시한다(/api/icon/{key}).

- 외부 사이트에서 로고를 받지 않는다. 이 PC의 실행 파일에 들어 있는 아이콘만 쓴다.
- 경로를 읽을 수 없거나(권한 없는 시스템 프로세스 등) 아이콘이 없으면 None → 화면은 이름 첫 글자 원형 배지.
- 키는 프로세스 이름(소문자)의 해시 앞 12자리. 경로나 이름을 URL에 그대로 싣지 않는다.
- 추출은 전용 스레드에서 한다(요청 스레드는 캐시만 읽음). PNG는 data_dir/icons/에도 저장해 재시작 후 다시 뽑지 않는다.
"""
from __future__ import annotations

import hashlib
import logging
import os
import queue
import struct
import sys
import threading
import time
import zlib
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
ICON_PX = 48
NEGATIVE_TTL_S = 600  # 실패한 이름은 10분 뒤 다시 시도(앱이 새로 설치·업데이트될 수 있음)


def icon_key(name: str) -> str:
    return hashlib.sha1((name or "").strip().lower().encode("utf-8")).hexdigest()[:12]


def png_encode(width: int, height: int, rgba: bytes) -> bytes:
    """RGBA 8비트 → PNG(의존성 없이)."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def extract_icon_png(path: str, size: int = ICON_PX) -> Optional[bytes]:
    """실행 파일의 첫 아이콘을 size×size PNG로. 아이콘이 없으면 None."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    user32, gdi32, shell32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.shell32
    user32.PrivateExtractIconsW.restype = wintypes.UINT
    user32.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
                                            wintypes.UINT, wintypes.UINT]
    shell32.ExtractIconExW.restype = wintypes.UINT
    shell32.ExtractIconExW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.HICON),
                                       ctypes.POINTER(wintypes.HICON), wintypes.UINT]
    user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON, ctypes.c_int,
                                  ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT]
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]

    hicon = wintypes.HICON()
    n = user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon), None, 1, 0)
    if n in (0, 0xFFFFFFFF) or not hicon:
        large = wintypes.HICON()
        if shell32.ExtractIconExW(path, 0, ctypes.byref(large), None, 1) == 0 or not large:
            return None
        hicon = large

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    def draw(flags: int) -> bytes:
        bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hdc = gdi32.CreateCompatibleDC(None)
        hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
        if not hbm:
            gdi32.DeleteDC(hdc)
            raise OSError("CreateDIBSection 실패")
        old = gdi32.SelectObject(hdc, hbm)
        try:
            ctypes.memset(bits, 0, size * size * 4)
            user32.DrawIconEx(hdc, 0, 0, hicon, size, size, 0, None, flags)
            gdi32.GdiFlush()
            return ctypes.string_at(bits, size * size * 4)
        finally:
            gdi32.SelectObject(hdc, old)
            gdi32.DeleteObject(hbm)
            gdi32.DeleteDC(hdc)

    try:
        bgra = bytearray(draw(0x0003))  # DI_NORMAL
        has_alpha = any(bgra[i] for i in range(3, len(bgra), 4))
        if has_alpha:
            for i in range(0, len(bgra), 4):  # 미리 곱해진 색 → 원래 색
                a = bgra[i + 3]
                if 0 < a < 255:
                    bgra[i] = min(255, bgra[i] * 255 // a)
                    bgra[i + 1] = min(255, bgra[i + 1] * 255 // a)
                    bgra[i + 2] = min(255, bgra[i + 2] * 255 // a)
        else:  # 알파 없는 옛 아이콘: 마스크(검정=불투명)로 투명도를 만든다
            mask = draw(0x0001)  # DI_MASK
            for i in range(0, len(bgra), 4):
                bgra[i + 3] = 255 if mask[i] == 0 else 0
        if not any(bgra[i] for i in range(3, len(bgra), 4)):
            return None
        rgba = bytearray(len(bgra))
        rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = bgra[2::4], bgra[1::4], bgra[0::4], bgra[3::4]
        return png_encode(size, size, bytes(rgba))
    finally:
        user32.DestroyIcon(hicon)


def exe_path_of(pid: int) -> Optional[str]:
    """PID의 실행 파일 경로(QueryFullProcessImageName, 제한된 조회 권한). 읽을 수 없으면 None."""
    try:
        import psutil
        return psutil.Process(pid).exe() or None
    except Exception:
        return None


class IconCache:
    """이름 → 아이콘 PNG. lookup()은 즉시 돌아온다(없으면 백그라운드 추출을 예약하고 None)."""

    def __init__(self, cache_dir: Optional[Path] = None, enabled: bool = IS_WINDOWS,
                 extract_fn: Callable[[str], Optional[bytes]] = extract_icon_png,
                 path_fn: Callable[[int], Optional[str]] = exe_path_of):
        self.enabled = enabled
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._extract, self._path_of = extract_fn, path_fn
        self._png: dict[str, bytes] = {}          # key → PNG
        self._failed: dict[str, float] = {}       # key → 실패 시각
        self._pending: set[str] = set()
        self._q: "queue.Queue[tuple[str, str, int]]" = queue.Queue()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    # ---- 조회 ----
    def lookup(self, name: Optional[str], pid=None) -> Optional[str]:
        """아이콘이 준비돼 있으면 키, 아니면 None(pid 또는 실행 파일 경로(str)가 있으면 추출을 예약)."""
        if not self.enabled or not name:
            return None
        key = icon_key(name)
        with self._lock:
            if key in self._png:
                return key
            if self._load_disk(key):
                return key
            t = self._failed.get(key)
            if t is not None and time.monotonic() - t < NEGATIVE_TTL_S:
                return None
            if pid is None or key in self._pending:
                return None
            self._pending.add(key)
        self._q.put((key, name, pid if isinstance(pid, str) else int(pid)))
        self._ensure_thread()
        return None

    def get_png(self, key: str) -> Optional[bytes]:
        with self._lock:
            return self._png.get(key) or (self._png.get(key) if self._load_disk(key) else None)

    def _load_disk(self, key: str) -> bool:
        if not self.cache_dir:
            return False
        f = self.cache_dir / f"{key}.png"
        try:
            if f.is_file():
                self._png[key] = f.read_bytes()
                return True
        except OSError:
            pass
        return False

    # ---- 추출(전용 스레드) ----
    def _ensure_thread(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._worker, name="app-icons", daemon=True)
            self._thread.start()

    def resolve_now(self, key: str, name: str, pid) -> Optional[bytes]:
        png = None
        try:
            path = pid if isinstance(pid, str) else self._path_of(pid)
            if path and path.lower().endswith(".png"):   # 스토어 앱: 패키지에 든 아이콘 그림을 그대로(크기 제한·PNG 확인)
                with open(path, "rb") as f:
                    data = f.read(512 * 1024 + 1)
                png = data if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) <= 512 * 1024 else None
            else:
                png = self._extract(path) if path else None
        except Exception as e:
            log.debug("아이콘 추출 실패 %s: %s", name, e)
        if png and self.cache_dir:
            try:  # 임시 파일에 쓴 뒤 바꿔치기: 다른 스레드가 쓰는 도중의 잘린 PNG를 읽지 않게
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = self.cache_dir / f"{key}.png.tmp{threading.get_ident()}"
                tmp.write_bytes(png)
                os.replace(tmp, self.cache_dir / f"{key}.png")
            except OSError as e:
                log.debug("아이콘 캐시 저장 실패: %s", e)
        with self._lock:
            self._pending.discard(key)
            if png:
                self._png[key] = png
                self._failed.pop(key, None)
            else:
                self._failed[key] = time.monotonic()
        return png

    def _worker(self):
        # 데몬 스레드 하나가 계속 기다린다(끝났다 다시 시작하는 사이에 넣은 항목이 큐에 갇히는 경쟁을 없앰)
        while True:
            key, name, pid = self._q.get()
            self.resolve_now(key, name, pid)
