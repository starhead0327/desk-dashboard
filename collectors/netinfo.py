"""지금 인터넷에 쓰는 네트워크 연결(Wi-Fi/이더넷)과 연결 속도.

- 어떤 연결인지: 기본 경로(인터넷 방향)의 IPv4를 가진 인터페이스. UDP connect는 패킷을 보내지 않는다.
- 종류·어댑터 이름·연결 속도: Windows는 GetAdaptersAddresses(IfType 71 = Wi-Fi, 6 = 이더넷),
  그 밖의 OS는 인터페이스 이름과 psutil 속도로 추정한다.
"""
from __future__ import annotations

import ctypes
import logging
import socket
import sys
from typing import Optional

import psutil

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

IF_TYPE = {6: "ethernet", 71: "wifi", 243: "mobile", 244: "mobile"}
_WIFI_HINTS = ("wi-fi", "wifi", "wlan", "wireless", "무선")
_ETH_HINTS = ("ethernet", "이더넷", "eth", "enp", "eno", "lan")


def primary_ipv4() -> Optional[str]:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET 주소: 실제 전송 없음
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def iface_of(ip: Optional[str]) -> Optional[str]:
    if not ip:
        return None
    for name, addrs in psutil.net_if_addrs().items():
        if any(a.family == socket.AF_INET and a.address == ip for a in addrs):
            return name
    return None


if IS_WINDOWS:
    class _AA(ctypes.Structure):
        pass

    # IP_ADAPTER_ADDRESSES 앞부분(ReceiveLinkSpeed까지)만 정의한다. 메모리는 API가 채운 버퍼를 읽기만 한다.
    _AA._fields_ = [
        ("Length", ctypes.c_ulong), ("IfIndex", ctypes.c_ulong), ("Next", ctypes.POINTER(_AA)),
        ("AdapterName", ctypes.c_char_p), ("FirstUnicast", ctypes.c_void_p), ("FirstAnycast", ctypes.c_void_p),
        ("FirstMulticast", ctypes.c_void_p), ("FirstDnsServer", ctypes.c_void_p),
        ("DnsSuffix", ctypes.c_wchar_p), ("Description", ctypes.c_wchar_p), ("FriendlyName", ctypes.c_wchar_p),
        ("PhysicalAddress", ctypes.c_ubyte * 8), ("PhysicalAddressLength", ctypes.c_ulong),
        ("Flags", ctypes.c_ulong), ("Mtu", ctypes.c_ulong), ("IfType", ctypes.c_ulong), ("OperStatus", ctypes.c_int),
        ("Ipv6IfIndex", ctypes.c_ulong), ("ZoneIndices", ctypes.c_ulong * 16), ("FirstPrefix", ctypes.c_void_p),
        ("TransmitLinkSpeed", ctypes.c_ulonglong), ("ReceiveLinkSpeed", ctypes.c_ulonglong),
    ]


def windows_adapters() -> dict[str, dict]:
    """켜져 있는 어댑터 {FriendlyName: {if_type, description, rx_bps, tx_bps}}."""
    if not IS_WINDOWS:
        return {}
    fn = ctypes.windll.iphlpapi.GetAdaptersAddresses
    size = ctypes.c_ulong(16384)
    buf = None
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        # AF_UNSPEC, SKIP_ANYCAST|SKIP_MULTICAST|SKIP_DNS_SERVER
        ret = fn(0, 0x0002 | 0x0004 | 0x0008, None, buf, ctypes.byref(size))
        if ret != 111:  # ERROR_BUFFER_OVERFLOW → size가 필요한 크기로 바뀌어 있다
            break
    else:
        return {}
    if ret != 0:
        raise OSError(f"GetAdaptersAddresses 실패({ret})")
    out: dict[str, dict] = {}
    p = ctypes.cast(buf, ctypes.POINTER(_AA))
    while p:
        a = p.contents
        if a.OperStatus == 1 and a.FriendlyName:  # IfOperStatusUp
            out[a.FriendlyName] = {"if_type": int(a.IfType), "description": a.Description or "",
                                   "rx_bps": int(a.ReceiveLinkSpeed), "tx_bps": int(a.TransmitLinkSpeed)}
        p = a.Next
    return out


def guess_type(name: str) -> str:
    n = (name or "").lower()
    if any(h in n for h in _WIFI_HINTS):
        return "wifi"
    if any(n.startswith(h) or h in n for h in _ETH_HINTS):
        return "ethernet"
    return "other"


def _mbps(bps: Optional[int]) -> Optional[float]:
    # 2^64-1 등은 "모름"을 뜻한다
    if not bps or bps <= 0 or bps >= 2**63:
        return None
    return round(bps / 1e6, 1)


def read_network() -> dict:
    """{connected, type: wifi|ethernet|mobile|other|None, name, adapter, link_mbps, iface}."""
    iface = iface_of(primary_ipv4())
    if not iface:
        return {"connected": False, "type": None, "name": None, "adapter": None, "link_mbps": None, "iface": None}
    info = {}
    try:
        info = windows_adapters().get(iface, {})
    except Exception as e:
        log.debug("어댑터 정보 조회 실패: %s", e)
    kind = IF_TYPE.get(info.get("if_type")) if info else None
    if kind is None:
        kind = guess_type(iface)
    link = _mbps(info.get("rx_bps")) if info else None
    if link is None:
        st = psutil.net_if_stats().get(iface)
        link = float(st.speed) if st and st.speed and st.speed > 0 else None
    return {"connected": True, "type": kind, "name": iface, "adapter": info.get("description") or None,
            "link_mbps": link, "iface": iface}


# ---------------- 집 네트워크 구분(펜 입력용) ----------------
if IS_WINDOWS:
    class _FwdRow(ctypes.Structure):   # MIB_IPFORWARDROW
        _fields_ = [(n, ctypes.c_ulong) for n in (
            "dest", "mask", "policy", "next_hop", "if_index", "type", "proto", "age", "next_hop_as",
            "metric1", "metric2", "metric3", "metric4", "metric5")]


def _ipv4_dword(ip: str) -> int:
    """IPAddr(네트워크 바이트 순서 그대로 담은 DWORD)."""
    return int.from_bytes(socket.inet_aton(ip), "little")


def gateway_mac() -> Optional[str]:
    """인터넷 방향 기본 게이트웨이(공유기)의 MAC 주소 'aa:bb:..'. 모르면 None.

    GetBestRoute로 다음 홉 IPv4를 얻고 SendARP로 MAC을 읽는다(보통 ARP 캐시에 있어 바로 끝남).
    게이트웨이 없이 바로 붙은 경로(다음 홉 0)나 VPN처럼 ARP가 없는 연결은 None.
    """
    if not IS_WINDOWS:
        return None
    ip = ctypes.windll.iphlpapi
    row = _FwdRow()
    if ip.GetBestRoute(_ipv4_dword("1.1.1.1"), 0, ctypes.byref(row)) != 0 or not row.next_hop:
        return None
    buf = (ctypes.c_ubyte * 8)()
    n = ctypes.c_ulong(8)
    if ip.SendARP(row.next_hop, 0, buf, ctypes.byref(n)) != 0 or n.value != 6:
        return None
    mac = bytes(buf[:6])
    if not any(mac) or mac == b"\xff" * 6:
        return None
    return ":".join(f"{b:02x}" for b in mac)


def network_signature() -> Optional[str]:
    """지금 연결된 네트워크를 가리키는 짧은 값(공유기 MAC의 해시). 설정에는 MAC 대신 이 값만 남긴다."""
    import hashlib
    mac = gateway_mac()
    if not mac:
        return None
    return "gw-" + hashlib.sha256(("desk-dashboard:" + mac).encode()).hexdigest()[:16]
