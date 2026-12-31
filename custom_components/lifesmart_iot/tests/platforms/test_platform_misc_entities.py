"""Remaining platform entity setup, state parsing, and command coverage.

These tests exercise setup, command dispatch, entity state parsing, update handlers,
and event determination without a live Home Assistant instance or LifeSmart network.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from ..utils.helpers import (
    attach_hub,
    create_mock_hub,
    resolve_test_io_command,
    set_hub_devices,
)


def _device(devtype="BATCH12_DEV", me="dev1", data=None, name="Batch12 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


def _ready(entity, hass=None, entity_id="test.batch12"):
    if hass is not None:
        entity.hass = hass
    entity.entity_id = entity_id
    entity.async_write_ha_state = MagicMock()
    return entity


def _expected_io_command_args(device, platform, io_key, command_name, *, value=None):
    """Return async_send_single_command args resolved from Gen2 command metadata."""
    if value is None:
        expected = resolve_test_io_command(device, platform, io_key, command_name)
    else:
        expected = resolve_test_io_command(
            device,
            platform,
            io_key,
            command_name,
            value,
        )
    return (
        device[HUB_ID_KEY],
        device[DEVICE_ID_KEY],
        expected.idx,
        expected.command_type,
        expected.val,
    )


class TestBatch12SirenRuntime:
    @pytest.mark.asyncio
    async def test_siren_setup_does_not_create_without_strict_siren_block(
        self, hass, mock_config_entry
    ):
        """SL_DF_SR.P1 creates siren; a non-siren device without block does not."""
        from custom_components.lifesmart_iot.siren import async_setup_entry

        hub = create_mock_hub(
            [
                _device(
                    devtype="SL_DF_SR",
                    data={"P1": {"type": CMD_TYPE_ON}, "SR": {"type": CMD_TYPE_ON}},
                ),
                _device(
                    devtype="SL_CP_AIR",
                    me="not_siren",
                    data={"P1": {"val": 1}, "P2": {"type": CMD_TYPE_ON}},
                ),
            ],
            SimpleNamespace(async_send_single_command=AsyncMock()),
        )
        attach_hub(hass, hub, mock_config_entry)
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        entities = add_entities.call_args[0][0]
        assert len(entities) == 1
        assert entities[0]._devtype == "SL_DF_SR"
        assert entities[0].entity_description.key == "P1"

    @pytest.mark.asyncio
    async def test_siren_setup_commands_updates_auto_off_and_refresh(
        self, hass, mock_config_entry
    ):
        """真实 SL_DF_SR：开关与带参数播放，推送与刷新按 IO 数据更新，失败原样抛出。"""
        from homeassistant.components.siren import SirenEntityFeature

        from custom_components.lifesmart_iot.siren import async_setup_entry

        client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=0),
            async_send_command=AsyncMock(
                side_effect=AssertionError("legacy siren send used")
            ),
        )
        siren_device = _device(
            devtype="SL_DF_SR",
            data={"P1": {"type": CMD_TYPE_ON, "val": 2, "name": "Alarm"}},
        )
        hub = create_mock_hub(
            [
                siren_device,
                _device(devtype="SL_DF_SR", me="excluded_hub", data={"P1": {"val": 1}})
                | {HUB_ID_KEY: "excluded_hub"},
            ],
            client,
        )
        hub.get_exclude_config.return_value = (set(), {"excluded_hub"})
        attach_hub(hass, hub, mock_config_entry)
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        assert len(add_entities.call_args[0][0]) == 1
        siren = _ready(add_entities.call_args[0][0][0], hass, "siren.batch12")
        assert siren.has_entity_name is True
        assert siren.name == "Alarm"
        assert siren.is_on is True
        assert siren.supported_features == (
            SirenEntityFeature.TURN_ON
            | SirenEntityFeature.TURN_OFF
            | SirenEntityFeature.DURATION
            | SirenEntityFeature.VOLUME_SET
            | SirenEntityFeature.TONES
        )

        # p44：带参数时用 0xFF 下发改过位段的 val；时长单位 0.1 秒，音量 136-255。
        await siren.async_turn_on(duration=3, volume_level=1, tone=2)
        client.async_send_single_command.assert_awaited_with(
            siren_device[HUB_ID_KEY],
            siren_device[DEVICE_ID_KEY],
            "P1",
            0xFF,
            (30 << 16) | (255 << 8) | 2,
        )
        await siren.async_turn_on()
        client.async_send_single_command.assert_awaited_with(
            *_expected_io_command_args(siren_device, "siren", "P1", "on")
        )
        assert siren.is_on is True
        await siren.async_turn_off()
        client.async_send_single_command.assert_awaited_with(
            *_expected_io_command_args(siren_device, "siren", "P1", "off")
        )
        client.async_send_command.assert_not_awaited()
        assert siren.is_on is False

        siren.async_write_ha_state.reset_mock()
        siren._handle_push("P1", {"type": CMD_TYPE_ON, "val": 1})
        assert siren.is_on is True
        siren.async_write_ha_state.assert_called_once()

        set_hub_devices(
            mock_config_entry,
            [
                _device(
                    devtype="SL_DF_SR", data={"P1": {"type": CMD_TYPE_OFF, "val": 3}}
                )
            ],
        )
        siren._handle_refresh()
        assert siren.is_on is False
        assert siren.available is True

        set_hub_devices(mock_config_entry, [])
        siren._handle_refresh()
        assert siren.available is False

        set_hub_devices(
            mock_config_entry,
            [
                _device(
                    devtype="SL_DF_SR", data={"P1": {"type": CMD_TYPE_ON, "val": 1}}
                )
            ],
        )
        siren._handle_refresh()
        assert siren.available is True
        assert siren.is_on is True

        client.async_send_single_command.return_value = 1
        with pytest.raises(HomeAssistantError) as exc_info:
            await siren.async_turn_off()
        assert exc_info.value.translation_key == "command_failed"
        assert siren.is_on is True
        client.async_send_single_command.side_effect = RuntimeError("boom")
        with pytest.raises(RuntimeError, match="boom"):
            await siren.async_turn_off()
        assert siren.is_on is True


class TestBatch12EventRuntime:
    @pytest.mark.asyncio
    async def test_event_setup_filters_enabled_event_configs(self, hass):
        from custom_components.lifesmart_iot.event import async_setup_entry

        from ..utils.typed_factories import create_gen2_devices

        button = create_gen2_devices(["SL_SC_BB"])[0]
        excluded = {**button, DEVICE_ID_KEY: "excluded"}
        no_event = create_gen2_devices(["SL_P_SW"])[0]
        hub = create_mock_hub([button, excluded, no_event], MagicMock())
        hub.get_exclude_config.return_value = ({"excluded"}, set())
        entry = attach_hub(hass, hub, entry_id="event_entry")
        add_entities = MagicMock()

        await async_setup_entry(hass, entry, add_entities)

        add_entities.assert_called_once()
        entities = add_entities.call_args[0][0]
        assert [e.entity_description.key for e in entities] == ["B"]
        assert entities[0]._me == button[DEVICE_ID_KEY]

    @pytest.mark.asyncio
    async def test_event_properties_trigger_value_map_and_signal_paths(self, hass):
        from homeassistant.components.event import EventDeviceClass

        from custom_components.lifesmart_iot.core.helpers import generate_unique_id
        from custom_components.lifesmart_iot.core.resolver import get_device_resolver
        from custom_components.lifesmart_iot.event import (
            LifeSmartEvent,
            build_event_description,
        )

        from ..utils.typed_factories import create_gen2_devices

        device = create_gen2_devices(["SL_SC_BB"])[0]
        event_cfg = get_device_resolver().get_platform_config(device, "event")["B"]
        # 规格基线 2.2.4 SL_SC_BB B 按键状态：val 0 未按下按键，1 按下按键。
        assert event_cfg["event_value_map"] == {1: "button_press"}

        hub_devices = [{**device, DEVICE_DATA_KEY: dict(device[DEVICE_DATA_KEY])}]
        hub = create_mock_hub(hub_devices, MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry1")
        description = build_event_description("B", event_cfg)
        event = _ready(
            LifeSmartEvent(entry, device, "SL_SC_BB", description),
            entity_id="event.button_switch_b",
        )
        assert event.device_class == EventDeviceClass.BUTTON
        assert event.event_types == ["button_press"]
        assert event.has_entity_name is True
        assert event.unique_id == generate_unique_id(
            "SL_SC_BB", device[HUB_ID_KEY], device[DEVICE_ID_KEY], "B"
        )
        assert event.name == "B"
        assert event.available is True
        assert event.device_info["model"] == "SL_SC_BB"
        named_device = {**device, DEVICE_DATA_KEY: {"B": {"name": "Button", "val": 0}}}
        named = LifeSmartEvent(entry, named_device, "SL_SC_BB", description)
        assert named.name == "Button"
        # 构造时设备数据里已有 B val=1，启动不补发按键事件。
        assert event.state is None

        event._trigger_event = MagicMock(wraps=event._trigger_event)
        flat = {"type": 129}

        # 扁平推送中 map 内的值触发对应事件，event_data 带 value/device_type/sub_key。
        event._handle_push("B", {**flat, "val": 1})
        event._trigger_event.assert_called_once_with(
            "button_press", {"value": 1, "device_type": "SL_SC_BB", "sub_key": "B"}
        )
        assert event.state_attributes == {
            "event_type": "button_press",
            "value": 1,
            "device_type": "SL_SC_BB",
            "sub_key": "B",
        }
        event.async_write_ha_state.assert_called_once()

        # 0 未按下：不触发；1→0→1 触发两次；连发两次 1 也触发两次（不按值去重）。
        event._handle_push("B", {**flat, "val": 0})
        assert event._trigger_event.call_count == 1
        event._handle_push("B", {**flat, "val": 1})
        assert event._trigger_event.call_count == 2
        event._handle_push("B", {**flat, "val": 1})
        assert event._trigger_event.call_count == 3
        assert event.async_write_ha_state.call_count == 4

        # map 以外的值、None、非整数、嵌套 msg 都不触发（但推送仍写状态）。
        event._handle_push("B", {**flat, "val": 2})
        event._handle_push("B", dict(flat))
        event._handle_push("B", {**flat, "val": 1.5})
        event._handle_push("B", {**flat, "val": "pressed"})
        event._handle_push("B", {})
        event._handle_push("B", {"msg": {"B": {"type": 129, "val": 1}}})
        assert event._trigger_event.call_count == 3
        assert event.async_write_ha_state.call_count == 10

        # 全局刷新只按 hub 当前设备表更新可用性，不触发事件。
        event.async_write_ha_state.reset_mock()
        event._handle_refresh()
        assert event.available is True
        hub_devices[0][DEVICE_DATA_KEY] = {"V": {"val": 95}}
        event._handle_refresh()
        assert event.available is True
        hub_devices.clear()
        event._handle_refresh()
        assert event.available is False
        assert event.async_write_ha_state.call_count == 3
        assert event._trigger_event.call_count == 3

        # 设备缺失后，该 IO 的推送照常触发，但不恢复可用。
        event._handle_push("B", {**flat, "val": 1})
        assert event.available is False
        assert event._trigger_event.call_count == 4

    @pytest.mark.asyncio
    async def test_event_description_requires_value_map(self):
        from custom_components.lifesmart_iot.core.resolver import get_device_resolver
        from custom_components.lifesmart_iot.event import build_event_description

        from ..utils.typed_factories import create_gen2_devices

        device = create_gen2_devices(["SL_SC_BB"])[0]
        event_cfg = get_device_resolver().get_platform_config(device, "event")["B"]
        no_map_cfg = {k: v for k, v in event_cfg.items() if k != "event_value_map"}

        with pytest.raises(ValueError, match="event_value_map"):
            build_event_description("B", no_map_cfg)
