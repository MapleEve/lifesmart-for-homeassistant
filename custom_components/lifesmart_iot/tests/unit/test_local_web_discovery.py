"""发现协议（《智慧中心本地 web 服务接口》PDF p59）。应答内容为合成值。"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from custom_components.lifesmart_iot.core import local_web_discovery as discovery

MODULE = "custom_components.lifesmart_iot.core.local_web_discovery"


@pytest.mark.parametrize(
    "payload",
    [
        b"MOD=HUB\nSN=SN01\nNAME=Home\n",
        b"MGAMOD=HUB\nLSID=SN01\nNAME=Home\nEXTRA=1\n",
    ],
    ids=["mod_sn", "mgamod_lsid"],
)
def test_parse_both_reply_formats(payload):
    assert discovery.parse_reply(payload, "192.0.2.1") == (
        "192.0.2.1",
        "HUB",
        "SN01",
        "Home",
    )


@pytest.mark.parametrize(
    "payload",
    [b"", b"Z-SEARCH * \r\n", b"MOD=HUB\n", b"SN=SN01\n", b"\xff\xfe\x00"],
)
def test_bad_reply_is_ignored(payload):
    assert discovery.parse_reply(payload, "192.0.2.1") is None


def test_busy_port_falls_back_to_ephemeral_port():
    with patch(f"{MODULE}.socket.socket") as factory:
        sock = factory.return_value
        sock.bind.side_effect = [OSError("in use"), None]
        assert discovery._open_socket() is sock
    assert [c.args[0][1] for c in sock.bind.call_args_list] == [12345, 0]


@pytest.mark.asyncio
async def test_search_collects_replies():
    transport = MagicMock()

    async def endpoint(factory, sock):
        protocol = factory()
        transport.sendto.side_effect = lambda *_: protocol.datagram_received(
            b"MOD=HUB\nSN=SN01\nNAME=Home\n", ("192.0.2.1", 12345)
        )
        return transport, protocol

    with (
        patch(f"{MODULE}._open_socket"),
        patch.object(asyncio.get_running_loop(), "create_datagram_endpoint", endpoint),
    ):
        found = await discovery.async_discover_gateways(timeout=0)

    assert [gateway.host for gateway in found] == ["192.0.2.1"]
    transport.sendto.assert_called_once_with(
        b"Z-SEARCH * \r\n", ("255.255.255.255", 12345)
    )
    transport.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_unavailable_network_returns_nothing():
    with patch(f"{MODULE}._open_socket", side_effect=OSError("no network")):
        assert await discovery.async_discover_gateways(timeout=0) == []
