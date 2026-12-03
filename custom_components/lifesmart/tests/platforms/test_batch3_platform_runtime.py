"""Batch3 high-yield platform/runtime behavior tests without real network/HA live."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.climate import HVACMode, FAN_HIGH, FAN_LOW, FAN_MEDIUM
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_EFFECT, ATTR_RGBW_COLOR

from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.command_dispatch import (
    get_io_command,
    get_io_command_with_value,
)
from ..utils.helpers import attach_hub, create_mock_hub, set_hub_devices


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


def _disable_write(entity):
    entity.async_write_ha_state = MagicMock()
    entity.entity_id = f"test.{entity.me}"
    return entity


def _fake_gen2_resolver(monkeypatch, source_mapping):
    """PURE UNIT climate parser shim using current Gen2 source_mapping shape."""

    class FakeResolver:
        def resolve_device_config(self, device):
            # PURE UNIT: climate.py expects native resolver results to carry
            # source_mapping; these injected mappings are parser-branch fixtures,
            # not release-positive device metadata.
            return SimpleNamespace(source_mapping=source_mapping, success=True)

    import custom_components.lifesmart.core.resolver as resolver_module

    monkeypatch.setattr(resolver_module, "get_device_resolver", lambda: FakeResolver())


def _expected_light_command(device, io_key, command_name, *, value=None):
    """Return async_send_single_command args from Gen2 light command metadata."""
    if value is None:
        expected = get_io_command(device, "light", io_key, command_name)
    else:
        expected = get_io_command_with_value(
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
            get_io_command_with_value(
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


class TestBatch3ClimateRuntime:
    def test_temperature_helper_prefers_v_then_raw_val_and_ignores_bad_values(self):
        from custom_components.lifesmart.climate import (
            _temperature_from_v_or_val_div_10,
        )

        assert (
            _temperature_from_v_or_val_div_10({"P4": {"v": 22.25, "val": 199}}, "P4")
            == 22.25
        )
        assert _temperature_from_v_or_val_div_10({"P4": {"val": "215"}}, "P4") == 21.5
        assert _temperature_from_v_or_val_div_10({"P4": {"val": "bad"}}, "P4") is None
        assert _temperature_from_v_or_val_div_10({}, "P4") is None

    def test_gen2_feature_parsing_supports_nested_config_and_heat_cool(
        self, monkeypatch
    ):
        from custom_components.lifesmart.climate import LifeSmartClimate

        _fake_gen2_resolver(
            monkeypatch,
            {
                "climate_config": {
                    "hvac_modes": {
                        "modes": {
                            "0": "cool",
                            "1": "heat_cool",
                            "2": "dry",
                            "3": "fan_only",
                        }
                    },
                    "fan_modes": {
                        "modes": {"0": "low", "1": "medium", "2": "high", "3": "auto"}
                    },
                    "temperature": {"range": [16, 32]},
                },
            },
        )
        climate = LifeSmartClimate(
            _device(
                "SL_NATURE",
                data={
                    "P1": {"type": CMD_TYPE_ON, "val": 1},
                    "P7": {"type": CMD_TYPE_ON, "val": 1},
                    "P4": {"val": 223},
                    "P8": {"val": 241},
                    "P9": {"val": 3},
                },
                name="Nested Climate",
            ),
            MagicMock(),
            "entry",
        )

        assert HVACMode.HEAT_COOL in climate.hvac_modes
        assert HVACMode.DRY in climate.hvac_modes
        assert climate.min_temp == 16
        assert climate.max_temp == 32
        assert climate.current_temperature == 22.3
        assert climate.target_temperature == 24.1
        assert climate.fan_mode in {FAN_HIGH, FAN_MEDIUM, FAN_LOW, "auto"}

    def test_missing_gen2_config_and_missing_updater_raise_real_errors(
        self, monkeypatch
    ):
        from custom_components.lifesmart.climate import LifeSmartClimate

        _fake_gen2_resolver(monkeypatch, {"name": "NO_CLIMATE_CONFIG"})
        with pytest.raises(ValueError, match="Missing Gen2 climate configuration"):
            LifeSmartClimate(_device("NO_CLIMATE_CONFIG"), MagicMock(), "entry")

        _fake_gen2_resolver(
            monkeypatch,
            {
                "climate_config": {
                    "hvac_modes": {"modes": {"1": "heat"}},
                },
            },
        )
        with pytest.raises(ValueError, match="Missing Gen2 climate state updater"):
            LifeSmartClimate(_device("UNKNOWN_CLIMATE"), MagicMock(), "entry")

    def test_climate_handle_update_raw_io_ignored_and_global_refresh_updates(
        self, hass, monkeypatch
    ):
        from custom_components.lifesmart.climate import LifeSmartClimate

        _fake_gen2_resolver(
            monkeypatch,
            {
                "climate_config": {
                    "hvac_modes": {"modes": {"1": "heat", "2": "auto"}},
                    "temperature": {"range": [5, 35]},
                },
            },
        )
        climate = _disable_write(
            LifeSmartClimate(
                _device(
                    "SL_CP_DN",
                    me="floor1",
                    data={
                        "P1": {"type": CMD_TYPE_ON, "val": 1},
                        "P4": {"v": 20},
                        "P3": {"v": 21},
                    },
                ),
                MagicMock(),
                "entry",
            )
        )
        climate.hass = hass
        before = climate.hvac_mode

        climate._handle_update({"type": CMD_TYPE_OFF, "val": 0})
        assert climate.hvac_mode == before
        climate.async_write_ha_state.assert_not_called()

        attach_hub(
            hass,
            create_mock_hub(
                [
                    _device(
                        "SL_CP_DN",
                        me="floor1",
                        data={
                            "P1": {"type": CMD_TYPE_ON, "val": (1 << 31) | 1},
                            "P4": {"v": 19.5},
                            "P3": {"v": 22.0},
                        },
                    )
                ],
                MagicMock(),
            ),
            entry_id="entry",
        )
        climate._handle_global_refresh()
        assert climate.hvac_mode == HVACMode.AUTO
        assert climate.current_temperature == 19.5
        climate.async_write_ha_state.assert_called_once()


class TestBatch3LightRuntime:
    @pytest.mark.asyncio
    async def test_亮度灯缺少亮度配置时使用乐观亮度并发送命令(self, caplog):
        from custom_components.lifesmart.light import LifeSmartBrightnessLight

        client = SimpleNamespace(async_send_single_command=AsyncMock())
        device = _device(
            "SL_LI_GD1",
            me="wall_dimmer1",
            data={"P1": {"type": CMD_TYPE_ON}},
            name="Brightness",
        )
        light = _disable_write(
            LifeSmartBrightnessLight(
                device,
                client,
                "entry",
                "P1",
            )
        )
        assert light.brightness is None
        assert "No brightness configuration" in caplog.text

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
    async def test_dimmer_clamps_optimistic_kelvin_and_sends_metadata_backed_multi_io_command(
        self,
    ):
        from custom_components.lifesmart.light import (
            LifeSmartDimmerLight,
            ATTR_COLOR_TEMP_KELVIN,
        )

        client = SimpleNamespace(async_send_multi_command=AsyncMock())
        device = _device(
            "SL_LI_WW",
            me="cct_bulb_v1",
            data={"P1": {"type": CMD_TYPE_ON, "val": 40}, "P2": {"val": 255}},
            name="Dimmer",
            ver="V1",
            full_cls="SL_LI_WW_V1",
        )
        light = _disable_write(
            LifeSmartDimmerLight(
                device,
                client,
                "entry",
            )
        )
        light._apply_optimistic_update(
            True, **{ATTR_BRIGHTNESS: 128, ATTR_COLOR_TEMP_KELVIN: 9999}
        )
        assert light.brightness == 128
        assert light.color_temp_kelvin == 6500

        # 规格基线 2.4.3 SL_LI_WW P2（raw:1886-1887）：0 表示暖光，255 表示冷光；
        # 下限 2700K（暖）下发 type=0xcf,val=0。
        await light.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 2700})
        client.async_send_multi_command.assert_awaited_once_with(
            device[HUB_ID_KEY],
            device[DEVICE_ID_KEY],
            _expected_light_multi_commands(
                device,
                [
                    ("P1", "set_brightness", 128),
                    ("P2", "set_color_temp", 0),
                ],
            ),
        )
        io_list = client.async_send_multi_command.await_args.args[2]
        assert io_list[1] == {"idx": "P2", "type": 0xCF, "val": 0}

    @pytest.mark.asyncio
    async def test_spot_rgb未知效果使用默认命令且错误回滚(self):
        from custom_components.lifesmart.light import LifeSmartSPOTRGBLight

        client = SimpleNamespace(
            async_send_single_command=AsyncMock(side_effect=RuntimeError("boom"))
        )
        device = _device(
            "SL_SPOT",
            me="spot_rgb1",
            data={"RGB": {"type": CMD_TYPE_OFF, "val": 0}},
            name="Spot",
        )
        light = _disable_write(
            LifeSmartSPOTRGBLight(
                device,
                client,
                "entry",
            )
        )
        light._attr_rgb_color = (1, 2, 3)
        light._attr_brightness = 12
        light._attr_effect = None

        with pytest.raises(Exception, match="Command failed: boom"):
            await light.async_turn_on(**{ATTR_EFFECT: "missing-effect"})
        _assert_light_single_command_once(client, device, "RGB", "on")
        assert light.is_on is False
        assert light.rgb_color == (1, 2, 3)
        assert light.brightness == 12

    @pytest.mark.asyncio
    async def test_quantum_rgbw_effect_commands_and_turn_off_error_rollback(self):
        from custom_components.lifesmart.light import (
            LifeSmartQuantumLight,
            ALL_EFFECT_LIST,
            ALL_EFFECT_MAP,
        )

        effect = next(name for name in ALL_EFFECT_LIST if name in ALL_EFFECT_MAP)
        client = SimpleNamespace(
            async_send_multi_command=AsyncMock(),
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
        light = _disable_write(
            LifeSmartQuantumLight(
                device,
                client,
                "entry",
            )
        )

        await light.async_turn_on(**{ATTR_EFFECT: effect})
        sent = client.async_send_multi_command.await_args.args[2]
        assert sent == _expected_light_multi_commands(
            device,
            [("P2", "set_scene", ALL_EFFECT_MAP[effect])],
        )
        _assert_light_single_command_once(client, device, "P1", "on")

        assert light.is_on is True
        with pytest.raises(RuntimeError, match="off failed"):
            await light.async_turn_off()
        assert light.is_on is True

    @pytest.mark.asyncio
    async def test_single_io_rgbw_garden_protocol_default_off_and_error_rollback(self):
        from custom_components.lifesmart.light import LifeSmartSingleIORGBWLight

        client = SimpleNamespace(async_send_single_command=AsyncMock())
        device = _device(
            "SL_LI_UG1",
            me="garden_rgbw1",
            data={"P1": {"type": CMD_TYPE_OFF, "val": 0}},
            name="Garden",
        )
        light = _disable_write(
            LifeSmartSingleIORGBWLight(
                device,
                client,
                "entry",
                "P1",
            )
        )
        assert light._encode_rgbw_value((0, 0, 0, 255)) == 100 << 24
        light._attr_rgbw_color = None

        await light.async_turn_on()
        _assert_light_single_command(
            client,
            device,
            "P1",
            "set_color_on",
            value=100 << 24,
        )

        light._attr_rgbw_color = None
        await light.async_turn_off()
        _assert_light_single_command(
            client,
            device,
            "P1",
            "set_color_off",
            value=100 << 24,
        )

        client.async_send_single_command.side_effect = RuntimeError("on failed")
        light._attr_is_on = False
        with pytest.raises(RuntimeError, match="on failed"):
            await light.async_turn_on(**{ATTR_RGBW_COLOR: (10, 20, 30, 40)})
        assert light.is_on is False

    @pytest.mark.asyncio
    async def test_dual_io_rgbw_default_paths_and_error_rollbacks(self):
        from custom_components.lifesmart.light import (
            LifeSmartDualIORGBWLight,
            DYN_EFFECT_LIST,
            DYN_EFFECT_MAP,
        )

        effect = next(name for name in DYN_EFFECT_LIST if name in DYN_EFFECT_MAP)
        client = SimpleNamespace(
            async_send_multi_command=AsyncMock(),
            async_send_single_command=AsyncMock(),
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
        light = _disable_write(
            LifeSmartDualIORGBWLight(
                device,
                client,
                "entry",
                "RGBW",
                "DYN",
            )
        )

        await light.async_turn_on()
        _assert_light_single_command_once(client, device, "RGBW", "on")

        light._attr_rgbw_color = None
        light._attr_effect = effect
        await light.async_turn_off()
        off_items = client.async_send_multi_command.await_args.args[2]
        assert off_items == _expected_light_multi_commands(
            device,
            [
                ("RGBW", "off", 0),
                ("DYN", "set_effect_off", DYN_EFFECT_MAP[effect]),
            ],
        )

        client.async_send_multi_command.side_effect = RuntimeError("multi failed")
        light._attr_is_on = True
        with pytest.raises(RuntimeError, match="multi failed"):
            await light.async_turn_off()
        assert light.is_on is True

    def test_light_handle_update_and_global_refresh_branches(self, hass):
        from custom_components.lifesmart.light import LifeSmartLight

        # SL_SW_IF3 switch channels are L1/L2/L3. Use a real light-platform
        # indicator IO from the docs/static mapping instead of pretending P1 is
        # a light; this keeps the strict constructor path release-positive.
        light_io = "dark1"
        light = _disable_write(
            LifeSmartLight(
                _device(
                    "SL_SW_IF3",
                    me="sw1",
                    data={light_io: {"type": CMD_TYPE_OFF, "val": 0}},
                ),
                MagicMock(),
                "entry",
                light_io,
            )
        )
        light.hass = hass

        light._handle_update({"type": CMD_TYPE_ON, "val": 1})
        assert light.is_on is True
        assert light._raw_device[DEVICE_DATA_KEY][light_io]["type"] == CMD_TYPE_ON

        hub = create_mock_hub([], MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry")
        hub.get_devices.return_value = [
            _device(
                "SL_SW_IF3",
                me="sw1",
                data={light_io: {"type": CMD_TYPE_OFF, "val": 0}},
            )
        ]
        light._handle_global_refresh()
        assert light.is_on is False

        set_hub_devices(
            entry,
            [
                {
                    k: v
                    for k, v in _device(
                        "SL_SW_IF3",
                        me="sw1",
                        data={light_io: {"type": CMD_TYPE_OFF, "val": 0}},
                    ).items()
                    if k != HUB_ID_KEY
                }
            ],
        )
        light._handle_global_refresh()


class TestBatch3OpenAPIClientRuntime:
    def _client(self, hass):
        from custom_components.lifesmart.core.client.openapi_client import (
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
        from custom_components.lifesmart.core.exceptions import LifeSmartAPIError

        client = self._client(hass)
        client._async_get_scene_list = AsyncMock(
            side_effect=RuntimeError("list failed")
        )
        with pytest.raises(RuntimeError, match="list failed"):
            await client._async_set_scene("agt", "scene")

        client._async_get_scene_list = AsyncMock(
            return_value=[{"name": "scene", "id": "s0"}]
        )
        client._async_call_api = AsyncMock(side_effect=RuntimeError("scene set failed"))
        with pytest.raises(RuntimeError, match="scene set failed"):
            await client._async_set_scene("agt", "scene")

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
        assert await client._async_delete_scene("agt", "bad") == -1

        client._async_call_api = AsyncMock(side_effect=LifeSmartAPIError("unsupported"))
        assert await client._async_add_scene("agt", "new", "[]") == -1
        assert await client._async_change_device_icon("dev", "mdi:lamp") == -1

    @pytest.mark.asyncio
    async def test_ir_control_and_raw_code_branches(self, hass):
        from custom_components.lifesmart.core.exceptions import LifeSmartAPIError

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
        assert (
            await client._async_ir_control(
                "dev", {"agt": "agt", "category": "tv", "brand": "sony", "idx": "idx"}
            )
            == -1
        )
        assert (
            await client._async_send_ir_code("ir1", {"agt": "agt", "codes": "AABB"})
            == -1
        )
        assert await client._async_ir_raw_control("ir1", "AABB") == -1
