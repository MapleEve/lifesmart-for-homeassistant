"""PDF v2.33 §2.15 赛博林系列（SL_COLW / V_COTP）平台行为测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ColorMode,
)
from homeassistant.core import HomeAssistant

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_VAL,
)
from custom_components.lifesmart_iot.core.platform.platform_detection import (
    get_light_subdevices,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.light import (
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_KELVIN,
    LifeSmartBrightnessLight,
    LifeSmartDimmerLight,
    async_setup_entry as light_async_setup_entry,
    build_light_description,
)
from custom_components.lifesmart_iot.number import (
    LifeSmartNumber,
    async_setup_entry as number_async_setup_entry,
    build_number_description,
)


def _make_entry(entry_id: str, device: dict, config, client: AsyncMock):
    entry = type("FakeEntry", (), {})()
    entry.entry_id = entry_id
    entry.data = {}
    entry.runtime_data = type(
        "FakeRuntime",
        (),
        {
            "available": True,
            "resolved_devices": [(device, config)],
            "get_client": lambda self: client,
            "gateway_device_id": lambda self, _agt: None,
        },
    )()
    return entry


def test_sl_colw_resolves_with_empty_platforms() -> None:
    """§2.15.1 SL_COLW 经生产 resolver 解析成功且无平台实体。"""
    result = get_device_resolver().resolve_device_config(
        {"agt": "hub1", "me": "colw1", "devtype": "SL_COLW", "data": {}}
    )
    assert result.success
    assert result.device_config is not None
    assert result.device_config.platforms == {}


def test_cotp_paired_light_subdevices_and_description() -> None:
    """配对 L1+WW1 仅暴露主灯 L1，主/辅 IO 与命令码严格对应 PDF v2.33。"""
    device = {
        "agt": "hub1",
        "me": "al2_1",
        "devtype": "V_COTP",
        "modelKey": "0x083141",
        "data": {
            "L1": {"type": 0xCF, "val": 128},
            "WW1": {"type": 0xCF, "val": 0},
            "L2": {"type": 0xCF, "val": 64},
        },
    }
    assert get_light_subdevices(device) == ["L1", "L2"]

    light_cfg = get_device_resolver().get_platform_config(device, "light")
    assert light_cfg is not None
    paired_desc = build_light_description("L1", light_cfg, devtype="V_COTP")
    assert paired_desc.key == "L1"
    assert paired_desc.primary_io == "L1"
    assert paired_desc.secondary_io == "WW1"
    assert paired_desc.ios["L1"].commands["set_brightness"].cmd_type == CMD_TYPE_SET_VAL
    assert (
        paired_desc.ios["WW1"].commands["set_color_temp"].cmd_type == CMD_TYPE_SET_VAL
    )

    single_desc = build_light_description("L2", light_cfg, devtype="V_COTP")
    assert single_desc.key == "L2"
    assert single_desc.secondary_io is None
    assert "set_brightness_off" not in single_desc.ios["L2"].commands


def test_cotp_standalone_ww_builds_number_description() -> None:
    """独立 WW1 生成 0-255 色温 number 描述（命令 type=0xCF）。"""
    device = {
        "agt": "hub1",
        "me": "ww_only",
        "devtype": "V_COTP",
        "modelKey": "0x083141",
        "data": {"WW1": {"type": 0xCF, "val": 128}},
    }
    number_cfg = get_device_resolver().get_platform_config(device, "number")
    assert number_cfg is not None
    desc = build_number_description("WW1", number_cfg["WW1"])
    assert desc.native_min_value == 0
    assert desc.native_max_value == 255
    assert desc.native_step == 1
    assert desc.set_command_name == "set_color_temp"
    assert desc.ios["WW1"].commands["set_color_temp"].cmd_type == CMD_TYPE_SET_VAL


@pytest.mark.asyncio
async def test_cotp_light_entities_setup_and_commands(hass: HomeAssistant) -> None:
    """验证配对 L1+WW1（LifeSmartDimmerLight）与独立 L2 调光灯指令。"""
    device = {
        "agt": "hub1",
        "me": "cotp_lights",
        "name": "AL2",
        "devtype": "V_COTP",
        "modelKey": "0x083141",
        "data": {
            "L1": {"type": 0xCF, "val": 128},
            "WW1": {"type": 0xCF, "val": 0},
            "L2": {"type": 0x80, "val": 64},
        },
    }
    resolved = get_device_resolver().resolve_device_config(device)
    assert resolved.success and resolved.device_config is not None

    client = AsyncMock()
    client.async_send_single_command = AsyncMock(return_value=0)
    client.async_send_multi_command = AsyncMock(return_value=0)
    entry = _make_entry("entry_cotp_light", device, resolved.device_config, client)

    added: list = []
    await light_async_setup_entry(hass, entry, added.extend)
    assert len(added) == 2
    by_key = {entity.entity_description.key: entity for entity in added}
    assert isinstance(by_key["L1"], LifeSmartDimmerLight)
    assert isinstance(by_key["L2"], LifeSmartBrightnessLight)

    paired = by_key["L1"]
    paired.hass = hass
    paired.async_write_ha_state = lambda: None
    assert paired.color_mode == ColorMode.COLOR_TEMP
    assert paired.brightness == 128
    assert paired.color_temp_kelvin == DEFAULT_MIN_KELVIN

    await paired.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: DEFAULT_MAX_KELVIN})
    client.async_send_multi_command.assert_awaited_with(
        "hub1",
        "cotp_lights",
        [{"idx": "WW1", "type": CMD_TYPE_SET_VAL, "val": 255}],
    )

    dimmer = by_key["L2"]
    dimmer.hass = hass
    dimmer.async_write_ha_state = lambda: None
    await dimmer.async_turn_on(**{ATTR_BRIGHTNESS: 200})
    client.async_send_single_command.assert_awaited_with(
        "hub1", "cotp_lights", "L2", CMD_TYPE_SET_VAL, 200
    )
    await dimmer.async_turn_on()
    client.async_send_single_command.assert_awaited_with(
        "hub1", "cotp_lights", "L2", CMD_TYPE_ON, 1
    )
    await dimmer.async_turn_off()
    client.async_send_single_command.assert_awaited_with(
        "hub1", "cotp_lights", "L2", CMD_TYPE_OFF, 0
    )


@pytest.mark.asyncio
async def test_cotp_standalone_ww_number_entity_sets_value(
    hass: HomeAssistant,
) -> None:
    """独立 WW1 实体按 0-255 范围读取并下发 0xCF。"""
    device = {
        "agt": "hub1",
        "me": "ww_only",
        "name": "AL2 WW",
        "devtype": "V_COTP",
        "modelKey": "0x083141",
        "data": {"WW1": {"type": 0xCF, "val": 128}},
    }
    resolved = get_device_resolver().resolve_device_config(device)
    assert resolved.success and resolved.device_config is not None

    client = AsyncMock()
    client.async_send_single_command = AsyncMock(return_value=0)
    entry = _make_entry("entry_cotp_ww", device, resolved.device_config, client)

    added: list = []
    await number_async_setup_entry(hass, entry, added.extend)
    assert len(added) == 1
    entity = added[0]
    assert isinstance(entity, LifeSmartNumber)
    assert entity.native_value == 128

    entity.hass = hass
    entity.async_write_ha_state = lambda: None
    await entity.async_set_native_value(200)
    client.async_send_single_command.assert_awaited_with(
        "hub1", "ww_only", "WW1", CMD_TYPE_SET_VAL, 200
    )
