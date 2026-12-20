"""LAN(Wi-Fi) 모드 보조 기능: 설정 파일 준비, API 토큰 생성·저장, LAN IP 탐지, 시작 안내 출력.

방화벽/네트워크 설정은 읽기만 하고 절대 바꾸지 않는다.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Optional

log = logging.getLogger("desk-dashboard")
IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

# 가상 어댑터는 태블릿이 접속할 주소가 아니므로 후보에서 뒤로 미룬다.
VIRTUAL_HINTS = ("vethernet", "virtual", "vmware", "vbox", "hyper-v", "wsl", "docker", "loopback",
                 "tailscale", "zerotier", "hamachi", "bluetooth", "teredo", "isatap")


def ensure_config_file(config_path: Path, example_path: Path) -> bool:
    """config.json이 없으면 config.example.json을 복사해 만든다. 만들었으면 True."""
    if config_path.exists() or not example_path.exists():
        return False
    shutil.copyfile(example_path, config_path)
    log.info("%s 이(가) 없어 %s 에서 만들었습니다.", config_path.name, example_path.name)
    return True


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _save_token(token: str, config_path: Optional[Path]) -> bool:
    """config.json의 api_token만 바꿔 저장(다른 값은 그대로). 토큰 값은 로그·화면에 남기지 않는다."""
    if not config_path:
        return False
    try:
        data = {}
        if config_path.exists():
            with config_path.open(encoding="utf-8-sig") as f:
                data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("config.json 최상위가 객체가 아님")
        data["api_token"] = token
        _write_json_atomic(config_path, data)
        return True
    except Exception as e:
        log.warning("토큰을 %s 에 저장하지 못했습니다(%s).", config_path.name, e)
        return False


def ensure_api_token(cfg: dict, config_path: Path) -> Optional[str]:
    """LAN 모드인데 토큰이 비어 있으면 새로 만들어 cfg와 config.json에 저장한다.

    반환: 새로 만든 토큰(만들지 않았으면 None).
    - DASHBOARD_API_TOKEN 환경변수로 토큰을 준 경우 파일에 쓰지 않는다.
    - 파일 쓰기에 실패하면 이번 실행에서만 쓰는 임시 토큰으로 동작한다(경고 출력).
    """
    if not cfg.get("lan_mode") or cfg.get("api_token"):
        return None
    token = secrets.token_urlsafe(24)
    cfg["api_token"] = token
    if _save_token(token, config_path):
        log.info("API 토큰을 새로 만들어 %s 에 저장했습니다.", config_path.name)
    else:
        log.warning("이번 실행에서만 임시 토큰을 씁니다.")
    return token


def rotate_api_token(cfg: dict, config_path: Optional[Path]) -> tuple[str, bool]:
    """토큰 재발급(회전): 새 토큰을 만들어 cfg와 config.json에 넣는다. 반환 (새 토큰, 파일에 저장했는가).
    예전 토큰을 가진 기기(태블릿·잃어버린 기기)는 바로 막힌다. 새 토큰은 이 PC 화면의 '태블릿 연결' QR로만 옮긴다.
    DASHBOARD_API_TOKEN 환경변수로 토큰을 주고 있으면 그쪽을 바꿔야 하므로 ValueError."""
    if os.environ.get("DASHBOARD_API_TOKEN"):
        raise ValueError("토큰을 환경변수 DASHBOARD_API_TOKEN으로 주고 있어 여기서 바꿀 수 없습니다(그 값을 바꾸세요)")
    token = secrets.token_urlsafe(24)
    cfg["api_token"] = token
    saved = _save_token(token, config_path)
    log.warning("API 토큰을 새로 만들었습니다(예전 토큰은 더 이상 쓸 수 없음)%s", "" if saved else " · 파일 저장 실패: 서버를 다시 켜면 예전 토큰으로 돌아갑니다")
    return token, saved


def primary_ipv4() -> Optional[str]:
    """기본 경로(인터넷 방향) 인터페이스의 IPv4. UDP connect는 패킷을 보내지 않는다."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET 주소: 실제 전송 없음
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def lan_ipv4s() -> list[dict]:
    """접속 후보 IPv4 목록 [{ip, iface, primary}]. 사설 대역·실제 어댑터를 앞에 둔다."""
    primary = primary_ipv4()
    found: dict[str, dict] = {}
    try:
        import psutil
        stats = psutil.net_if_stats()
        for iface, addrs in psutil.net_if_addrs().items():
            if iface in stats and not stats[iface].isup:
                continue
            for a in addrs:
                if a.family != socket.AF_INET:
                    continue
                ip = ipaddress.ip_address(a.address)
                if ip.is_loopback or ip.is_link_local:
                    continue
                found[a.address] = {"ip": a.address, "iface": iface, "primary": a.address == primary,
                                    "virtual": any(h in iface.lower() for h in VIRTUAL_HINTS),
                                    "private": ip.is_private}
    except Exception as e:
        log.debug("인터페이스 조회 실패: %s", e)
    if primary and primary not in found:
        found[primary] = {"ip": primary, "iface": "?", "primary": True, "virtual": False, "private": True}
    return sorted(found.values(), key=lambda d: (not d["primary"], d["virtual"], not d["private"], d["ip"]))


def windows_network_check(port: int, ifaces: Optional[set[str]] = None) -> list[str]:
    """(Windows) 네트워크 프로필과 방화벽 허용 규칙을 읽기 전용으로 점검해 경고 문구를 돌려준다.
    ifaces를 주면 그 인터페이스(태블릿 접속 후보)의 프로필만 본다."""
    if not IS_WINDOWS:
        return []
    ps = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ErrorActionPreference='SilentlyContinue';"
        "$p = Get-NetConnectionProfile | Select-Object InterfaceAlias,NetworkCategory;"
        f"$r = Get-NetFirewallPortFilter -Protocol TCP | Where-Object {{ $_.LocalPort -eq '{port}' }} | Get-NetFirewallRule |"
        " Where-Object { $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow' } |"
        " Select-Object DisplayName,Profile;"
        "@{profiles=@($p); rules=@($r)} | ConvertTo-Json -Depth 3 -Compress"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        data = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
    except Exception as e:
        log.debug("방화벽 점검 실패: %s", e)
        return []
    warnings = []
    cat_names = {0: "Public", 1: "Private", 2: "DomainAuthenticated"}
    profiles = data.get("profiles") or []
    for p in profiles:
        cat = p.get("NetworkCategory")
        cat = cat_names.get(cat, cat)
        if ifaces is not None and p.get("InterfaceAlias") not in ifaces:
            continue
        if str(cat) == "Public":
            warnings.append(f"'{p.get('InterfaceAlias')}' 네트워크가 '공용(Public)'입니다. 개인(Private) 전용 방화벽 규칙이 적용되지 않으니 "
                            "README의 '네트워크를 개인으로 바꾸기'를 참고하세요.")
    if not data.get("rules"):
        warnings.append(f"TCP {port} 인바운드 허용 규칙을 찾지 못했습니다. 태블릿이 접속하지 못하면 README의 방화벽 명령을 관리자 PowerShell에서 실행하세요.")
    return warnings


def startup_banner(host: str, port: int, cfg: dict, config_path: Path, new_token: bool,
                   check_firewall: bool = True) -> str:
    lines = ["", "=" * 64, " desk-dashboard"]
    if not cfg.get("lan_mode"):
        lines += [f"  로컬 전용 모드: http://127.0.0.1:{port}",
                  f"  USB 태블릿: adb reverse tcp:{port} tcp:{port} → http://localhost:{port}"]
    else:
        token = cfg.get("api_token") or ""
        ips = lan_ipv4s()
        best = [d for d in ips if not d["virtual"]] or ips
        lines.append(f"  LAN 모드: {host}:{port} 에서 대기 (POST 요청은 토큰 필요)")
        if host.startswith("127.") or host == "localhost":
            lines.append("  ⚠ 바인딩 주소가 로컬 전용이라 태블릿은 접속할 수 없습니다(--host를 빼면 0.0.0.0).")
        if best:
            lines.append("  노트북 LAN IP:")
            for d in ips:
                mark = " ← 기본" if d["primary"] else (" (가상)" if d["virtual"] else "")
                lines.append(f"    {d['ip']:<15} {d['iface']}{mark}")
            lines += ["", "  태블릿에서 처음 한 번 이 주소로 접속하세요 (토큰이 브라우저에 저장됨):",
                      f"    http://{best[0]['ip']}:{port}/?token={token}",
                      "  이후에는 토큰 없이:",
                      f"    http://{best[0]['ip']}:{port}/"]
        else:
            lines.append("  LAN IP를 찾지 못했습니다. Wi-Fi 연결을 확인하세요.")
        lines.append(f"  토큰 위치: {config_path.name} 의 api_token"
                     + (" (방금 새로 만듦)" if new_token else ""))
        if check_firewall:
            for w in windows_network_check(port, {d["iface"] for d in best} if best else None):
                lines.append("  ⚠ " + w)
    lines.append("=" * 64)
    return "\n".join(lines)
