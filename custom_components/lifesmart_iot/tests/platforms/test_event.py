"""LifeSmart event 平台测试：描述校验、实体创建、推送触发事件与可用性。"""

from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.event import DOMAIN as EVENT_DOMAIN, EventDeviceClass
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

import custom_components.lifesmart_iot.event as event_module
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
    MANUFACTURER,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.event import (
    LifeSmartEventEntityDescription,
    build_event_description,
)
from custom_components.lifesmart_iot.tests.utils.helpers import (
    async_return_to_table,
    current_table,
    get_hub_id,
    get_loaded_entry_id,
    patched_hub_setup,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
)

_A35_ENTRY_ID = "event_a35_entry"

_VALID_CONFIG = {
    "processor_type": "direct_value",
    "device_class": "button",
    "event_types": ["button_press", "button_long_press"],
    "event_value_map": {1: "button_press", 255: "button_long_press"},
}


def _a35_device(devtype: str, io_key: str, io: dict | None, name: str | None = None):
    """规格书事件设备；io 为 None 时去掉该 IO，否则以 io 替换其数据。"""
    if devtype == "SL_SC_BB_V2":
        device = {
            "agt": get_hub_id(0),
            "me": "sc_bb_v2_a35",
            "devtype": "SL_SC_BB_V2",
            "name": "Cube Clicker 2",
            "data": {"P1": {"val": 0}, "P2": {"val": 90}},
            "stat": 1,
            "ver": "1.0.0",
        }
    else:
        device = create_gen2_devices([devtype])[0]
    if io is None:
        device["data"].pop(io_key, None)
    else:
        device["data"][io_key] = dict(io)
        if name is not None:
            device["data"][io_key]["name"] = name
    return device


def _a35_unique_id(device: dict, io_key: str) -> str:
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _a35_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取 event 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        EVENT_DOMAIN, DOMAIN, _a35_unique_id(device, io_key)
    )


async def _a35_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a35_loaded_entry(hass, devices, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A35_ENTRY_ID
    )
    entry.add_to_hass(hass)
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=0)
    with patched_hub_setup(devices, client) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                        new=_a35_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _a35_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


async def _a35_push(
    hass: HomeAssistant, device: dict, io_key: str, payload: dict
) -> None:
    """向该 IO 的单实体信号推送一条扁平 IO 数据。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _a35_unique_id(device, io_key)),
        payload,
    )
    await hass.async_block_till_done()


class TestBuildEventDescription:
    """build_event_description 的校验与取值规则。"""

    def test_builds_description(self):
        description = build_event_description("B", _VALID_CONFIG)

        assert isinstance(description, LifeSmartEventEntityDescription)
        assert description.key == "B"
        assert description.device_class == EventDeviceClass.BUTTON
        assert description.event_types == ["button_press", "button_long_press"]
        assert dict(description.event_value_map) == {
            1: "button_press",
            255: "button_long_press",
        }
        io = description.ios["B"]
        assert io.processor_type == "direct_value"
        assert io.commands == {}

    def test_device_class_defaults_to_none(self):
        config = {k: v for k, v in _VALID_CONFIG.items() if k != "device_class"}

        assert build_event_description("B", config).device_class is None

    def test_event_value_map_is_read_only(self):
        description = build_event_description("B", _VALID_CONFIG)

        with pytest.raises(TypeError):
            description.event_value_map[2] = "button_press"

    @pytest.mark.parametrize(
        ("override", "match"),
        [
            ({"processor_type": None}, "Missing processor_type"),
            ({"device_class": "not_real"}, "not_real"),
            ({"event_types": None}, "event_types"),
            ({"event_types": []}, "event_types"),
            ({"event_types": ["button_press", ""]}, "event_types"),
            ({"event_types": "button_press"}, "event_types"),
            ({"event_value_map": None}, "event_value_map"),
            ({"event_value_map": {True: "button_press"}}, "event_value_map"),
            ({"event_value_map": {"1": "button_press"}}, "event_value_map"),
            ({"event_value_map": {1: "unlisted_type"}}, "event_value_map"),
        ],
        ids=[
            "missing_processor_type",
            "invalid_device_class",
            "missing_event_types",
            "empty_event_types",
            "blank_event_type",
            "event_types_not_a_list",
            "missing_event_value_map",
            "bool_key",
            "str_key",
            "unknown_event_type",
        ],
    )
    def test_invalid_config_raises(self, override, match):
        config = {**_VALID_CONFIG, **override}

        with pytest.raises(ValueError, match=match):
            build_event_description("B", config)


class TestEventA35Contracts:
    """A3-5：event 平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """N5：设备注册表条目的厂商、三元组标识符、上级网关与固件版本。"""
        bb = _a35_device("SL_SC_BB", "B", {"val": 0})
        bb_v2 = _a35_device("SL_SC_BB_V2", "P1", {"val": 0})
        bb["ver"] = "1.2.3"
        bb_v2.pop("ver", None)

        async with _a35_loaded_entry(hass, [bb, bb_v2], register_gateways=True) as (
            entry,
            _,
        ):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(bb["agt"])
            assert gateway_id is not None

            for device, sw_version in ((bb, "1.2.3"), (bb_v2, None)):
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_entity_naming_and_parallel_updates(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称按 has_entity_name 取 IO 名称或键。"""
        assert event_module.PARALLEL_UPDATES == 0
        named = _a35_device("SL_SC_BB", "B", {"val": 0}, name="Doorbell")
        unnamed = _a35_device("SL_SC_BB_V2", "P1", {"val": 0})

        async with _a35_loaded_entry(hass, [named, unnamed]):
            registry = er.async_get(hass)
            for device, io_key, expected_name in (
                (named, "B", "Doorbell"),
                (unnamed, "P1", "P1"),
            ):
                entity_id = _a35_entity_id(hass, device, io_key)
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name == expected_name
                entity = hass.data["entity_components"][EVENT_DOMAIN].get_entity(
                    entity_id
                )
                assert entity.has_entity_name is True

    @pytest.mark.asyncio
    async def test_load_refresh_and_push_trigger_rules(self, hass: HomeAssistant):
        """N36：加载与全局刷新不触发事件；扁平推送触发一次并写状态；未映射值不触发。"""
        device = _a35_device("SL_SC_BB", "B", {"val": 1, "type": 129})

        async with _a35_loaded_entry(hass, [device]):
            entity_id = _a35_entity_id(hass, device, "B")
            state = hass.states.get(entity_id)
            assert state.state == STATE_UNKNOWN
            assert state.attributes["event_types"] == ["button_press"]
            assert state.attributes["device_class"] == "button"

            await _a35_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            changes = async_capture_events(hass, "state_changed")
            await _a35_push(hass, device, "B", {"val": 1, "type": 129})
            mine = [e for e in changes if e.data["entity_id"] == entity_id]
            assert len(mine) == 1
            state = hass.states.get(entity_id)
            assert state.state != STATE_UNKNOWN
            assert state.attributes["event_type"] == "button_press"
            assert state.attributes["value"] == 1
            assert state.attributes["device_type"] == "SL_SC_BB"
            assert state.attributes["sub_key"] == "B"
            fired_at = state.state

            await _a35_push(hass, device, "B", {"val": 99, "type": 129})
            await _a35_refresh(hass)
            mine = [e for e in changes if e.data["entity_id"] == entity_id]
            assert len(mine) == 1
            assert hass.states.get(entity_id).state == fired_at

    @pytest.mark.parametrize(
        ("value", "event_type"),
        [(1, "button_press"), (2, "button_double_press"), (255, "button_long_press")],
        ids=["press", "double_press", "long_press"],
    )
    @pytest.mark.asyncio
    async def test_value_map_selects_event_type(
        self, hass: HomeAssistant, value: int, event_type: str
    ):
        """SL_SC_BB_V2 的 P1 按 event_value_map 把推送值映射为事件类型。"""
        device = _a35_device("SL_SC_BB_V2", "P1", {"val": 0})

        async with _a35_loaded_entry(hass, [device]):
            entity_id = _a35_entity_id(hass, device, "P1")
            await _a35_push(hass, device, "P1", {"val": value, "type": 129})
            state = hass.states.get(entity_id)

            assert state.attributes["event_type"] == event_type
            assert state.attributes["value"] == value

    @pytest.mark.asyncio
    async def test_missing_device_stays_unavailable_after_push(
        self, hass: HomeAssistant
    ):
        """T3：设备缺失致不可用；该 IO 的推送不让实体恢复可用；回到设备表后实体可用并触发事件。"""
        device = _a35_device("SL_SC_BB", "B", {"val": 0})

        async with _a35_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a35_entity_id(hass, device, "B")
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            table = current_table(hass)
            get_devices.return_value = []
            await _a35_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _a35_push(hass, device, "B", {"val": 1, "type": 129})
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            state = hass.states.get(entity_id)
            assert state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            assert state.attributes["event_type"] == "button_press"

    @pytest.mark.asyncio
    async def test_missing_io_still_creates_available_entity(
        self, hass: HomeAssistant
    ):
        """T3：设备数据里没有该 IO 时实体仍创建、unknown 且可用，推送照常触发。"""
        device = _a35_device("SL_SC_BB", "B", None)

        async with _a35_loaded_entry(hass, [device]):
            entity_id = _a35_entity_id(hass, device, "B")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            await _a35_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            await _a35_push(hass, device, "B", {"val": 1, "type": 129})
            state = hass.states.get(entity_id)
            assert state.state != STATE_UNKNOWN
            assert state.attributes["event_type"] == "button_press"
