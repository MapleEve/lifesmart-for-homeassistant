"""LifeSmart climate 平台测试：描述构造、状态解析、命令下发与错误映射。

设备依据规格书 v2.32：V_AIR_P（第 54 页）、SL_TR_ACIPM（第 54-55 页）、SL_CP_DN
（第 55-56 页）、SL_CP_AIR（第 57 页）、SL_NATURE（第 72-73 页）、SL_FCU（第 74-76 页）。
"""

import copy
import logging
from contextlib import ExitStack, asynccontextmanager
from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.climate.const import (
    ATTR_FAN_MODE,
    ATTR_HVAC_MODE,
    FAN_OFF,
)
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.climate as climate_module
from custom_components.lifesmart_iot.climate import (
    _HAS_NATIVE_CLIMATE_TEMP,
    LIFESMART_CP_AIR_HVAC_MODE_MAP as HA_CP_AIR_HVAC_MODE_MAP,
    LifeSmartClimate,
    LifeSmartClimateEntityDescription,
    LifeSmartIRClimateEntity,
    build_climate_description,
)
from custom_components.lifesmart_iot.core.config.device_specs import (
    LIFESMART_CP_AIR_HVAC_MODE_MAP as RAW_CP_AIR_HVAC_MODE_MAP,
)
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
    CMD_TYPE_SET_TEMP_FCU,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DOMAIN,
    MANUFACTURER,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.ir_remotes import parse_ir_ac_ability
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_hub_id,
    get_loaded_entry_id,
    patched_hub_setup,
)
from ..utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
    create_nature_switch_panel,
)

_ENTRY_ID = "climate_a36_entry"
_ON = {"type": CMD_TYPE_ON, "val": 1}


def _current_temp(entity: Any) -> float | None:
    if hasattr(type(entity), "native_current_temperature"):
        return entity.native_current_temperature
    return entity.current_temperature


def _target_temp(entity: Any) -> float | None:
    if hasattr(type(entity), "native_target_temperature"):
        return entity.native_target_temperature
    return entity.target_temperature


def test_climate_adapter_maps_pure_device_spec_hvac_strings_to_ha_modes():
    """Climate platform is the HA adapter for pure string HVAC values."""
    assert RAW_CP_AIR_HVAC_MODE_MAP == {
        0: "cool",
        1: "heat",
        2: "fan_only",
    }
    assert HA_CP_AIR_HVAC_MODE_MAP == {
        0: HVACMode.COOL,
        1: HVACMode.HEAT,
        2: HVACMode.FAN_ONLY,
    }


# ==================== 测试辅助 ====================


def _client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _inline(devtype: str, data: dict, me: str | None = None) -> dict:
    """不在工厂里的设备，直接构造。"""
    return {
        "agt": get_hub_id(0),
        "me": me or f"{devtype.lower()}_a36",
        "devtype": devtype,
        "name": f"{devtype} Test",
        "data": data,
        "stat": 1,
        "ver": "0.0.0.7",
    }


def _factory(devtype: str, data: dict | None = None) -> dict:
    """工厂设备；给 data 时整体替换其数据。"""
    device = create_gen2_devices([devtype])[0]
    if data is not None:
        device["data"] = data
    return device


def _fcu(data: dict | None = None) -> dict:
    """SL_FCU：开机、制冷、中档目标风速。"""
    return _inline(
        "SL_FCU",
        data
        or {
            "P1": dict(_ON),
            "P4": {"v": 20.5, "val": 205},
            "P7": {"val": 3},
            "P8": {"v": 23.5, "val": 235},
            "P9": {"val": 45},
            "P10": {"val": 15},
        },
    )


def _acipm(data: dict | None = None) -> dict:
    """SL_TR_ACIPM：开机、手动模式（val 位 13-14 为 2）、中速风。"""
    return _inline(
        "SL_TR_ACIPM",
        data
        or {
            "P1": {"type": CMD_TYPE_ON, "val": 2 << 13},
            "P2": {"type": 0xA1, "val": 2},
        },
    )


def _cp_dn(p1_type: int = 0xFF) -> dict:
    """SL_CP_DN 工厂数据补上当前 type；故意不用 0xCE，验证「type 保持当前值」。"""
    device = _factory("SL_CP_DN")
    device["data"]["P1"]["type"] = p1_type
    device["data"]["P3"]["type"] = 0x88
    return device


def _cp_air(p1_type: int = 0xE1) -> dict:
    """SL_CP_AIR 工厂数据补上当前 type。"""
    device = _factory("SL_CP_AIR")
    device["data"]["P1"]["type"] = p1_type
    device["data"]["P4"]["type"] = 0x88
    return device


# 没有 climate_config 的设备：只有一个可开关的电源 IO。发布的型号都有
# climate_config，这里用构造的描述验证「没有配置只保留开关机」。
_POWER_ONLY_IOS = {
    "P1": {
        "processor_type": "type_bit_0_switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }
}


# P6 里 CFG 位段（bit 6-8）以外的位；读取与限定都不能受它影响。
_P6_OTHER_BITS = 0x100A


def _gated(devtype: str, cfg: int | None) -> dict:
    """SL_NATURE（工厂数据）或 SL_FCU：P6 的 (val>>6)&0x7 为 cfg，其余位非零；
    cfg 为 None 时数据里没有 P6。"""
    device = _factory("SL_NATURE") if devtype == "SL_NATURE" else _fcu()
    if cfg is None:
        device["data"].pop("P6", None)
    else:
        device["data"]["P6"] = {"val": (cfg << 6) | _P6_OTHER_BITS}
    return device


def _config(device: dict):
    return get_device_resolver().resolve_device_config(device).device_config


def _description_for(device: dict) -> LifeSmartClimateEntityDescription:
    """用真实解析器的设备配置构造描述。"""
    config = _config(device)
    return build_climate_description(
        config.platforms["climate"],
        config.platforms.get("sensor", {}),
        (config.source_mapping or {}).get("climate_config"),
    )


def _unit_climate(device: dict, client: MagicMock | None = None, description=None):
    """不经 hass 直接构造实体，写状态改为 MagicMock；返回实体与客户端。"""
    client = client or _client()
    hub = SimpleNamespace(
        get_client=lambda: client,
        gateway_device_id=lambda agt: None,
        get_device=lambda agt, me: device,
    )
    climate = LifeSmartClimate(
        SimpleNamespace(runtime_data=hub),
        device,
        device["devtype"],
        description or _description_for(device),
    )
    climate.async_write_ha_state = MagicMock()
    return climate, client


def _entity_id(hass: HomeAssistant, device: dict) -> str | None:
    """climate 是设备级实体，unique_id 不带 IO 键。"""
    return er.async_get(hass).async_get_entity_id(
        CLIMATE_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], None),
    )


async def _register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _loaded_entry(hass, devices, client=None, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                        new=_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


async def _push(hass: HomeAssistant, device: dict, io_key: str, payload: dict) -> None:
    """向某个 IO 的单实体信号推送一条数据。"""
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(
        hass, push_signal(get_loaded_entry_id(hass), unique_id), payload
    )
    await hass.async_block_till_done()


async def _call(hass: HomeAssistant, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


def _sent(device: dict, io_key: str, cmd_type: int, val: int):
    """一次 async_send_single_command 的期望调用。"""
    return call(device["agt"], device["me"], io_key, cmd_type, val)


# ==================== 描述构造 ====================

_GATING_IOS = {"P1": {"processor_type": "direct_value"}}
_GATING_BASE_CONFIG = {
    "hvac_modes": {"io_field": "P1", "modes": {1: "heat", 2: "cool"}},
    "fan_modes": {"io_field": "P1", "modes": {15: "low"}},
}
_GATING_CONFIG = {
    "io_field": "P2",
    "bit_shift": 0,
    "bit_mask": 3,
    "modes": {
        0: {"hvac_modes": [1], "fan_modes": [15]},
        1: {"hvac_modes": [], "fan_modes": []},
    },
}


def _gating_modes(modes: dict) -> dict:
    """把 cfg_mode_gating 的 modes 换成给定的映射。"""
    return {**_GATING_CONFIG, "modes": modes}


def _gating_codes(hvac_codes, fan_codes) -> dict:
    """cfg_mode_gating 只有 cfg 为 0 的一项，模式码为给定值。"""
    return _gating_modes({0: {"hvac_modes": hvac_codes, "fan_modes": fan_codes}})


class TestBuildClimateDescription:
    """build_climate_description 的校验与取值规则（不需要 hass）。"""

    def test_nature_follows_spec_p72_p73(self):
        """SL_NATURE：P7 模式 1 自动、2 通风、3 制冷，4 制热与 7 地暖都是制热、用预设
        区分，8 地暖加空调与 main 一样是 heat_cool；P9 目标风速；热模式反查取先出现的
        4。"""
        description = _description_for(_factory("SL_NATURE"))

        assert description.key == ""
        assert description.power_io == "P1"
        assert description.hvac_io == "P7"
        assert description.hvac_command == "set_config"
        assert description.hvac_modes == (
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.HEAT_COOL,
        )
        assert description.hvac_mode_map[7] == HVACMode.HEAT
        assert description.hvac_mode_map[8] == HVACMode.HEAT_COOL
        assert description.preset_io == "P7"
        assert description.preset_mode_map == {4: "heating", 7: "floor_heating"}
        assert description.reverse_hvac_mode_map == {
            HVACMode.AUTO: 1,
            HVACMode.FAN_ONLY: 2,
            HVACMode.COOL: 3,
            HVACMode.HEAT: 4,
            HVACMode.HEAT_COOL: 8,
        }
        assert description.fan_io == "P9"
        assert "P10" not in description.ios
        assert description.fan_command == "set_config"
        assert description.fan_uses_ranges is True
        assert description.fan_modes == (
            FAN_OFF,
            FAN_LOW,
            FAN_MEDIUM,
            FAN_HIGH,
            FAN_AUTO,
        )
        assert description.reverse_fan_mode_map == {
            FAN_OFF: 0,
            FAN_LOW: 15,
            FAN_MEDIUM: 45,
            FAN_HIGH: 75,
            FAN_AUTO: 101,
        }
        assert description.cfg_io == "P6"
        assert (description.cfg_bit_shift, description.cfg_bit_mask) == (6, 7)
        assert set(description.cfg_hvac_modes) == set(range(7))
        assert description.cfg_hvac_modes[5] == (2, 7)
        assert description.cfg_fan_modes[6] == (0, 15)
        assert description.cfg_power_modes == {
            0: HVACMode.FAN_ONLY,
            2: HVACMode.HEAT,
        }
        assert "P6" in description.ios
        assert (description.target_temp_io, description.current_temp_io) == ("P8", "P4")
        assert (description.min_temp, description.max_temp) == (5.0, 35.0)
        assert description.supported_features == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )

    def test_cp_dn_mode_is_bit_31(self):
        """规格书第 56 页：val 位 31 为 0 手动（制热）、1 自动。"""
        description = _description_for(_factory("SL_CP_DN"))

        assert description.hvac_io == "P1"
        assert (description.hvac_bit_shift, description.hvac_bit_mask) == (31, 1)
        assert description.hvac_modes == (HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO)
        assert description.reverse_hvac_mode_map == {
            HVACMode.HEAT: 0,
            HVACMode.AUTO: 1,
        }
        assert description.fan_io is None
        assert not description.supported_features & ClimateEntityFeature.FAN_MODE
        assert (description.target_temp_io, description.current_temp_io) == ("P3", "P4")
        assert description.temp_step == 0.5
        assert "P4" in description.ios

    def test_cp_air_mode_and_fan_are_bit_fields(self):
        """规格书第 57 页：位 13-14 模式（制冷、制热、通风，没有自动）；位 15-16 风速。"""
        description = _description_for(_factory("SL_CP_AIR"))

        assert description.hvac_modes == (
            HVACMode.OFF,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.FAN_ONLY,
        )
        assert (description.hvac_bit_shift, description.hvac_bit_mask) == (13, 3)
        assert description.hvac_command == "set_config"
        assert description.fan_io == "P1"
        assert (description.fan_bit_shift, description.fan_bit_mask) == (15, 3)
        assert description.fan_uses_ranges is False
        assert description.reverse_fan_mode_map == {
            FAN_AUTO: 0,
            FAN_LOW: 1,
            FAN_MEDIUM: 2,
            FAN_HIGH: 3,
        }
        assert description.target_temp_io is None
        assert description.current_temp_io == "P5"
        assert description.temp_step == 0.1
        assert "P5" in description.ios
        assert "P4" not in description.ios

    def test_tr_acipm_is_fresh_air_without_cool_heat_or_temperature(self):
        """规格书第 54-55 页：开机为通风（与 main 一致），自动、手动、定时是工作模式；
        风速只在手动模式下可设；P3 设定 VOC 是数值实体，不进 climate。"""
        description = _description_for(_acipm())

        assert description.hvac_modes == (HVACMode.OFF, HVACMode.FAN_ONLY)
        assert description.power_mode == HVACMode.FAN_ONLY
        assert description.hvac_io is None
        assert (description.preset_io, description.preset_command) == ("P1", "set_mode")
        assert description.preset_mode_map == {1: "auto", 2: "manual", 3: "timer"}
        assert description.fan_requires_preset == "manual"
        assert description.fan_modes == (FAN_OFF, FAN_LOW, FAN_MEDIUM, FAN_HIGH)
        assert "P3" not in description.ios
        assert description.fan_io == "P2"
        assert description.fan_command == "set_config"
        assert description.fan_uses_ranges is False
        assert description.target_temp_io is None
        assert description.supported_features == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
        )

    def test_fcu_command_types_are_int_constants(self):
        """规格书第 74-76 页：命令类型是 int 常量，温度命令是 0x89。"""
        description = _description_for(_fcu())

        commands = {
            (io_key, name): command.cmd_type
            for io_key, io in description.ios.items()
            for name, command in io.commands.items()
        }
        assert commands[("P1", "on")] == CMD_TYPE_ON
        assert commands[("P1", "off")] == CMD_TYPE_OFF
        assert commands[("P7", "set_config")] == CMD_TYPE_SET_VAL
        assert commands[("P8", "set_temperature")] == CMD_TYPE_SET_TEMP_FCU == 0x89
        assert commands[("P9", "set_config")] == CMD_TYPE_SET_VAL == 0xCF
        assert description.reverse_hvac_mode_map[HVACMode.HEAT] == 4
        assert description.reverse_hvac_mode_map[HVACMode.HEAT_COOL] == 8
        assert description.fan_io == "P9"
        assert description.fan_modes[0] == FAN_OFF
        assert description.reverse_fan_mode_map[FAN_OFF] == 0
        assert (description.cfg_io, description.cfg_bit_shift) == ("P6", 6)
        assert description.cfg_bit_mask == 7
        assert set(description.cfg_hvac_modes) == set(range(6))
        assert description.cfg_hvac_modes[5] == (2, 7)
        assert description.cfg_fan_modes[2] == ()
        assert {"P4", "P6"} <= set(description.ios)

    def test_v_air_p_uses_set_mode_and_set_fan_speed(self):
        description = _description_for(_factory("V_AIR_P"))

        assert description.power_io == "O"
        assert description.hvac_command == "set_mode"
        assert description.fan_command == "set_fan_speed"
        assert description.fan_modes == (FAN_LOW, FAN_MEDIUM, FAN_HIGH)
        assert (description.min_temp, description.max_temp) == (10.0, 35.0)

    def test_config_commands_take_the_reported_type(self):
        """规格书第 54-61 页：写明「type 保持原样/当前值」的命令都取当前上报的 type；
        只有第 54、58 页写明了数值的型号才有未知时的取值，开关机始终是固定命令。"""
        fallbacks = {
            "V_AIR_P": {"MODE": 0xCE, "F": 0xCE, "tT": 0x88},
            "V_SZJSXR_P": {"MODE": 0xCE, "F": 0xCE, "tT": 0x88},
            "V_T8600_P": {"MODE": 0xCE, "F": 0xCE, "tT": 0x88},
            "SL_UACCB": {"P2": 0xCE, "P3": 0x88, "P4": 0xCE},
            "SL_TR_ACIPM": {"P1": None, "P2": None},
            "SL_CP_DN": {"P1": None, "P3": None},
            "SL_CP_AIR": {"P1": None},
            "SL_CP_VL": {"P1": None, "P3": None},
            "V_FRESH_P": {"MODE": None, "F1": None},
            "SL_DN": {"P8": None},
        }
        for devtype, expected in fallbacks.items():
            found = {}
            for io_key, io in _description_for(_inline(devtype, {})).ios.items():
                for name, command in io.commands.items():
                    if name in ("on", "off"):
                        power = (CMD_TYPE_ON, 1) if name == "on" else (CMD_TYPE_OFF, 0)
                        assert (command.cmd_type, command.val) == power
                        assert command.type_from_state is False
                    else:
                        assert command.type_from_state is True
                        assert command.cmd_type is None
                        found[io_key] = command.fallback_type
            assert found == expected, devtype

    def test_no_climate_config_only_exposes_power(self):
        """没有 climate_config 时只保留开关机，不暴露未定义的能力。"""
        description = build_climate_description(_POWER_ONLY_IOS)

        assert description.hvac_modes == (HVACMode.OFF,)
        assert description.hvac_io is None
        assert description.fan_modes == ()
        assert description.min_temp is None
        assert description.supported_features == (
            ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        )

    def test_ios_mapping_is_read_only(self):
        description = _description_for(_factory("SL_NATURE"))

        assert isinstance(description.ios, MappingProxyType)
        with pytest.raises(TypeError):
            description.ios["P99"] = description.ios["P1"]

    @pytest.mark.parametrize(
        ("platform_ios", "climate_config", "message"),
        [
            ({}, None, "Missing climate IO configs"),
            ({"P1": {}}, None, "Missing processor_type"),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"hvac_modes": {"io_field": "P1", "modes": {1: "eco"}}},
                "Unknown LifeSmart HVAC mode",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"hvac_modes": {"io_field": "P1", "modes": {True: "heat"}}},
                "Invalid raw mode value",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"hvac_modes": {"io_field": "P1"}},
                "modes must be a mapping",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"fan_modes": {"io_field": "P1", "modes": {1: "turbo"}}},
                "Unknown LifeSmart fan mode",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"temperature": {"target_io": "P1", "range": [30, 10]}},
                "min < max",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"temperature": {"target_io": "P1", "range": [True, 30]}},
                "must be numeric",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"temperature": {"target_io": "P1"}},
                "range",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {"temperature": {"current_io": "P1", "precision": 0.25}},
                "precision",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {
                    "power_mode": "heat",
                    "hvac_modes": {"io_field": "P1", "modes": {1: "heat"}},
                },
                "both power_mode and hvac_modes",
            ),
            (
                {"P1": {"processor_type": "direct_value"}},
                {
                    "fan_modes": {
                        "io_field": "P1",
                        "modes": {1: "low"},
                        "requires_preset": "manual",
                    }
                },
                "Unknown LifeSmart preset mode",
            ),
        ],
        ids=[
            "empty",
            "missing_processor",
            "unknown_hvac_mode",
            "bool_mode_key",
            "modes_not_mapping",
            "unknown_fan_mode",
            "reversed_range",
            "bool_range",
            "missing_range",
            "bad_precision",
            "power_mode_with_hvac_modes",
            "unknown_required_preset",
        ],
    )
    def test_invalid_configs_raise_value_error(
        self, platform_ios, climate_config, message
    ):
        with pytest.raises(ValueError, match=message):
            build_climate_description(platform_ios, None, climate_config)

    def test_fan_selector_is_hidden_when_it_cannot_be_sent(self):
        platform_ios = {"P1": {"processor_type": "direct_value"}}
        config = {"fan_modes": {"io_field": "P1", "modes": {1: "low"}}}

        description = build_climate_description(platform_ios, None, config)

        assert description.fan_modes == (FAN_LOW,)
        assert description.fan_command is None
        assert not description.supported_features & ClimateEntityFeature.FAN_MODE

    def test_model_without_cfg_mode_gating_has_no_cfg_io(self):
        description = _description_for(_factory("SL_CP_AIR"))

        assert description.cfg_io is None
        assert (description.cfg_bit_shift, description.cfg_bit_mask) == (0, 0)
        assert description.cfg_hvac_modes == {}
        assert description.cfg_fan_modes == {}

    @pytest.mark.parametrize(
        ("gating", "message"),
        [
            ([], "cfg_mode_gating must be a mapping"),
            ({**_GATING_CONFIG, "io_field": ""}, "io_field must be a string"),
            ({**_GATING_CONFIG, "bit_shift": True}, "bit_shift must be int >= 0"),
            ({**_GATING_CONFIG, "bit_shift": -1}, "bit_shift must be int >= 0"),
            ({**_GATING_CONFIG, "bit_mask": 0}, "bit_mask must be int > 0"),
            ({**_GATING_CONFIG, "modes": {}}, "modes must be a mapping"),
            (_gating_modes({"0": {"hvac_modes": [], "fan_modes": []}}), "Invalid"),
            (_gating_codes([9], []), "hvac_modes has unknown code"),
            (_gating_codes([], [9]), "fan_modes has unknown code"),
            (_gating_codes([True], []), "hvac_modes has unknown code"),
            (_gating_codes(1, []), "hvac_modes must be a list"),
            (
                _gating_modes(
                    {0: {"hvac_modes": [1], "fan_modes": [], "power_mode": "heat"}}
                ),
                "both power_mode and",
            ),
        ],
        ids=[
            "not_mapping",
            "empty_io_field",
            "bool_bit_shift",
            "negative_bit_shift",
            "zero_bit_mask",
            "empty_modes",
            "str_cfg_key",
            "unknown_hvac_code",
            "unknown_fan_code",
            "bool_hvac_code",
            "codes_not_list",
            "power_mode_with_codes",
        ],
    )
    def test_invalid_cfg_mode_gating_raises_value_error(self, gating, message):
        config = {**_GATING_BASE_CONFIG, "cfg_mode_gating": gating}

        with pytest.raises(ValueError, match=message):
            build_climate_description(_GATING_IOS, None, config)

    def test_cfg_io_is_included_from_sensor_platform(self):
        config = {**_GATING_BASE_CONFIG, "cfg_mode_gating": _GATING_CONFIG}
        sensor_ios = {"P2": {"processor_type": "direct_value"}}

        without = build_climate_description(_GATING_IOS, None, config)
        included = build_climate_description(_GATING_IOS, sensor_ios, config)

        assert "P2" not in without.ios
        assert "P2" in included.ios
        assert included.cfg_hvac_modes == {0: (1,), 1: ()}
        assert included.cfg_fan_modes == {0: (15,), 1: ()}


# ==================== 状态解析（直接构造实体） ====================


class TestClimateStateDecoding:
    """状态解析规则，不需要 hass。"""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (None, None),
            ({"v": 22.25, "val": 199}, 22.25),
            ({"val": 215}, 21.5),
            ({"val": "215"}, 21.5),
            ({"val": 0xFFE7}, -2.5),
            ({"type": 0x08, "val": 235}, 23.5),
            ({"type": 0x88, "val": 250}, 25.0),
            ({"type": 0x08, "val": 0xFFE7}, -2.5),
            ({"type": 0x02, "val": 0x41C80000}, 25.0),
            ({"type": 0x1E, "val": 100}, None),
            ({"type": True, "val": 215}, 21.5),
            ({"type": 0x08, "val": True}, None),
            ({"v": 0, "val": 100}, 0.0),
            ({"v": True}, None),
            ({"val": True}, None),
            ({"v": "bad"}, None),
            ({"val": "bad"}, None),
            ({}, None),
        ],
        ids=[
            "no_io",
            "v_first",
            "val_div_10",
            "val_string",
            "val_signed_without_type",
            "fixed_type_0x08",
            "fixed_type_0x88",
            "fixed_type_signed_16_bit",
            "float32_type",
            "invalid_type_0x1e",
            "bool_type_falls_back",
            "bool_val_with_fixed_type",
            "v_zero",
            "v_bool",
            "val_bool",
            "v_bad",
            "val_bad",
            "empty",
        ],
    )
    def test_read_temperature(self, raw, expected):
        assert LifeSmartClimate._read_temperature(raw) == expected

    @pytest.mark.parametrize(
        ("raw_val", "expected"),
        [
            (-1, None),
            (0, FAN_OFF),
            (1, FAN_LOW),
            (29, FAN_LOW),
            (30, FAN_MEDIUM),
            (64, FAN_MEDIUM),
            (65, FAN_HIGH),
            (99, FAN_HIGH),
            (100, None),
            (101, FAN_AUTO),
            (102, None),
        ],
    )
    def test_fan_ranges_follow_spec_p73(self, raw_val, expected):
        """规格书第 73 页：0 停止、101 自动，100 与大于 101 没有定义。"""
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        assert climate._decode_fan_mode(raw_val) == expected

    @pytest.mark.parametrize(
        ("raw_val", "expected"),
        [
            (0, FAN_LOW),
            (29, FAN_LOW),
            (64, FAN_MEDIUM),
            (65, FAN_HIGH),
            (100, FAN_HIGH),
        ],
    )
    def test_fan_range_without_off_or_auto(self, raw_val, expected):
        """规格书第 54、58 页：没有 Stop 与 Auto 的区间型风速，val 小于 30（含 0）为
        低档，不小于 65 为高档。"""
        climate, _ = _unit_climate(_factory("V_AIR_P"))

        assert climate._decode_fan_mode(raw_val) == expected

    def test_fan_range_above_99_without_auto_is_high(self):
        climate, _ = _unit_climate(_factory("V_AIR_P"))

        assert climate._decode_fan_mode(101) == FAN_HIGH

    def test_nature_state_from_factory_data(self):
        """SL_NATURE 工厂数据：开机、P7=3 制冷、P9=45 目标风速中档。"""
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        assert climate.hvac_mode == HVACMode.COOL
        assert climate.fan_mode == FAN_MEDIUM
        assert _current_temp(climate) == 22.5
        assert _target_temp(climate) == 24.0
        assert climate.hvac_modes[0] == HVACMode.OFF
        assert (climate.min_temp, climate.max_temp) == (5.0, 35.0)

    def test_cp_dn_state_reads_bit_31(self):
        climate, _ = _unit_climate(_factory("SL_CP_DN"))
        assert climate.hvac_mode == HVACMode.AUTO
        assert _current_temp(climate) == 21.5
        assert _target_temp(climate) == 23.0

        climate._update_from_push("P1", {"type": CMD_TYPE_ON, "val": 1})
        assert climate.hvac_mode == HVACMode.HEAT

    def test_cp_air_state_reads_bit_fields(self):
        climate, _ = _unit_climate(_factory("SL_CP_AIR"))
        assert climate.hvac_mode == HVACMode.HEAT
        assert climate.fan_mode == FAN_LOW
        assert _target_temp(climate) is None
        assert _current_temp(climate) == 23.5

        climate._update_from_push(
            "P1", {"type": CMD_TYPE_ON, "val": (3 << 15) | (2 << 13)}
        )
        assert climate.hvac_mode == HVACMode.FAN_ONLY
        assert climate.fan_mode == FAN_HIGH

        climate._update_from_push("P1", {"type": CMD_TYPE_ON, "val": 3 << 13})
        assert climate.hvac_mode is None

    def test_fcu_state(self):
        climate, _ = _unit_climate(_fcu())

        assert climate.hvac_mode == HVACMode.COOL
        assert climate.fan_mode == FAN_MEDIUM
        assert _current_temp(climate) == 20.5
        assert _target_temp(climate) == 23.5

    def test_acipm_state_is_fresh_air(self):
        climate, _ = _unit_climate(_acipm())

        assert climate.hvac_mode == HVACMode.FAN_ONLY
        assert climate.preset_mode == "manual"
        assert climate.fan_mode == FAN_MEDIUM
        assert _current_temp(climate) is None
        assert _target_temp(climate) is None

    def test_power_off_and_unknown_power(self):
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        climate._update_from_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        assert climate.hvac_mode == HVACMode.OFF

        climate._update_from_push("P1", {"val": 1})
        assert climate.hvac_mode is None

        climate._update_from_device({DEVICE_DATA_KEY: {}})
        assert climate.hvac_mode is None
        assert climate.fan_mode is None
        assert _current_temp(climate) is None
        assert _target_temp(climate) is None

    def test_unmapped_or_missing_mode_is_unknown(self):
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        climate._update_from_push("P7", {"val": 99})
        assert climate.hvac_mode is None

        climate._update_from_device({DEVICE_DATA_KEY: {"P1": dict(_ON)}})
        assert climate.hvac_mode is None

    def test_fan_mode_only_reads_the_target_io(self):
        """规格书第 73、75 页：P9 是目标风速，P10 是只读的当前风速。"""
        data = {
            "P1": dict(_ON),
            "P7": {"val": 3},
            "P9": {"val": 75},
            "P10": {"val": 15},
        }
        climate, _ = _unit_climate(_inline("SL_FCU", data))

        assert climate.fan_mode == FAN_HIGH

    def test_no_climate_config_state(self):
        climate, _ = _unit_climate(
            _inline("SL_FCU", {"P1": dict(_ON)}),
            description=build_climate_description(_POWER_ONLY_IOS),
        )
        assert climate.hvac_mode is None
        assert climate.hvac_modes == [HVACMode.OFF]
        assert climate.supported_features == (
            ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        )

        climate._update_from_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        assert climate.hvac_mode == HVACMode.OFF


# ==================== 命令（直接构造实体） ====================


class TestClimateCommands:
    """命令按描述里的 IO 下发，成功后才更新状态，不需要 hass。"""

    @pytest.mark.asyncio
    async def test_turn_on_and_off(self):
        device = _factory("SL_NATURE")
        climate, client = _unit_climate(device)

        await climate.async_turn_off()
        client.async_send_single_command.assert_awaited_with(
            device["agt"], device["me"], "P1", CMD_TYPE_OFF, 0
        )
        assert climate.hvac_mode == HVACMode.OFF

        await climate.async_turn_on()
        client.async_send_single_command.assert_awaited_with(
            device["agt"], device["me"], "P1", CMD_TYPE_ON, 1
        )
        assert climate.hvac_mode == HVACMode.COOL
        assert climate.async_write_ha_state.call_count == 2

    @pytest.mark.asyncio
    async def test_nature_set_hvac_mode_sends_power_then_mode(self):
        device = _gated("SL_NATURE", 3)
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.HEAT)
        await climate.async_set_preset_mode("floor_heating")
        await climate.async_set_hvac_mode(HVACMode.HEAT)
        await climate.async_set_hvac_mode(HVACMode.HEAT_COOL)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 4),
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 7),
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 7),
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 8),
        ]
        assert climate.hvac_mode == HVACMode.HEAT_COOL
        assert climate.preset_mode is None

    @pytest.mark.asyncio
    async def test_set_hvac_mode_off_turns_off(self):
        device = _factory("SL_NATURE")
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.OFF)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_OFF, 0)
        ]
        assert climate.hvac_mode == HVACMode.OFF

    @pytest.mark.asyncio
    async def test_nature_set_fan_mode_and_temperature(self):
        device = _factory("SL_NATURE")
        climate, client = _unit_climate(device)

        await climate.async_set_fan_mode(FAN_HIGH)
        await climate.async_set_fan_mode(FAN_AUTO)
        await climate.async_set_fan_mode(FAN_OFF)
        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 22.0})

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P9", CMD_TYPE_SET_CONFIG, 75),
            _sent(device, "P9", CMD_TYPE_SET_CONFIG, 101),
            _sent(device, "P9", CMD_TYPE_SET_CONFIG, 0),
            _sent(device, "P8", CMD_TYPE_SET_TEMP_DECIMAL, 220),
        ]
        assert _target_temp(climate) == 22.0

    @pytest.mark.parametrize(
        ("requested", "sent"), [(99, 350), (1, 50), (22.55, 226)]
    )
    @pytest.mark.asyncio
    async def test_set_temperature_is_clamped_to_range(self, requested, sent):
        device = _factory("SL_NATURE")
        climate, client = _unit_climate(device)

        await climate.async_set_temperature(**{ATTR_TEMPERATURE: requested})

        client.async_send_single_command.assert_awaited_once_with(
            device["agt"], device["me"], "P8", CMD_TYPE_SET_TEMP_DECIMAL, sent
        )

    @pytest.mark.asyncio
    async def test_set_temperature_without_value_does_nothing(self):
        climate, client = _unit_climate(_factory("SL_NATURE"))

        await climate.async_set_temperature()

        client.async_send_single_command.assert_not_awaited()
        climate.async_write_ha_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_cp_dn_mode_write_keeps_other_bits(self):
        """规格书第 55-56 页：type 保持当前值，val 只改位 31，位 0 的背光等其余位保持；
        开机状态在 type 最低位，已开机时不再先发开机。"""
        device = _cp_dn()
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.HEAT)
        await climate.async_set_hvac_mode(HVACMode.AUTO)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", 0xFF, 1),
            _sent(device, "P1", 0xFF, (1 << 31) | 1),
        ]
        assert climate.hvac_mode == HVACMode.AUTO

    @pytest.mark.asyncio
    async def test_cp_dn_set_temperature_uses_p3(self):
        """规格书第 55 页：P3 的 type 保持当前值。"""
        device = _cp_dn()
        climate, client = _unit_climate(device)

        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 25.5})

        client.async_send_single_command.assert_awaited_once_with(
            device["agt"], device["me"], "P3", 0x88, 255
        )

    @pytest.mark.asyncio
    async def test_cp_air_mode_and_fan_writes_keep_other_bits(self):
        """规格书第 57 页：模式占位 13-14、风速占位 15-16，各自写入不动对方，type 保持
        当前值。"""
        device = _cp_air()
        climate, client = _unit_climate(device)

        await climate.async_set_fan_mode(FAN_HIGH)
        await climate.async_set_hvac_mode(HVACMode.COOL)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", 0xE1, (3 << 15) | (1 << 13)),
            _sent(device, "P1", 0xE1, 3 << 15),
        ]
        assert climate.hvac_mode == HVACMode.COOL
        assert climate.fan_mode == FAN_HIGH

    @pytest.mark.asyncio
    async def test_cp_air_has_no_auto_mode(self):
        climate, client = _unit_climate(_factory("SL_CP_AIR"))

        with pytest.raises(ServiceValidationError) as exc_info:
            await climate.async_set_hvac_mode(HVACMode.AUTO)

        assert exc_info.value.translation_key == "command_not_supported"
        client.async_send_single_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_fcu_commands_use_int_command_types(self):
        device = _fcu()
        climate, client = _unit_climate(device)

        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 23.5})
        await climate.async_set_fan_mode(FAN_MEDIUM)
        await climate.async_set_hvac_mode(HVACMode.HEAT)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P8", 0x89, 235),
            _sent(device, "P9", 0xCF, 45),
            _sent(device, "P1", 0x81, 1),
            _sent(device, "P7", 0xCF, 4),
        ]

    @pytest.mark.asyncio
    async def test_acipm_mode_and_fan_commands(self):
        """规格书第 54-55 页：通风只发开机；工作模式改 P1 的位 13-14；风速只在手动模式
        下设置有效，其他模式下命令照发但不更新状态，警告只记一次。"""
        device = _acipm()
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.FAN_ONLY)
        await climate.async_set_fan_mode(FAN_HIGH)
        await climate.async_set_preset_mode("timer")
        with patch("custom_components.lifesmart_iot.climate._LOGGER.warning") as warning:
            await climate.async_set_fan_mode(FAN_LOW)
            await climate.async_set_fan_mode(FAN_LOW)

        warning.assert_called_once()
        assert climate.fan_mode == FAN_HIGH
        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P2", 0xA1, 3),
            _sent(device, "P1", CMD_TYPE_ON, 3 << 13),
            _sent(device, "P2", 0xA1, 1),
            _sent(device, "P2", 0xA1, 1),
        ]
        with pytest.raises(ServiceValidationError):
            await climate.async_set_hvac_mode(HVACMode.COOL)
        with pytest.raises(ServiceValidationError):
            await climate.async_set_temperature(**{ATTR_TEMPERATURE: 22})

    @pytest.mark.asyncio
    async def test_v_air_p_commands(self):
        """规格书第 54 页：开机固定 0x81；工厂数据没有 type，用同页写明的数值。"""
        device = _factory("V_AIR_P")
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.COOL)
        await climate.async_set_fan_mode(FAN_HIGH)
        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 22.0})

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "O", CMD_TYPE_ON, 1),
            _sent(device, "MODE", CMD_TYPE_SET_CONFIG, 3),
            _sent(device, "F", CMD_TYPE_SET_CONFIG, 75),
            _sent(device, "tT", CMD_TYPE_SET_TEMP_DECIMAL, 220),
        ]

    @pytest.mark.asyncio
    async def test_v_air_p_power_command_is_never_derived_from_state(self):
        """关机状态（type 0x80）下开机仍发 0x81；开机后 MODE 用自己的当前 type。"""
        device = _factory(
            "V_AIR_P",
            {"O": {"type": 0x80, "val": 0}, "MODE": {"type": 0xCC, "val": 3}},
        )
        climate, client = _unit_climate(device)

        await climate.async_turn_on()
        await climate.async_set_hvac_mode(HVACMode.HEAT)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "O", CMD_TYPE_ON, 1),
            _sent(device, "O", CMD_TYPE_ON, 1),
            _sent(device, "MODE", 0xCC, 4),
        ]
        assert climate.hvac_mode == HVACMode.HEAT

    @pytest.mark.asyncio
    async def test_mode_change_while_off_keeps_the_power_bit(self):
        """规格书第 56 页：关机时先开机，配置命令的 type 最低位随之为 1。"""
        device = _cp_dn(p1_type=0xFE)
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.HEAT)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P1", 0xFF, 1),
        ]
        assert climate.hvac_mode == HVACMode.HEAT

    @pytest.mark.asyncio
    async def test_assumed_power_type_is_not_used_for_config(self):
        """设备没有上报过 P1 的 type：开机后显示开机，但配置命令仍不能下发；设备上报
        之后才可以。"""
        device = _factory("SL_CP_DN", {"P1": {"val": 5}})
        climate, client = _unit_climate(device)

        await climate.async_turn_on()
        assert climate.hvac_mode == HVACMode.HEAT
        with pytest.raises(ServiceValidationError) as exc_info:
            await climate.async_set_hvac_mode(HVACMode.AUTO)
        assert exc_info.value.translation_key == "io_state_unknown"
        assert client.async_send_single_command.await_count == 1

        climate._update_from_push("P1", {"type": 0xFF, "val": 5})
        await climate.async_set_hvac_mode(HVACMode.AUTO)

        assert client.async_send_single_command.await_args_list[1:] == [
            _sent(device, "P1", 0xFF, (1 << 31) | 5)
        ]

    @pytest.mark.asyncio
    async def test_set_temperature_checks_mode_before_sending(self):
        """温度与模式一起设置：模式不可选时，温度也不下发。"""
        device = _cp_dn()
        climate, client = _unit_climate(device)

        with pytest.raises(ServiceValidationError):
            await climate.async_set_temperature(
                **{ATTR_TEMPERATURE: 22.0, ATTR_HVAC_MODE: HVACMode.COOL}
            )
        client.async_send_single_command.assert_not_awaited()

        await climate.async_set_temperature(
            **{ATTR_TEMPERATURE: 22.0, ATTR_HVAC_MODE: HVACMode.HEAT}
        )
        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", 0xFF, 1),
            _sent(device, "P3", 0x88, 220),
        ]

    @pytest.mark.asyncio
    async def test_no_climate_config_rejects_undefined_commands(self):
        device = _inline("SL_FCU", {"P1": dict(_ON)})
        climate, client = _unit_climate(
            device, description=build_climate_description(_POWER_ONLY_IOS)
        )

        with pytest.raises(ServiceValidationError):
            await climate.async_set_hvac_mode(HVACMode.HEAT)
        with pytest.raises(ServiceValidationError):
            await climate.async_set_fan_mode(FAN_LOW)
        with pytest.raises(ServiceValidationError):
            await climate.async_set_temperature(**{ATTR_TEMPERATURE: 20})
        client.async_send_single_command.assert_not_awaited()

        await climate.async_turn_off()
        client.async_send_single_command.assert_awaited_once_with(
            device["agt"], device["me"], "P1", CMD_TYPE_OFF, 0
        )

    @pytest.mark.asyncio
    async def test_failed_commands_leave_state_unchanged(self):
        device = _factory("SL_NATURE")
        climate, _ = _unit_climate(device, _client(return_code=5))

        actions = (
            climate.async_turn_off(),
            climate.async_set_hvac_mode(HVACMode.HEAT),
            climate.async_set_fan_mode(FAN_HIGH),
            climate.async_set_temperature(**{ATTR_TEMPERATURE: 30}),
        )
        for action in actions:
            with pytest.raises(HomeAssistantError):
                await action

        assert climate.hvac_mode == HVACMode.COOL
        assert climate.fan_mode == FAN_MEDIUM
        assert _target_temp(climate) == 24.0
        climate.async_write_ha_state.assert_not_called()


# ==================== P6 配置限定模式与风速 ====================

_FULL_FANS = [FAN_OFF, FAN_LOW, FAN_MEDIUM, FAN_HIGH, FAN_AUTO]
# 规格书第 73-74 页（SL_NATURE）、第 75-76 页（SL_FCU）：P6 的 (val>>6)&0x7 对应的
# (可选 hvac_modes, 可选 fan_modes)；0 与 2 的 P7 不支持 MODE（开机为通风、制热，与
# main 一致），2 的 P9 不支持 tF，
# 5 的 P7 为 Fan 与 DN（7 映射为 heat），SL_NATURE 的 6 的 P9 只有 Low 与 Stop。
_GATING = {
    0: ([HVACMode.OFF, HVACMode.FAN_ONLY], _FULL_FANS),
    1: (
        [HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.COOL, HVACMode.HEAT],
        _FULL_FANS,
    ),
    2: ([HVACMode.OFF, HVACMode.HEAT], []),
    3: (
        [
            HVACMode.OFF,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.HEAT_COOL,
        ],
        _FULL_FANS,
    ),
    4: (
        [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
        ],
        _FULL_FANS,
    ),
    5: ([HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.HEAT], _FULL_FANS),
    6: (
        [HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.COOL, HVACMode.HEAT],
        [FAN_OFF, FAN_LOW],
    ),
}
# 各 cfg 下的可选预设；只有一种制热时不出现预设。
_GATING_PRESETS = {
    3: ["heating", "floor_heating"],
    4: ["heating", "floor_heating"],
}
_GATING_CASES = [("SL_NATURE", cfg) for cfg in range(7)] + [
    ("SL_FCU", cfg) for cfg in range(6)
]
_GATING_IDS = [f"{devtype.lower()}-cfg-{cfg}" for devtype, cfg in _GATING_CASES]
_BASE_FEATURES = (
    ClimateEntityFeature.TURN_ON
    | ClimateEntityFeature.TURN_OFF
    | ClimateEntityFeature.TARGET_TEMPERATURE
)


def _mode_cmd(devtype: str) -> int:
    """P7 与 P9 的命令类型：SL_NATURE 为 0xCE，SL_FCU 为 0xCF。"""
    return CMD_TYPE_SET_CONFIG if devtype == "SL_NATURE" else CMD_TYPE_SET_VAL


class TestClimateCfgModeGating:
    """P6 的 CFG 位段限定 hvac_modes、fan_modes 与风速功能位，不需要 hass。"""

    @pytest.mark.parametrize(("devtype", "cfg"), _GATING_CASES, ids=_GATING_IDS)
    def test_tables_follow_p6_config(self, devtype, cfg):
        climate, _ = _unit_climate(_gated(devtype, cfg))
        hvac_modes, fan_modes = _GATING[cfg]

        assert climate.hvac_modes == hvac_modes
        assert climate.fan_modes == fan_modes
        assert climate.preset_modes == _GATING_PRESETS.get(cfg)
        expected = _BASE_FEATURES
        if fan_modes:
            expected |= ClimateEntityFeature.FAN_MODE
        if cfg in _GATING_PRESETS:
            expected |= ClimateEntityFeature.PRESET_MODE
        assert climate.supported_features == expected

    @pytest.mark.parametrize("devtype", ["SL_NATURE", "SL_FCU"])
    @pytest.mark.parametrize("cfg", [None, 7], ids=["p6-missing", "cfg-7-unknown"])
    def test_missing_or_unknown_p6_exposes_full_tables(self, devtype, cfg):
        device = _gated(devtype, cfg)
        climate, _ = _unit_climate(device)
        description = _description_for(device)

        assert climate.hvac_modes == list(description.hvac_modes)
        assert climate.preset_modes == _GATING_PRESETS[3]
        assert climate.fan_modes == _FULL_FANS
        assert climate.supported_features == description.supported_features
        assert climate.supported_features & ClimateEntityFeature.FAN_MODE

    @pytest.mark.parametrize("devtype", ["SL_NATURE", "SL_FCU"])
    def test_push_updates_tables_and_features(self, devtype):
        device = _gated(devtype, 1)
        climate, _ = _unit_climate(device)
        assert climate.fan_mode == FAN_MEDIUM

        climate._update_from_push("P6", {"val": 2 << 6})
        assert climate.hvac_modes == [HVACMode.OFF, HVACMode.HEAT]
        assert climate.fan_modes == []
        assert not climate.supported_features & ClimateEntityFeature.FAN_MODE
        assert climate.hvac_mode == HVACMode.HEAT
        # 没有可选风速时属性随功能位隐藏，读到的仍是设备的目标风速
        assert climate.fan_mode == FAN_MEDIUM

        climate._update_from_push("P6", {"val": 3 << 6})
        assert climate.hvac_modes == _GATING[3][0]
        assert climate.supported_features & ClimateEntityFeature.FAN_MODE
        assert climate.hvac_mode == HVACMode.COOL
        assert climate.fan_mode == FAN_MEDIUM

        climate._update_from_device({DEVICE_DATA_KEY: {"P1": dict(_ON)}})
        assert climate.hvac_modes == list(_description_for(device).hvac_modes)
        assert climate.fan_modes == _FULL_FANS
        assert climate.supported_features & ClimateEntityFeature.FAN_MODE

    @pytest.mark.parametrize("devtype", ["SL_NATURE", "SL_FCU"])
    @pytest.mark.parametrize("cfg", [1, 3, 4, 5])
    def test_reported_mode_is_shown_even_when_not_selectable(self, devtype, cfg):
        """规格书第 72、75 页定义的 P7 码都能解析，P6 只限制可选项；没有定义的码为
        未知。"""
        climate, _ = _unit_climate(_gated(devtype, cfg))
        expected = {
            1: HVACMode.AUTO,
            2: HVACMode.FAN_ONLY,
            3: HVACMode.COOL,
            4: HVACMode.HEAT,
            7: HVACMode.HEAT,
            8: HVACMode.HEAT_COOL,
            5: None,
            6: None,
        }

        for code, mode in expected.items():
            climate._update_from_push("P7", {"val": code})
            assert climate.hvac_mode == mode, code
            assert climate.hvac_modes == _GATING[cfg][0]

    @pytest.mark.parametrize("devtype", ["SL_NATURE", "SL_FCU"])
    def test_target_fan_outside_the_allowed_speeds_is_still_shown(self, devtype):
        """P6 只限制可选风速（p74：P6 为 2 时没有可选项，SL_NATURE 的 P6 为 6 时只有
        Stop 与 Low）；设备的目标风速按完整风速表显示。"""
        climate, _ = _unit_climate(_gated(devtype, 1))

        climate._update_from_push("P9", {"val": 45})
        assert climate.fan_mode == FAN_MEDIUM
        climate._update_from_push("P6", {"val": 2 << 6})
        assert climate.fan_modes == []
        assert climate.fan_mode == FAN_MEDIUM
        climate._update_from_push("P6", {"val": 4 << 6})
        assert climate.fan_mode == FAN_MEDIUM

        if devtype == "SL_NATURE":
            climate._update_from_push("P6", {"val": 6 << 6})
            assert climate.fan_modes == [FAN_OFF, FAN_LOW]
            for val, speed in ((45, FAN_MEDIUM), (75, FAN_HIGH), (101, FAN_AUTO)):
                climate._update_from_push("P9", {"val": val})
                assert climate.fan_mode == speed, val
            climate._update_from_push("P9", {"val": 0})
            assert climate.fan_mode == FAN_OFF

    @pytest.mark.parametrize(
        ("devtype", "cfg", "mode", "sent_val"),
        [
            ("SL_NATURE", 5, HVACMode.HEAT, 7),
            ("SL_NATURE", 5, HVACMode.FAN_ONLY, 2),
            ("SL_NATURE", 3, HVACMode.HEAT, 4),
            ("SL_NATURE", 4, HVACMode.AUTO, 1),
            ("SL_NATURE", 3, HVACMode.HEAT_COOL, 8),
            ("SL_FCU", 3, HVACMode.HEAT_COOL, 8),
            ("SL_FCU", 5, HVACMode.HEAT, 7),
            ("SL_FCU", 3, HVACMode.HEAT, 4),
            ("SL_FCU", 4, HVACMode.HEAT, 4),
        ],
        ids=[
            "nature-5-heat-7",
            "nature-5-fan-only-2",
            "nature-3-heat-4",
            "nature-4-auto-1",
            "nature-3-heat-cool-8",
            "fcu-3-heat-cool-8",
            "fcu-5-heat-7",
            "fcu-3-heat-4",
            "fcu-4-heat-4",
        ],
    )
    @pytest.mark.asyncio
    async def test_set_hvac_mode_uses_the_active_reverse_map(
        self, devtype, cfg, mode, sent_val
    ):
        """cfg 为 5 时 7 是唯一的制热码；cfg 为 3、4 时制热仍取先出现的 4。"""
        device = _gated(devtype, cfg)
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(mode)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P7", _mode_cmd(devtype), sent_val),
        ]

    @pytest.mark.parametrize(
        ("devtype", "cfg", "mode"),
        [
            ("SL_NATURE", 0, HVACMode.COOL),
            ("SL_NATURE", 1, HVACMode.HEAT_COOL),
            ("SL_NATURE", 1, HVACMode.AUTO),
            ("SL_NATURE", 2, HVACMode.FAN_ONLY),
            ("SL_NATURE", 4, HVACMode.HEAT_COOL),
            ("SL_NATURE", 3, HVACMode.AUTO),
            ("SL_NATURE", 5, HVACMode.COOL),
            ("SL_NATURE", 5, HVACMode.HEAT_COOL),
            ("SL_NATURE", 6, HVACMode.HEAT_COOL),
            ("SL_FCU", 0, HVACMode.HEAT),
            ("SL_FCU", 1, HVACMode.HEAT_COOL),
            ("SL_FCU", 2, HVACMode.COOL),
            ("SL_FCU", 3, HVACMode.AUTO),
            ("SL_FCU", 5, HVACMode.COOL),
            ("SL_FCU", 5, HVACMode.HEAT_COOL),
        ],
    )
    @pytest.mark.asyncio
    async def test_set_hvac_mode_outside_p6_options_is_rejected(
        self, devtype, cfg, mode
    ):
        climate, client = _unit_climate(_gated(devtype, cfg))

        with pytest.raises(ServiceValidationError) as exc_info:
            await climate.async_set_hvac_mode(mode)

        assert exc_info.value.translation_key == "command_not_supported"
        client.async_send_single_command.assert_not_awaited()

    @pytest.mark.parametrize(
        ("devtype", "cfg", "fan_mode"),
        [
            ("SL_NATURE", 2, FAN_LOW),
            ("SL_NATURE", 2, FAN_OFF),
            ("SL_NATURE", 6, FAN_MEDIUM),
            ("SL_NATURE", 6, FAN_HIGH),
            ("SL_NATURE", 6, FAN_AUTO),
            ("SL_FCU", 2, FAN_HIGH),
            ("SL_FCU", 2, FAN_OFF),
        ],
    )
    @pytest.mark.asyncio
    async def test_set_fan_mode_outside_p6_options_is_rejected(
        self, devtype, cfg, fan_mode
    ):
        climate, client = _unit_climate(_gated(devtype, cfg))

        with pytest.raises(ServiceValidationError) as exc_info:
            await climate.async_set_fan_mode(fan_mode)

        assert exc_info.value.translation_key == "command_not_supported"
        client.async_send_single_command.assert_not_awaited()

    @pytest.mark.parametrize(
        ("devtype", "cfg", "fan_mode", "sent_val"),
        [
            ("SL_NATURE", 6, FAN_OFF, 0),
            ("SL_NATURE", 6, FAN_LOW, 15),
            ("SL_NATURE", 0, FAN_AUTO, 101),
            ("SL_FCU", 4, FAN_OFF, 0),
            ("SL_FCU", 5, FAN_AUTO, 101),
        ],
    )
    @pytest.mark.asyncio
    async def test_set_fan_mode_sends_the_stop_and_speed_values(
        self, devtype, cfg, fan_mode, sent_val
    ):
        """规格书第 73、75 页：停止下发 0，低档 15，自动 101；命令类型随设备。"""
        device = _gated(devtype, cfg)
        climate, client = _unit_climate(device)

        await climate.async_set_fan_mode(fan_mode)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P9", _mode_cmd(devtype), sent_val)
        ]

    @pytest.mark.parametrize("devtype", ["SL_NATURE", "SL_FCU"])
    @pytest.mark.asyncio
    async def test_fan_off_is_reported_from_the_target_io(self, devtype):
        climate, _ = _unit_climate(_gated(devtype, 1))

        await climate.async_set_fan_mode(FAN_OFF)

        assert climate.fan_mode == FAN_OFF

    @pytest.mark.asyncio
    async def test_a_p6_push_changes_what_can_be_set(self):
        device = _gated("SL_NATURE", 1)
        climate, client = _unit_climate(device)
        with pytest.raises(ServiceValidationError):
            await climate.async_set_preset_mode("floor_heating")

        climate._update_from_push("P6", {"val": 3 << 6})
        await climate.async_set_preset_mode("floor_heating")
        climate._update_from_push("P6", {"val": 6 << 6})
        with pytest.raises(ServiceValidationError):
            await climate.async_set_fan_mode(FAN_MEDIUM)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 7),
        ]


# ==================== 真实 setup 的集成合同 ====================


class TestClimateIntegrationContracts:
    """climate 平台经真实 async_setup_entry 加载后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_one_device_level_entity_per_climate_device(
        self, hass: HomeAssistant
    ):
        devices = [
            _factory("SL_NATURE"),
            _factory("SL_CP_DN"),
            _factory("SL_CP_AIR"),
            _factory("V_AIR_P"),
        ]

        async with _loaded_entry(hass, devices):
            registry = er.async_get(hass)
            for device in devices:
                entity_id = _entity_id(hass, device)
                assert entity_id is not None
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name is None
                state = hass.states.get(entity_id)
                assert state.name == device["name"]

            climate_ids = {
                entry.unique_id
                for entry in registry.entities.values()
                if entry.domain == CLIMATE_DOMAIN
            }
            assert len(climate_ids) == 4

    @pytest.mark.asyncio
    async def test_nature_switch_mode_creates_no_climate_entity(
        self, hass: HomeAssistant
    ):
        device = create_nature_switch_panel()

        async with _loaded_entry(hass, [device]):
            assert _entity_id(hass, device) is None

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """N5：设备注册表条目的厂商、三元组标识符、上级网关与固件版本。"""
        with_ver = _factory("SL_NATURE")
        no_ver = _factory("SL_CP_AIR")
        no_ver.pop("ver", None)

        async with _loaded_entry(
            hass, [with_ver, no_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            for device, sw_version in ((with_ver, with_ver["ver"]), (no_ver, None)):
                gateway_id = entry.runtime_data.gateway_device_id(device["agt"])
                assert gateway_id is not None
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_parallel_updates_and_initial_states(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；工厂设备的初始状态与功能位。"""
        assert climate_module.PARALLEL_UPDATES == 0
        nature, dn, air = (
            _factory("SL_NATURE"),
            _factory("SL_CP_DN"),
            _factory("SL_CP_AIR"),
        )
        full = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        no_fan = full & ~ClimateEntityFeature.FAN_MODE
        no_target = full & ~ClimateEntityFeature.TARGET_TEMPERATURE
        expected = (
            (nature, HVACMode.COOL, full, {"current_temperature": 22.5}),
            (dn, HVACMode.AUTO, no_fan, {"current_temperature": 21.5}),
            (
                air,
                HVACMode.HEAT,
                no_target,
                {"fan_mode": FAN_LOW, "current_temperature": 23.5},
            ),
        )

        async with _loaded_entry(hass, [nature, dn, air]):
            for device, mode, features, attrs in expected:
                state = hass.states.get(_entity_id(hass, device))
                assert state.state == mode
                assert state.attributes["supported_features"] == features
                for key, value in attrs.items():
                    assert state.attributes.get(key) == value

            nature_state = hass.states.get(_entity_id(hass, nature))
            assert nature_state.attributes["fan_mode"] == FAN_MEDIUM
            assert nature_state.attributes["temperature"] == 24.0
            air_state = hass.states.get(_entity_id(hass, air))
            assert "temperature" not in air_state.attributes
            assert HVACMode.AUTO not in air_state.attributes["hvac_modes"]

    @pytest.mark.asyncio
    async def test_services_send_real_client_arguments(self, hass: HomeAssistant):
        device = _factory("SL_NATURE")
        client = _client()

        async with _loaded_entry(hass, [device], client):
            entity_id = _entity_id(hass, device)
            cases = (
                (
                    SERVICE_SET_TEMPERATURE,
                    {ATTR_TEMPERATURE: 22.0},
                    [_sent(device, "P8", CMD_TYPE_SET_TEMP_DECIMAL, 220)],
                ),
                (
                    SERVICE_SET_HVAC_MODE,
                    {ATTR_HVAC_MODE: HVACMode.HEAT},
                    [
                        _sent(device, "P1", CMD_TYPE_ON, 1),
                        _sent(device, "P7", CMD_TYPE_SET_CONFIG, 4),
                    ],
                ),
                (
                    SERVICE_SET_FAN_MODE,
                    {ATTR_FAN_MODE: FAN_HIGH},
                    [_sent(device, "P9", CMD_TYPE_SET_CONFIG, 75)],
                ),
                (
                    SERVICE_TURN_OFF,
                    {},
                    [_sent(device, "P1", CMD_TYPE_OFF, 0)],
                ),
                (
                    SERVICE_TURN_ON,
                    {},
                    [_sent(device, "P1", CMD_TYPE_ON, 1)],
                ),
            )
            for service, data, expected in cases:
                client.async_send_single_command.reset_mock()
                await _call(hass, service, entity_id, **data)
                assert client.async_send_single_command.await_args_list == expected

            state = hass.states.get(entity_id)
            assert state.state == HVACMode.HEAT
            assert state.attributes["temperature"] == 22.0

    @pytest.mark.asyncio
    async def test_p6_push_gates_services_and_state_attributes(
        self, hass: HomeAssistant
    ):
        """P6 的推送改变 hvac_modes、fan_modes 与风速功能位，服务只接受当前可选项。"""
        device = _factory("SL_NATURE")
        client = _client()

        async with _loaded_entry(hass, [device], client):
            entity_id = _entity_id(hass, device)
            attributes = hass.states.get(entity_id).attributes
            assert attributes["hvac_modes"] == _GATING[1][0]
            assert attributes["fan_modes"] == _FULL_FANS
            with pytest.raises(ServiceValidationError):
                await _call(
                    hass,
                    SERVICE_SET_HVAC_MODE,
                    entity_id,
                    **{ATTR_HVAC_MODE: HVACMode.AUTO},
                )
            client.async_send_single_command.assert_not_awaited()

            await _push(hass, device, "P6", {"val": 4 << 6})
            attributes = hass.states.get(entity_id).attributes
            assert attributes["hvac_modes"] == _GATING[4][0]
            assert attributes["preset_modes"] == _GATING_PRESETS[4]
            await _call(
                hass,
                SERVICE_SET_HVAC_MODE,
                entity_id,
                **{ATTR_HVAC_MODE: HVACMode.AUTO},
            )
            assert client.async_send_single_command.await_args_list == [
                _sent(device, "P1", CMD_TYPE_ON, 1),
                _sent(device, "P7", CMD_TYPE_SET_CONFIG, 1),
            ]
            assert hass.states.get(entity_id).state == HVACMode.AUTO

            await _push(hass, device, "P6", {"val": 2 << 6})
            attributes = hass.states.get(entity_id).attributes
            assert attributes["hvac_modes"] == [HVACMode.OFF, HVACMode.HEAT]
            assert not attributes["supported_features"] & ClimateEntityFeature.FAN_MODE
            assert hass.states.get(entity_id).state == HVACMode.HEAT

    @pytest.mark.parametrize(
        ("error", "translation_key", "reauth", "placeholders"),
        [
            (5, "command_failed", False, {"code": "5"}),
            (LifeSmartAuthError("expired", 10005), "auth_error", True, None),
            (LifeSmartAPIError("boom", 10008), "api_error", False, None),
            (ConnectionResetError("lost"), "communication_error", False, None),
        ],
        ids=["command_failed", "auth_error", "api_error", "communication_error"],
    )
    @pytest.mark.asyncio
    async def test_command_error_mapping(
        self, hass: HomeAssistant, error, translation_key, reauth, placeholders
    ):
        """T2：命令错误按类型映射；失败时状态不变，仅凭据错误发起 reauth。"""
        device = _factory("SL_NATURE")
        client = _client()
        if isinstance(error, int):
            client.async_send_single_command.return_value = error
        else:
            client.async_send_single_command.side_effect = error

        async with _loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _entity_id(hass, device)
            before = hass.states.get(entity_id)
            assert before.state == HVACMode.COOL

            with pytest.raises(HomeAssistantError) as exc_info:
                await _call(hass, SERVICE_TURN_OFF, entity_id)

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)
            assert hass.states.get(entity_id).state == before.state

    @pytest.mark.asyncio
    async def test_missing_device_stays_unavailable_after_push(
        self, hass: HomeAssistant
    ):
        """T3：设备缺失致不可用；任一订阅 IO 的推送恢复可用，含传感器 IO 的当前温度。"""
        device = _factory("SL_CP_DN")

        async with _loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _entity_id(hass, device)
            assert hass.states.get(entity_id).attributes["current_temperature"] == 21.5

            table = current_table(hass)
            get_devices.return_value = []
            await _refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _push(hass, device, "P4", {"v": 19.0, "val": 190})
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            state = hass.states.get(entity_id)
            assert state.state == HVACMode.AUTO
            assert state.attributes["current_temperature"] == 19.0

            await _push(hass, device, "P1", {"type": CMD_TYPE_OFF, "val": 0})
            assert hass.states.get(entity_id).state == HVACMode.OFF

    @pytest.mark.asyncio
    async def test_missing_io_is_unknown_and_stays_available(
        self, hass: HomeAssistant
    ):
        """T3：设备数据里没有电源 IO 时实体照常创建，状态未知而非不可用。"""
        device = _factory("SL_CP_DN", {"P3": {"v": 23.0, "val": 230}})

        async with _loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _entity_id(hass, device)
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            with_io = copy.deepcopy(device)
            with_io["data"]["P1"] = dict(_ON)
            get_devices.return_value = [with_io]
            await _refresh(hass)
            assert hass.states.get(entity_id).state == HVACMode.HEAT

            get_devices.return_value = [device]
            await _refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN


def test_native_temperature_api_matches_ha_climate_entity(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """温控实体须与当前 HA ClimateEntity 的温度属性版本匹配且无 2027.11 弃用日志。"""
    assert _HAS_NATIVE_CLIMATE_TEMP == hasattr(ClimateEntity, "native_temperature_unit")

    ability = parse_ir_ac_ability(
        {
            "code_mode": "full",
            "ability": [
                {
                    "mode": 1,
                    "temperature": "16,17,18,19,20,21,22,23,24,25,26,27,28,29,30",
                    "wind": "0,1,2,3",
                    "swing": "0,1",
                }
            ],
        }
    )
    assert ability is not None
    entry = SimpleNamespace(
        entry_id="e1",
        runtime_data=SimpleNamespace(
            get_client=lambda: SimpleNamespace(),
            gateway_device_id=lambda _agt: None,
        ),
    )
    climate, _ = _unit_climate(_factory("SL_NATURE"))
    ir_climate = LifeSmartIRClimateEntity(
        entry,
        {
            "remote_id": "hub1_ai1",
            "hub_id": "hub1",
            "device_id": "0001",
            "ai": "ai1",
            "category": "ac",
            "brand": "gree",
            "_ability": ability,
            "_ac_state": {"power": 1, "mode": 1, "temp": 24, "wind": 1, "swing": 0},
        },
    )

    with caplog.at_level(logging.WARNING):
        climate._recompute_state()
        if _HAS_NATIVE_CLIMATE_TEMP:
            assert "_attr_native_temperature_unit" in vars(LifeSmartClimate)
            assert "_attr_temperature_unit" not in vars(LifeSmartClimate)
            assert "_attr_native_temperature_unit" in vars(LifeSmartIRClimateEntity)
            assert "_attr_temperature_unit" not in vars(LifeSmartIRClimateEntity)
            assert "native_target_temperature" in vars(LifeSmartIRClimateEntity)
            assert "target_temperature" not in vars(LifeSmartIRClimateEntity)
            assert climate.native_temperature_unit == UnitOfTemperature.CELSIUS
            assert climate.native_current_temperature == 22.5
            assert climate.native_target_temperature == 24.0
            assert ir_climate.native_temperature_unit == UnitOfTemperature.CELSIUS
            assert ir_climate.native_target_temperature == 24.0
        else:
            assert "_attr_temperature_unit" in vars(LifeSmartClimate)
            assert "_attr_temperature_unit" in vars(LifeSmartIRClimateEntity)
            assert "target_temperature" in vars(LifeSmartIRClimateEntity)
            assert climate.temperature_unit == UnitOfTemperature.CELSIUS
            assert climate.current_temperature == 22.5
            assert climate.target_temperature == 24.0
            assert ir_climate.temperature_unit == UnitOfTemperature.CELSIUS
            assert ir_climate.target_temperature == 24.0

    for record in caplog.records:
        if record.name.startswith("custom_components.lifesmart_iot"):
            message = record.getMessage()
            assert "2027.11" not in message
            assert "deprecated" not in message.lower()
