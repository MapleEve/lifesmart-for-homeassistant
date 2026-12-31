"""Core platform runtime behavior tests without live HA or network."""

from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.climate import (
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGBW_COLOR,
)
from homeassistant.exceptions import HomeAssistantError

from custom_components.lifesmart_iot.climate import (
    LifeSmartClimate,
    build_climate_description,
)
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.core.config.effect_mappings import (
    ALL_EFFECT_LIST,
    ALL_EFFECT_MAP,
    DYN_EFFECT_LIST,
    DYN_EFFECT_MAP,
)
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.light import (
    LifeSmartBrightnessLight,
    LifeSmartDimmerLight,
    LifeSmartDualIORGBWLight,
    LifeSmartIndicatorLight,
    LifeSmartQuantumLight,
    LifeSmartSingleIORGBWLight,
    LifeSmartSPOTRGBLight,
    build_light_description,
)
from ..utils.helpers import (
    attach_hub,
    create_mock_hub,
    resolve_test_io_command,
)


def _current_temp(entity: Any) -> float | None:
    if hasattr(type(entity), "native_current_temperature"):
        return entity.native_current_temperature
    return entity.current_temperature


def _target_temp(entity: Any) -> float | None:
    if hasattr(type(entity), "native_target_temperature"):
        return entity.native_target_temperature
    return entity.target_temperature


def _device(
    devtype="SL_LI_GD1",
    me="gd1",
    data=None,
    name="Batch Device",
    ver="1.0",
    full_cls=None,
):
    device = {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": ver,
        DEVICE_DATA_KEY: data or {},
    }
    if full_cls:
        device["fullCls"] = full_cls
        device["version"] = full_cls.rsplit("_", 1)[-1]
    return device


def _light(hass, cls, device, client, sub_key):
    """用真实解析器的 light 配置构造灯实体，写状态改为 MagicMock。"""
    config = get_device_resolver().resolve_device_config(device).device_config
    description = build_light_description(
        sub_key, config.platforms["light"], devtype=device[DEVICE_TYPE_KEY]
    )
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry")
    light = cls(entry, device, config.model, description)
    light.hass = hass
    light.entity_id = f"light.{device[DEVICE_ID_KEY]}"
    light.async_write_ha_state = MagicMock()
    return light


def _expected_light_command(device, io_key, command_name, *, value=None):
    """Return async_send_single_command args from Gen2 light command metadata."""
    if value is None:
        expected = resolve_test_io_command(device, "light", io_key, command_name)
    else:
        expected = resolve_test_io_command(
            device,
            "light",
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


def _expected_light_multi_commands(device, command_specs):
    """Return multi-command payload from Gen2 light command metadata."""
    return [
        {
            "idx": expected.idx,
            "type": expected.command_type,
            "val": expected.val,
        }
        for expected in (
            resolve_test_io_command(
                device,
                "light",
                io_key,
                command_name,
                value,
            )
            for io_key, command_name, value in command_specs
        )
    ]


def _assert_light_single_command(client, device, io_key, command_name, *, value=None):
    """Assert a single light write used metadata-derived command values."""
    client.async_send_single_command.assert_awaited_with(
        *_expected_light_command(
            device,
            io_key,
            command_name,
            value=value,
        )
    )


def _assert_light_single_command_once(
    client, device, io_key, command_name, *, value=None
):
    """Assert one single light write used metadata-derived command values."""
    client.async_send_single_command.assert_awaited_once_with(
        *_expected_light_command(
            device,
            io_key,
            command_name,
            value=value,
        )
    )


def _climate_description(device):
    """用真实解析器的设备配置构造 climate 描述。"""
    config = get_device_resolver().resolve_device_config(device).device_config
    return build_climate_description(
        config.platforms["climate"],
        config.platforms.get("sensor", {}),
        (config.source_mapping or {}).get("climate_config"),
    )


def _unit_climate(device, description, client=None, holder=None):
    """不经 hass 直接构造 climate 实体；holder[0] 是 hub 当前返回的设备。"""
    holder = [device] if holder is None else holder
    hub = SimpleNamespace(
        get_client=lambda: client or SimpleNamespace(),
        gateway_device_id=lambda agt: None,
        get_device=lambda agt, me: holder[0],
        available=True,
        _offline_hubs=set(),
    )
    # 可用性用 hub 的真实计算
    hub.device_available = partial(LifeSmartHub.device_available, hub)
    climate = LifeSmartClimate(
        SimpleNamespace(runtime_data=hub), device, device[DEVICE_TYPE_KEY], description
    )
    climate.async_write_ha_state = MagicMock()
    climate.entity_id = "climate.batch3"
    return climate


class TestBatch3ClimateRuntime:
    def test_temperature_helper_prefers_v_then_raw_val_and_ignores_bad_values(self):
        read = LifeSmartClimate._read_temperature

        assert read({"v": 22.25, "val": 199}) == 22.25
        assert read({"val": "215"}) == 21.5
        assert read({"val": "bad"}) is None
        assert read({"v": "bad"}) is None
        assert read({"v": True}) is None
        assert read({}) is None
        assert read(None) is None

    def test_description_parsing_supports_nested_config_and_heat_cool(self):
        io = {"processor_type": "direct_value"}
        platform_ios = {
            "P1": {
                **io,
                "commands": {"on": {"type": CMD_TYPE_ON, "val": 1}},
            },
            "P4": io,
            "P7": {**io, "commands": {"set_config": {"type": CMD_TYPE_SET_CONFIG}}},
            "P8": {
                **io,
                "commands": {"set_temperature": {"type": CMD_TYPE_SET_TEMP_DECIMAL}},
            },
            "P9": {**io, "commands": {"set_config": {"type": CMD_TYPE_SET_CONFIG}}},
        }
        description = build_climate_description(
            platform_ios,
            None,
            {
                "hvac_modes": {
                    "io_field": "P7",
                    "modes": {
                        "0": "cool",
                        "1": "heat_cool",
                        "2": "dry",
                        "3": "fan_only",
                    },
                },
                "fan_modes": {
                    "io_field": "P9",
                    "modes": {"0": "low", "1": "medium", "2": "high", "3": "auto"},
                },
                "temperature": {
                    "target_io": "P8",
                    "current_io": "P4",
                    "range": [16, 32],
                },
            },
        )
        climate = _unit_climate(
            _device(
                "SL_NATURE",
                data={
                    "P1": {"type": CMD_TYPE_ON, "val": 1},
                    "P7": {"val": 1},
                    "P4": {"val": 223},
                    "P8": {"val": 241},
                    "P9": {"val": 3},
                },
                name="Nested Climate",
            ),
            description,
        )

        assert HVACMode.HEAT_COOL in climate.hvac_modes
        assert HVACMode.DRY in climate.hvac_modes
        assert climate.hvac_mode == HVACMode.HEAT_COOL
        assert climate.min_temp == 16
        assert climate.max_temp == 32
        assert _current_temp(climate) == 22.3
        assert _target_temp(climate) == 24.1
        assert climate.fan_mode == "auto"
        assert climate.fan_modes == [FAN_LOW, FAN_MEDIUM, FAN_HIGH, "auto"]
        assert climate.supported_features == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )

    def test_missing_or_invalid_config_raises_real_errors(self):
        with pytest.raises(ValueError, match="Missing climate IO configs"):
            build_climate_description({}, None, None)
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_climate_description({"P1": {}}, None, None)
        with pytest.raises(ValueError, match="Unknown LifeSmart HVAC mode"):
            build_climate_description(
                {"P1": {"processor_type": "direct_value"}},
                None,
                {"hvac_modes": {"io_field": "P1", "modes": {"1": "eco"}}},
            )

    def test_climate_push_and_global_refresh_update_state(self):
        device = _device(
            "SL_CP_DN",
            me="floor1",
            data={
                "P1": {"type": CMD_TYPE_ON, "val": 1},
                "P4": {"v": 20},
                "P3": {"v": 21},
            },
        )
        holder = [device]
        climate = _unit_climate(device, _climate_description(device), holder=holder)
        assert climate.hvac_mode == HVACMode.HEAT

        climate._handle_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        assert climate.hvac_mode == HVACMode.OFF
        climate.async_write_ha_state.assert_called_once()

        holder[0] = _device(
            "SL_CP_DN",
            me="floor1",
            data={
                "P1": {"type": CMD_TYPE_ON, "val": (1 << 31) | 1},
                "P4": {"v": 19.5},
                "P3": {"v": 22.0},
            },
        )
        climate._handle_refresh()
        assert climate.hvac_mode == HVACMode.AUTO
        assert _current_temp(climate) == 19.5
        assert _target_temp(climate) == 22.0
        assert climate.available is True
        assert climate.async_write_ha_state.call_count == 2

        holder[0] = None
        climate._handle_refresh()
        assert climate.available is False
        assert climate.hvac_mode == HVACMode.AUTO

        climate._handle_push("P1", {"type": CMD_TYPE_OFF, "val": 0})
        assert climate.available is False
        assert climate.hvac_mode == HVACMode.OFF


class TestBatch3LightRuntime:
    @pytest.mark.asyncio
    async def test_亮度灯缺少亮度值时亮度未知并发送元数据命令(self, hass):
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        device = _device(
            "SL_LI_GD1",
            me="wall_dimmer1",
            data={"P1": {"type": CMD_TYPE_ON}},
            name="Brightness",
        )
        light = _light(hass, LifeSmartBrightnessLight, device, client, "P1")
        assert light.is_on is True
        assert light.brightness is None

        await light.async_turn_on(**{ATTR_BRIGHTNESS: 77})
        _assert_light_single_command_once(
            client,
            device,
            "P1",
            "set_brightness",
            value=77,
        )
        assert light.brightness == 77

    @pytest.mark.asyncio
    async def test_dimmer_clamps_kelvin_and_sends_metadata_backed_multi_io_command(
        self, hass
    ):
        client = SimpleNamespace(async_send_multi_command=AsyncMock(return_value=0))
        device = _device(
            "SL_LI_WW",
            me="cct_bulb_v1",
            data={"P1": {"type": CMD_TYPE_ON, "val": 40}, "P2": {"val": 255}},
            name="Dimmer",
            ver="V1",
            full_cls="SL_LI_WW_V1",
        )
        light = _light(hass, LifeSmartDimmerLight, device, client, "P1")
        assert light.brightness == 40
        assert light.color_temp_kelvin == 6500

        await light.async_turn_on(
            **{ATTR_BRIGHTNESS: 128, ATTR_COLOR_TEMP_KELVIN: 9999}
        )
        client.async_send_multi_command.assert_awaited_once_with(
            device[HUB_ID_KEY],
            device[DEVICE_ID_KEY],
            _expected_light_multi_commands(
                device,
                [("P1", "set_brightness", 128), ("P2", "set_color_temp", 255)],
            ),
        )
        assert light.brightness == 128
        assert light.color_temp_kelvin == 6500

        # 规格基线 2.4.3 SL_LI_WW P2（raw:1886-1887）：0 表示暖光，255 表示冷光；
        # 下限 2700K（暖）下发 type=0xcf,val=0。灯开着时只调色温，不发 P1（PDF p30）。
        client.async_send_multi_command.reset_mock()
        await light.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 2700})
        client.async_send_multi_command.assert_awaited_once_with(
            device[HUB_ID_KEY],
            device[DEVICE_ID_KEY],
            _expected_light_multi_commands(
                device,
                [("P2", "set_color_temp", 0)],
            ),
        )
        io_list = client.async_send_multi_command.await_args.args[2]
        assert io_list == [{"idx": "P2", "type": 0xCF, "val": 0}]

    @pytest.mark.asyncio
    async def test_spot_rgb未知效果在下发前报错且状态不变(self, hass):
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        device = _device(
            "SL_SPOT",
            me="spot_rgb1",
            data={"RGB": {"type": CMD_TYPE_OFF, "val": 0x00010203}},
            name="Spot",
        )
        light = _light(hass, LifeSmartSPOTRGBLight, device, client, "RGB")
        before = (light.is_on, light.rgb_color, light.brightness)

        with pytest.raises(HomeAssistantError) as exc_info:
            await light.async_turn_on(**{ATTR_EFFECT: "missing-effect"})

        assert exc_info.value.translation_key == "command_not_supported"
        client.async_send_single_command.assert_not_awaited()
        assert (light.is_on, light.rgb_color, light.brightness) == before
        assert light.is_on is False

    @pytest.mark.asyncio
    async def test_quantum_rgbw_effect_commands_and_turn_off_error_keeps_state(
        self, hass
    ):
        effect = next(name for name in ALL_EFFECT_LIST if name in ALL_EFFECT_MAP)
        client = SimpleNamespace(
            async_send_multi_command=AsyncMock(return_value=0),
            async_send_single_command=AsyncMock(
                side_effect=[0, RuntimeError("off failed")]
            ),
        )
        device = _device(
            "OD_WE_QUAN",
            me="quantum_rgbw1",
            data={"P1": {"type": CMD_TYPE_ON, "val": 33}, "P2": {"val": 0x00112233}},
            name="Quantum",
        )
        light = _light(hass, LifeSmartQuantumLight, device, client, "P2")

        await light.async_turn_on(**{ATTR_EFFECT: effect})
        sent = client.async_send_multi_command.await_args.args[2]
        assert sent == _expected_light_multi_commands(
            device,
            [("P2", "set_scene", ALL_EFFECT_MAP[effect])],
        )
        _assert_light_single_command_once(client, device, "P1", "on")
        assert light.is_on is True
        assert light.effect == effect

        with pytest.raises(RuntimeError, match="off failed"):
            await light.async_turn_off()
        assert light.is_on is True

    @pytest.mark.asyncio
    async def test_single_io_rgbw_garden_protocol_default_off_and_error_keeps_state(
        self, hass
    ):
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        device = _device(
            "SL_LI_UG1",
            me="garden_rgbw1",
            data={"P1": {"type": CMD_TYPE_OFF}},
            name="Garden",
        )
        light = _light(hass, LifeSmartSingleIORGBWLight, device, client, "P1")
        assert light.is_on is False
        assert light.rgbw_color is None

        # 规格基线 p32：开灯 0x81/1；颜色未知时关灯 0x80/0
        await light.async_turn_on()
        _assert_light_single_command(client, device, "P1", "on")
        assert light.is_on is True
        await light.async_turn_off()
        _assert_light_single_command(client, device, "P1", "off")
        assert light.is_on is False

        client.async_send_single_command.side_effect = RuntimeError("on failed")
        with pytest.raises(RuntimeError, match="on failed"):
            await light.async_turn_on(**{ATTR_RGBW_COLOR: (10, 20, 30, 40)})
        assert light.is_on is False

    @pytest.mark.asyncio
    async def test_dual_io_rgbw_default_paths_and_error_keeps_state(self, hass):
        effect = next(name for name in DYN_EFFECT_LIST if name in DYN_EFFECT_MAP)
        client = SimpleNamespace(
            async_send_multi_command=AsyncMock(return_value=0),
            async_send_single_command=AsyncMock(return_value=0),
        )
        device = _device(
            "SL_CT_RGBW",
            me="dual_rgbw1",
            data={
                "RGBW": {"type": CMD_TYPE_ON, "val": 0x000A141E},
                "DYN": {"type": CMD_TYPE_OFF, "val": 0},
            },
            name="Dual",
        )
        light = _light(hass, LifeSmartDualIORGBWLight, device, client, "RGBW")

        await light.async_turn_on()
        _assert_light_single_command_once(client, device, "RGBW", "on")

        light._handle_push("DYN", {"type": CMD_TYPE_ON, "val": DYN_EFFECT_MAP[effect]})
        assert light.effect == effect
        await light.async_turn_off()
        off_items = client.async_send_multi_command.await_args.args[2]
        assert off_items == _expected_light_multi_commands(
            device,
            [
                ("RGBW", "set_color_off", 0x000A141E),
                ("DYN", "set_effect_off", DYN_EFFECT_MAP[effect]),
            ],
        )
        assert light.is_on is False

        client.async_send_multi_command.side_effect = RuntimeError("multi failed")
        light._handle_push("RGBW", {"type": CMD_TYPE_ON, "val": 0x000A141E})
        with pytest.raises(RuntimeError, match="multi failed"):
            await light.async_turn_off()
        assert light.is_on is True

    def test_light_push_and_global_refresh_update_state(self, hass):
        # SL_SW_IF3 的开关口是 L1/L2/L3，light 平台用真实的指示灯 dark1。
        light_io = "dark1"
        device = _device(
            "SL_SW_IF3",
            me="sw1",
            data={light_io: {"type": CMD_TYPE_OFF, "val": 0}},
        )
        light = _light(hass, LifeSmartIndicatorLight, device, MagicMock(), light_io)
        hub = light._hub

        light._handle_push(light_io, {"type": CMD_TYPE_ON, "val": 1})
        assert light.is_on is True

        hub.get_devices.return_value = [
            _device(
                "SL_SW_IF3",
                me="sw1",
                data={light_io: {"type": CMD_TYPE_OFF, "val": 0}},
            )
        ]
        light._handle_refresh()
        assert light.is_on is False
        assert light.available is True

        hub.get_devices.return_value = []
        light._handle_refresh()
        assert light.available is False

        light._handle_push(light_io, {"type": CMD_TYPE_ON, "val": 1})
        assert light.available is False
        assert light.is_on is True


class TestBatch3OpenAPIClientRuntime:
    def _client(self, hass):
        from custom_components.lifesmart_iot.core.client.openapi_client import (
            LifeSmartOpenAPIClient,
        )

        return LifeSmartOpenAPIClient(
            hass, "cn2", "appkey", "apptoken", "utoken", "userid", "password"
        )

    @pytest.mark.asyncio
    async def test_ir_query_wrappers_shape_and_validation(self, hass):
        client = self._client(hass)
        client._async_call_api = AsyncMock(
            side_effect=[
                {"code": 0, "message": [{"code": "A"}]},
                {"code": 0, "message": {"data": {"POWER": "p"}}},
                {"code": 0, "message": {"feature": True}},
                {"code": 0, "message": []},
            ]
        )

        assert await client.get_ir_ac_codes_async(
            "ac", "brand", "idx", "power", power=1, mode=2, temp=23, wind=3, swing=4
        ) == [{"code": "A"}]
        assert await client.get_ir_custom_keys_async(
            "agt", "ai", "custom", "brand"
        ) == {"POWER": "p"}
        assert await client.get_ir_remote_feature_async("ac", "brand", idx="idx") == {
            "feature": True
        }
        assert (
            await client.get_ir_remote_feature_async("", "", agt="agt", ai="ai") == {}
        )
        with pytest.raises(ValueError, match=r"必须提供idx参数或agt\+ai参数组合"):
            await client.get_ir_remote_feature_async("ac", "brand")

        assert client._async_call_api.await_args_list[2].args[1] == {
            "category": "ac",
            "brand": "brand",
            "idx": "idx",
        }
        assert client._async_call_api.await_args_list[3].args[1] == {
            "category": "",
            "brand": "",
            HUB_ID_KEY: "agt",
            "ai": "ai",
        }

    @pytest.mark.asyncio
    async def test_cloud_scene_and_optional_mutation_error_paths(self, hass):
        from custom_components.lifesmart_iot.core.exceptions import LifeSmartAPIError

        client = self._client(hass)
        client._async_get_scene_list = AsyncMock(
            side_effect=RuntimeError("list failed")
        )
        with pytest.raises(RuntimeError, match="list failed"):
            await client.async_get_scene_id("agt", "scene")

        client._async_call_api = AsyncMock(side_effect=RuntimeError("scene set failed"))
        with pytest.raises(RuntimeError, match="scene set failed"):
            await client._async_set_scene("agt", "s0")

        client._async_get_scene_list = AsyncMock(
            side_effect=[
                [{"name": "keep", "id": "s1"}],
                [{"name": "missing", "id": "s2"}],
                [{"name": "bad", "id": "s3"}],
            ]
        )
        client._async_call_api = AsyncMock(
            side_effect=[{"code": "0"}, LifeSmartAPIError("unsupported")]
        )
        assert await client._async_delete_scene("agt", "keep") == 0
        assert await client._async_delete_scene("agt", "absent") == -1
        with pytest.raises(LifeSmartAPIError, match="unsupported"):
            await client._async_delete_scene("agt", "bad")

        client._async_call_api = AsyncMock(side_effect=LifeSmartAPIError("unsupported"))
        with pytest.raises(LifeSmartAPIError, match="unsupported"):
            await client._async_add_scene("agt", "new", "[]")
        with pytest.raises(LifeSmartAPIError, match="unsupported"):
            await client._async_change_device_icon("dev", "mdi:lamp")

    @pytest.mark.asyncio
    async def test_ir_control_and_raw_code_branches(self, hass):
        from custom_components.lifesmart_iot.core.exceptions import LifeSmartAPIError

        client = self._client(hass)
        client._async_call_api = AsyncMock(return_value={"code": 0})

        assert (
            await client._async_ir_control("dev", {"category": "tv", "brand": "sony"})
            == -1
        )
        assert (
            await client._async_ir_control(
                "dev",
                {
                    "agt": "agt",
                    "category": "tv",
                    "brand": "sony",
                    "keys": ["POWER"],
                    "idx": "idx",
                },
            )
            == 0
        )
        keys_params = client._async_call_api.await_args.args[1]
        assert keys_params["me"] == "dev"
        assert keys_params["keys"] == '["POWER"]'

        assert (
            await client._async_ir_control(
                "acdev",
                {
                    "agt": "agt",
                    "me": "air",
                    "category": "ac",
                    "brand": "gree",
                    "keyDetail": {"x": 1},
                    "ai": "ai",
                },
            )
            == 0
        )
        ac_params = client._async_call_api.await_args.args[1]
        assert ac_params["keyDetail"] == {"x": 1}
        assert ac_params["ai"] == "ai"

        calls_before_raw_without_agt = client._async_call_api.await_count
        assert await client._async_send_ir_code("ir1", b"\x01\xfe") == -1
        assert client._async_call_api.await_count == calls_before_raw_without_agt

        assert (
            await client._async_send_ir_code(
                "ir1", {"agt": "agt", "me": "ir1", "codes": b"\x01\xfe"}
            )
            == 0
        )
        code_params = client._async_call_api.await_args.args[1]
        assert code_params["agt"] == "agt"
        assert code_params["me"] == "ir1"
        assert "01FE" in code_params["keys"]

        assert (
            await client._async_send_ir_code(
                "ir1", {"agt": "agt", "codes": [1, 2, 255]}
            )
            == 0
        )
        assert "0102FF" in client._async_call_api.await_args.args[1]["keys"]

        client._async_call_api.side_effect = LifeSmartAPIError("ir failed")
        with pytest.raises(LifeSmartAPIError, match="ir failed"):
            await client._async_ir_control(
                "dev", {"agt": "agt", "category": "tv", "brand": "sony", "idx": "idx"}
            )
        with pytest.raises(LifeSmartAPIError, match="ir failed"):
            await client._async_send_ir_code("ir1", {"agt": "agt", "codes": "AABB"})
        with pytest.raises(LifeSmartAPIError, match="ir failed"):
            await client._async_ir_raw_control("ir1", "AABB")
