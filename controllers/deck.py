"""버튼 페이지(스트림덱처럼): 5×3 버튼에 단축키·앱/파일/웹 열기·내장 동작·기다리기·글자 입력을 묶어 둔다.

보안 원칙
- 태블릿(다른 기기)은 버튼 id로 '누르기'만 한다(POST /api/deck/run/{id}). 명령어·경로·키는 실행 API로 받지 않는다.
- 버튼 만들기·고치기(경로·URL·단축키 저장)는 이 PC(localhost)에서 연 화면에서만 된다(server.py가 막음).
- 열기(open)는 이미 있는 파일·폴더의 절대 경로나 http(s) 등 정해 둔 주소만, 인자 없이 연다(셸 명령 없음).
  네트워크 경로(\\\\서버\\…)는 받지 않는다.
- 동작(action)은 controllers/quick_actions.py의 BUILTINS와 서버가 넘겨 준 이름(미디어·마이크)만 고를 수 있다.
- 화면 잠금·모니터 끄기가 든 버튼은 언제나 두 번 눌러야 실행한다.
- 한 번에 버튼 하나만 실행한다(누르고 있는 동안 다른 버튼은 409).

설정(config.json):
    "deck": {"pages": [{"name": "기본", "buttons": [
        {"id": "b1a2b3c4d", "slot": 0, "label": "복사", "icon": "", "color": "blue", "confirm": false,
         "steps": [{"type": "keys", "keys": "ctrl+c"}]}]}]}
단계 종류: keys(단축키) · open(target) · action(action) · wait(ms) · text(text)
"""
from __future__ import annotations

import copy
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections import deque
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from controllers.power_guard import IRREVERSIBLE, PowerCountdown
from controllers.quick_actions import BUILTINS, ICON_EXE

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

COLS, ROWS = 5, 3
SLOTS = COLS * ROWS
MAX_PAGES = 6
MAX_STEPS = 10
MAX_TEXT = 500
MAX_WAIT_MS = 5000          # 기다리기 한 단계
MAX_TOTAL_WAIT_MS = 10000   # 버튼 하나의 기다리기 합
MAX_KEYS = 5                # 한 단축키에 함께 누르는 키 수
LABEL_MAX, ICON_MAX, PAGE_NAME_MAX, TARGET_MAX = 20, 16, 12, 400   # 아이콘: 합친 이모지(ZWJ)도 잘리지 않게
ID_RE = re.compile(r"^b[0-9a-f]{8}$")
COLORS = ("none", "blue", "green", "orange", "yellow", "red", "purple", "pink", "gray")
URL_SCHEMES = ("http", "https", "steam", "ms-settings", "spotify")   # 열기에 쓸 수 있는 주소 종류
CONFIRM_WINDOW_S = 4.0   # 두 번 누르기: 첫 누름 뒤 이 안에 다시 눌러야 실행(화면은 3초 안내)
REPLY_WAIT_S = 1.5   # 실행 결과를 이만큼 기다렸다 답한다(더 걸리면 '실행 중'으로 먼저 답함)

# ---------- 키 이름 → 가상 키 코드 ----------
MODS = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
MOD_ORDER = ("ctrl", "alt", "shift", "win")
KEYS: dict[str, int] = {
    **MODS,
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},     # a–z → 0x41–0x5A
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{n}": 0x6F + n for n in range(1, 25)},                    # f1–f24 → 0x70–0x87
    **{f"num{d}": 0x60 + d for d in range(10)},
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91, "pause": 0x13, "menu": 0x5D,
    "nummultiply": 0x6A, "numplus": 0x6B, "numminus": 0x6D, "numdot": 0x6E, "numslash": 0x6F,
    "minus": 0xBD, "equals": 0xBB, "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "semicolon": 0xBA,
    "quote": 0xDE, "bracketleft": 0xDB, "bracketright": 0xDD, "backslash": 0xDC, "backquote": 0xC0,
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "mediastop": 0xB2,
    "hangul": 0x15, "hanja": 0x19,
}
ALIASES = {"control": "ctrl", "cmd": "win", "meta": "win", "windows": "win", "super": "win", "option": "alt",
           "return": "enter", "escape": "esc", "del": "delete", "ins": "insert", "pgup": "pageup", "pgdn": "pagedown",
           "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "prtsc": "printscreen",
           "spacebar": "space", "plus": "equals", "한영": "hangul", "한자": "hanja"}
# 확장 키(스캔 코드 앞에 E0이 붙는 키): 이 표시가 없으면 일부 앱이 숫자 패드 키로 읽는다
EXTENDED = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x2C, 0x90, 0x6F, 0x5B, 0x5D,
            0xAF, 0xAE, 0xAD, 0xB3, 0xB0, 0xB1, 0xB2}

# 덱이 스스로 하는 동작(키 한 번): 이름 → (라벨, 가상 키)
KEY_ACTIONS = {"volume_up": ("볼륨 올리기", 0xAF), "volume_down": ("볼륨 내리기", 0xAE),
               "volume_mute": ("소리 끄기/켜기", 0xAD)}


STEP_LABEL = {"keys": "단축키", "open": "열기", "action": "동작", "wait": "기다리기", "text": "글자 입력"}


def _public_error(step: dict, e: Exception) -> str:
    """태블릿에 보낼 실패 이유. 열기 오류에는 전체 경로·URL이 들어 있어(WinError 2 '…: C:\\…') 그대로 보내지 않는다."""
    if step.get("type") == "open":
        win = getattr(e, "winerror", None)
        if isinstance(e, FileNotFoundError) or win in (2, 3):
            return "파일·폴더를 찾지 못했습니다"
        if win == 1155:
            return "이 파일·주소를 열 프로그램이 없습니다"
        if win == 5 or isinstance(e, PermissionError):
            return "권한이 없습니다"
        return "열지 못했습니다"
    return str(e)[:120]   # 단축키·글자·동작: 우리 코드와 내장 동작의 고정 문구('키 입력이 막혔습니다…' 등)


def parse_keys(s: Any) -> list[str]:
    """'Ctrl + Shift + M' → ['ctrl', 'shift', 'm'] (수정 키 먼저, 정해진 순서). 모르는 이름이면 ValueError."""
    if not isinstance(s, str) or not s.strip():
        raise ValueError("단축키가 비어 있습니다")
    names = []
    for part in s.lower().replace(" ", "").split("+"):
        if not part:
            raise ValueError(f"단축키 형식이 틀렸습니다: {s!r}")
        part = ALIASES.get(part, part)
        if part not in KEYS:
            raise ValueError(f"모르는 키 이름: {part!r}")
        if part in names:
            raise ValueError(f"같은 키가 두 번 들어 있습니다: {part}")
        names.append(part)
    if len(names) > MAX_KEYS:
        raise ValueError(f"한 번에 누르는 키는 {MAX_KEYS}개까지입니다")
    mods = [m for m in MOD_ORDER if m in names]
    return mods + [n for n in names if n not in MODS]


def _clean_target(t: Any) -> str:
    """탐색기의 '경로로 복사'처럼 따옴표로 감싼 값도 받는다."""
    if not isinstance(t, str):
        raise ValueError("열 대상이 비어 있습니다")
    t = t.strip()
    if len(t) >= 2 and t[0] == t[-1] == '"':
        t = t[1:-1].strip()
    if not t:
        raise ValueError("열 대상이 비어 있습니다")
    if len(t) > TARGET_MAX:
        raise ValueError(f"열 대상이 너무 깁니다({TARGET_MAX}자까지)")
    if any(ord(c) < 32 for c in t):
        raise ValueError("열 대상에 쓸 수 없는 문자가 있습니다")
    return t


def target_kind(t: str) -> str:
    """'url' 또는 'path'. 둘 다 아니면 ValueError(파일 존재 여부는 따로 본다)."""
    m = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*):", t)
    if m and len(m.group(1)) > 1:   # 'C:'(드라이브 문자)는 주소가 아니다
        scheme = m.group(1).lower()
        if scheme not in URL_SCHEMES:
            raise ValueError(f"열 수 있는 주소는 {', '.join(s + ':' for s in URL_SCHEMES)} 뿐입니다")
        if any(c.isspace() for c in t):
            raise ValueError("주소에 빈칸이 있습니다")
        if scheme in ("http", "https") and not urlsplit(t).netloc:
            raise ValueError("웹 주소 형식이 틀렸습니다")
        return "url"
    if t.startswith(("\\\\", "//")):
        raise ValueError("네트워크 경로(\\\\서버\\…)는 열 수 없습니다")
    if not re.match(r"^[a-zA-Z]:[\\/]", t):
        raise ValueError("파일·폴더는 C:\\… 같은 전체 경로로 적어 주세요")
    return "path"


class Deck:
    def __init__(self, cfg: Optional[dict] = None, mock: bool = False,
                 extra_actions: Optional[dict[str, tuple[str, Callable[[], None], bool]]] = None,
                 exists_fn: Callable[[str], bool] = os.path.exists, countdown: Optional[PowerCountdown] = None):
        self.mock = mock
        # 되돌릴 수 없는 동작(전원 끄기)은 바로 실행하지 않고 취소할 수 있는 카운트다운에 건다(서버가 빠른 실행과 같이 쓴다)
        self.countdown = countdown or PowerCountdown(mock=mock)
        self._exists = exists_fn
        # 고를 수 있는 동작: 이름 → (라벨, 실행 함수, 두 번 눌러야 하는가)
        self.actions: dict[str, tuple[str, Callable[[], None], bool]] = {
            **{k: (v[0], v[1], v[2]) for k, v in BUILTINS.items()},
            **{k: (lab, (lambda vk=vk: _tap_vk(vk)), False) for k, (lab, vk) in KEY_ACTIONS.items()},
            **(extra_actions or {}),
        }
        self._lock = threading.Lock()        # pages 바꾸기·읽기
        self._busy = threading.Lock()        # 한 번에 버튼 하나만 실행
        self._icon_exe: dict[str, Optional[str]] = {}
        self.history: "deque[tuple[float, str, list]]" = deque(maxlen=50)   # 최근 실행: (시각, 버튼 id, 단계)
        self._armed: dict[str, float] = {}   # 두 번 누르기: 버튼 id → 첫 누름 시각
        self.errors: list[str] = []
        pages, errs = self.validate((cfg or {}).get("pages"), strict=False)
        self.errors = errs
        self.pages = pages

    # ---------- 검증 ----------
    def validate(self, pages: Any, strict: bool = True, known: frozenset = frozenset()) -> tuple[list[dict], list[str]]:
        """화면·설정에서 온 페이지 목록을 정리한다. strict면 잘못된 버튼이 하나라도 있으면 errors에 담고(저장 거절은 호출자가),
        strict가 아니면(설정 읽기) 잘못된 버튼만 빼고 나머지를 쓴다."""
        errors: list[str] = []
        if not isinstance(pages, list) or not pages:
            if strict:
                return [], ["페이지가 없습니다"]
            pages = [{"name": "기본", "buttons": []}]
        if len(pages) > MAX_PAGES:
            errors.append(f"페이지는 {MAX_PAGES}개까지입니다")
            pages = pages[:MAX_PAGES]
        out, ids = [], set()
        for pi, p in enumerate(pages):
            if not isinstance(p, dict):
                errors.append(f"{pi + 1}번 페이지 형식이 틀렸습니다")
                continue
            name = str(p.get("name") or "").strip()[:PAGE_NAME_MAX] or f"페이지 {pi + 1}"
            buttons, slots = [], set()
            raw = p.get("buttons") if isinstance(p.get("buttons"), list) else []
            if strict and len(raw) > SLOTS:
                errors.append(f"'{name}' 페이지 버튼은 {SLOTS}개까지입니다")
            for b in raw[:SLOTS * 2]:
                try:
                    btn = self._button(b, check_exists=strict, known=known)
                except ValueError as e:
                    lab = (b.get("label") if isinstance(b, dict) else None) or "?"
                    errors.append(f"'{name}' 페이지 '{str(lab)[:LABEL_MAX]}': {e}")
                    continue
                if btn["slot"] in slots:
                    errors.append(f"'{name}' 페이지 {btn['slot'] + 1}번 칸에 버튼이 둘 있습니다")
                    continue
                if btn["id"] in ids:
                    btn["id"] = self._new_id(ids)
                slots.add(btn["slot"])
                ids.add(btn["id"])
                buttons.append(btn)
            buttons.sort(key=lambda x: x["slot"])
            out.append({"name": name, "buttons": buttons})
        if not out:
            out = [{"name": "기본", "buttons": []}]
        return out, errors

    def _new_id(self, used: set) -> str:
        while True:
            i = "b" + secrets.token_hex(4)
            if i not in used:
                return i

    def _button(self, b: Any, check_exists: bool = True, known: frozenset = frozenset()) -> dict:
        if not isinstance(b, dict):
            raise ValueError("버튼 형식이 틀렸습니다")
        slot = b.get("slot")
        if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot < SLOTS:
            raise ValueError(f"칸 번호는 0–{SLOTS - 1}입니다")
        bid = b.get("id") if isinstance(b.get("id"), str) and ID_RE.match(b.get("id")) else "b" + secrets.token_hex(4)
        color = b.get("color") if b.get("color") in COLORS else "none"
        steps_in = b.get("steps")
        if not isinstance(steps_in, list) or not steps_in:
            raise ValueError("할 동작이 없습니다")
        if len(steps_in) > MAX_STEPS:
            raise ValueError(f"동작은 {MAX_STEPS}개까지입니다")
        steps = [self._step(s, check_exists, known) for s in steps_in]
        if sum(s.get("ms", 0) for s in steps) > MAX_TOTAL_WAIT_MS:
            raise ValueError(f"기다리기는 모두 합쳐 {MAX_TOTAL_WAIT_MS // 1000}초까지입니다")
        label = str(b.get("label") or "").strip()[:LABEL_MAX] or self._auto_label(steps)
        icon = str(b.get("icon") or "").strip()[:ICON_MAX]
        return {"id": bid, "slot": slot, "label": label, "icon": icon, "color": color,
                "confirm": bool(b.get("confirm")), "steps": steps}

    def _step(self, s: Any, check_exists: bool = True, known: frozenset = frozenset()) -> dict:
        # 파일이 있는지는 저장할 때만 본다. 설정을 읽을 때 보면 외장 드라이브를 뺀 채 켰을 때 버튼이 빠지고,
        # 다음 저장에서 영구히 지워진다(실행할 때 _do가 다시 확인한다). 저장 때도 이미 저장돼 있던 경로(known)는
        # 다시 보지 않는다: 드라이브를 뺀 동안 다른 버튼을 고쳐 저장할 수 있게.
        if not isinstance(s, dict):
            raise ValueError("동작 형식이 틀렸습니다")
        t = s.get("type")
        if t == "keys":
            return {"type": "keys", "keys": "+".join(parse_keys(s.get("keys")))}
        if t == "open":
            target = _clean_target(s.get("target"))
            if target_kind(target) == "path" and check_exists and target not in known and not self._exists(target):
                raise ValueError(f"없는 파일·폴더입니다: {target}")
            return {"type": "open", "target": target}
        if t == "action":
            a = s.get("action")
            if a not in self.actions:
                raise ValueError(f"모르는 동작: {a!r}")
            return {"type": "action", "action": a}
        if t == "wait":
            ms = s.get("ms")
            if isinstance(ms, bool) or not isinstance(ms, (int, float)) or not 10 <= ms <= MAX_WAIT_MS:
                raise ValueError(f"기다리기는 10–{MAX_WAIT_MS}ms입니다")
            return {"type": "wait", "ms": int(ms)}
        if t == "text":
            text = s.get("text")
            if not isinstance(text, str) or not text:
                raise ValueError("입력할 글자가 비어 있습니다")
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            if len(text) > MAX_TEXT:
                raise ValueError(f"글자 입력은 {MAX_TEXT}자까지입니다")
            if any(ord(c) < 32 and c not in "\n\t" for c in text):
                raise ValueError("입력할 글자에 쓸 수 없는 문자가 있습니다")
            return {"type": "text", "text": text}
        raise ValueError(f"모르는 동작 종류: {t!r}")

    def _auto_label(self, steps: list[dict]) -> str:
        s = steps[0]
        if s["type"] == "action":
            return self.actions[s["action"]][0][:LABEL_MAX]
        if s["type"] == "keys":
            return s["keys"].upper()[:LABEL_MAX]
        if s["type"] == "open":
            t = s["target"]
            if target_kind(t) == "url":
                return (urlsplit(t).netloc or t)[:LABEL_MAX]
            base = os.path.basename(t.rstrip("\\/")) or t
            return os.path.splitext(base)[0][:LABEL_MAX] if os.path.splitext(base)[1] else base[:LABEL_MAX]
        return {"wait": "기다리기", "text": "글자 입력"}[s["type"]]

    # ---------- 바꾸기·보기 ----------
    def replace(self, pages: Any) -> tuple[bool, list[str]]:
        known = frozenset(st["target"] for p in self.snapshot() for b in p["buttons"] for st in b["steps"] if st["type"] == "open")
        clean, errors = self.validate(pages, strict=True, known=known)
        if errors:
            return False, errors
        with self._lock:
            self.pages = clean
        return True, []

    def snapshot(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self.pages)

    def confirm_of(self, b: dict) -> bool:
        """사용자가 고른 값 + 화면 잠금·모니터 끄기처럼 위험한 동작은 언제나 두 번 누르기."""
        return bool(b.get("confirm")) or any(s["type"] == "action" and self.actions[s["action"]][2] for s in b["steps"])

    def countdown_of(self, b: dict) -> bool:
        """그 버튼에 되돌릴 수 없는 동작(전원 끄기 등)이 들어 있는가: 화면이 누른 뒤 카운트다운을 보여 준다."""
        return any(s["type"] == "action" and s["action"] in IRREVERSIBLE for s in b["steps"])

    def view(self, local: bool) -> dict:
        """화면에 보낼 목록. 단계(경로·URL·단축키·글자)는 이 PC 화면(local)에만 보낸다."""
        pages = []
        for p in self.snapshot():
            btns = []
            for b in p["buttons"]:
                s0 = b["steps"][0]
                kind = s0["action"] if s0["type"] == "action" else (
                    target_kind(s0["target"]) if s0["type"] == "open" else s0["type"])
                row = {"id": b["id"], "slot": b["slot"], "label": b["label"], "icon": b["icon"], "color": b["color"],
                       "confirm": self.confirm_of(b), "countdown": self.countdown_of(b), "kind": kind, "n": len(b["steps"])}
                if local:
                    row["steps"] = b["steps"]
                    row["confirm_set"] = b["confirm"]
                btns.append(row)
            pages.append({"name": p["name"], "buttons": btns})
        out: dict[str, Any] = {"pages": pages, "cols": COLS, "rows": ROWS}
        if local:
            out["actions"] = [{"name": k, "label": v[0], "confirm": v[2]} for k, v in self.actions.items()]
            out["colors"] = list(COLORS)
            out["keys"] = sorted(KEYS)
            out["limits"] = {"steps": MAX_STEPS, "text": MAX_TEXT, "wait_ms": MAX_WAIT_MS, "pages": MAX_PAGES,
                             "total_wait_ms": MAX_TOTAL_WAIT_MS}
        return out

    def icon_source(self, b: dict) -> Optional[tuple[str, Optional[str]]]:
        """버튼 아이콘을 뽑을 실행 파일: (아이콘 캐시 이름, 경로). 첫 단계가 .exe 열기거나 프로그램 동작일 때만.
        경로는 서버 안에서만 쓰고 화면에는 보내지 않는다."""
        if self.mock:
            return None
        s = b["steps"][0]
        if s["type"] == "open" and s["target"].lower().endswith(".exe") and target_kind(s["target"]) == "path":
            return s["target"].lower(), s["target"]   # 전체 경로로 구분(이름이 같은 launcher.exe끼리 섞이지 않게)
        if s["type"] == "action" and s["action"] in ICON_EXE:
            name, fn = ICON_EXE[s["action"]]
            if s["action"] not in self._icon_exe:
                try:
                    self._icon_exe[s["action"]] = fn()
                except Exception:
                    self._icon_exe[s["action"]] = None
            return name, self._icon_exe[s["action"]]
        return None

    def find(self, bid: str) -> Optional[dict]:
        with self._lock:
            for p in self.pages:
                for b in p["buttons"]:
                    if b["id"] == bid:
                        return copy.deepcopy(b)
        return None

    # ---------- 실행 ----------
    def run(self, bid: str) -> dict:
        """버튼 id로만 실행한다. 결과를 REPLY_WAIT_S까지 기다리고, 더 걸리면 running으로 먼저 답한다."""
        b = self.find(bid) if isinstance(bid, str) and ID_RE.match(bid) else None
        if b is None:
            return {"ok": False, "status": 404, "error": "등록되지 않은 버튼"}
        if self.confirm_of(b):
            # 두 번 누르기를 서버도 지킨다(화면만 막으면 API를 한 번 부르는 것으로 바로 실행됨)
            now = time.monotonic()
            at = self._armed.pop(bid, None)
            if at is None or now - at > CONFIRM_WINDOW_S:
                self._armed[bid] = now
                return {"ok": True, "status": 200, "id": bid, "armed": True}
        if not self._busy.acquire(blocking=False):
            return {"ok": False, "status": 409, "error": "다른 버튼을 실행하는 중입니다"}
        self.history.append((time.time(), bid, b["steps"]))
        if self.mock:
            self._busy.release()
            out = {"ok": True, "status": 200, "id": bid, "mock": True}
            for s in b["steps"]:   # 가짜 모드도 카운트다운 화면은 보이게(실행 함수는 부르지 않음)
                if s["type"] == "action" and s["action"] in IRREVERSIBLE:
                    out["countdown"] = self.countdown.start(self.actions[s["action"]][0], lambda: None)
                    break
            return out
        if not IS_WINDOWS:
            self._busy.release()
            return {"ok": False, "status": 503, "error": "Windows 전용"}
        res: dict = {}
        done = threading.Event()

        def work():
            try:
                for i, s in enumerate(b["steps"]):
                    self._do(s)
                res["ok"] = True
            except Exception as e:
                log.warning("deck %s step %d failed: %s", bid, i + 1, e)
                res["error"] = f"{i + 1}번째 동작({STEP_LABEL.get(s['type'], s['type'])}) 실패: {_public_error(s, e)}"
            finally:
                self._busy.release()
                done.set()

        try:
            threading.Thread(target=work, name="deck-run", daemon=True).start()
        except Exception:
            self._busy.release()
            raise
        if not done.wait(REPLY_WAIT_S):
            return {"ok": True, "status": 200, "id": bid, "running": True}
        if res.get("ok"):
            out = {"ok": True, "status": 200, "id": bid}
            if self.countdown_of(b):
                out["countdown"] = self.countdown.status()   # 마지막 단계가 전원 끄기면 지금 카운트다운 중
            return out
        return {"ok": False, "status": 503, "error": res.get("error") or "실행 실패"}

    def _do(self, s: dict) -> None:
        t = s["type"]
        if t == "keys":
            send_keys([KEYS[n] for n in s["keys"].split("+")])
        elif t == "open":
            target = s["target"]
            if target_kind(target) == "path" and not os.path.exists(target):
                raise FileNotFoundError(f"없는 파일·폴더: {os.path.basename(target) or target}")
            os.startfile(target)  # type: ignore[attr-defined]  # 인자 없이 기본 프로그램으로 연다
        elif t == "action":
            label, fn = self.actions[s["action"]][0], self.actions[s["action"]][1]
            if s["action"] in IRREVERSIBLE:
                self.countdown.start(label, fn)   # 바로 실행하지 않는다: 취소할 수 있게 COUNTDOWN_S초 뒤에
            else:
                fn()
        elif t == "wait":
            time.sleep(s["ms"] / 1000)
        elif t == "text":
            send_text(s["text"])


# ---------- Windows 키 입력(SendInput) ----------
_SI = None


def _sendinput():
    global _SI
    if _SI is not None:
        return _SI
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):   # 공용체 크기를 맞추려고만 둔다(가장 큰 멤버)
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    u.SendInput.restype = wintypes.UINT
    u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    u.MapVirtualKeyW.restype = wintypes.UINT
    _SI = (ctypes, u, INPUT)
    return _SI


KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4


def _send(events: list[tuple[int, int, int]]) -> None:
    """events: (vk, scan, flags) 목록을 한 번에 보낸다."""
    ctypes, u, INPUT = _sendinput()
    arr = (INPUT * len(events))()
    for i, (vk, scan, flags) in enumerate(events):
        arr[i].type = 1   # INPUT_KEYBOARD
        arr[i].u.ki.wVk, arr[i].u.ki.wScan, arr[i].u.ki.dwFlags = vk, scan, flags
    n = u.SendInput(len(events), arr, ctypes.sizeof(INPUT))
    if n != len(events):
        raise OSError("키 입력이 막혔습니다(다른 프로그램이 입력을 잠갔을 수 있음)")


def _key_event(vk: int, up: bool) -> tuple[int, int, int]:
    _, u, _ = _sendinput()
    flags = (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0) | (KEYEVENTF_KEYUP if up else 0)
    return vk, u.MapVirtualKeyW(vk, 0) & 0xFF, flags   # 스캔 코드도 함께(게임 등 스캔 코드를 읽는 앱)


def send_keys(vks: list[int]) -> None:
    """수정 키부터 차례로 누르고, 잠깐 뒤 거꾸로 뗀다(관리자 권한으로 실행 중인 창에는 Windows가 넣어 주지 않는다)."""
    try:
        _send([_key_event(vk, False) for vk in vks])
        time.sleep(0.03)
    finally:   # 누르기가 일부만 들어갔어도 늘 뗀다(Ctrl·Win이 눌린 채 남지 않게)
        _send([_key_event(vk, True) for vk in reversed(vks)])


def _tap_vk(vk: int) -> None:
    send_keys([vk])


def send_text(text: str) -> None:
    """글자를 그대로 입력(유니코드 입력: 한/영 상태와 상관없음). 줄바꿈은 Enter, 탭은 Tab 키."""
    chunk: list[tuple[int, int, int]] = []

    def flush():
        if chunk:
            _send(chunk)
            chunk.clear()
            time.sleep(0.005)

    for ch in text:
        if ch in "\n\t":
            flush()
            vk = 0x0D if ch == "\n" else 0x09
            _send([_key_event(vk, False), _key_event(vk, True)])
            continue
        b = ch.encode("utf-16-le")
        for i in range(0, len(b), 2):
            unit = int.from_bytes(b[i:i + 2], "little")
            chunk += [(0, unit, KEYEVENTF_UNICODE), (0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
        if len(chunk) >= 80:
            flush()
    flush()


DEFAULT_DECK = {"pages": [{"name": "기본", "buttons": [
    {"id": "b00000001", "slot": 0, "label": "재생/일시정지", "color": "blue", "steps": [{"type": "action", "action": "media_play_pause"}]},
    {"id": "b00000002", "slot": 1, "label": "이전 곡", "color": "blue", "steps": [{"type": "action", "action": "media_prev"}]},
    {"id": "b00000003", "slot": 2, "label": "다음 곡", "color": "blue", "steps": [{"type": "action", "action": "media_next"}]},
    {"id": "b00000004", "slot": 3, "label": "소리 끄기/켜기", "color": "purple", "steps": [{"type": "action", "action": "volume_mute"}]},
    {"id": "b00000005", "slot": 4, "label": "마이크 켜기/끄기", "color": "purple", "steps": [{"type": "action", "action": "mic_mute"}]},
    {"id": "b00000006", "slot": 5, "label": "복사", "color": "green", "steps": [{"type": "keys", "keys": "ctrl+c"}]},
    {"id": "b00000007", "slot": 6, "label": "붙여넣기", "color": "green", "steps": [{"type": "keys", "keys": "ctrl+v"}]},
    {"id": "b00000008", "slot": 7, "label": "실행 취소", "color": "green", "steps": [{"type": "keys", "keys": "ctrl+z"}]},
    {"id": "b00000009", "slot": 8, "label": "창 전환", "color": "gray", "steps": [{"type": "keys", "keys": "alt+tab"}]},
    {"id": "b0000000a", "slot": 9, "label": "바탕화면 보기", "color": "gray", "steps": [{"type": "action", "action": "show_desktop"}]},
    {"id": "b0000000b", "slot": 10, "label": "화면 캡처", "steps": [{"type": "action", "action": "screen_snip"}]},
    {"id": "b0000000c", "slot": 11, "label": "작업 관리자", "steps": [{"type": "action", "action": "task_manager"}]},
    {"id": "b0000000d", "slot": 12, "label": "파일 탐색기", "steps": [{"type": "action", "action": "file_explorer"}]},
    {"id": "b0000000e", "slot": 13, "label": "구글", "icon": "🔎", "steps": [{"type": "open", "target": "https://www.google.com"}]},
    {"id": "b0000000f", "slot": 14, "label": "화면 잠금", "color": "red", "steps": [{"type": "action", "action": "lock_workstation"}]},
]}]}
