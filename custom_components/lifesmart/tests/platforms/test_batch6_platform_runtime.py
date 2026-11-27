"""PURE UNIT/SYNTHETIC Batch6 platform runtime branch coverage without real HA live/network."""

import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.climate import HVACMode, FAN_HIGH, FAN_LOW, FAN_MEDIUM
from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntityFeature,
)
from homeassistant.components.number import NumberMode
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.exceptions import HomeAssistantError

from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
    DOMAIN,
)

from ..utils.helpers import get_hub_id
from ..utils.typed_factories import create_power_meter_plug


def _device(devtype="SL_SW_IF3", me="dev1", data=None, name="Batch6 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


def _fake_resolver(monkeypatch, *, io_config=None, result=None, platform_config=None):
    """PURE UNIT/SYNTHETIC resolver stub for parser/error branches only."""
    resolver = SimpleNamespace(
        get_io_config=MagicMock(return_value=io_config),
        resolve_device_config=MagicMock(
            return_value=result
            or SimpleNamespace(success=True, device_config=None, error_message="")
        ),
        get_platform_config=MagicMock(return_value=platform_config),
    )
    import custom_components.lifesmart.core.resolver as resolver_module

    monkeypatch.setattr(resolver_module, "get_device_resolver", lambda: resolver)
    return resolver


class TestBatch6ClimateRuntimeBranches:
    def test_gen2_feature_parser_initializes_native_climate_config(self, monkeypatch):
        """PURE UNIT/SYNTHETIC parser branch: injected source_mapping is not release metadata."""
        from custom_components.lifesmart.climate import LifeSmartClimate

        climate = object.__new__(LifeSmartClimate)
        climate._raw_device = _device("BATCH6_CLIMATE")
        climate._attr_name = "Batch6 Climate"

        source_mapping = {
            "_generation": 2,
            "climate_config": {
                "hvac_modes": {"modes": {"1": "auto", "2": "cool", "3": "heat"}},
                "fan_modes": {
                    "modes": {"1": "low", "2": "medium", "3": "high", "4": "auto"}
                },
                "temperature": {"range": [7, 31]},
            },
        }
        _fake_resolver(
            monkeypatch,
            result=SimpleNamespace(source_mapping=source_mapping),
        )

        climate._init_from_climate_config()
        assert climate.hvac_modes == [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.COOL,
            HVACMode.HEAT,
        ]
        assert climate.fan_modes == [FAN_LOW, FAN_MEDIUM, FAN_HIGH, "auto"]
        assert climate.min_temp == 7
        assert climate.max_temp == 31

    def test_climate_legacy_update_methods_and_missing_update_error(self):
        from custom_components.lifesmart.climate import LifeSmartClimate

        climate = object.__new__(LifeSmartClimate)
        climate._raw_device = _device("V_AIR_P")
        climate._devtype = "V_AIR_P"
        climate._update_v_air_p(
            {
                "O": {"type": CMD_TYPE_ON, "val": 1},
                "MODE": {"val": 1},
                "T": {"v": 20},
                "tT": {"v": 22},
                "F": {"val": 2},
            }
        )
        assert climate.hvac_mode != HVACMode.OFF
        assert climate.current_temperature == 20
        assert climate.target_temperature == 22

        climate._update_sl_uaccb(
            {
                "P1": {"type": CMD_TYPE_OFF, "val": 0},
                "P6": {"v": 21},
                "P3": {"v": 23},
                "P4": {"val": 3},
            }
        )
        assert climate.hvac_mode == HVACMode.OFF
        assert climate.fan_mode is not None

        climate._update_sl_cp_vl(
            {
                "P1": {"type": CMD_TYPE_ON, "val": 1 | (2 << 1)},
                "P4": {"v": 18},
                "P3": {"v": 19},
            }
        )
        assert climate.hvac_mode == HVACMode.AUTO
        assert climate.current_temperature == 18

        climate._update_sl_fcu(
            {
                "P1": {"type": CMD_TYPE_OFF, "val": 0},
                "P4": {"val": 205},
                "P8": {"val": 235},
                "P10": {"val": 2},
            }
        )
        assert climate.hvac_mode == HVACMode.OFF
        assert climate.current_temperature == 20.5
        assert climate.target_temperature == 23.5

        climate._attr_current_temperature = 99
        climate._attr_target_temperature = 98
        climate._attr_fan_mode = "unchanged"
        climate._update_sl_nature({"P1": {"type": CMD_TYPE_OFF, "val": 0}})
        assert climate.hvac_mode == HVACMode.OFF
        assert climate.current_temperature == 99
        assert climate.target_temperature == 98
        assert climate.fan_mode == "unchanged"

        climate._update_sl_nature(
            {"P1": {"type": CMD_TYPE_OFF, "val": 0}, "P9": {"val": 75}}
        )
        assert climate.fan_mode == FAN_HIGH

        climate._update_sl_tr_acipm(
            {"P1": {"type": CMD_TYPE_ON, "val": 3}, "P6": {"v": 24}}
        )
        assert climate.hvac_mode == HVACMode.FAN_ONLY
        assert climate.current_temperature == 24
        climate._update_v_fresh_p(
            {"O": {"type": CMD_TYPE_OFF, "val": 0}, "F1": {"val": 1}, "T": {"v": 25}}
        )
        assert climate.hvac_mode == HVACMode.OFF

        climate._raw_device = _device("NO_UPDATE")
        climate._devtype = "NO_UPDATE"
        with pytest.raises(ValueError, match="Missing Gen2 climate state updater"):
            climate._update_state({})

    @pytest.mark.asyncio
    async def test_climate_command_dispatch_uses_cached_values_and_clamps_temperature(
        self,
    ):
        from custom_components.lifesmart.climate import LifeSmartClimate

        climate = object.__new__(LifeSmartClimate)
        climate._client = SimpleNamespace(
            async_set_climate_hvac_mode=AsyncMock(),
            async_set_climate_fan_mode=AsyncMock(),
            async_set_climate_temperature=AsyncMock(),
        )
        climate._raw_device = _device("SL_CP_AIR")
        climate._agt = "hub1"
        climate._me = "dev1"
        climate._devtype = "SL_CP_AIR"
        climate._p1_val = 12345
        climate._attr_min_temp = 10
        climate._attr_max_temp = 28

        await climate.async_set_hvac_mode(HVACMode.COOL)
        climate._client.async_set_climate_hvac_mode.assert_awaited_once_with(
            "hub1", "dev1", "SL_CP_AIR", HVACMode.COOL, 12345
        )
        await climate.async_set_fan_mode(FAN_MEDIUM)
        climate._client.async_set_climate_fan_mode.assert_awaited_once_with(
            "hub1", "dev1", "SL_CP_AIR", FAN_MEDIUM, 12345
        )
        await climate.async_set_temperature(**{ATTR_TEMPERATURE: 99})
        climate._client.async_set_climate_temperature.assert_awaited_once_with(
            "hub1", "dev1", "SL_CP_AIR", 28
        )


class TestBatch6CoverRuntimeBranches:
    def test_enhanced_io_config_and_positional_feature_state_paths(self, monkeypatch):
        import custom_components.lifesmart.cover as cover_module
        from custom_components.lifesmart.cover import (
            _get_enhanced_io_config,
            LifeSmartPositionalCover,
        )

        platform_config = {
            "P1": {
                "description": "Garage Door",
                "data_type": "position_control",
                "rw": "rw",
                "device_class": None,
                "conversion": "cover_position",
                "processor_type": "cover_position",
            }
        }
        result = SimpleNamespace(
            success=True,
            source_mapping={
                "_generation": 2,
                "cover_features": {
                    "control_mapping": {"stop": "P3"},
                    "position_feedback": True,
                    "tilt_control": True,
                },
            },
            device_config=SimpleNamespace(
                source_mapping={
                    "_generation": 2,
                    "cover_features": {
                        "control_mapping": {"stop": "P3"},
                        "position_feedback": True,
                        "tilt_control": True,
                    },
                }
            ),
        )
        _fake_resolver(monkeypatch, platform_config=platform_config, result=result)
        cfg = _get_enhanced_io_config(_device(data={"P1": {"val": 50}}), "P1")
        assert cfg["cover_features"]["tilt_control"] is True

        monkeypatch.setattr(
            cover_module, "_get_enhanced_io_config", lambda device, sub_key: cfg
        )
        cover = object.__new__(LifeSmartPositionalCover)
        cover._raw_device = _device(
            data={"P1": {"type": CMD_TYPE_ON, "val": 0x80 | 45}}
        )
        cover._sub_key = "P1"
        cover._attr_name = "Garage Cover"
        cover._configure_features()
        assert cover.supported_features & CoverEntityFeature.SET_TILT_POSITION
        assert cover._determine_device_class() == CoverDeviceClass.GARAGE
        cover._initialize_state()
        assert cover.current_cover_position == 45
        assert (cover.is_opening, cover.is_closing) in {(True, False), (False, True)}

        plain_cfg = {
            **cfg,
            "conversion": "direct",
            "data_type": "other",
            "processor_type": "direct_value",
        }
        monkeypatch.setattr(
            cover_module, "_get_enhanced_io_config", lambda device, sub_key: plain_cfg
        )
        cover._raw_device = _device(data={"P1": {"type": CMD_TYPE_ON, "val": 33}})
        cover._initialize_state()
        assert cover.current_cover_position == 33
        assert cover.is_opening is True

    @pytest.mark.asyncio
    async def test_cover_non_positional_and_command_update_paths(
        self, monkeypatch, hass
    ):
        import custom_components.lifesmart.cover as cover_module
        from custom_components.lifesmart.cover import LifeSmartNonPositionalCover

        cfg = {
            "description": "curtain",
            "data_type": "switch",
            "cover_features": {
                "control_mapping": {"open": "P1", "close": "P2", "stop": "P3"},
                "optimistic_mode": True,
            },
        }
        monkeypatch.setattr(
            cover_module, "_get_enhanced_io_config", lambda device, sub_key: cfg
        )
        client = SimpleNamespace(
            open_cover_async=AsyncMock(),
            close_cover_async=AsyncMock(),
            stop_cover_async=AsyncMock(),
        )
        cover = LifeSmartNonPositionalCover(
            _device(
                data={
                    "P1": {"type": CMD_TYPE_ON, "val": 1},
                    "P2": {"type": CMD_TYPE_OFF, "val": 0},
                }
            ),
            client,
            "entry",
            "P1",
        )
        cover.hass = hass
        cover.entity_id = "cover.batch6"
        cover.async_write_ha_state = MagicMock()
        assert cover.supported_features & CoverEntityFeature.STOP
        assert cover.is_opening is True
        assert cover.is_closed is False

        await cover.async_close_cover()
        client.close_cover_async.assert_awaited_once_with("hub1", "dev1", "SL_SW_IF3")
        assert cover.is_closing is True
        await cover.async_stop_cover()
        client.stop_cover_async.assert_awaited_once_with("hub1", "dev1", "SL_SW_IF3")
        assert cover.is_opening is False and cover.is_closing is False

        cover._handle_update(
            {
                "P1": {"type": CMD_TYPE_OFF, "val": 0},
                "P2": {"type": CMD_TYPE_ON, "val": 1},
            }
        )
        assert cover.is_closing is True
        hass.data.setdefault(DOMAIN, {})["entry"] = {
            "devices": [
                _device(
                    data={
                        "P1": {"type": CMD_TYPE_OFF, "val": 0},
                        "P2": {"type": CMD_TYPE_OFF, "val": 0},
                    }
                )
            ]
        }
        cover._handle_global_refresh()
        assert cover.is_closed is True


class TestBatch6NumberAndSwitchRuntimeBranches:
    @pytest.mark.asyncio
    async def test_number_mapping_conversion_commands_updates_and_device_info(self):
        """PURE UNIT/SYNTHETIC guard plus entity runtime branches; production config used for release-positive command metadata."""
        from custom_components.lifesmart.core.config.device_specs import (
            DEVICE_SPECS_DATA,
        )
        from custom_components.lifesmart.number import (
            LifeSmartNumber,
            _get_number_mapping,
        )

        assert _get_number_mapping(None) == {}
        assert _get_number_mapping({"platforms": {"number": ["P1"]}}) == {}
        assert _get_number_mapping(
            {"platforms": {"number": {"io_configs": {"P1": {"name": "Level"}}}}}
        ) == {"P1": {"name": "Level"}}

        number_config = DEVICE_SPECS_DATA["SL_OE_3C"]["platforms"]["number"][
            "io_configs"
        ]["P4"]
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        number_device = copy.deepcopy(create_power_meter_plug())
        number_device[DEVICE_DATA_KEY]["P4"] = {"type": CMD_TYPE_ON, "val": 50}
        number = LifeSmartNumber(
            number_device,
            "P4",
            {**number_config, "step": 0.5, "mode": "bad", "device_class": "bad"},
            client,
            "entry",
        )
        assert number.mode == NumberMode.SLIDER
        assert number.native_step == 0.5
        assert number.available is True
        # 规格基线 2.1.2 P4：按当前上报 type 的奇偶选设门限命令（PM 答复「按奇偶读」）。
        # 奇（使能）→ enable_and_set（207），偶（不使能）→ disable_and_set（206），
        # 缺 type 时使能状态未知，报错不下发。
        assert number._get_set_command_name() == "enable_and_set"
        number._io_data = {"type": CMD_TYPE_OFF, "val": 50}
        assert number._get_set_command_name() == "disable_and_set"
        number._io_data = {"val": 50}
        with pytest.raises(HomeAssistantError):
            number._get_set_command_name()
        number._io_data = {"type": CMD_TYPE_ON, "val": 50}
        assert number._get_set_command_name() == "enable_and_set"
        device_value = number._convert_to_device_value(25)
        assert device_value == 25
        assert isinstance(device_value, int)
        assert number._convert_from_device_value("bad") is None
        assert number.device_info["manufacturer"]

        await number.async_set_native_value(4000)
        # 使能并设门限：type=207,val=门限值（规格基线 2.1.2 P4）；4000 夹到上限 3500。
        client.async_send_single_command.assert_awaited_once_with(
            get_hub_id(1),
            "sensor_power_plug",
            "P4",
            207,
            3500,
        )
        assert isinstance(client.async_send_single_command.await_args.args[4], int)
        number.async_write_ha_state = MagicMock()
        number._number_config = {
            "conversion": "scale",
            "scale": 10,
            "processor_type": "direct_value",
        }
        number.hass = SimpleNamespace(
            data={
                DOMAIN: {
                    "entry": {
                        "hub": SimpleNamespace(
                            get_devices=MagicMock(return_value=[number_device])
                        )
                    }
                }
            }
        )
        number._handle_global_refresh()
        assert number.native_value == 5
        number.async_write_ha_state.assert_called_once()

        inverse = LifeSmartNumber(
            _device(data={"P2": {"val": 4}}),
            "P2",
            {"min_value": 0, "max_value": 10, "conversion": "inverse", "commands": []},
            SimpleNamespace(async_send_single_command=AsyncMock()),
            "entry",
        )
        assert inverse._get_set_command_name() == "set_value"
        assert inverse._convert_to_device_value(3) == 7
        assert inverse._convert_from_device_value(7) == 3
        assert inverse.available is True

    @pytest.mark.asyncio
    async def test_开关resolver错误会刷新并使用元数据命令(self, monkeypatch, hass):
        from custom_components.lifesmart.switch import LifeSmartSwitch
        from custom_components.lifesmart.core.command_dispatch import (
            get_io_command,
        )

        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        switch_device = _device(
            "SL_P_SW",
            me="SL_P_SW",
            data={"P1": {"type": CMD_TYPE_ON, "val": 1}},
            name="Nine Switch",
        )
        switch = LifeSmartSwitch(
            switch_device, "P1", client, "entry", {"type": CMD_TYPE_ON, "val": 1}
        )
        expected_on = get_io_command(switch_device, "switch", "P1", "on")
        expected_off = get_io_command(switch_device, "switch", "P1", "off")
        switch.hass = hass
        switch.entity_id = "switch.batch6"
        switch.async_write_ha_state = MagicMock()
        assert switch.device_class == SwitchDeviceClass.SWITCH
        assert switch.is_on is True

        switch._handle_update({"type": CMD_TYPE_OFF, "val": 0})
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

        # 全局刷新读 hub 当前设备表（hub.get_devices()），不读装载时的 "devices"。
        hass.data.setdefault(DOMAIN, {})["entry"] = {
            "hub": SimpleNamespace(
                get_devices=MagicMock(
                    return_value=[
                        _device(
                            "SL_P_SW",
                            me="SL_P_SW",
                            data={"P1": {"type": CMD_TYPE_ON, "val": 1}},
                        )
                    ]
                )
            )
        }
        await switch._handle_global_refresh()
        assert switch.is_on is True

        switch._attr_is_on = False
        hass.data[DOMAIN]["entry"] = {
            "hub": SimpleNamespace(
                get_devices=MagicMock(
                    return_value=[
                        _device(
                            "OTHER_SWITCH",
                            me="other",
                            data={"P1": {"type": CMD_TYPE_ON, "val": 1}},
                        )
                    ]
                )
            )
        }
        await switch._handle_global_refresh()
        assert switch.is_on is False

        _fake_resolver(
            monkeypatch,
            io_config=None,
            result=SimpleNamespace(success=True, device_config=None, error_message=""),
        )
        with pytest.raises(HomeAssistantError, match="No switch configuration"):
            switch._parse_state({"type": CMD_TYPE_ON, "val": 1})

        bad_io = {"processor_type": None, "conversion": None, "device_class": None}
        _fake_resolver(
            monkeypatch,
            io_config=bad_io,
            result=SimpleNamespace(success=True, device_config=None, error_message=""),
        )
        with pytest.raises(HomeAssistantError, match="Missing processor_type"):
            switch._parse_state({"type": CMD_TYPE_ON, "val": 1})

        _fake_resolver(
            monkeypatch,
            io_config=bad_io,
            result=SimpleNamespace(
                success=False, device_config=None, error_message="resolver failed"
            ),
        )
        with pytest.raises(HomeAssistantError, match="resolver failed"):
            switch._parse_state({"type": CMD_TYPE_ON, "val": 1})
