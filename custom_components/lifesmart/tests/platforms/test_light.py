"""
针对 LifeSmart 灯光 (Light) 平台的单元和集成测试。

此测试套件验证 light 平台迁移到 LifeSmartDeviceEntity 之后的行为：
- 描述构造（build_light_description）与实体类映射。
- 每种灯光实体的初始属性、服务调用（开、关、亮度/颜色/色温/效果）与下发命令。
- 通过逐 IO 推送与全局刷新接收状态，整机灯的每个组成 IO 都会订阅。
- 命令成功之后才更新状态；命令失败时状态不变；错误按类型映射。
- 设备缺失为 unavailable、IO 缺失为 unknown 且保持可用。
规格依据：规格基线 PDF v2.32 p22、p25~p34、p83、p84。
"""

import copy
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    ColorMode,
)
from homeassistant.components.light.reproduce_state import async_reproduce_states
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart.light as light_module
from custom_components.lifesmart.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart.core.config.effect_mappings import (
    ALL_EFFECT_LIST,
    ALL_EFFECT_MAP,
    DYN_EFFECT_LIST,
    DYN_EFFECT_MAP,
)
from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    DOMAIN,
    MANUFACTURER,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart.light import (
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_KELVIN,
    LifeSmartBaseLight,
    LifeSmartCoverLight,
    LifeSmartDualIORGBWLight,
    LifeSmartLight,
    LifeSmartLightEntityDescription,
    LifeSmartSingleIORGBWLight,
    LifeSmartSPOTRGBWLight,
    build_light_description,
)

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_entity_unique_id,
    get_loaded_entry_id,
    patched_hub_setup,
    resolve_test_io_command,
)
from ..utils.typed_factories import create_gen2_devices, create_mock_config_data


# --- 辅助函数测试 ---
def test_decode_color_splits_wrgb_bytes():
    """4 字节颜色值：bit0~7 Blue、bit8~15 Green、bit16~23 Red、bit24~31 White。"""
    assert light_module._decode_color(0x00AABBCC) == (0xAA, 0xBB, 0xCC, 0)
    assert light_module._decode_color(0xDDEEFF00) == (0xEE, 0xFF, 0x00, 0xDD)
    assert light_module._decode_color(0x00000000) == (0, 0, 0, 0)
    assert light_module._decode_color(0xFFFFFFFF) == (255, 255, 255, 255)
    assert light_module._decode_color(0x12345678) == (0x34, 0x56, 0x78, 0x12)


@pytest.mark.parametrize("value", [None, "123", 1.5, True, -1, 0x1_0000_0000])
def test_decode_color_rejects_non_32_bit_int(value):
    """缺失、非整数、布尔或越界的颜色值为未知，不能伪装成黑色。"""
    assert light_module._decode_color(value) is None


def test_encode_color_round_trips_decode():
    assert light_module._encode_color(0x10, 0x20, 0x30) == 0x00102030
    assert light_module._encode_color(0x10, 0x20, 0x30, 0x40) == 0x40102030
    assert light_module._decode_color(0x40102030) == (0x10, 0x20, 0x30, 0x40)


def test_normalize_and_scale_helpers():
    assert light_module._normalize((0x12, 0x34, 0x56)) == (53, 154, 255)
    assert light_module._normalize((0, 0, 0)) is None
    assert light_module._scale((255, 0, 128), 128) == (128, 0, 64)
    assert light_module._byte(255) == 255
    assert light_module._byte(256) is None
    assert light_module._byte(True) is None


@pytest.mark.parametrize(
    ("value", "expected"), [(-5, 0), (0, 0), (1, 1), (3, 1), (128, 50), (300, 100)]
)
def test_to_device_range_keeps_nonzero_at_least_one(value, expected):
    """0~255 换算到 0~100：非零值至少为 1（规格 p29、p32 的 0 表示不亮）。"""
    assert light_module._to_device_range(value, 100) == expected


def test_effect_tables_match_main_names_and_spec_values():
    """效果名：21 个标准名与 main 完全相同；量子灯 12 个，「听音变色」沿用 main 的名称。"""
    assert len(DYN_EFFECT_MAP) == 21
    assert DYN_EFFECT_MAP["深蓝山脉"] == 0x8418CC80
    assert len(ALL_EFFECT_MAP) == 33
    assert ALL_EFFECT_MAP["听音变色(二代专属)"] == 0x07BD0990
    assert "听音变色(二代专属)" in ALL_EFFECT_LIST


# ==================== 测试套件 ====================


class TestLightSetup:
    """测试灯光平台的设置逻辑。"""

    @pytest.mark.asyncio
    async def test_setup_entry_creates_all_entities(
        self, hass: HomeAssistant, setup_integration_light_only: ConfigEntry
    ) -> None:
        """测试从共享 fixtures 成功设置所有灯光实体类型。"""
        actual_light_entities = hass.states.async_entity_ids(LIGHT_DOMAIN)
        assert len(actual_light_entities) > 0, "应该至少创建一个灯光实体"

        expected_entities = [
            "light.white_light_bulb",
            "light.smart_bulb_cool_warm",
            "light.rgbw_light_strip",
            "light.single_io_rgb_single_test_rgb",
            "light.spot_rgb_single_test_rgb",
            "light.spot_rgbw_light",
            "light.quantum_light",
            "light.wall_dimmer_light_p1",
            "light.outdoor_light_p1",
            "light.single_io_rgbw_single_test",
        ]
        created_entities = [e for e in expected_entities if e in actual_light_entities]
        assert (
            len(created_entities) >= 3
        ), f"应该创建至少 3 个预期的实体，实际创建: {created_entities}"
        for entity_id in created_entities:
            state = hass.states.get(entity_id)
            assert state is not None, f"{entity_id} 应有状态"
            assert state.state in [
                STATE_ON,
                STATE_OFF,
                STATE_UNKNOWN,
                STATE_UNAVAILABLE,
            ]

        # 确认非灯光设备或子项没有被错误创建
        assert hass.states.get("light.garage_door_p2") is None, "车库门不应该作为灯光实体"
        assert hass.states.get("light.3_gang_switch_l1") is None, "3路开关应为 switch"


def _state(hass: HomeAssistant, entity_id: str):
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} should exist in current Gen2 light fixture"
    return state


def _light_fixture_devices() -> list[dict]:
    """Rebuild the Gen2 light fixture devices used by setup_integration_light_only."""
    devices = create_gen2_devices(
        [
            "SL_LI_WW",
            "SL_LI_WW",
            "SL_CT_RGBW",
            "SL_SC_RGB",
            "SL_SPOT",
            "MSL_IRCTL",
            "OD_WE_QUAN",
            "SL_LI_GD1",
            "SL_LI_UG1",
            "SL_LI_RGBW",
        ]
    )
    devices[0]["name"] = "White Light Bulb"
    devices[1]["name"] = "Smart Bulb Cool Warm"
    return devices


def _device_for_entity(hass: HomeAssistant, entity_id: str) -> dict:
    """经实体与设备注册表（三元组标识符）取回实体背后的夹具设备。"""
    entity_entry = er.async_get(hass).async_get(entity_id)
    assert entity_entry is not None, f"{entity_id} 应已注册"
    device_entry = dr.async_get(hass).async_get(entity_entry.device_id)
    assert device_entry is not None
    _, agt, me = next(i for i in device_entry.identifiers if i[0] == DOMAIN)
    for device in _light_fixture_devices():
        if device["agt"] == agt and device["me"] == me:
            return device
    raise AssertionError(f"No Gen2 light fixture device matches {entity_id}")


def _expected_light_command(
    device: dict,
    io_key: str,
    command_names: str | tuple[str, ...] | list[str],
    value=None,
) -> tuple[str, int, object]:
    """Return expected write command from production Gen2 command metadata."""
    if isinstance(command_names, str):
        command_names = (command_names,)
    last_error: AssertionError | None = None
    for command_name in command_names:
        try:
            if value is None:
                command = resolve_test_io_command(device, "light", io_key, command_name)
            else:
                command = resolve_test_io_command(
                    device, "light", io_key, command_name, value
                )
        except AssertionError as err:
            last_error = err
            continue
        return command.idx, command.command_type, command.val
    if last_error is not None:
        raise last_error
    raise AssertionError(f"No command names supplied for {device['me']} {io_key}")


def _assert_last_light_single_command(
    mock_client: MagicMock,
    device: dict,
    io_key: str,
    command_names: str | tuple[str, ...] | list[str],
    value=None,
) -> None:
    """Assert a single light write used Gen2 metadata-derived command values."""
    idx, command_type, val = _expected_light_command(
        device, io_key, command_names, value
    )
    mock_client.async_send_single_command.assert_called_with(
        device["agt"], device["me"], idx, command_type, val
    )


def _expected_light_multi_commands(device: dict, specs: list[tuple]) -> list[dict]:
    """Build expected multi-command payload from Gen2 command metadata specs."""
    expected = []
    for io_key, command_names, *value_parts in specs:
        value = value_parts[0] if value_parts else None
        idx, command_type, val = _expected_light_command(
            device, io_key, command_names, value
        )
        expected.append({"idx": idx, "type": command_type, "val": val})
    return expected


def _assert_last_light_multi_command(
    mock_client: MagicMock, device: dict, specs: list[tuple]
) -> None:
    """Assert a multi-light write used Gen2 metadata-derived command values."""
    mock_client.async_send_multi_command.assert_called_with(
        device["agt"], device["me"], _expected_light_multi_commands(device, specs)
    )


async def _call_light(hass: HomeAssistant, service: str, entity_id: str, **data):
    await hass.services.async_call(
        LIGHT_DOMAIN,
        service,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


async def _dispatch_entity_update(hass: HomeAssistant, entity_id: str, payload: dict):
    """向单 IO 灯实体的 IO 推送信号（unique_id 即该 IO 的信号后缀）。"""
    unique_id = get_entity_unique_id(hass, entity_id)
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), unique_id),
        payload,
    )
    await hass.async_block_till_done()


async def _dispatch_io_update(
    hass: HomeAssistant, device: dict, io_key: str, payload: dict
):
    """向整机灯的某个组成 IO 推送信号。"""
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(
        hass, push_signal(get_loaded_entry_id(hass), unique_id), payload
    )
    await hass.async_block_till_done()


class TestLifeSmartBrightnessLight:
    """Active Gen2 coverage for LifeSmartBrightnessLight (SL_LI_GD1 P1，规格书 p31)。"""

    ENTITY_ID = "light.wall_dimmer_light_p1"
    SUB_KEY = "P1"

    @pytest.mark.asyncio
    async def test_initial_properties(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get("color_mode") == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_BRIGHTNESS) == 100

    @pytest.mark.asyncio
    async def test_turn_on_off_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, "set_brightness_off", 100
        )

        await _call_light(hass, SERVICE_TURN_ON, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_ON
        _assert_last_light_single_command(mock_client, device, self.SUB_KEY, "on", 1)

    @pytest.mark.asyncio
    async def test_turn_off_unknown_brightness_falls_back_to_off(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_entity_update(hass, self.ENTITY_ID, {"type": CMD_TYPE_ON})
        assert _state(hass, self.ENTITY_ID).attributes.get(ATTR_BRIGHTNESS) is None

        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_single_command(mock_client, device, self.SUB_KEY, "off", 0)

    @pytest.mark.asyncio
    async def test_attribute_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 150}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 150
        _assert_last_light_single_command(
            mock_client,
            device,
            self.SUB_KEY,
            ("set_brightness_on", "set_brightness", "set_value"),
            150,
        )

    @pytest.mark.asyncio
    async def test_state_update(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_OFF, "val": 50}
        )
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF

        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_ON, "val": 75}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 75

    @pytest.mark.asyncio
    async def test_out_of_range_brightness_is_unknown(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_ON, "val": 300}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) is None

    @pytest.mark.asyncio
    async def test_api_failure_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        initial = _state(hass, self.ENTITY_ID)
        mock_client.async_send_single_command.side_effect = Exception("API Error")
        with pytest.raises(Exception, match="API Error|Command failed"):
            await _call_light(
                hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 200}
            )
        final = _state(hass, self.ENTITY_ID)
        assert final.state == initial.state
        assert final.attributes.get(ATTR_BRIGHTNESS) == initial.attributes.get(
            ATTR_BRIGHTNESS
        )


class TestLifeSmartDimmerLight:
    """Active Gen2 coverage for LifeSmartDimmerLight (current SL_LI_WW，p30、p34)。"""

    ENTITY_ID = "light.white_light_bulb"

    @pytest.mark.asyncio
    async def test_initial_properties(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get("color_mode") == ColorMode.COLOR_TEMP
        assert state.attributes.get(ATTR_BRIGHTNESS) == 100
        # 规格基线 2.4.3 SL_LI_WW P2（raw:1886-1887）：[0,255]，0 表示暖光，
        # 255 表示冷光；工厂 P2 val=27 按线性插值映射到 [min_kelvin, max_kelvin]。
        expected_kelvin = DEFAULT_MIN_KELVIN + (27 / 255.0) * (
            DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN
        )
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == pytest.approx(
            expected_kelvin, abs=1
        )

    @pytest.mark.asyncio
    async def test_turn_on_off_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_single_command(mock_client, device, "P1", "off", 0)

        await _call_light(hass, SERVICE_TURN_ON, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_ON
        _assert_last_light_single_command(mock_client, device, "P1", "on", 1)

    @pytest.mark.asyncio
    async def test_attribute_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        kelvin = 3726
        # 规格基线 2.4.3 SL_LI_WW P2（raw:1886-1887）：0 暖光、255 冷光，
        # 下发 type=0xcf,val=色温值；Kelvin 按线性比例映射到 [0,255]。
        expected_temp_val = round(
            ((kelvin - DEFAULT_MIN_KELVIN) / (DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN))
            * 255
        )
        await _call_light(
            hass,
            SERVICE_TURN_ON,
            self.ENTITY_ID,
            **{ATTR_BRIGHTNESS: 200, ATTR_COLOR_TEMP_KELVIN: kelvin},
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 200
        # 状态由下发的 [0,255] 色温值换算回来，与请求值相差不超过一个色温步长
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == pytest.approx(
            kelvin, abs=15
        )
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                ("P1", ("set_brightness_on", "set_brightness", "set_value"), 200),
                ("P2", ("set_color_temp",), expected_temp_val),
            ],
        )

    @pytest.mark.asyncio
    async def test_only_brightness_does_not_send_color_temp(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        current = _state(hass, self.ENTITY_ID).attributes[ATTR_COLOR_TEMP_KELVIN]
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 64}
        )
        # 规格 p30：设置亮度只对 P1 下发；色温保持当前
        _assert_last_light_multi_command(
            mock_client, device, [("P1", ("set_brightness",), 64)]
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes[ATTR_COLOR_TEMP_KELVIN] == current

    @pytest.mark.asyncio
    async def test_color_temp_state_follows_spec_direction(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        """规格基线 2.4.3 SL_LI_WW P2（raw:1886-1887）：0 暖光，255 冷光。"""
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_io_update(
            hass, device, "P1", {"type": CMD_TYPE_ON, "val": 100}
        )
        # P2 val=0（暖光）→ min_kelvin
        await _dispatch_io_update(hass, device, "P2", {"val": 0})
        assert (
            _state(hass, self.ENTITY_ID).attributes.get(ATTR_COLOR_TEMP_KELVIN)
            == DEFAULT_MIN_KELVIN
        )

        # P2 val=255（冷光）→ max_kelvin
        await _dispatch_io_update(hass, device, "P2", {"val": 255})
        assert (
            _state(hass, self.ENTITY_ID).attributes.get(ATTR_COLOR_TEMP_KELVIN)
            == DEFAULT_MAX_KELVIN
        )

        # 中间值按线性插值
        await _dispatch_io_update(hass, device, "P2", {"val": 128})
        expected_kelvin = DEFAULT_MIN_KELVIN + (128 / 255.0) * (
            DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN
        )
        assert _state(hass, self.ENTITY_ID).attributes.get(
            ATTR_COLOR_TEMP_KELVIN
        ) == pytest.approx(expected_kelvin, abs=1)

    @pytest.mark.asyncio
    async def test_color_temp_command_follows_spec_direction(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        """规格基线 2.4.3 SL_LI_WW P2（raw:1886-1887）：下发 type=0xcf,val=色温值，
        0 表示暖光，255 表示冷光。"""
        device = _device_for_entity(hass, self.ENTITY_ID)
        for kelvin, expected_temp_val in (
            (DEFAULT_MIN_KELVIN, 0),
            (DEFAULT_MAX_KELVIN, 255),
        ):
            await _call_light(
                hass,
                SERVICE_TURN_ON,
                self.ENTITY_ID,
                **{ATTR_BRIGHTNESS: 200, ATTR_COLOR_TEMP_KELVIN: kelvin},
            )
            _assert_last_light_multi_command(
                mock_client,
                device,
                [
                    ("P1", ("set_brightness_on", "set_brightness", "set_value"), 200),
                    ("P2", ("set_color_temp",), expected_temp_val),
                ],
            )
            io_list = mock_client.async_send_multi_command.call_args.args[2]
            assert io_list[1] == {"idx": "P2", "type": 0xCF, "val": expected_temp_val}

    @pytest.mark.asyncio
    async def test_state_update(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_io_update(
            hass, device, "P1", {"type": CMD_TYPE_OFF, "val": 10}
        )
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        await _dispatch_io_update(hass, device, "P2", {"val": 200})
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF

    @pytest.mark.asyncio
    async def test_api_failure_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        initial = _state(hass, self.ENTITY_ID)
        mock_client.async_send_multi_command.side_effect = Exception("API Error")
        with pytest.raises(Exception, match="API Error|Command failed"):
            await _call_light(
                hass,
                SERVICE_TURN_ON,
                self.ENTITY_ID,
                **{ATTR_BRIGHTNESS: 200, ATTR_COLOR_TEMP_KELVIN: 4000},
            )
        final = _state(hass, self.ENTITY_ID)
        assert final.state == initial.state
        assert final.attributes.get(ATTR_BRIGHTNESS) == initial.attributes.get(
            ATTR_BRIGHTNESS
        )
        assert final.attributes.get(ATTR_COLOR_TEMP_KELVIN) == pytest.approx(
            initial.attributes.get(ATTR_COLOR_TEMP_KELVIN)
        )


class TestLifeSmartQuantumLight:
    """Active Gen2 coverage for LifeSmartQuantumLight（OD_WE_QUAN，p29、p30、p83、p84）。"""

    ENTITY_ID = "light.quantum_light"

    @pytest.mark.asyncio
    async def test_initial_properties(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get("color_mode") == ColorMode.RGB
        # 规格 p29：P1 亮度 [0,100]，工厂 val=100 即最亮，换算为 HA 的 255
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert list(state.attributes.get(ATTR_EFFECT_LIST)) == ALL_EFFECT_LIST

    @pytest.mark.asyncio
    async def test_turn_on_off_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_single_command(mock_client, device, "P1", "off", 0)
        mock_client.async_send_multi_command.assert_not_called()

        await _call_light(hass, SERVICE_TURN_ON, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_ON
        _assert_last_light_single_command(mock_client, device, "P1", "on", 1)

    @pytest.mark.asyncio
    async def test_attribute_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_EFFECT: "魔力红"}
        )
        assert _state(hass, self.ENTITY_ID).attributes.get(ATTR_EFFECT) == "魔力红"
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                (
                    "P2",
                    ("set_color_on", "set_scene", "set_effect_on"),
                    ALL_EFFECT_MAP["魔力红"],
                )
            ],
        )
        _assert_last_light_single_command(mock_client, device, "P1", "on", 1)

        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_RGB_COLOR: (10, 20, 30)}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_RGB_COLOR) == (10, 20, 30)
        assert state.attributes.get(ATTR_EFFECT) is None
        _assert_last_light_multi_command(
            mock_client,
            device,
            [("P2", ("set_color_on", "set_scene", "set_effect_on"), 0x000A141E)],
        )

    @pytest.mark.asyncio
    async def test_brightness_write_scales_to_p1_range(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        """规格 p29：P1 亮度 [0,100]；HA 128 → 50（type=0xcf）；灯已开，不再补发
        P1 开灯。"""
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 128}
        )
        _assert_last_light_multi_command(
            mock_client, device, [("P1", ("set_brightness",), 50)]
        )
        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, self.ENTITY_ID).attributes.get(ATTR_BRIGHTNESS) == 128

    @pytest.mark.asyncio
    async def test_brightness_write_is_clamped_to_p1_range(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 255}
        )
        _assert_last_light_multi_command(
            mock_client, device, [("P1", ("set_brightness",), 100)]
        )

    @pytest.mark.asyncio
    async def test_state_update(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        # P1 val=50（规格 [0,100]）→ HA 亮度 128；P2 白光字节大于 0 为动态模式，不是颜色
        await _dispatch_io_update(hass, device, "P1", {"type": CMD_TYPE_ON, "val": 50})
        await _dispatch_io_update(hass, device, "P2", {"val": 0x100A141E})
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_RGB_COLOR) is None

    @pytest.mark.asyncio
    async def test_out_of_range_p1_is_unknown_brightness(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_io_update(
            hass, device, "P1", {"type": CMD_TYPE_ON, "val": 200}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) is None

    @pytest.mark.asyncio
    async def test_api_failure_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        initial = _state(hass, self.ENTITY_ID)
        mock_client.async_send_multi_command.side_effect = HomeAssistantError(
            "API Error"
        )
        with pytest.raises(HomeAssistantError, match="API Error"):
            await _call_light(
                hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_EFFECT: "魔力红"}
            )
        final = _state(hass, self.ENTITY_ID)
        assert final.state == initial.state
        assert final.attributes.get(ATTR_EFFECT) == initial.attributes.get(ATTR_EFFECT)
        assert final.attributes.get(ATTR_RGB_COLOR) == initial.attributes.get(
            ATTR_RGB_COLOR
        )


class TestLifeSmartSingleIORGBWLight:
    """Active Gen2 coverage for LifeSmartSingleIORGBWLight using SL_LI_UG1（p32）。"""

    ENTITY_ID = "light.outdoor_light_p1"
    SUB_KEY = "P1"

    @pytest.mark.asyncio
    async def test_initial_properties(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get("color_mode") == ColorMode.RGBW
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert state.attributes.get(ATTR_RGBW_COLOR) == (0, 0, 0, 255)

    @pytest.mark.parametrize(
        ("service_data", "command_names", "expected_val"),
        [
            # 规格 p32：开灯 type=0x81,val=1
            ({}, "on", 1),
            # 只给颜色：归一后乘当前亮度 255
            ({ATTR_RGBW_COLOR: (10, 20, 30, 40)}, "set_color_on", 0x644080BF),
            ({ATTR_EFFECT: "魔力红"}, "set_color_on", DYN_EFFECT_MAP["魔力红"]),
            ({ATTR_BRIGHTNESS: 128}, "set_color_on", 50 << 24),
        ],
    )
    @pytest.mark.asyncio
    async def test_turn_on_protocol(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        setup_integration,
        service_data,
        command_names,
        expected_val,
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_ON, self.ENTITY_ID, **service_data)
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, command_names, expected_val
        )

    @pytest.mark.asyncio
    async def test_turn_off_protocol(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        """颜色已知时 type=0xfe 带当前颜色值关灯（保留颜色）。"""
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, "set_color_off", 100 << 24
        )

    @pytest.mark.asyncio
    async def test_turn_off_with_unknown_color_sends_plain_off(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        """规格 p32：颜色未知时关灯 type=0x80,val=0。"""
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_entity_update(hass, self.ENTITY_ID, {"type": CMD_TYPE_ON})
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        _assert_last_light_single_command(mock_client, device, self.SUB_KEY, "off", 0)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF

    @pytest.mark.asyncio
    async def test_state_update(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_ON, "val": 0x320A141E}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        # 最大通道是白光 50 → 128，各通道按它归一（规格 p32）
        assert state.attributes.get(ATTR_RGBW_COLOR) == (20, 40, 60, 255)

    @pytest.mark.asyncio
    async def test_dynamic_threshold_is_128(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        """规格 p32：White 在 [0,100] 为白光，大于等于 128 为动态模式。"""
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_ON, "val": 0x64000000}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_EFFECT) is None
        await _dispatch_entity_update(
            hass,
            self.ENTITY_ID,
            {"type": CMD_TYPE_ON, "val": DYN_EFFECT_MAP["海浪"]},
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_EFFECT) == "海浪"
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert state.attributes.get(ATTR_RGBW_COLOR) is None

    @pytest.mark.parametrize("val", [0x650A141E, 0x7F0A141E])
    @pytest.mark.asyncio
    async def test_undefined_white_gap_yields_unknown_brightness_and_color(
        self, hass: HomeAssistant, setup_integration_light_only, val: int
    ):
        """规格 p32：White 在 101~127 为未定义区间，不输出越界亮度或颜色。"""
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_ON, "val": val}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.asyncio
    async def test_encode_rgbw_clamps_white_to_spec_range(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        """编程态越界输入下，_encode_rgbw 仍将白光钳制在 [0, 100]。"""
        entity = hass.data["entity_components"][LIGHT_DOMAIN].get_entity(self.ENTITY_ID)
        assert isinstance(entity, LifeSmartSingleIORGBWLight)
        assert entity._encode_rgbw(10, 20, 30, -5) == 0x000A141E
        assert entity._encode_rgbw(10, 20, 30, 300) == 0x640A141E

    @pytest.mark.asyncio
    async def test_cn_if_dyn_hides_color_and_brightness_scales_white(
        self, hass: HomeAssistant, mock_hub_for_testing
    ):
        """SL_CN_IF P4（规格 p26）是 RGB 灯：动态态没有颜色，仅调亮度按白色缩放且
        W=0。"""
        device = {
            "agt": create_gen2_devices(["SL_LI_GD1"])[0]["agt"],
            "me": "cn_if_a37",
            "devtype": "SL_CN_IF",
            "name": "Flow Curtain",
            "data": {"P4": {"type": CMD_TYPE_ON, "val": DYN_EFFECT_MAP["青草"]}},
            "stat": 1,
            "ver": "0.0.0.7",
        }
        client = _a37_client()
        async with _a37_loaded_entry(hass, [device], client):
            entity_id = _a37_entity_id(hass, device, "P4")
            state = _state(hass, entity_id)
            assert state.attributes.get(ATTR_EFFECT) == "青草"
            assert state.attributes.get(ATTR_SUPPORTED_COLOR_MODES) == [ColorMode.RGB]
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
            assert state.attributes.get(ATTR_RGB_COLOR) is None
            assert state.attributes.get(ATTR_BRIGHTNESS) == 255

            await _call_light(
                hass, SERVICE_TURN_ON, entity_id, **{ATTR_BRIGHTNESS: 128}
            )

            _assert_last_light_single_command(
                client, device, "P4", "set_color_on", 0x00808080
            )

    @pytest.mark.asyncio
    async def test_api_failure_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        initial = _state(hass, self.ENTITY_ID)
        mock_client.async_send_single_command.side_effect = HomeAssistantError(
            "API Error"
        )
        with pytest.raises(HomeAssistantError, match="API Error"):
            await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        final = _state(hass, self.ENTITY_ID)
        assert final.state == initial.state
        assert final.attributes.get(ATTR_RGBW_COLOR) == initial.attributes.get(
            ATTR_RGBW_COLOR
        )


class TestLifeSmartDualIORGBWLight:
    """Active Gen2 coverage for LifeSmartDualIORGBWLight using SL_CT_RGBW（p28、p29）。"""

    ENTITY_ID = "light.rgbw_light_strip"
    COLOR_IO = "RGBW"
    EFFECT_IO = "DYN"
    INITIAL_RGBW = (255, 0, 0, 0)
    INITIAL_COLOR_VAL = 0x00FF0000
    HALF_BRIGHTNESS_VAL = 0x00800000

    @pytest.mark.asyncio
    async def test_initial_properties(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get("color_mode") == ColorMode.RGBW
        assert state.attributes.get(ATTR_RGBW_COLOR) == self.INITIAL_RGBW
        assert state.attributes.get(ATTR_EFFECT) is None
        assert list(state.attributes.get(ATTR_EFFECT_LIST)) == DYN_EFFECT_LIST

    @pytest.mark.asyncio
    async def test_turn_on_off_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                (self.COLOR_IO, "set_color_off", self.INITIAL_COLOR_VAL),
                (self.EFFECT_IO, "off", 0),
            ],
        )

        await _call_light(hass, SERVICE_TURN_ON, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_ON
        _assert_last_light_single_command(mock_client, device, self.COLOR_IO, "on", 1)

    @pytest.mark.asyncio
    async def test_effect_and_color_priority(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_EFFECT: "魔力红"}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_EFFECT) == "魔力红"
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                (self.COLOR_IO, "on", 1),
                (
                    self.EFFECT_IO,
                    ("set_effect_on", "set_color_on"),
                    DYN_EFFECT_MAP["魔力红"],
                ),
            ],
        )

        # 设置颜色时必须同时关闭 DYN（DYN 优先级高于 RGBW）；
        # rgbw_color 归一到最大通道 255：(10,20,30,40) → (64,128,191,255)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_RGBW_COLOR: (10, 20, 30, 40)}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) == (64, 128, 191, 255)
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                (self.COLOR_IO, "set_color_on", 0xFF4080BF),
                (self.EFFECT_IO, "off", 0),
            ],
        )

    @pytest.mark.asyncio
    async def test_brightness_scales_current_color(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 128}
        )
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                (self.COLOR_IO, "set_color_on", self.HALF_BRIGHTNESS_VAL),
                (self.EFFECT_IO, "off", 0),
            ],
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_RGBW_COLOR) == self.INITIAL_RGBW

    @pytest.mark.asyncio
    async def test_turn_off_keeps_active_effect(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        """DYN 开启时关灯：RGBW 保留颜色值，DYN 带当前动态值关闭。"""
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_io_update(
            hass,
            device,
            self.EFFECT_IO,
            {"type": CMD_TYPE_ON, "val": DYN_EFFECT_MAP["魔力红"]},
        )
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        _assert_last_light_multi_command(
            mock_client,
            device,
            [
                (self.COLOR_IO, "set_color_off", self.INITIAL_COLOR_VAL),
                (
                    self.EFFECT_IO,
                    ("set_effect_off", "set_color_off"),
                    DYN_EFFECT_MAP["魔力红"],
                ),
            ],
        )

    @pytest.mark.asyncio
    async def test_state_update(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _dispatch_io_update(
            hass, device, self.COLOR_IO, {"type": CMD_TYPE_ON, "val": 0x11223344}
        )
        await _dispatch_io_update(
            hass,
            device,
            self.EFFECT_IO,
            {"type": CMD_TYPE_ON, "val": DYN_EFFECT_MAP["魔力红"]},
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == "魔力红"
        assert state.attributes.get(ATTR_RGBW_COLOR) is None

        # DYN 关闭后恢复 RGBW：(0x22,0x33,0x44,0x11) 归一到最大通道 255，亮度为 0x44
        await _dispatch_io_update(
            hass, device, self.EFFECT_IO, {"type": CMD_TYPE_OFF, "val": 0}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) == (128, 191, 255, 64)
        assert state.attributes.get(ATTR_BRIGHTNESS) == 0x44

    @pytest.mark.asyncio
    async def test_api_failure_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        initial = _state(hass, self.ENTITY_ID)
        mock_client.async_send_multi_command.side_effect = HomeAssistantError(
            "API Error"
        )
        with pytest.raises(HomeAssistantError, match="API Error"):
            await _call_light(
                hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_EFFECT: "魔力红"}
            )
        final = _state(hass, self.ENTITY_ID)
        assert final.state == initial.state
        assert final.attributes.get(ATTR_EFFECT) == initial.attributes.get(ATTR_EFFECT)
        assert final.attributes.get(ATTR_RGBW_COLOR) == initial.attributes.get(
            ATTR_RGBW_COLOR
        )


class TestLifeSmartSPOTRGBLight:
    """Active Gen2 coverage for LifeSmartSPOTRGBLight（p29、p34）。"""

    ENTITY_ID = "light.spot_rgb_single_test_rgb"
    SUB_KEY = "RGB"

    @pytest.mark.asyncio
    async def test_initial_properties(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get("color_mode") == ColorMode.RGB
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 128, 64)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert set(state.attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}

    @pytest.mark.asyncio
    async def test_turn_on_off_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, "set_color_off", 0xFF8040
        )

        await _call_light(hass, SERVICE_TURN_ON, self.ENTITY_ID)
        assert _state(hass, self.ENTITY_ID).state == STATE_ON
        _assert_last_light_single_command(mock_client, device, self.SUB_KEY, "on", 1)

    @pytest.mark.asyncio
    async def test_attribute_services(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_EFFECT: "魔力红"}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_EFFECT) == "魔力红"
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, "set_color_on", DYN_EFFECT_MAP["魔力红"]
        )

        # rgb_color 归一到最大通道 255：(10,20,30) → (85,170,255)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_RGB_COLOR: (10, 20, 30)}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_RGB_COLOR) == (85, 170, 255)
        assert state.attributes.get(ATTR_EFFECT) is None
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, "set_color_on", 0x55AAFF
        )

    @pytest.mark.asyncio
    async def test_brightness_scales_current_color(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        device = _device_for_entity(hass, self.ENTITY_ID)
        await _call_light(
            hass, SERVICE_TURN_ON, self.ENTITY_ID, **{ATTR_BRIGHTNESS: 128}
        )
        # (255,128,64) 按 128/255 缩放 → (128,64,32)
        _assert_last_light_single_command(
            mock_client, device, self.SUB_KEY, "set_color_on", 0x804020
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 128, 64)

    @pytest.mark.asyncio
    async def test_state_update(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": CMD_TYPE_ON, "val": DYN_EFFECT_MAP["海浪"]}
        )
        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == "海浪"

    @pytest.mark.asyncio
    async def test_api_failure_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        initial = _state(hass, self.ENTITY_ID)
        mock_client.async_send_single_command.side_effect = HomeAssistantError(
            "API Error"
        )
        with pytest.raises(HomeAssistantError, match="API Error"):
            await _call_light(hass, SERVICE_TURN_OFF, self.ENTITY_ID)
        final = _state(hass, self.ENTITY_ID)
        assert final.state == initial.state
        assert final.attributes.get(ATTR_RGB_COLOR) == initial.attributes.get(
            ATTR_RGB_COLOR
        )


class TestLifeSmartSPOTRGBWLight(TestLifeSmartDualIORGBWLight):
    """Active Gen2 coverage for LifeSmartSPOTRGBWLight（MSL_IRCTL，p33）。"""

    ENTITY_ID = "light.spot_rgbw_light"
    INITIAL_RGBW = (255, 0, 128, 0)
    INITIAL_COLOR_VAL = 0x00FF0080
    HALF_BRIGHTNESS_VAL = 0x00800040


class TestLifeSmartCoverLight:
    """Obsolete cover-light fixture has no current Gen2 light entity."""

    ENTITY_ID = "light.cover_light_p1"

    @pytest.mark.asyncio
    async def test_no_current_gen2_cover_light_fixture(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        assert hass.states.get(self.ENTITY_ID) is None


class TestLifeSmartOutdoorLight:
    """Outdoor light coverage is provided by TestLifeSmartSingleIORGBWLight."""


class TestLightObsoleteLegacyGuards:
    """Active Gen2-only assertions replacing obsolete pre-Gen2 light fixtures."""

    @pytest.mark.parametrize(
        "entity_id",
        [
            "light.cover_light_p1",
            "light.white_light_bulb_p1",
            "light.wall_dimmer_light",
            "light.dual_io_rgbw_single_test",
        ],
    )
    @pytest.mark.asyncio
    async def test_obsolete_legacy_light_entity_ids_are_not_created(
        self, hass: HomeAssistant, setup_integration_light_only, entity_id: str
    ):
        assert hass.states.get(entity_id) is None


class TestLightEffectValidation:
    """未知效果必须在下发前抛 command_not_supported，且不下发任何命令。"""

    @pytest.mark.parametrize(
        "entity_id",
        [
            "light.quantum_light",
            "light.rgbw_light_strip",
            "light.spot_rgbw_light",
            "light.spot_rgb_single_test_rgb",
            "light.outdoor_light_p1",
        ],
    )
    @pytest.mark.asyncio
    async def test_unknown_effect_raises_before_sending(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        setup_integration,
        entity_id: str,
    ):
        # 直接调实体方法，绕开 HA 核心对 effect_list 的前置校验
        entity = hass.data["entity_components"][LIGHT_DOMAIN].get_entity(entity_id)
        assert entity is not None
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.reset_mock()
        mock_client.async_send_multi_command.reset_mock()

        with pytest.raises(ServiceValidationError) as exc_info:
            await entity.async_turn_on(**{ATTR_EFFECT: "不存在"})

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "command_not_supported"
        assert exc_info.value.translation_placeholders == {
            "entity_id": entity_id,
            "command": "不存在",
        }
        mock_client.async_send_single_command.assert_not_called()
        mock_client.async_send_multi_command.assert_not_called()
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert after.attributes == before.attributes


class TestLightErrorHandlingAndEdgeCases:
    """Current Gen2 error/edge assertions that do not depend on obsolete fixtures."""

    @pytest.mark.asyncio
    async def test_quantum_light_unlisted_dynamic_value_is_named_by_value(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        entity_id = "light.quantum_light"
        device = _device_for_entity(hass, entity_id)
        unknown_effect_val = 0xFF112233
        await _dispatch_io_update(hass, device, "P2", {"val": unknown_effect_val})

        state = _state(hass, entity_id)
        # 附录没列出的动态值用带原值的名称表示，HA 场景才能存下并恢复
        assert state.attributes.get(ATTR_EFFECT) == "自定义动态 0xFF112233"
        # 规格 p30：White 大于 0 为动态模式，字节不是颜色
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS

    @pytest.mark.asyncio
    async def test_dimmer_missing_values_are_unknown(
        self, hass: HomeAssistant, setup_integration_light_only
    ):
        entity_id = "light.white_light_bulb"
        device = _device_for_entity(hass, entity_id)
        empty = {"type": CMD_TYPE_ON, "val": None}
        await _dispatch_io_update(hass, device, "P1", empty)
        await _dispatch_io_update(hass, device, "P2", empty)

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) is None
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) is None

    @pytest.mark.asyncio
    async def test_single_command_nonzero_result_raises_and_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        entity_id = "light.wall_dimmer_light_p1"
        initial = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 23

        with pytest.raises(HomeAssistantError) as exc_info:
            await _call_light(
                hass, SERVICE_TURN_ON, entity_id, **{ATTR_BRIGHTNESS: 200}
            )

        assert exc_info.value.translation_key == "command_failed"
        assert exc_info.value.translation_placeholders == {"code": "23"}
        final = _state(hass, entity_id)
        assert final.state == initial.state
        assert final.attributes == initial.attributes

    @pytest.mark.asyncio
    async def test_multi_command_nonzero_result_raises_and_keeps_state(
        self, hass: HomeAssistant, mock_client: MagicMock, setup_integration
    ):
        entity_id = "light.white_light_bulb"
        initial = _state(hass, entity_id)
        mock_client.async_send_multi_command.return_value = 77

        with pytest.raises(HomeAssistantError) as exc_info:
            await _call_light(
                hass,
                SERVICE_TURN_ON,
                entity_id,
                **{ATTR_BRIGHTNESS: 200, ATTR_COLOR_TEMP_KELVIN: 4000},
            )

        assert exc_info.value.translation_key == "command_failed"
        assert exc_info.value.translation_placeholders == {"code": "77"}
        final = _state(hass, entity_id)
        assert final.state == initial.state
        assert final.attributes == initial.attributes


# ============================================================================
# === A3-7 合同：描述构造、整机灯命名、设备注册表、错误映射与可用性 ===
# ============================================================================

_A37_ENTRY_ID = "light_a37_entry"
_PRIMARY_IO = {
    "SL_LI_GD1": "P1",
    "SL_LI_WW": "P1",
    "OD_WE_QUAN": "P1",
    "SL_CT_RGBW": "RGBW",
}
_DEVICE_LEVEL = frozenset({"SL_LI_WW", "OD_WE_QUAN", "SL_CT_RGBW", "MSL_IRCTL"})


def _a37_client(return_code: int = 0) -> MagicMock:
    """单、多命令下发都返回 return_code 的客户端替身（MagicMock 不等于 0）。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    client.async_send_multi_command = AsyncMock(return_value=return_code)
    return client


def _a37_device(
    devtype: str, me: str, name: str, data: dict | None = None, ver: str | None = "1.0"
) -> dict:
    """以工厂设备为基础改 me、名称、IO 数据与固件版本。"""
    device = copy.deepcopy(create_gen2_devices([devtype])[0])
    device["me"] = me
    device["name"] = name
    if data is not None:
        device["data"] = data
    if ver is None:
        device.pop("ver", None)
    else:
        device["ver"] = ver
    return device


def _a37_key(devtype: str) -> str:
    """整机灯的 unique_id 不含 IO 后缀，其余灯取 IO 键。"""
    return "" if devtype in _DEVICE_LEVEL else _PRIMARY_IO[devtype]


def _a37_entity_id(hass: HomeAssistant, device: dict, key: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        LIGHT_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], key),
    )


async def _a37_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a37_loaded_entry(hass, devices, client=None, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A37_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _a37_client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart.core.hub.LifeSmartHub.async_setup",
                        new=_a37_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _a37_refresh(hass: HomeAssistant) -> None:
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


class TestBuildLightDescription:
    """build_light_description 的校验、整机灯组成与按设备的换算常量。"""

    @staticmethod
    def _io(data_type: str, **extra) -> dict:
        return {
            "data_type": data_type,
            "processor_type": "direct_value",
            "commands": {
                "on": {"type": "CMD_TYPE_ON", "val": 1},
                "off": {"type": 0x80, "val": 0},
                **extra.pop("commands", {}),
            },
            **extra,
        }

    @pytest.mark.parametrize(
        ("data_type", "sub_key", "io_keys", "primary", "secondary"),
        [
            ("dimmer_light", "P1", ["P1", "P2"], "P1", "P2"),
            ("quantum_light", "P2", ["P1", "P2"], "P1", "P2"),
            ("dual_rgbw_light", "RGBW", ["RGBW", "DYN"], "RGBW", "DYN"),
            ("spot_rgbw_light", "RGBW", ["RGBW", "DYN"], "RGBW", "DYN"),
        ],
    )
    def test_device_level_description_has_empty_key_and_all_ios(
        self, data_type, sub_key, io_keys, primary, secondary
    ):
        platform_ios = {key: self._io("generic") for key in io_keys}
        platform_ios[sub_key] = self._io(data_type)

        description = build_light_description(sub_key, platform_ios)

        assert isinstance(description, LifeSmartLightEntityDescription)
        assert description.key == ""
        assert description.is_device_level is True
        assert description.data_type == data_type
        assert description.primary_io == primary
        assert description.secondary_io == secondary
        assert list(description.ios) == io_keys
        assert description.ios["P1" if "P1" in io_keys else "RGBW"].key == primary

    @pytest.mark.parametrize(
        "data_type",
        [
            "brightness_light",
            "spot_rgb_light",
            "single_io_rgbw_light",
            "indicator_light",
            "cover_light",
            "binary_switch",
            "generic",
        ],
    )
    def test_io_level_description_uses_sub_key(self, data_type):
        platform_ios = {
            "P1": self._io(data_type, range=[0, 255]),
            "P2": self._io("generic"),
        }

        description = build_light_description("P1", platform_ios)

        assert description.key == "P1"
        assert description.is_device_level is False
        assert description.primary_io == "P1"
        assert description.secondary_io is None
        assert list(description.ios) == ["P1"]

    def test_commands_are_resolved_to_int_types(self):
        platform_ios = {
            "P1": self._io(
                "generic", commands={"set_brightness": {"idx": "X", "type": 0xCF}}
            )
        }

        io = build_light_description("P1", platform_ios).ios["P1"]

        assert io.commands["on"].cmd_type == 0x81
        assert io.commands["on"].val == 1
        assert io.commands["on"].idx == "P1"
        assert io.commands["set_brightness"].idx == "X"
        assert io.commands["set_brightness"].val is None

    def test_missing_secondary_io_is_none(self):
        description = build_light_description(
            "P1", {"P1": self._io("dimmer_light")}
        )
        assert description.secondary_io is None
        assert list(description.ios) == ["P1"]

    def test_flags_are_taken_from_primary_io(self):
        platform_ios = {
            "P1": self._io(
                "indicator_light", has_color=True, has_brightness=False, range=None
            )
        }
        description = build_light_description("P1", platform_ios)
        assert description.has_color is True
        assert description.has_brightness is False
        assert description.has_color_temp is False
        assert description.value_range is None

    def test_empty_platform_ios_raises(self):
        with pytest.raises(ValueError, match="Missing light IO configs"):
            build_light_description("P1", {})

    def test_sub_key_not_in_platform_ios_raises(self):
        with pytest.raises(ValueError, match="P9 is not in the light IO configs"):
            build_light_description("P9", {"P1": self._io("generic")})

    def test_missing_processor_type_raises(self):
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_light_description("P1", {"P1": {"data_type": "generic"}})

    def test_missing_processor_type_on_secondary_io_raises(self):
        platform_ios = {
            "P1": self._io("dimmer_light"),
            "P2": {"data_type": "color_temperature"},
        }
        with pytest.raises(ValueError, match="Missing processor_type.*P2"):
            build_light_description("P1", platform_ios)

    @pytest.mark.parametrize(
        "value_range",
        [None, [0], [0, 1, 2], [5, 5], [9, 1], [0.0, 1.0], [True, 5], ["0", "9"]],
    )
    def test_indicator_brightness_mode_requires_explicit_int_range(self, value_range):
        io = self._io("indicator_light", has_color=False)
        if value_range is not None:
            io["range"] = value_range
        with pytest.raises(ValueError, match="indicator brightness range"):
            build_light_description("dark", {"dark": io})

    def test_indicator_brightness_mode_keeps_range(self):
        io = self._io("indicator_light", has_color=False, range=[0, 1023])
        description = build_light_description("dark", {"dark": io})
        assert description.value_range == (0, 1023)

    def test_indicator_rgb_mode_needs_no_range(self):
        io = self._io("indicator_light", has_color=True)
        description = build_light_description("dark", {"dark": io})
        assert description.value_range is None
        assert description.has_color is True

    @pytest.mark.parametrize(
        ("devtype", "white_scale", "threshold", "brightness_max"),
        [
            ("", 255, 1, 255),
            ("SL_CT_RGBW", 255, 1, 255),
            ("SL_LI_UG1", 100, 128, 255),
            ("SL_SC_RGB", 255, 128, 255),
            ("SL_SPOT", 255, 1, 255),
            ("OD_WE_IRCTL", 255, 1, 255),
            ("OD_WE_QUAN", 255, 1, 100),
        ],
    )
    def test_per_device_scaling_constants(
        self, devtype, white_scale, threshold, brightness_max
    ):
        description = build_light_description(
            "P1", {"P1": self._io("generic")}, devtype=devtype
        )
        assert description.white_scale == white_scale
        assert description.dyn_white_threshold == threshold
        assert description.brightness_max == brightness_max

    def test_class_map_covers_every_light_data_type(self):
        class_map = light_module._LIGHT_CLASS_MAP
        assert class_map
        for data_type, light_cls in class_map.items():
            assert isinstance(data_type, str) and data_type
            assert isinstance(light_cls, type)
            assert issubclass(light_cls, LifeSmartBaseLight), (data_type, light_cls)

        spec_light_data_types: set[str] = set()
        for spec in DEVICE_SPECS_DATA.values():
            if not isinstance(spec, dict):
                continue
            platform_sources = [spec.get("platforms")]
            version_modes = spec.get("version_modes")
            if isinstance(version_modes, dict):
                platform_sources.extend(
                    mode_cfg.get("platforms")
                    for mode_cfg in version_modes.values()
                    if isinstance(mode_cfg, dict)
                )
            for platforms in platform_sources:
                if not isinstance(platforms, dict):
                    continue
                light_cfg = platforms.get("light")
                io_configs = (
                    light_cfg.get("io_configs") if isinstance(light_cfg, dict) else None
                )
                if not isinstance(io_configs, dict):
                    continue
                for io_config in io_configs.values():
                    if isinstance(io_config, dict) and io_config.get("data_type"):
                        spec_light_data_types.add(io_config["data_type"])

        # 通用开关灯回退 LifeSmartLight（light.py:LifeSmartLight），辅助 IO 由复合灯主实体持有
        fallback_or_helper_data_types = {
            "binary_switch",
            "infrared_light",
            "generic",
            "color_temperature",
            "dynamic_effect",
        }
        dynamic_zigbee_light_data_types = {
            "zigbee_color_temp_light",
            "zigbee_rgb_ww_light",
        }
        expected_mapped = (
            spec_light_data_types - fallback_or_helper_data_types
        ) | dynamic_zigbee_light_data_types
        assert expected_mapped
        missing = expected_mapped - set(class_map)
        assert not missing, f"Unmapped light data_type(s): {sorted(missing)}"

        assert issubclass(LifeSmartLight, LifeSmartBaseLight)
        assert issubclass(LifeSmartSPOTRGBWLight, LifeSmartDualIORGBWLight)
        assert issubclass(LifeSmartCoverLight, LifeSmartLight)

    def test_every_spec_light_io_builds_a_description(self):
        """规格表里所有根级 light IO 都能构造描述，整机灯 key 为空串。

        SL_SW_DM1 的 data_type 是 brightness_light，但按型号算整机灯：main 的标识
        不带 _p1（main light.py:415-422），本线沿用以延续老实体。
        """
        built = 0
        for devtype, spec in DEVICE_SPECS_DATA.items():
            platform_ios = spec.get("platforms", {}).get("light", {}).get("io_configs")
            if not platform_ios:
                continue
            for sub_key, io_config in platform_ios.items():
                description = build_light_description(
                    sub_key, platform_ios, devtype=devtype
                )
                built += 1
                if devtype == "SL_SW_DM1" or io_config.get("data_type") in {
                    "dimmer_light",
                    "quantum_light",
                    "dual_rgbw_light",
                    "spot_rgbw_light",
                }:
                    assert description.key == "", devtype
                else:
                    assert description.key == sub_key, (devtype, sub_key)
        assert built > 0


class TestLightIntegrationContracts:
    """A3-7：light 平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_naming_for_device_level_and_io_level_lights(
        self, hass: HomeAssistant
    ):
        """T1：PARALLEL_UPDATES 为 0；整机灯无实体名，IO 灯取 IO 名称或键。"""
        assert light_module.PARALLEL_UPDATES == 0
        quantum = _a37_device("OD_WE_QUAN", "quan_a37", "Quantum A37")
        named = _a37_device(
            "SL_LI_GD1",
            "gd1_named",
            "Gd1 Named",
            {"P1": {"type": 0x81, "val": 10, "name": "Hall Lamp"}},
        )
        unnamed = _a37_device(
            "SL_LI_GD1", "gd1_plain", "Gd1 Plain", {"P1": {"type": 0x81, "val": 10}}
        )

        async with _a37_loaded_entry(hass, [quantum, named, unnamed]):
            registry = er.async_get(hass)
            quantum_id = _a37_entity_id(hass, quantum, "")
            assert quantum_id == "light.quantum_a37"
            quantum_entry = registry.async_get(quantum_id)
            assert quantum_entry.has_entity_name is True
            assert quantum_entry.original_name is None
            for device, expected in ((named, "Hall Lamp"), (unnamed, "P1")):
                entry = registry.async_get(_a37_entity_id(hass, device, "P1"))
                assert entry.has_entity_name is True
                assert entry.original_name == expected

    @pytest.mark.asyncio
    async def test_unique_ids_keep_the_baseline_formula(self, hass: HomeAssistant):
        """整机灯无 IO 后缀，其余灯为 generate_unique_id(devtype, agt, me, IO 键)。"""
        cases = [
            ("SL_LI_WW", ""),
            ("OD_WE_QUAN", ""),
            ("SL_CT_RGBW", ""),
            ("MSL_IRCTL", ""),
            ("SL_LI_GD1", "P1"),
            ("SL_SC_RGB", "RGB"),
            ("SL_SPOT", "RGB"),
            ("SL_LI_UG1", "P1"),
        ]
        devices = [
            _a37_device(devtype, f"uid_{devtype.lower()}", f"Uid {devtype}")
            for devtype, _ in cases
        ]

        async with _a37_loaded_entry(hass, devices):
            for device, (devtype, key) in zip(devices, cases, strict=True):
                entity_id = _a37_entity_id(hass, device, key)
                assert entity_id is not None, f"{devtype} 的 light 实体应已注册"
                entry = er.async_get(hass).async_get(entity_id)
                assert entry.unique_id == generate_unique_id(
                    devtype, device["agt"], device["me"], key
                )
            assert len(hass.states.async_entity_ids(LIGHT_DOMAIN)) == len(devices)

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """N5：三元组标识符、上级网关与固件版本（无版本为 None）。"""
        with_ver = _a37_device("SL_LI_GD1", "gd1_ver", "Gd1 Ver", ver="2.0.1")
        no_ver = _a37_device("SL_LI_GD1", "gd1_nover", "Gd1 No Ver", ver=None)

        async with _a37_loaded_entry(
            hass, [with_ver, no_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(with_ver["agt"])
            assert gateway_id is not None

            for device, sw_version in ((with_ver, "2.0.1"), (no_ver, None)):
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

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
    @pytest.mark.parametrize(
        ("devtype", "client_method", "service_data"),
        [
            ("SL_LI_GD1", "async_send_single_command", {ATTR_BRIGHTNESS: 200}),
            (
                "SL_LI_WW",
                "async_send_multi_command",
                {ATTR_BRIGHTNESS: 200, ATTR_COLOR_TEMP_KELVIN: 4000},
            ),
        ],
        ids=["single_command", "multi_command"],
    )
    @pytest.mark.asyncio
    async def test_command_error_mapping_keeps_state(
        self,
        hass: HomeAssistant,
        devtype,
        client_method,
        service_data,
        error,
        translation_key,
        reauth,
        placeholders,
    ):
        """T2：单、多命令失败都按类型映射；状态不变，仅凭据错误发起 reauth。"""
        device = _a37_device(devtype, "err_a37", "Err A37")
        client = _a37_client()
        method = getattr(client, client_method)
        if isinstance(error, int):
            method.return_value = error
        else:
            method.side_effect = error
        key = _a37_key(devtype)

        async with _a37_loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _a37_entity_id(hass, device, key)
            before = hass.states.get(entity_id)

            with pytest.raises(HomeAssistantError) as exc_info:
                await _call_light(hass, SERVICE_TURN_ON, entity_id, **service_data)

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)
            after = hass.states.get(entity_id)
            assert after.state == before.state
            assert after.attributes == before.attributes

    @pytest.mark.parametrize(
        ("devtype", "push_io"),
        [
            ("SL_LI_GD1", "P1"),
            ("SL_LI_WW", "P1"),
            ("SL_LI_WW", "P2"),
            ("OD_WE_QUAN", "P1"),
            ("OD_WE_QUAN", "P2"),
            ("SL_CT_RGBW", "RGBW"),
            ("SL_CT_RGBW", "DYN"),
        ],
    )
    @pytest.mark.asyncio
    async def test_missing_device_stays_unavailable_after_any_io_push(
        self, hass: HomeAssistant, devtype, push_io
    ):
        """T3：设备缺失致不可用；任一组成 IO 的推送不让实体恢复可用；回到设备表后实体可用。"""
        device = _a37_device(devtype, "avail_a37", "Avail A37")
        key = _a37_key(devtype)

        async with _a37_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a37_entity_id(hass, device, key)
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
            table = current_table(hass)
            get_devices.return_value = []
            await _a37_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _dispatch_io_update(
                hass, device, push_io, {"type": CMD_TYPE_ON, "val": 1}
            )
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

    @pytest.mark.parametrize("devtype", ["SL_LI_GD1", "OD_WE_QUAN", "SL_CT_RGBW"])
    @pytest.mark.asyncio
    async def test_missing_io_is_unknown_and_stays_available(
        self, hass: HomeAssistant, devtype
    ):
        """T3：设备数据里没有主 IO 时实体照常创建，状态未知而非不可用。"""
        device = _a37_device(devtype, "unk_a37", "Unk A37", {})
        key = _a37_key(devtype)
        primary = _PRIMARY_IO[devtype]

        async with _a37_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a37_entity_id(hass, device, key)
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            with_io = copy.deepcopy(device)
            with_io["data"][primary] = {"type": CMD_TYPE_ON, "val": 1}
            get_devices.return_value = [with_io]
            await _a37_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_ON

            get_devices.return_value = [device]
            await _a37_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_secondary_io_alone_does_not_make_light_on(
        self, hass: HomeAssistant
    ):
        """OD_WE_QUAN 只有 P2 数据：开关取主 IO P1，状态仍为 unknown；颜色可读。"""
        device = _a37_device(
            "OD_WE_QUAN", "sec_a37", "Sec A37", {"P2": {"val": 0x00FF0000}}
        )

        async with _a37_loaded_entry(hass, [device]):
            entity_id = _a37_entity_id(hass, device, "")
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            await _dispatch_io_update(
                hass, device, "P1", {"type": CMD_TYPE_ON, "val": 100}
            )
            state = hass.states.get(entity_id)
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)

    @pytest.mark.parametrize(
        ("devtype", "val", "rgb", "effect"),
        [
            # 规格 p29：SL_SC_RGB 的 White 大于等于 128 才是动态模式
            ("SL_SC_RGB", 0x7F0000FF, (0, 0, 255), None),
            ("SL_SC_RGB", 0x8218CC80, None, "青草"),
            # 规格 p34：SL_SPOT 的 White 大于 0 即动态模式，未列出的动态值无效果名
            ("SL_SPOT", 0x7F0000FF, None, None),
            ("SL_SPOT", 0x8218CC80, None, "青草"),
        ],
    )
    @pytest.mark.asyncio
    async def test_spot_rgb_dynamic_threshold_follows_device(
        self, hass: HomeAssistant, devtype, val, rgb, effect
    ):
        device = _a37_device(devtype, "thr_a37", "Thr A37")

        async with _a37_loaded_entry(hass, [device]):
            entity_id = _a37_entity_id(hass, device, "RGB")
            await _dispatch_io_update(
                hass, device, "RGB", {"type": CMD_TYPE_ON, "val": val}
            )
            state = hass.states.get(entity_id)
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_RGB_COLOR) == rgb
            assert state.attributes.get(ATTR_EFFECT) == effect

    @pytest.mark.asyncio
    async def test_success_updates_state_only_after_command(
        self, hass: HomeAssistant
    ):
        """命令成功后才写状态：先挂起命令时状态保持，完成后更新。"""
        device = _a37_device("SL_LI_GD1", "seq_a37", "Seq A37")
        client = _a37_client()
        gate_states: list[str] = []

        async def _record_state(*args, **kwargs) -> int:
            gate_states.append(hass.states.get(entity_id).state)
            return 0

        client.async_send_single_command.side_effect = _record_state

        async with _a37_loaded_entry(hass, [device], client):
            entity_id = _a37_entity_id(hass, device, "P1")
            assert hass.states.get(entity_id).state == STATE_ON

            await _call_light(hass, SERVICE_TURN_OFF, entity_id)

            assert gate_states == [STATE_ON]
            assert hass.states.get(entity_id).state == STATE_OFF

    @pytest.mark.asyncio
    async def test_io_level_light_ignores_other_io_pushes(self, hass: HomeAssistant):
        """单 IO 灯只订阅自己的 IO；其它 IO 的推送不改变其状态。"""
        device = _a37_device("SL_LI_GD1", "iso_a37", "Iso A37")

        async with _a37_loaded_entry(hass, [device]):
            entity_id = _a37_entity_id(hass, device, "P1")
            await _dispatch_io_update(
                hass, device, "P2", {"type": CMD_TYPE_OFF, "val": 0}
            )
            assert hass.states.get(entity_id).state == STATE_ON


def _sent_ios(client: MagicMock) -> list[tuple[str, int, int]]:
    """按 (idx, type, val) 汇总单命令与多命令下发的全部 IO。"""
    sent = [tuple(c.args[2:]) for c in client.async_send_single_command.call_args_list]
    for call in client.async_send_multi_command.call_args_list:
        sent += [(io["idx"], io["type"], io["val"]) for io in call.args[2]]
    return sent


class TestLightSceneRestore:
    """HA 场景：记下的状态经 light.reproduce_state 恢复后，下发原来的设备值。

    走 HA 自己的恢复代码：色彩模式对应的颜色缺失时它会直接放弃这盏灯
    （2026.8.0 components/light/reproduce_state.py 136-147）。
    """

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @staticmethod
    def _device(devtype: str, data: dict) -> dict:
        return {
            **_a37_device("SL_LI_GD1", "scene_d17", "Scene D17", data),
            "devtype": devtype,
        }

    @pytest.mark.parametrize(
        ("devtype", "key", "data", "other", "expected"),
        [
            # 彩色与白光：颜色、亮度都在同一个值里，恢复后逐字节一致
            ("SL_LI_UG1", "P1", {"P1": 0x00FF0000}, {"P1": 0x64000000}, None),
            ("SL_LI_UG1", "P1", {"P1": 0x00800000}, {"P1": 0x64000000}, None),
            ("SL_LI_UG1", "P1", {"P1": 0x32000000}, {"P1": 0x64000000}, None),
            ("SL_LI_UG1", "P1", {"P1": 0x14123456}, {"P1": 0x64000000}, None),
            ("SL_CN_IF", "P4", {"P4": 0x00402010}, {"P4": 0x000000FF}, None),
            ("SL_SC_RGB", "RGB", {"RGB": 0x00402010}, {"RGB": 0x000000FF}, None),
            ("SL_SPOT", "RGB", {"RGB": 0x00402010}, {"RGB": 0x000000FF}, None),
            (
                "OD_WE_QUAN",
                "",
                {"P1": 20, "P2": 0x00123456},
                {"P1": 100, "P2": 0x000000FF},
                [("P1", 0xCF, 20), ("P2", 0xFF, 0x00123456)],
            ),
            (
                "SL_CT_RGBW",
                "",
                {"RGBW": 0x40102030},
                {"RGBW": 0x000000FF},
                None,
            ),
            # 动态效果
            ("SL_LI_UG1", "P1", {"P1": 0x8318CC80}, {"P1": 0x64000000}, None),
            ("SL_CN_IF", "P4", {"P4": 0x8318CC80}, {"P4": 0x000000FF}, None),
            ("SL_SC_RGB", "RGB", {"RGB": 0x8318CC80}, {"RGB": 0x000000FF}, None),
            ("SL_SPOT", "RGB", {"RGB": 0x8318CC80}, {"RGB": 0x000000FF}, None),
            (
                "OD_WE_QUAN",
                "",
                {"P1": 20, "P2": 0x04810130},
                {"P1": 100, "P2": 0x000000FF},
                [("P1", 0xCF, 20), ("P2", 0xFF, 0x04810130)],
            ),
            (
                # 附录 3.2、3.3 都没列出的动态值，main 能原样恢复
                "OD_WE_QUAN",
                "",
                {"P1": 20, "P2": 0x03810690},
                {"P1": 100, "P2": 0x000000FF},
                [("P1", 0xCF, 20), ("P2", 0xFF, 0x03810690)],
            ),
            (
                "SL_CT_RGBW",
                "",
                {"RGBW": 0x00FF0000, "DYN": 0x8318CC80},
                {"DYN": None},
                [("RGBW", 0x81, 1), ("DYN", 0xFF, 0x8318CC80)],
            ),
        ],
        ids=[
            "ug1-red",
            "ug1-half-red",
            "ug1-half-white",
            "ug1-mixed",
            "cn-if-color",
            "sc-rgb-color",
            "spot-color",
            "quantum-color",
            "ct-rgbw-color",
            "ug1-effect",
            "cn-if-effect",
            "sc-rgb-effect",
            "spot-effect",
            "quantum-effect",
            "quantum-unlisted-effect",
            "ct-rgbw-effect",
        ],
    )
    @pytest.mark.asyncio
    async def test_scene_restores_original_device_value(
        self, hass: HomeAssistant, devtype, key, data, other, expected
    ):
        """记下状态 → 设备变成别的颜色 → 恢复：下发原值，状态与记下的一致。"""
        device = self._device(
            devtype,
            {io: {"type": CMD_TYPE_ON, "val": val} for io, val in data.items()},
        )
        client = _a37_client()

        async with _a37_loaded_entry(hass, [device], client):
            entity_id = _a37_entity_id(hass, device, key)
            saved = _state(hass, entity_id)
            assert saved.state == STATE_ON
            for io_key, val in other.items():
                off = {"type": CMD_TYPE_OFF, "val": 0}
                io = off if val is None else {"type": CMD_TYPE_ON, "val": val}
                await _dispatch_io_update(hass, device, io_key, io)
            assert _state(hass, entity_id).attributes != saved.attributes

            await async_reproduce_states(hass, [saved])

            sent = _sent_ios(client)
            for command in expected or [(io, 0xFF, val) for io, val in data.items()]:
                assert command in sent
            restored = _state(hass, entity_id)
            assert restored.state == STATE_ON
            assert restored.attributes == saved.attributes

    @pytest.mark.parametrize(
        ("devtype", "key", "io_key", "color_attributes", "expected_val"),
        [
            # main 的场景亮度恒为 255，明暗只在颜色通道里（p28、p29、p32、p33）
            (
                "SL_CT_RGBW",
                "",
                "RGBW",
                {ATTR_COLOR_MODE: "rgbw", "rgbw_color": (0, 0, 0, 128)},
                0x80000000,
            ),
            (
                "MSL_IRCTL",
                "",
                "RGBW",
                {ATTR_COLOR_MODE: "rgbw", "rgbw_color": (16, 32, 48, 64)},
                0x40102030,
            ),
            (
                "SL_SPOT",
                "RGB",
                "RGB",
                {ATTR_COLOR_MODE: "rgb", "rgb_color": (64, 32, 16)},
                0x00402010,
            ),
            (
                "SL_LI_UG1",
                "P1",
                "P1",
                {ATTR_COLOR_MODE: "rgbw", "rgbw_color": (128, 0, 0, 0)},
                0x00800000,
            ),
        ],
        ids=["ct-rgbw-dim-white", "irctl-dim-mixed", "spot-dim", "ug1-dim-red"],
    )
    @pytest.mark.asyncio
    async def test_dim_scene_saved_by_main_keeps_its_level(
        self,
        hass: HomeAssistant,
        devtype,
        key,
        io_key,
        color_attributes,
        expected_val,
    ):
        """main 创建的暗色场景恢复后不会被放大到最亮。"""
        ios = {io_key: {"type": CMD_TYPE_ON, "val": 0x000000FF}}
        if devtype in ("SL_CT_RGBW", "MSL_IRCTL"):
            ios["DYN"] = {"type": CMD_TYPE_OFF, "val": 0}
        device = self._device(devtype, ios)
        client = _a37_client()

        async with _a37_loaded_entry(hass, [device], client):
            entity_id = _a37_entity_id(hass, device, key)
            saved = State(
                entity_id,
                STATE_ON,
                {ATTR_BRIGHTNESS: 255, **color_attributes},
            )

            await async_reproduce_states(hass, [saved])

            assert (io_key, 0xFF, expected_val) in _sent_ios(client)

    @pytest.mark.parametrize(
        ("attributes", "expected_val"),
        [
            # main 的场景记的是 rgbw：静态颜色换算成 rgb，White 字节为 0
            ({"rgbw_color": (255, 0, 0, 0), "effect": None}, 0x00FF0000),
            ({"rgbw_color": (0, 0, 0, 255), "effect": None}, 0x00FFFFFF),
            # 效果优先于 main 记下的假颜色；旧效果名仍可用
            ({"rgbw_color": (24, 204, 128, 132), "effect": "深蓝山脉"}, 0x8418CC80),
            (
                {"rgbw_color": (189, 9, 144, 7), "effect": "听音变色(二代专属)"},
                0x07BD0990,
            ),
        ],
        ids=["red", "white", "standard-effect", "main-effect-name"],
    )
    @pytest.mark.asyncio
    async def test_quantum_scene_saved_by_main_still_restores(
        self, hass: HomeAssistant, attributes, expected_val
    ):
        """main 创建的量子灯场景（color_mode 为 rgbw）仍能恢复。"""
        device = self._device(
            "OD_WE_QUAN",
            {
                "P1": {"type": CMD_TYPE_ON, "val": 100},
                "P2": {"type": CMD_TYPE_ON, "val": 0x000000FF},
            },
        )
        client = _a37_client()

        async with _a37_loaded_entry(hass, [device], client):
            entity_id = _a37_entity_id(hass, device, "")
            saved = State(
                entity_id,
                STATE_ON,
                {ATTR_COLOR_MODE: "rgbw", ATTR_BRIGHTNESS: 255, **attributes},
            )

            await async_reproduce_states(hass, [saved])

            assert ("P2", 0xFF, expected_val) in _sent_ios(client)


class TestLightIOType:
    """IO 的 type 是无效数据或字符串（规格书 p86）。"""

    ENTITY_ID = "light.wall_dimmer_light_p1"

    @pytest.mark.parametrize("io_type", [0x1E, 0x1F, 0x9E, 0x9F, "0x9F"])
    @pytest.mark.asyncio
    async def test_invalid_type_is_unknown(
        self, hass: HomeAssistant, setup_integration_light_only, io_type
    ):
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": io_type, "val": 120}
        )

        assert _state(hass, self.ENTITY_ID).state == STATE_UNKNOWN

    @pytest.mark.parametrize("io_type", ["0x81", "129"])
    @pytest.mark.asyncio
    async def test_string_type_is_normalized(
        self, hass: HomeAssistant, setup_integration_light_only, io_type
    ):
        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": "0x80", "val": 120}
        )
        assert _state(hass, self.ENTITY_ID).state == STATE_OFF

        await _dispatch_entity_update(
            hass, self.ENTITY_ID, {"type": io_type, "val": 120}
        )

        state = _state(hass, self.ENTITY_ID)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 120
