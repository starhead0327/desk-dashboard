"""빠른 실행 버튼. config.json의 quick_actions 항목 중 '내장 동작'에 연결된 것만 실행한다.

보안 원칙
- API는 항목 id만 받는다. 명령어·경로·인자는 API로 받지 않는다.
- config 항목도 셸 명령이 아니라 아래 BUILTINS의 이름(action)만 고를 수 있다.
  새 동작이 필요하면 이 파일의 BUILTINS에 코드로 추가한다(임의 실행 경로를 열지 않기 위해).

config 예:
    "quick_actions": [
      {"id": "lock", "label": "화면 잠금", "action": "lock_workstation"},
      {"id": "monitor_off", "label": "모니터 끄기", "action": "monitor_off"}
    ]
게임: {"id": "ow", "label": "오버워치", "action": "overwatch"}, {"id": "lol", "label": "롤", "action": "league_of_legends"}
  설치 위치는 레지스트리·Riot 설정 파일에서 찾고, Battle.net / Riot Client로 실행한다.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import time
from typing import Callable, Optional

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


def _lock_workstation():
    import ctypes
    if not ctypes.windll.user32.LockWorkStation():
        raise OSError("LockWorkStation 실패")


def _monitor_off():
    import ctypes
    # SendMessage는 응답 없는 창이 있으면 멈출 수 있어 PostMessage로 보낸다.
    HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER = 0xFFFF, 0x0112, 0xF170
    ctypes.windll.user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


def _power_off():
    # Windows 기본 종료(shutdown /s). 경로는 고정이고 인자도 바꿀 수 없다. 저장 안 한 문서가 있으면 Windows가 묻는다.
    import subprocess
    exe = _windows_file("System32", "shutdown.exe")
    if not exe:
        raise FileNotFoundError("shutdown.exe를 찾지 못했습니다")
    subprocess.Popen([exe, "/s", "/t", "0"], creationflags=0x08000000, close_fds=True,   # CREATE_NO_WINDOW
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _key_combo(*vks: int):
    import ctypes
    kb = ctypes.windll.user32.keybd_event
    for vk in vks:
        kb(vk, 0, 0, 0)
    for vk in reversed(vks):
        kb(vk, 0, 2, 0)  # KEYEVENTF_KEYUP


def _show_desktop():
    _key_combo(0x5B, 0x44)  # Win + D (한 번 더 누르면 창이 돌아온다)


# ---------- 게임 실행: 설치 위치는 이 PC의 레지스트리·런처 설정에서만 찾는다(API·config로 경로를 받지 않음) ----------
def _uninstall_location(key_name: str) -> Optional[str]:
    """Windows '프로그램 제거' 목록의 설치 폴더(키 이름으로 찾음: 표시 이름은 언어마다 다름)."""
    if not IS_WINDOWS:
        return None
    import winreg
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")):
        try:
            with winreg.OpenKey(root, sub + "\\" + key_name) as k:
                loc, _ = winreg.QueryValueEx(k, "InstallLocation")
                if loc:
                    return str(loc)
        except OSError:
            continue
    return None


def _existing(*paths: Optional[str]) -> Optional[str]:
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


def battlenet_exe() -> Optional[str]:
    loc = _uninstall_location("Battle.net")
    return _existing(os.path.join(loc, "Battle.net.exe") if loc else None,
                     r"C:\Program Files (x86)\Battle.net\Battle.net.exe")


def riot_client_exe() -> Optional[str]:
    try:
        import json
        with open(r"C:\ProgramData\Riot Games\RiotClientInstalls.json", encoding="utf-8") as f:
            d = json.load(f)
        rc = d.get("rc_default") or d.get("rc_live")
    except Exception:   # 파일 없음·형식이 다름
        rc = None
    return _existing(rc.replace("/", "\\") if isinstance(rc, str) else None,
                     r"C:\Riot Games\Riot Client\RiotClientServices.exe")


def overwatch_exe() -> Optional[str]:
    """아이콘을 뽑을 오버워치 실행 파일(실행은 Battle.net으로 한다)."""
    loc = _uninstall_location("Overwatch")
    if not loc:
        return None
    return _existing(os.path.join(loc, "_retail_", "Overwatch.exe"), os.path.join(loc, "Overwatch Launcher.exe"))


def lol_exe() -> Optional[str]:
    """아이콘을 뽑을 리그 오브 레전드 클라이언트(실행은 Riot Client로 한다)."""
    try:
        import json
        with open(r"C:\ProgramData\Riot Games\RiotClientInstalls.json", encoding="utf-8") as f:
            d = json.load(f)
        for folder in (d.get("associated_client") or {}):
            if "league of legends" in folder.lower():
                p = _existing(os.path.join(folder.replace("/", "\\"), "LeagueClient.exe"))
                if p:
                    return p
    except Exception:   # 파일 없음·형식이 다름
        pass
    loc = _uninstall_location("Riot Game league_of_legends.live")
    return _existing(os.path.join(loc, "LeagueClient.exe") if loc else None)


def discord_exe() -> Optional[str]:
    """디스코드 실행 파일(사용자별 설치: %LOCALAPPDATA%\\Discord). 시작 메뉴 바로가기와 같은 파일."""
    base = os.environ.get("LOCALAPPDATA")
    return _existing(os.path.join(base, "Discord", "Discord.exe")) if base else None


def discord_updater() -> Optional[str]:
    """예전 설치 방식(Squirrel)에서 디스코드를 켜는 Update.exe."""
    base = os.environ.get("LOCALAPPDATA")
    return _existing(os.path.join(base, "Discord", "Update.exe")) if base else None


_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)|^(DASHBOARD_|ANTHROPIC_|OPENWEATHER_)", re.I)


def _clean_env() -> dict:
    """게임·런처에는 대시보드가 읽은 비밀값(.env의 API 키 등)을 넘기지 않는다."""
    return {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}


def _windows_file(*parts: str) -> Optional[str]:
    return _existing(os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", *parts))


def snipping_tool_png() -> Optional[str]:
    """캡처 도구(스토어 앱)의 아이콘 그림. WindowsApps 폴더는 목록을 볼 수 없어 레지스트리에 적힌 패키지 폴더로 찾는다."""
    if not IS_WINDOWS:
        return None
    import winreg
    sub = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
            for i in range(4096):
                try:
                    n = winreg.EnumKey(k, i)
                except OSError:
                    break
                if not n.startswith("Microsoft.ScreenSketch_"):
                    continue
                try:
                    with winreg.OpenKey(k, n) as pk:
                        root, _ = winreg.QueryValueEx(pk, "PackageRootFolder")
                except OSError:
                    continue   # 열 수 없거나 폴더 값이 없는 항목은 건너뛰고 다음 항목을 본다
                for f in ("SnippingToolAppList.targetsize-64_altform-unplated.png", "SnippingToolAppList.targetsize-48.png",
                          "SnippingToolAppList.scale-200.png"):
                    p = _existing(os.path.join(str(root), "Assets", f))
                    if p:
                        return p
    except OSError:
        pass
    return None


def _spawn(exe: str, args: str) -> None:
    import subprocess
    DETACHED, NEW_GROUP = 0x00000008, 0x00000200   # 대시보드 서버가 꺼져도 게임은 계속 돌게
    subprocess.Popen(f'"{exe}" {args}', creationflags=DETACHED | NEW_GROUP, close_fds=True,
                     cwd=os.path.dirname(exe), env=_clean_env(),   # 프로젝트 폴더를 붙잡지 않게 런처 폴더에서
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _launch_overwatch():
    exe = battlenet_exe()
    if not exe:
        raise FileNotFoundError("Battle.net을 찾지 못했습니다")
    _spawn(exe, '--exec="launch Pro"')   # Pro = Battle.net의 오버워치 제품 코드


def _launch_lol():
    exe = riot_client_exe()
    if not exe:
        raise FileNotFoundError("Riot Client를 찾지 못했습니다")
    _spawn(exe, "--launch-product=league_of_legends --launch-patchline=live")


def _launch_discord():
    # 이미 켜져 있으면 디스코드가 기존 창을 앞으로 띄운다(한 개만 실행됨).
    exe = discord_exe()
    if exe:
        _spawn(exe, "")
        return
    upd = discord_updater()
    if not upd:
        raise FileNotFoundError("디스코드를 찾지 못했습니다")
    _spawn(upd, "--processStart Discord.exe")


def _open(target: str) -> Callable[[], None]:
    # 고정된 Windows 기본 프로그램·URI만 연다(ShellExecute). API나 config로 경로를 받지 않는다.
    return lambda: os.startfile(target)  # type: ignore[attr-defined]


# action 이름 → (기본 라벨, 실행 함수, 두 번 눌러야 실행하는가)
# 화면을 잠그거나 끄는 동작은 실수로 눌리면 곤란해 두 번 눌러야 실행한다.
BUILTINS: dict[str, tuple[str, Callable[[], None], bool]] = {
    "lock_workstation": ("화면 잠금", _lock_workstation, True),
    "monitor_off": ("모니터 끄기", _monitor_off, True),
    "power_off": ("전원 끄기", _power_off, True),
    "task_manager": ("작업 관리자", _open("taskmgr.exe"), False),
    "file_explorer": ("파일 탐색기", _open("explorer.exe"), False),
    "show_desktop": ("바탕화면 보기", _show_desktop, False),
    "screen_snip": ("화면 캡처", _open("ms-screenclip:"), False),
    "overwatch": ("오버워치", _launch_overwatch, False),
    "league_of_legends": ("리그 오브 레전드", _launch_lol, False),
    "discord": ("디스코드", _launch_discord, False),
}

# 버튼에 실행 파일 아이콘을 쓰는 동작: action → (아이콘 캐시 이름, 실행 파일 찾기)
# (그 프로그램 자신의 아이콘을 쓰고, 실행 파일이 없는 동작(바탕화면 보기 등)은 화면의 기본 그림을 쓴다)
ICON_EXE: dict[str, tuple[str, Callable[[], Optional[str]]]] = {
    "overwatch": ("overwatch.exe", overwatch_exe),
    "league_of_legends": ("leagueclient.exe", lol_exe),
    "discord": ("discord.exe", discord_exe),
    "task_manager": ("taskmgr.exe", lambda: _windows_file("System32", "Taskmgr.exe")),
    "file_explorer": ("explorer.exe", lambda: _windows_file("explorer.exe")),
    "screen_snip": ("snippingtool.png", snipping_tool_png),
}

DEFAULT_QUICK_ACTIONS = [
    {"id": "lock", "label": "화면 잠금", "action": "lock_workstation"},
    {"id": "monitor_off", "label": "모니터 끄기", "action": "monitor_off"},
    {"id": "taskmgr", "label": "작업 관리자", "action": "task_manager"},
    {"id": "explorer", "label": "파일 탐색기", "action": "file_explorer"},
    {"id": "desktop", "label": "바탕화면 보기", "action": "show_desktop"},
    {"id": "snip", "label": "화면 캡처", "action": "screen_snip"},
]


class QuickActions:
    def __init__(self, items: Optional[list] = None, mock: bool = False, countdown=None):
        from controllers.power_guard import PowerCountdown
        self.mock = mock
        self.countdown = countdown or PowerCountdown(mock=mock)   # 전원 끄기 등은 취소할 수 있는 카운트다운을 거친다
        self.items: list[dict] = []
        self.errors: list[str] = []
        self.history: list[tuple[float, str]] = []  # mock/테스트용 실행 기록
        seen = set()
        for it in (DEFAULT_QUICK_ACTIONS if items is None else items):
            if not isinstance(it, dict):
                continue
            iid, action = str(it.get("id", "")).strip(), str(it.get("action", "")).strip()
            if not ID_RE.match(iid) or iid in seen:
                self.errors.append(f"잘못되었거나 중복된 id: {iid!r}")
                continue
            if action not in BUILTINS:
                self.errors.append(f"{iid}: 지원하지 않는 action {action!r} (내장 동작만 허용: {', '.join(BUILTINS)})")
                continue
            seen.add(iid)
            self.items.append({"id": iid, "label": str(it.get("label") or BUILTINS[action][0])[:20],
                               "action": action, "icon": str(it.get("icon") or action)[:24],
                               "confirm": bool(BUILTINS[action][2])})

    def list(self) -> list[dict]:
        from controllers.power_guard import IRREVERSIBLE
        return [{"id": i["id"], "label": i["label"], "icon": i["icon"], "confirm": i["confirm"],
                 "countdown": i["action"] in IRREVERSIBLE} for i in self.items]

    def icon_sources(self) -> dict[str, tuple[str, Optional[str]]]:
        """항목 id → (아이콘 캐시 이름, 실행 파일 경로). 경로는 서버 안에서만 쓰고 화면에는 보내지 않는다."""
        out = {}
        for i in self.items:
            src = ICON_EXE.get(i["action"])
            if src and not self.mock:
                try:
                    out[i["id"]] = (src[0], src[1]())
                except Exception:
                    out[i["id"]] = (src[0], None)
        return out

    def run(self, item_id: str) -> dict:
        it = next((i for i in self.items if i["id"] == item_id), None)
        if it is None:
            return {"ok": False, "status": 404, "error": "등록되지 않은 빠른 실행 항목"}
        from controllers.power_guard import IRREVERSIBLE
        self.history.append((time.time(), it["id"]))
        if self.mock:
            out = {"ok": True, "status": 200, "id": it["id"], "mock": True}
            if it["action"] in IRREVERSIBLE:   # 가짜 모드도 카운트다운 화면은 보이게(실행 함수는 부르지 않음)
                out["countdown"] = self.countdown.start(it["label"], lambda: None)
            return out
        if not IS_WINDOWS:
            return {"ok": False, "status": 503, "error": "Windows 전용"}
        if it["action"] in IRREVERSIBLE:   # 바로 실행하지 않는다: 취소할 수 있게 몇 초 뒤에
            return {"ok": True, "status": 200, "id": it["id"],
                    "countdown": self.countdown.start(it["label"], BUILTINS[it["action"]][1])}
        try:
            BUILTINS[it["action"]][1]()
        except Exception as e:
            log.warning("quick action %s failed: %s", it["id"], e)
            return {"ok": False, "status": 503, "error": f"{type(e).__name__}: {e}"}
        return {"ok": True, "status": 200, "id": it["id"]}
