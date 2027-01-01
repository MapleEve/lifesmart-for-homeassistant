"""PURE UNIT/SYNTHETIC platform runtime branch coverage without live HA or network."""

import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from homeassistant.components.climate import (
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntityFeature,
)
from homeassistant.components.number import NumberMode
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)

from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    attach_hub,
    create_mock_hub,
    get_hub_id,
    resolve_test_io_command,
)
from ..utils.typed_factories import create_power_meter_plug


def _current_temp(entity: Any) -> float | None:
    if hasattr(type(entity), "native_current_temperature"):
        return entity.native_current_temperature
    return entity.current_temperature


def _target_temp(entity: Any) -> float | None:
    if hasattr(type(entity), "native_target_temperature"):
        return entity.native_target_temperature
    return entity.target_temperature


def _device(devtype="SL_SW_IF3", me="dev1", data=None, name="Batch6 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


def _unit_entry(client=None, holder=None):
    """不经 hass 构造实体所需的 config entry 替身；holder[0] 是 hub 当前返回的设备。"""
    holder = [None] if holder is None else holder
    hub = SimpleNamespace(
        get_client=lambda: client or SimpleNamespace(),
        gateway_device_id=lambda agt: None,
        get_device=lambda agt, me: holder[0],
    )
    return SimpleNamespace(runtime_data=hub)


def _resolved_climate(device, client=None):
    """用真实解析器的设备配置构造 climate 实体，写状态改为 MagicMock。"""
    from custom_components.lifesmart_iot.climate import (
        LifeSmartClimate,
        build_climate_description,
    )

    config = get_device_resolver().resolve_device_config(device).device_config
    description = build_climate_description(
        config.platforms["climate"],
        config.platforms.get("sensor", {}),
        (config.source_mapping or {}).get("climate_config"),
    )
    climate = LifeSmartClimate(
        _unit_entry(client), device, device[DEVICE_TYPE_KEY], description
    )
    climate.async_write_ha_state = MagicMock()
    return climate


class TestBatch6ClimateRuntimeBranches:
    def test_description_initializes_native_climate_config(self):
        """合成配置：只验证解析分支，不代表发布的设备元数据。"""
        from custom_components.lifesmart_iot.climate import (
            LifeSmartClimate,
            build_climate_description,
        )

        io = {"processor_type": "direct_value"}
        platform_ios = {
            "P1": {**io, "commands": {"off": {"type": CMD_TYPE_OFF, "val": 0}}},
            "P2": {**io, "commands": {"set_mode": {"type": CMD_TYPE_SET_CONFIG}}},
            "P3": {**io, "commands": {"set_fan_speed": {"type": CMD_TYPE_SET_CONFIG}}},
        }
        description = build_climate_description(
            platform_ios,
            None,
            {
                "hvac_modes": {
                    "io_field": "P2",
                    "modes": {"1": "auto", "2": "cool", "3": "heat"},
                },
                "fan_modes": {
                    "io_field": "P3",
                    "modes": {"1": "low", "2": "medium", "3": "high", "4": "auto"},
                },
                "temperature": {"range": [7, 31]},
            },
        )
        climate = LifeSmartClimate(
            _unit_entry(), _device("BATCH6_CLIMATE"), "BATCH6_CLIMATE", description
        )

        assert climate.hvac_modes == [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.COOL,
            HVACMode.HEAT,
        ]
        assert climate.fan_modes == [FAN_LOW, FAN_MEDIUM, FAN_HIGH, "auto"]
        assert climate.min_temp == 7
        assert climate.max_temp == 31
        assert climate.supported_features == (
            ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.FAN_MODE
        )

    def test_model_variants_decode_state_from_their_own_config(self):
        """各型号的状态只由自己的电源、模式、风速与温度 IO 配置决定。"""
        air_p = _resolved_climate(
            _device(
                "V_AIR_P",
                data={
                    "O": {"type": CMD_TYPE_ON, "val": 1},
                    "MODE": {"val": 1},
                    "T": {"v": 20},
                    "tT": {"v": 22},
                    "F": {"val": 45},
                },
            )
        )
        assert air_p.hvac_mode == HVACMode.AUTO
        assert _current_temp(air_p) == 20
        assert _target_temp(air_p) == 22
        assert air_p.fan_mode == FAN_MEDIUM

        # 规格书第 58 页：P2 模式、P3 目标温度、P4 风速、P6 当前温度
        uaccb = _resolved_climate(
            _device(
                "SL_UACCB",
                data={
                    "P1": {"type": CMD_TYPE_ON, "val": 1},
                    "P2": {"val": 5},
                    "P3": {"val": 240},
                    "P4": {"val": 29},
                    "P6": {"val": 231, "v": 23.1},
                },
            )
        )
        assert uaccb.hvac_mode == HVACMode.DRY
        assert _target_temp(uaccb) == 24.0
        assert uaccb.fan_mode == FAN_LOW
        assert _current_temp(uaccb) == 23.1
        assert uaccb.supported_features == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )

        # 规格书第 59 页：P1 的 bit2-1 为 0 手动、1 节能、2 自动，bit0 为儿童锁
        cp_vl = _resolved_climate(
            _device("SL_CP_VL", data={"P1": {"type": CMD_TYPE_ON, "val": 1}})
        )
        assert cp_vl.hvac_mode == HVACMode.HEAT
        assert cp_vl.preset_mode == "manual"
        assert cp_vl.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]

        fcu = _resolved_climate(
            _device(
                "SL_FCU",
                data={
                    "P1": {"type": CMD_TYPE_OFF, "val": 0},
                    "P4": {"val": 205},
                    "P8": {"val": 235},
                    "P9": {"val": 2},
                    "P10": {"val": 75},
                },
            )
        )
        assert fcu.hvac_mode == HVACMode.OFF
        assert _current_temp(fcu) == 20.5
        assert _target_temp(fcu) == 23.5
        # 规格书第 75 页：P9 是目标风速，P10 是只读的当前风速
        assert fcu.fan_mode == FAN_LOW

        acipm = _resolved_climate(
            _device(
                "SL_TR_ACIPM",
                data={"P1": {"type": CMD_TYPE_ON, "val": 2 << 13}, "P2": {"val": 3}},
            )
        )
        assert acipm.hvac_mode == HVACMode.FAN_ONLY
        assert acipm.fan_mode == FAN_HIGH
        assert _current_temp(acipm) is None

        nature = _resolved_climate(
            _device(
                "SL_NATURE",
                data={"P1": {"type": CMD_TYPE_OFF, "val": 0}, "P5": {"val": 3}},
            )
        )
        nature._update_from_push("P4", {"v": 99})
        nature._update_from_push("P8", {"v": 98})
        assert nature.hvac_mode == HVACMode.OFF
        assert _current_temp(nature) == 99
        assert _target_temp(nature) == 98
        assert nature.fan_mode is None
        nature._update_from_push("P9", {"val": 75})
        assert nature.fan_mode == FAN_HIGH

    @pytest.mark.asyncio
    async def test_climate_command_dispatch_uses_cached_values_and_clamps_temperature(
        self,
    ):
        """规格书 v2.33 第 57 页：P1 改配置时 type 保持当前值，已开机不再先发开机；
        P4 命令栏为空，目标温度只读，下发抛 command_not_supported。"""
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        data = {
            "P1": {"type": 0xE1, "val": 12345},
            "P4": {"type": 0x88, "val": 250},
        }
        climate = _resolved_climate(_device("SL_CP_AIR", data=data), client)

        await climate.async_set_hvac_mode(HVACMode.COOL)
        assert client.async_send_single_command.await_args_list == [
            call("hub1", "dev1", "P1", 0xE1, 12345 & ~(3 << 13)),
        ]

        client.async_send_single_command.reset_mock()
        climate = _resolved_climate(_device("SL_CP_AIR", data=data), client)
        await climate.async_set_fan_mode(FAN_MEDIUM)
        client.async_send_single_command.assert_awaited_once_with(
            "hub1", "dev1", "P1", 0xE1, (12345 & ~(3 << 15)) | (2 << 15)
        )

        client.async_send_single_command.reset_mock()
        with pytest.raises(ServiceValidationError) as exc_info:
            await climate.async_set_temperature(**{ATTR_TEMPERATURE: 99})
        assert exc_info.value.translation_key == "command_not_supported"
        client.async_send_single_command.assert_not_awaited()


class TestBatch6CoverRuntimeBranches:
    def test_description_and_positional_feature_state_paths(self):
        """合成配置：只验证解析与状态分支，不代表发布的设备元数据。"""
        from custom_components.lifesmart_iot.cover import (
            LifeSmartCover,
            build_cover_description,
        )

        platform_ios = {
            "P1": {
                "description": "status",
                "processor_type": "cover_position",
                "commands": {"set_position": {"type": CMD_TYPE_SET_VAL}},
            },
            "P3": {
                "processor_type": "direct_value",
                "commands": {"stop": {"type": CMD_TYPE_SET_CONFIG, "val": 128}},
            },
        }
        description = build_cover_description(
            "P1",
            platform_ios,
            {"control_mapping": {"stop": "P3"}, "position_feedback": True},
        )
        cover = LifeSmartCover(
            _unit_entry(),
            _device(data={"P1": {"type": CMD_TYPE_ON, "val": 0x80 | 45}}),
            "SL_SW_IF3",
            description,
        )

        assert cover.device_class == CoverDeviceClass.CURTAIN
        assert cover.supported_features == (
            CoverEntityFeature.STOP | CoverEntityFeature.SET_POSITION
        )
        assert cover.current_cover_position == 45
        assert (cover.is_opening, cover.is_closing) == (False, True)

        plain = build_cover_description(
            "P1",
            {"P1": {**platform_ios["P1"], "processor_type": "direct_value"}},
            {"position_feedback": True},
        )
        scalar = LifeSmartCover(
            _unit_entry(),
            _device(data={"P1": {"type": CMD_TYPE_ON, "val": 33}}),
            "SL_SW_IF3",
            plain,
        )
        assert scalar.current_cover_position == 33
        assert (scalar.is_opening, scalar.is_closing) == (False, False)
        assert scalar.is_closed is False

        scalar._update_from_push("P1", {"type": CMD_TYPE_OFF, "val": 101})
        assert scalar.current_cover_position is None
        assert scalar.is_closed is None

    @pytest.mark.asyncio
    async def test_cover_non_positional_and_command_update_paths(self):
        from custom_components.lifesmart_iot.cover import (
            LifeSmartCover,
            build_cover_description,
        )

        def switch(command):
            return {
                "processor_type": "type_bit_0_switch",
                "commands": {command: {"type": CMD_TYPE_ON, "val": 1}},
            }

        description = build_cover_description(
            "P1",
            {"P1": switch("open"), "P2": switch("close"), "P3": switch("stop")},
            {
                "control_mapping": {"open": "P1", "close": "P2", "stop": "P3"},
                "optimistic_mode": True,
            },
        )
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        holder = [None]
        cover = LifeSmartCover(
            _unit_entry(client, holder),
            _device(
                data={
                    "P1": {"type": CMD_TYPE_ON, "val": 1},
                    "P2": {"type": CMD_TYPE_OFF, "val": 0},
                }
            ),
            "SL_SW_IF3",
            description,
        )
        cover.entity_id = "cover.batch6"
        cover.async_write_ha_state = MagicMock()
        assert cover.supported_features & CoverEntityFeature.STOP
        assert cover.assumed_state is True
        assert cover.is_opening is True
        assert cover.is_closed is False

        await cover.async_close_cover()
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P2", CMD_TYPE_ON, 1
        )
        assert cover.is_closing is True
        await cover.async_stop_cover()
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P3", CMD_TYPE_ON, 1
        )
        assert cover.is_opening is False and cover.is_closing is False

        cover._handle_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        cover._handle_push("P2", {"type": CMD_TYPE_ON, "val": 1})
        assert cover.is_closing is True
        holder[0] = _device(
            data={
                "P1": {"type": CMD_TYPE_OFF, "val": 0},
                "P2": {"type": CMD_TYPE_OFF, "val": 0},
            }
        )
        cover._handle_refresh()
        assert cover.is_closed is True


class TestBatch6NumberAndSwitchRuntimeBranches:
    @pytest.mark.asyncio
    async def test_number_mapping_conversion_commands_updates_and_device_info(
        self, hass
    ):
        """PURE UNIT/SYNTHETIC guard plus entity runtime branches; production config used for release-positive command metadata."""
        from custom_components.lifesmart_iot.core.config.device_specs import (
            DEVICE_SPECS_DATA,
        )
        from custom_components.lifesmart_iot.number import (
            LifeSmartNumber,
            build_number_description,
        )

        number_config = DEVICE_SPECS_DATA["SL_OE_3C"]["platforms"]["number"][
            "io_configs"
        ]["P4"]
        with pytest.raises(ValueError):
            build_number_description("P4", {**number_config, "mode": "bad"})
        with pytest.raises(ValueError):
            build_number_description("P4", {**number_config, "device_class": "bad"})

        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        number_device = copy.deepcopy(create_power_meter_plug())
        number_device[DEVICE_DATA_KEY]["P4"] = {"type": CMD_TYPE_ON, "val": 50}
        number_hub = create_mock_hub([number_device], client)
        entry = attach_hub(hass, number_hub, entry_id="entry")
        number = LifeSmartNumber(
            entry,
            number_device,
            "SL_OE_3C",
            build_number_description("P4", {**number_config, "step": 0.5}),
        )
        number.hass = hass
        number.entity_id = "number.batch6"
        number.async_write_ha_state = MagicMock()
        assert number.mode == NumberMode.SLIDER
        assert number.native_step == 0.5
        assert number.native_value == 50
        assert number.available is True
        assert number.device_info["manufacturer"]

        # 规格基线 2.1.2 P4：按当前上报 type 的奇偶选设门限命令（PM 答复「按奇偶读」）。
        # 奇（使能）→ enable_and_set（207），偶（不使能）→ disable_and_set（206），
        # 缺 type 时使能状态未知，报错不下发。
        agt, me = get_hub_id(1), "sensor_power_plug"
        await number.async_set_native_value(25)
        client.async_send_single_command.assert_awaited_with(agt, me, "P4", 207, 25)
        assert isinstance(client.async_send_single_command.await_args.args[4], int)

        number._handle_push("P4", {"type": CMD_TYPE_OFF, "val": 50})
        await number.async_set_native_value(25)
        client.async_send_single_command.assert_awaited_with(agt, me, "P4", 206, 25)

        client.async_send_single_command.reset_mock()
        number._handle_push("P4", {"val": 50})
        with pytest.raises(HomeAssistantError):
            await number.async_set_native_value(25)
        client.async_send_single_command.assert_not_awaited()

        number._handle_push("P4", {"type": CMD_TYPE_ON, "val": 50})
        await number.async_set_native_value(4000)
        # 使能并设门限：type=207,val=门限值（规格基线 2.1.2 P4）；4000 夹到上限 3500。
        client.async_send_single_command.assert_awaited_once_with(
            agt, me, "P4", 207, 3500
        )
        assert isinstance(client.async_send_single_command.await_args.args[4], int)

        # 全局刷新读 hub 当前设备表；本 IO 数据变更后数值随之更新，设备缺失则不可用。
        number.async_write_ha_state.reset_mock()
        refreshed = copy.deepcopy(number_device)
        refreshed[DEVICE_DATA_KEY]["P4"] = {"type": CMD_TYPE_OFF, "val": 5}
        number_hub.get_devices.return_value = [refreshed]
        number._handle_refresh()
        assert number.native_value == 5
        assert number.available is True
        number.async_write_ha_state.assert_called_once()

        number_hub.get_devices.return_value = []
        number._handle_refresh()
        assert number.available is False

    @pytest.mark.asyncio
    async def test_开关resolver错误会刷新并使用元数据命令(self, hass):
        from custom_components.lifesmart_iot.core.resolver import get_device_resolver
        from custom_components.lifesmart_iot.switch import (
            LifeSmartSwitch,
            build_switch_description,
        )

        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        switch_device = _device(
            "SL_P_SW",
            me="SL_P_SW",
            data={"P1": {"type": CMD_TYPE_ON, "val": 1}},
            name="Nine Switch",
        )
        hub = create_mock_hub([switch_device], client)
        entry = attach_hub(hass, hub, entry_id="entry")
        resolver = get_device_resolver()
        config = resolver.resolve_device_config(switch_device).device_config
        io_config = (resolver.get_platform_config(switch_device, "switch") or {}).get("P1")
        switch = LifeSmartSwitch(
            entry,
            switch_device,
            config.model,
            build_switch_description("P1", io_config),
        )
        expected_on = resolve_test_io_command(switch_device, "switch", "P1", "on")
        expected_off = resolve_test_io_command(switch_device, "switch", "P1", "off")
        switch.hass = hass
        switch.entity_id = "switch.batch6"
        switch.async_write_ha_state = MagicMock()
        assert switch.device_class == SwitchDeviceClass.SWITCH
        assert switch.is_on is True

        switch._handle_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        assert switch.is_on is False
        await switch.async_turn_on()
        client.async_send_single_command.assert_awaited_with(
            "hub1",
            "SL_P_SW",
            expected_on.idx,
            expected_on.command_type,
            expected_on.val,
        )
        assert switch.is_on is True
        await switch.async_turn_off()
        client.async_send_single_command.assert_awaited_with(
            "hub1",
            "SL_P_SW",
            expected_off.idx,
            expected_off.command_type,
            expected_off.val,
        )
        assert switch.is_on is False

        # 全局刷新读 hub 当前设备表（hub.get_devices()），不读装载时交给 hub 的设备列表。
        hub.get_devices.return_value = [
            _device(
                "SL_P_SW",
                me="SL_P_SW",
                data={"P1": {"type": CMD_TYPE_ON, "val": 1}},
            )
        ]
        switch._handle_refresh()
        assert switch.is_on is True
        assert switch.available is True

        switch._attr_is_on = False
        hub.get_devices.return_value = [
            _device(
                "OTHER_SWITCH",
                me="other",
                data={"P1": {"type": CMD_TYPE_ON, "val": 1}},
            )
        ]
        switch._handle_refresh()
        assert switch.is_on is False
        assert switch.available is False

        with pytest.raises(ValueError):
            build_switch_description(
                "P1", {"processor_type": "type_bit_0_switch", "device_class": "bad"}
            )
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_switch_description("P1", {"processor_type": None})
