"""局域网搜索智慧中心（《智慧中心本地 web 服务接口》发现协议 PDF p59）。

只在用户添加本地 Web 网关时搜索一次，不做后台监听。

待真机确认：网关回给搜索报文的来源端口还是 12345（这里尽量用 12345 发送，两种都
收得到；12345 被占用时改用临时端口）。
"""

from __future__ import annotations

import asyncio
import socket
from typing import NamedTuple

from .log_redaction import get_logger

_LOGGER = get_logger(__name__)

DISCOVERY_PORT = 12345
DISCOVERY_MESSAGE = b"Z-SEARCH * \r\n"
DISCOVERY_ADDRESS = "255.255.255.255"
DISCOVERY_TIMEOUT = 3.0  # 等待应答的秒数


class DiscoveredGateway(NamedTuple):
    """一台应答了搜索的设备。"""

    host: str
    model: str
    serial: str
    name: str


def parse_reply(data: bytes, host: str) -> DiscoveredGateway | None:
    """解析应答；两种格式是 MOD/SN/NAME 与 MGAMOD/LSID/NAME，坏应答返回 None。"""
    fields: dict[str, str] = {}
    for line in data.decode("utf-8", errors="replace").split("\n"):
        key, separator, value = line.partition("=")
        if separator:
            fields[key.strip()] = value.strip()
    model = fields.get("MOD") or fields.get("MGAMOD")
    serial = fields.get("SN") or fields.get("LSID")
    if not model or not serial:
        return None
    return DiscoveredGateway(host, model, serial, fields.get("NAME", ""))


class _SearchProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.found: dict[str, DiscoveredGateway] = {}

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        gateway = parse_reply(data, addr[0])
        if gateway is not None:
            self.found[gateway.host] = gateway


def _open_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setblocking(False)
        try:
            sock.bind(("0.0.0.0", DISCOVERY_PORT))
        except OSError:
            sock.bind(("0.0.0.0", 0))
    except OSError:
        sock.close()
        raise
    return sock


async def async_discover_gateways(
    timeout: float = DISCOVERY_TIMEOUT,
) -> list[DiscoveredGateway]:
    """广播一次搜索并收集应答；网络不可用时返回空列表。"""
    try:
        sock = _open_socket()
    except OSError as err:
        _LOGGER.debug("无法搜索智慧中心: %s", err)
        return []
    try:
        loop = asyncio.get_running_loop()
        transport, protocol = await loop.create_datagram_endpoint(
            _SearchProtocol, sock=sock
        )
    except OSError as err:
        sock.close()
        _LOGGER.debug("无法搜索智慧中心: %s", err)
        return []
    try:
        transport.sendto(DISCOVERY_MESSAGE, (DISCOVERY_ADDRESS, DISCOVERY_PORT))
        await asyncio.sleep(timeout)
    finally:
        transport.close()
    return sorted(protocol.found.values())
