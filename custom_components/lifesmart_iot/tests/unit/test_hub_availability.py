"""推送分类与实体可用性：上下线、增删、全量同步。

事件报文取自《LifeSmart 云平台服务接口》PDF p123-125 的范例。
"""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.exceptions import LifeSmartAPIError
from custom_components.lifesmart_iot.core.helpers import refresh_signal
from custom_components.lifesmart_iot.core.hub import LifeSmartHub

from ..utils.typed_factories import create_mock_config_data

AGT = "A3EAAABtAEwQRzM0Njg5NA"
OTHER_AGT = "A3EAAABtAEwQRzM0Njg5NB"
ME = "2aca"


def _device(agt=AGT, me=ME, **extra):
    return {"agt": agt, "me": me, "devtype": "SL_SF_IF3", "data": {}, **extra}


def _event(**msg):
    base = {"userid": "10001", "agt": AGT, "idx": "s", "ts": 1521532876138}
    return {"type": "io", "msg": {**base, **msg}, "id": 1}


def _device_event(**msg):
    return _event(me=ME, devtype="SL_SF_IF3", **msg)


ONLINE = _device_event(v=1)
OFFLINE = _device_event(v=2)
GATEWAY_ONLINE = _event(devtype="agt", v=1)
GATEWAY_OFFLINE = _event(devtype="agt", v=2)
IO_PUSH = {
    "type": "io",
    "msg": {"agt": AGT, "me": ME, "idx": "L1", "type": 129, "val": 1},
}


@pytest.fixture(autouse=True)
def no_delay():
    with patch("custom_components.lifesmart_iot.core.hub._EVENT_REFRESH_DELAY", 0):
        yield


@pytest.fixture
def hub(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, data=create_mock_config_data())
    entry.add_to_hass(hass)
    instance = LifeSmartHub(hass, entry)
    instance.devices = [_device(stat=1), _device(agt=OTHER_AGT, stat=1)]
    instance.client = AsyncMock()
    instance.client.async_get_all_devices.side_effect = lambda: [
        dict(d) for d in instance.devices
    ]
    instance._loaded_devices = instance._device_keys()
    return instance


async def _push(hass: HomeAssistant, hub: LifeSmartHub, *messages):
    for message in messages:
        await hub.data_update_handler(message)
    await hass.async_block_till_done(wait_background_tasks=True)


def _fetches(hub):
    return hub.client.async_get_all_devices.await_count


@pytest.mark.asyncio
async def test_device_offline_late_push_then_online(hass, hub):
    await _push(hass, hub, OFFLINE)
    assert not hub.device_available(AGT, ME)
    assert hub.device_available(OTHER_AGT, ME)

    await _push(hass, hub, IO_PUSH)
    assert not hub.device_available(AGT, ME)
    assert _fetches(hub) == 0

    await _push(hass, hub, ONLINE)
    assert hub.device_available(AGT, ME)
    assert _fetches(hub) == 1


@pytest.mark.asyncio
async def test_gateway_offline_only_affects_its_devices(hass, hub):
    await _push(hass, hub, GATEWAY_OFFLINE, IO_PUSH)
    assert not hub.device_available(AGT, ME)
    assert hub.device_available(OTHER_AGT, ME)

    await _push(hass, hub, GATEWAY_ONLINE)
    assert hub.device_available(AGT, ME)
    assert _fetches(hub) == 1


@pytest.mark.asyncio
async def test_status_change_does_not_ask_entities_to_reread(hass, hub):
    calls = []
    async_dispatcher_connect(
        hass, refresh_signal(hub.config_entry.entry_id), lambda *a: calls.append(a)
    )
    await _push(hass, hub, OFFLINE)
    assert calls == [(False,)]


def test_missing_stat_counts_as_online(hub):
    hub.devices = [_device()]
    assert hub.device_available(AGT, ME)
    assert not hub.device_available(AGT, "gone")


@pytest.mark.asyncio
async def test_refresh_recomputes_from_table_when_online_push_was_lost(hass, hub):
    await _push(hass, hub, OFFLINE, GATEWAY_OFFLINE)
    hub.devices = [_device(stat=1)]
    assert await hub._async_periodic_refresh()
    assert hub.device_available(AGT, ME)

    hub.devices = [_device(stat=0)]
    assert await hub._async_periodic_refresh()
    assert not hub.device_available(AGT, ME)


@pytest.mark.parametrize("offline", [OFFLINE, GATEWAY_OFFLINE], ids=["ep", "agt"])
@pytest.mark.asyncio
async def test_offline_push_during_refresh_wins(hass, hub, offline):
    async def _fetch():
        await hub.data_update_handler(offline)
        return [_device(stat=1)]

    hub.client.async_get_all_devices.side_effect = _fetch
    assert await hub._async_periodic_refresh()
    assert not hub.device_available(AGT, ME)


@pytest.mark.asyncio
async def test_failed_refresh_keeps_table_and_availability(hass, hub):
    hub.client.async_get_all_devices.side_effect = LifeSmartAPIError("boom")
    await _push(hass, hub, _event(devtype="agt", info="full"))
    assert hub.device_available(AGT, ME)
    assert len(hub.devices) == 2


@pytest.mark.parametrize(
    "event",
    [
        _device_event(info="add", v=0),
        _event(devtype="agt", info="add", v=0),
        _event(devtype="agt", info="full"),
    ],
    ids=["ep_add", "agt_add", "full"],
)
@pytest.mark.asyncio
async def test_additions_fetch_once_and_reload_once(hass, hub, event):
    added = [*hub.devices, _device(me="new", stat=1)]
    hub.client.async_get_all_devices.side_effect = lambda: added
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _push(hass, hub, event, event, event)
        assert _fetches(hub) == 1
        await _push(hass, hub, event)
    reload.assert_called_once_with(hub.config_entry.entry_id)


@pytest.mark.parametrize(
    "event",
    [_device_event(info="del", v=-1), _event(devtype="agt", info="del", v=-1)],
    ids=["ep", "agt"],
)
@pytest.mark.asyncio
async def test_deletion_refreshes_without_reload(hass, hub, event):
    hub.client.async_get_all_devices.side_effect = lambda: [
        _device(agt=OTHER_AGT, stat=1)
    ]
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _push(hass, hub, event, event)
    assert _fetches(hub) == 1
    assert not hub.device_available(AGT, ME)
    reload.assert_not_called()


@pytest.mark.parametrize(
    "event",
    [
        _device_event(info="name", name="NEW_NAME"),
        _device_event(info="ioname", name="NEW_IO_NAME", io="L2"),
        _event(me="AI1544609170", devtype="ai", info="add", v=0),
        _event(me="AI1544609170", devtype="ai", info="chg", stat=3),
        _event(devtype="elog", elog={"cgy": "alm", "cls": "TR", "lvl": 3}),
    ],
    ids=["name", "ioname", "ai_add", "ai_stat", "elog"],
)
@pytest.mark.asyncio
async def test_other_events_change_nothing(hass, hub, event):
    await _push(hass, hub, event)
    assert hub.device_available(AGT, ME)
    assert hub.devices[0]["data"] == {}
    assert _fetches(hub) == 0
