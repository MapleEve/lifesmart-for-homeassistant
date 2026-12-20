"""LifeSmart climate 平台测试：描述构造、状态解析、命令下发与错误映射。

设备依据规格书 v2.32：SL_TR_ACIPM（第 54-55 页）、SL_CP_DN（第 56 页）、
SL_CP_AIR（第 57 页）、SL_NATURE（第 72-73 页）、SL_FCU（第 74-76 页）。
"""

import copy
from contextlib import ExitStack, asynccontextmanager
from types import MappingProxyType, SimpleNamespace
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
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.climate.const import ATTR_FAN_MODE, ATTR_HVAC_MODE
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart.climate as climate_module
from custom_components.lifesmart.climate import (
    LIFESMART_CP_AIR_HVAC_MODE_MAP as HA_CP_AIR_HVAC_MODE_MAP,
    LifeSmartClimate,
    LifeSmartClimateEntityDescription,
    build_climate_description,
)
from custom_components.lifesmart.core.config.device_specs import (
    LIFESMART_CP_AIR_HVAC_MODE_MAP as RAW_CP_AIR_HVAC_MODE_MAP,
)
from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
    CMD_TYPE_SET_TEMP_FCU,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DOMAIN,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
    MANUFACTURER,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import generate_unique_id
from custom_components.lifesmart.core.resolver import get_device_resolver
from ..utils.helpers import get_hub_id, patched_hub_setup
from ..utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
    create_nature_switch_panel,
)

_ENTRY_ID = "climate_a36_entry"
_ON = {"type": CMD_TYPE_ON, "val": 1}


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
    """SL_FCU：开机、制冷、中档目标风速、当前风速低档。"""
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
    """SL_TR_ACIPM：开机、自动模式（val 位 13-14 为 1）、中速风。"""
    return _inline(
        "SL_TR_ACIPM",
        data or {"P1": {"type": CMD_TYPE_ON, "val": 1 << 13}, "P2": {"val": 2}},
    )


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


def _unit_climate(device: dict, client: MagicMock | None = None):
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
        _description_for(device),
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
                        "custom_components.lifesmart.core.hub.LifeSmartHub.async_setup",
                        new=_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
    await hass.async_block_till_done()


async def _push(hass: HomeAssistant, device: dict, io_key: str, payload: dict) -> None:
    """向某个 IO 的单实体信号推送一条数据。"""
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(
        hass, f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{unique_id}", payload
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


class TestBuildClimateDescription:
    """build_climate_description 的校验与取值规则（不需要 hass）。"""

    def test_nature_follows_spec_p72_p73(self):
        """SL_NATURE：P7 模式 1 自动、2 通风、3 制冷、4 制热、7 制热、8 冷暖；
        P9 目标风速、P10 当前风速；热模式反查取先出现的 4 与 8。"""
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
        assert description.reverse_hvac_mode_map == {
            HVACMode.AUTO: 1,
            HVACMode.FAN_ONLY: 2,
            HVACMode.COOL: 3,
            HVACMode.HEAT: 4,
            HVACMode.HEAT_COOL: 8,
        }
        assert (description.fan_io, description.fan_status_io) == ("P9", "P10")
        assert description.fan_command == "set_config"
        assert description.fan_uses_ranges is True
        assert description.fan_modes == (FAN_LOW, FAN_MEDIUM, FAN_HIGH, FAN_AUTO)
        assert description.reverse_fan_mode_map == {
            FAN_LOW: 15,
            FAN_MEDIUM: 45,
            FAN_HIGH: 75,
            FAN_AUTO: 101,
        }
        assert (description.target_temp_io, description.current_temp_io) == ("P8", "P4")
        assert (description.min_temp, description.max_temp) == (5.0, 35.0)
        assert description.supported_features == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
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
        assert (description.fan_io, description.fan_status_io) == ("P1", "P1")
        assert (description.fan_bit_shift, description.fan_bit_mask) == (15, 3)
        assert description.fan_uses_ranges is False
        assert description.reverse_fan_mode_map == {
            FAN_AUTO: 0,
            FAN_LOW: 1,
            FAN_MEDIUM: 2,
            FAN_HIGH: 3,
        }
        assert description.current_temp_io == "P5"
        assert "P5" in description.ios

    def test_tr_acipm_is_fresh_air_without_cool_heat_or_temperature(self):
        """规格书第 54-55 页：新风系统只有自动、通风；P3 设定 VOC 不进 climate 功能。"""
        description = _description_for(_acipm())

        assert description.hvac_modes == (
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
        )
        assert description.hvac_command == "set_mode"
        assert description.fan_io == "P2"
        assert description.fan_command == "set_config"
        assert description.fan_uses_ranges is False
        assert description.target_temp_io is None
        assert description.supported_features == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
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
        assert commands[("P9", "set_config")] == CMD_TYPE_SET_CONFIG == 206
        assert description.reverse_hvac_mode_map[HVACMode.HEAT] == 4
        assert description.reverse_hvac_mode_map[HVACMode.HEAT_COOL] == 8
        assert (description.fan_io, description.fan_status_io) == ("P9", "P10")
        assert {"P4", "P10"} <= set(description.ios)

    def test_v_air_p_uses_set_mode_and_set_fan_speed(self):
        description = _description_for(_factory("V_AIR_P"))

        assert description.power_io == "O"
        assert description.hvac_command == "set_mode"
        assert description.fan_command == "set_fan_speed"
        assert description.fan_modes == (FAN_LOW, FAN_MEDIUM, FAN_HIGH)
        assert (description.min_temp, description.max_temp) == (16.0, 30.0)

    def test_model_without_climate_config_only_exposes_power(self):
        """没有 climate_config 的型号只保留开关机，不暴露未定义的能力。"""
        device = _inline("SL_CP_VL", {"P1": dict(_ON)})
        description = _description_for(device)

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
            (0, None),
            (1, FAN_LOW),
            (29, FAN_LOW),
            (30, FAN_MEDIUM),
            (64, FAN_MEDIUM),
            (65, FAN_HIGH),
            (99, FAN_HIGH),
            (100, FAN_AUTO),
            (101, FAN_AUTO),
        ],
    )
    def test_fan_ranges_follow_spec_p73(self, raw_val, expected):
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        assert climate._decode_fan_mode(raw_val) == expected

    def test_fan_range_above_99_without_auto_is_high(self):
        climate, _ = _unit_climate(_factory("V_AIR_P"))

        assert climate._decode_fan_mode(101) == FAN_HIGH

    def test_nature_state_from_factory_data(self):
        """SL_NATURE 工厂数据：开机、P7=3 制冷、P10=15 当前风速低档。"""
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        assert climate.hvac_mode == HVACMode.COOL
        assert climate.fan_mode == FAN_LOW
        assert climate.current_temperature == 22.5
        assert climate.target_temperature == 24.0
        assert climate.hvac_modes[0] == HVACMode.OFF
        assert (climate.min_temp, climate.max_temp) == (5.0, 35.0)

    def test_cp_dn_state_reads_bit_31(self):
        climate, _ = _unit_climate(_factory("SL_CP_DN"))
        assert climate.hvac_mode == HVACMode.AUTO
        assert climate.current_temperature == 21.5
        assert climate.target_temperature == 23.0

        climate._update_from_push("P1", {"type": CMD_TYPE_ON, "val": 1})
        assert climate.hvac_mode == HVACMode.HEAT

    def test_cp_air_state_reads_bit_fields(self):
        climate, _ = _unit_climate(_factory("SL_CP_AIR"))
        assert climate.hvac_mode == HVACMode.HEAT
        assert climate.fan_mode == FAN_LOW
        assert climate.target_temperature == 25.0
        assert climate.current_temperature == 23.5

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
        assert climate.fan_mode == FAN_LOW
        assert climate.current_temperature == 20.5
        assert climate.target_temperature == 23.5

    def test_acipm_state_is_fresh_air(self):
        climate, _ = _unit_climate(_acipm())

        assert climate.hvac_mode == HVACMode.AUTO
        assert climate.fan_mode == FAN_MEDIUM
        assert climate.current_temperature is None
        assert climate.target_temperature is None

    def test_power_off_and_unknown_power(self):
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        climate._update_from_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        assert climate.hvac_mode == HVACMode.OFF

        climate._update_from_push("P1", {"val": 1})
        assert climate.hvac_mode is None

        climate._update_from_device({DEVICE_DATA_KEY: {}})
        assert climate.hvac_mode is None
        assert climate.fan_mode is None
        assert climate.current_temperature is None
        assert climate.target_temperature is None

    def test_unmapped_or_missing_mode_is_unknown(self):
        climate, _ = _unit_climate(_factory("SL_NATURE"))

        climate._update_from_push("P7", {"val": 99})
        assert climate.hvac_mode is None

        climate._update_from_device({DEVICE_DATA_KEY: {"P1": dict(_ON)}})
        assert climate.hvac_mode is None

    def test_fan_falls_back_to_target_io_without_status(self):
        data = {"P1": dict(_ON), "P7": {"val": 3}, "P9": {"val": 75}}
        climate, _ = _unit_climate(_inline("SL_FCU", data))

        assert climate.fan_mode == FAN_HIGH

    def test_model_without_climate_config_state(self):
        climate, _ = _unit_climate(_inline("SL_CP_VL", {"P1": dict(_ON)}))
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
        device = _factory("SL_NATURE")
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.HEAT)
        await climate.async_set_hvac_mode(HVACMode.HEAT_COOL)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 4),
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P7", CMD_TYPE_SET_CONFIG, 8),
        ]
        assert climate.hvac_mode == HVACMode.HEAT_COOL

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
        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 22.0})

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P9", CMD_TYPE_SET_CONFIG, 75),
            _sent(device, "P9", CMD_TYPE_SET_CONFIG, 101),
            _sent(device, "P8", CMD_TYPE_SET_TEMP_DECIMAL, 220),
        ]
        assert climate.target_temperature == 22.0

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
        """规格书第 56 页：只改位 31，位 0 开机状态等其余位保持。"""
        device = _factory("SL_CP_DN")
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.HEAT)
        await climate.async_set_hvac_mode(HVACMode.AUTO)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P1", CMD_TYPE_SET_CONFIG, 1),
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P1", CMD_TYPE_SET_CONFIG, (1 << 31) | 1),
        ]
        assert climate.hvac_mode == HVACMode.AUTO

    @pytest.mark.asyncio
    async def test_cp_dn_set_temperature_uses_p3(self):
        device = _factory("SL_CP_DN")
        climate, client = _unit_climate(device)

        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 25.5})

        client.async_send_single_command.assert_awaited_once_with(
            device["agt"], device["me"], "P3", CMD_TYPE_SET_CONFIG, 255
        )

    @pytest.mark.asyncio
    async def test_cp_air_mode_and_fan_writes_keep_other_bits(self):
        """规格书第 57 页：模式占位 13-14、风速占位 15-16，各自写入不动对方。"""
        device = _factory("SL_CP_AIR")
        climate, client = _unit_climate(device)

        await climate.async_set_fan_mode(FAN_HIGH)
        await climate.async_set_hvac_mode(HVACMode.COOL)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_SET_CONFIG, (3 << 15) | (1 << 13)),
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P1", CMD_TYPE_SET_CONFIG, 3 << 15),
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
            _sent(device, "P9", 206, 45),
            _sent(device, "P1", 0x81, 1),
            _sent(device, "P7", 0xCF, 4),
        ]

    @pytest.mark.asyncio
    async def test_acipm_mode_and_fan_commands(self):
        device = _acipm()
        climate, client = _unit_climate(device)

        await climate.async_set_hvac_mode(HVACMode.FAN_ONLY)
        await climate.async_set_fan_mode(FAN_HIGH)

        assert client.async_send_single_command.await_args_list == [
            _sent(device, "P1", CMD_TYPE_ON, 1),
            _sent(device, "P1", CMD_TYPE_SET_CONFIG, 2 << 13),
            _sent(device, "P2", CMD_TYPE_SET_CONFIG, 3),
        ]
        with pytest.raises(ServiceValidationError):
            await climate.async_set_hvac_mode(HVACMode.COOL)
        with pytest.raises(ServiceValidationError):
            await climate.async_set_temperature(**{ATTR_TEMPERATURE: 22})

    @pytest.mark.asyncio
    async def test_v_air_p_commands(self):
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
    async def test_model_without_climate_config_rejects_undefined_commands(self):
        device = _inline("SL_CP_VL", {"P1": dict(_ON)})
        climate, client = _unit_climate(device)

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
        assert climate.fan_mode == FAN_LOW
        assert climate.target_temperature == 24.0
        climate.async_write_ha_state.assert_not_called()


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
        expected = (
            (nature, HVACMode.COOL, full, {"current_temperature": 22.5}),
            (dn, HVACMode.AUTO, no_fan, {"current_temperature": 21.5}),
            (air, HVACMode.HEAT, full, {"fan_mode": FAN_LOW, "temperature": 25.0}),
        )

        async with _loaded_entry(hass, [nature, dn, air]):
            for device, mode, features, attrs in expected:
                state = hass.states.get(_entity_id(hass, device))
                assert state.state == mode
                assert state.attributes["supported_features"] == features
                for key, value in attrs.items():
                    assert state.attributes.get(key) == value

            nature_state = hass.states.get(_entity_id(hass, nature))
            assert nature_state.attributes["fan_mode"] == FAN_LOW
            assert nature_state.attributes["temperature"] == 24.0
            air_state = hass.states.get(_entity_id(hass, air))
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
    async def test_missing_device_is_unavailable_and_push_restores(
        self, hass: HomeAssistant
    ):
        """T3：设备缺失致不可用；任一订阅 IO 的推送恢复可用，含传感器 IO 的当前温度。"""
        device = _factory("SL_CP_DN")

        async with _loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _entity_id(hass, device)
            assert hass.states.get(entity_id).attributes["current_temperature"] == 21.5

            get_devices.return_value = []
            await _refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _push(hass, device, "P4", {"v": 19.0, "val": 190})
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
