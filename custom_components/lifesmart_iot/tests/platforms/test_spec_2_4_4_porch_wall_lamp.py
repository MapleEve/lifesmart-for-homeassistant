"""
规格基线 2.4.4 门廊壁灯逐 IO 测试（SL_LI_GD1）。

依据：规格基线 PDF v2.32 p31（2.4.4 表：P1 开关加亮度、P2 移动检测、P3 环境光照）、
附录 3.1（p80 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B6 命名工厂（经 setup_integration_lights_spots_2_4_to_2_5 装载 12 个型号
  各一台，本文件取 SL_LI_GD1）；
- 实体恰为三个：light P1、binary_sensor P2、sensor P3，unique_id 带 IO 后缀；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 亮度 0 的下发直调实体的 async_turn_on（HA 服务层会把亮度 0 转为关灯）；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_EFFECT_LIST,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
    LightEntityFeature,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.4.4 参数表 ===
# ============================================================================

DEVTYPE = "SL_LI_GD1"
SPEC_NAME = "调光壁灯"  # 附录 3.1（p80）。〔附录〕

# 实体 (domain, 键)。〔基线〕IO idx 列；平台归属〔配置〕。
LIGHT_IO = "P1"
MOTION_IO = "P2"
LUX_IO = "P3"
SPEC_ENTITIES = (
    (LIGHT_DOMAIN, LIGHT_IO),
    (BINARY_SENSOR_DOMAIN, MOTION_IO),
    (SENSOR_DOMAIN, LUX_IO),
)

# 规格基线下发命令字面值。〔基线〕p31
TYPE_ON = 0x81  # 打开：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭：type=0x80,val=0
TYPE_ON_WITH_VAL = 207  # 打开并且设置亮度：type=207(0xcf),val=亮度值 [0,255]
TYPE_OFF_WITH_VAL = 206  # 关闭并设置亮度：type=206(0xce),val=亮度值 [0,255]


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_LI_GD1。"""
    matched = [device for device in devices if device["devtype"] == DEVTYPE]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], sub_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, sub_key)
    )
    assert entity_id is not None, f"{DEVTYPE} 的 {domain}.{sub_key} 实体应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, domain: str, entity_id: str) -> Any:
    """取已加载的实体对象。"""
    entity = hass.data["entity_components"][domain].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


def _float_state(hass: HomeAssistant, entity_id: str) -> float:
    """取 sensor 状态并转成 float（状态字符串可能为 250 或 250.0）。"""
    return float(_state(hass, entity_id).state)


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    sub_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（core/hub.py 按 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, sub_key)),
        dict(io_data),
    )
    await hass.async_block_till_done()


async def _global_refresh_with_replaced_table(
    hass: HomeAssistant,
    entry: ConfigEntry,
    mutate: Callable[[list[dict[str, Any]]], None],
) -> None:
    """
    模拟 hub 整表替换后发全局刷新信号。

    hub 当前表换成新列表（深拷贝后由 mutate 修改），装载时交给 hub 的设备列表
    （夹具对象）保持不动。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


async def _refresh_with_table(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
) -> None:
    """把 hub 当前表整表换成 devices 并发全局刷新信号。"""
    get_attached_hub(entry).get_devices.return_value = devices
    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


def _set_io(sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中 SL_LI_GD1 的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices)["data"][sub_key] = dict(io_data)

    return _mutate


def _drop_ios(*sub_keys: str):
    """返回 mutate 函数：从新表中去掉 SL_LI_GD1 的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices)["data"]
        for sub_key in sub_keys:
            del data[sub_key]

    return _mutate


def _drop_device(devices: list[dict[str, Any]]) -> None:
    """mutate 函数：从新表中去掉 SL_LI_GD1。"""
    devices[:] = [device for device in devices if device["devtype"] != DEVTYPE]


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    sub_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], sub_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"
    mock_client.async_send_multi_command.assert_not_called()


async def _light_call(
    hass: HomeAssistant, service: str, entity_id: str, **service_data: Any
) -> None:
    """调用 light 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        LIGHT_DOMAIN,
        service,
        {ATTR_ENTITY_ID: entity_id, **service_data},
        blocking=True,
    )


def _device_entry(hass: HomeAssistant, device: dict[str, Any]) -> dr.DeviceEntry:
    """取设备注册表中 (lifesmart, agt, me) 对应的唯一设备条目。"""
    identifier = (DOMAIN, device["agt"], device["me"])
    matched = [
        entry
        for entry in dr.async_get(hass).devices.values()
        if identifier in entry.identifiers
    ]
    assert len(matched) == 1, f"{identifier} 应恰有一个设备条目"
    return matched[0]


def _registry_entities(
    hass: HomeAssistant, device: dict[str, Any]
) -> set[tuple[str, str]]:
    """取设备注册表条目下全部实体的 (domain, unique_id) 集合。"""
    device_id = _device_entry(hass, device).id
    return {
        (entry.domain, entry.unique_id)
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
    }


# ============================================================================
# === 设备层：实体集合、model 与名称 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestPorchLampDeviceLevel:
    """SL_LI_GD1 一台：实体注册表恰为 light P1、binary_sensor P2、sensor P3。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G1 实体注册表集合恰为三个实体，不多不少，unique_id 带 IO 后缀。

        〔基线〕P1 开关加亮度、P2 移动检测、P3 环境光照；平台归属〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)

        expected = {
            (domain, _unique_id(device, sub_key)) for domain, sub_key in SPEC_ENTITIES
        }
        assert _registry_entities(hass, device) == expected
        assert len(expected) == 3

    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_LI_GD1。〔推论〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


    async def test_g4_entity_descriptions(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G4 三个实体的描述：light P1 为亮度灯（data_type brightness_light、非整机
        灯，命令类型与固定值逐项等于规格字面值）；binary_sensor P2 设备类 motion；
        sensor P3 设备类 illuminance、单位 lx、状态类 measurement。

        〔基线〕p31：打开 0x81/1、关闭 0x80/0、打开并设置亮度 0xcf（207）、关闭并设置
        亮度 0xce（206）；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        light = _entity_object(
            hass, LIGHT_DOMAIN, _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        )
        motion = _entity_object(
            hass,
            BINARY_SENSOR_DOMAIN,
            _entity_id(hass, BINARY_SENSOR_DOMAIN, device, MOTION_IO),
        )
        lux = _entity_object(
            hass, SENSOR_DOMAIN, _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)
        )

        description = light.entity_description
        assert type(light).__name__ == "LifeSmartBrightnessLight"
        assert description.key == LIGHT_IO
        assert description.data_type == "brightness_light"
        assert description.is_device_level is False
        assert description.primary_io == LIGHT_IO
        assert description.secondary_io is None
        assert set(description.ios) == {LIGHT_IO}
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios[LIGHT_IO].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_brightness": (TYPE_ON_WITH_VAL, None),
            "set_brightness_off": (TYPE_OFF_WITH_VAL, None),
        }
        assert motion.entity_description.key == MOTION_IO
        assert motion.entity_description.device_class == "motion"
        assert lux.entity_description.key == LUX_IO
        assert lux.entity_description.device_class == "illuminance"
        assert lux.entity_description.native_unit_of_measurement == "lx"
        assert lux.entity_description.state_class == "measurement"


class TestPorchLampNames:
    """SL_LI_GD1：解析名称（不装载集成）。"""

    def test_g3_base_resolved_name(self, mock_light_spot_devices_2_4_to_2_5: list):
        """G3 基础码解析名称等于附录 3.1 名称，model 为 SL_LI_GD1。〔附录〕p80。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE


# ============================================================================
# === light P1：开关与亮度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestPorchLampLight:
    """P1：type%2 判开关，val 为亮度 [0,255]，0 最暗（完全熄灭）、255 最亮。"""

    async def test_l1_initial_state_and_capabilities(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """L1 初始：工厂 P1 {0x81, 120} → on、亮度 120、color_mode brightness；色模式
        只有 brightness，不支持效果。

        〔基线〕type%2、亮度 [0,255]；色模式〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert attributes.get(ATTR_BRIGHTNESS) == 120
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {
            ColorMode.BRIGHTNESS
        }
        assert not attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert ATTR_EFFECT_LIST not in attributes

    @pytest.mark.parametrize(
        ("val", "expected_brightness"),
        [
            # 〔基线〕亮度范围 [0,255]，0 最暗，255 最亮，直接取原值
            (0, 0),
            (120, 120),
            (255, 255),
            # 〔推论〕区间外、非整数不夹取，亮度未知
            (256, None),
            (-1, None),
            ("bad", None),
            (12.5, None),
        ],
        ids=["zero", "120", "255", "above-255", "below-0", "string", "float"],
    )
    async def test_l2_brightness_value(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        val: Any,
        expected_brightness: int | None,
    ):
        """L2 逐实体信号 P1 {0x81, val}：on，亮度等于 val，区间外或非整数时亮度为
        None。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 120}, STATE_ON),
            ({"type": 0x80, "val": 120}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    async def test_l3_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """L3 逐实体信号：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": opposite_type, "val": 120}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, LIGHT_IO, io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_l4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """L4 全局刷新：hub 整表替换，先 {0x81, 200} → on、亮度 200；再 {0x80, 0}
        → off。〔基线〕type%2、亮度范围；装载时交给 hub 的设备列表（夹具对象）不变
        （P1 仍为 120）：新状态只可能来自 hub 当前表。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(LIGHT_IO, {"type": 0x81, "val": 200})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 200
        assert device["data"][LIGHT_IO]["val"] == 120

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(LIGHT_IO, {"type": 0x80, "val": 0})
        )
        assert _state(hass, entity_id).state == STATE_OFF

    async def test_l5_turn_on_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
    ):
        """L5 打开：type=0x81；val=1。〔基线〕p31。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, LIGHT_IO, TYPE_ON, 1)

    @pytest.mark.parametrize("brightness", [200, 255], ids=["200", "255"])
    async def test_l6_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        brightness: int,
    ):
        """L6 打开并且设置亮度：type=207（0xcf）；val=亮度值 [0,255]，成功后亮度
        更新。〔基线〕p31。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=brightness)

        _assert_single_command(
            mock_client, device, LIGHT_IO, TYPE_ON_WITH_VAL, brightness
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == brightness

    async def test_l7_turn_on_with_zero_brightness_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
    ):
        """L7 亮度 0 是合法的 [0,255] 取值：实体 turn_on(brightness=0) 下发
        type=207；val=0。

        HA 的 light.turn_on 服务层把 brightness=0 转为关灯，所以这里直接调实体方法，
        覆盖生产代码对 0 值的处理。〔基线〕p31 亮度范围 [0,255]。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)

        await entity.async_turn_on(brightness=0)

        _assert_single_command(mock_client, device, LIGHT_IO, TYPE_ON_WITH_VAL, 0)
        assert _state(hass, entity_id).attributes.get(ATTR_BRIGHTNESS) == 0

    @pytest.mark.parametrize("raw", [120, 255, 0], ids=["120", "255", "zero"])
    async def test_l8_turn_off_with_known_brightness_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        raw: int,
    ):
        """L8 关闭并设置亮度（亮度已知，含 val=0）：type=206（0xce）；val=当前亮度，
        状态为 off、亮度保留。〔基线〕p31；保留已知值〔推论〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": raw}
        )

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, LIGHT_IO, TYPE_OFF_WITH_VAL, raw)
        assert _state(hass, entity_id).state == STATE_OFF
        assert _entity_object(hass, LIGHT_DOMAIN, entity_id).brightness == raw

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0x81},
            {"type": 0x81, "val": 256},
            {"type": 0x81, "val": "bad"},
        ],
        ids=["no-val", "out-of-range", "non-int"],
    )
    async def test_l9_turn_off_with_unknown_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        io_data: dict[str, Any],
    ):
        """L9 关闭（亮度未知：缺失、越界或非整数）→ type=0x80；val=0。

        〔基线〕p31 关闭 type=0x80,val=0；未知值发普通关闭〔推论〕。当前值经全局刷新
        整 IO 替换得到。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _set_io(LIGHT_IO, io_data)
        )
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, LIGHT_IO, TYPE_OFF, 0)

    @pytest.mark.parametrize(
        ("service", "service_data"),
        [
            (SERVICE_TURN_ON, {}),
            (SERVICE_TURN_ON, {"brightness": 200}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["turn-on", "turn-on-brightness", "turn-off"],
    )
    async def test_l10_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        service: str,
        service_data: dict[str, Any],
    ):
        """L10 下发返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === binary_sensor P2：移动检测 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestPorchLampMotion:
    """P2：val 为 0 表示没有检测到移动，1 表示有检测到移动。"""

    async def test_m1_initial_state_and_device_class(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """M1 初始：工厂 P2 {val 0} → off；device_class motion。〔基线〕0 没有检测到
        移动；设备类〔配置〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, MOTION_IO)
        state = _state(hass, entity_id)

        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "motion"

    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [
            # 〔基线〕0 没有检测到移动，1 有检测到移动
            (1, STATE_ON),
            (0, STATE_OFF),
            # 〔推论〕val 不是数值：状态未知，不当作 0
            ("bad", STATE_UNKNOWN),
            (None, STATE_UNKNOWN),
        ],
        ids=["one", "zero", "string", "none"],
    )
    async def test_m2_entity_update(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        val: Any,
        expected_state: str,
    ):
        """M2 逐实体信号 P2 {val}：1 → on，0 → off，非法值 → unknown。

        先推送与期望不同的值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, MOTION_IO)
        seed = 1 if expected_state != STATE_ON else 0
        await _push_entity_update(hass, device, MOTION_IO, {"val": seed})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, MOTION_IO, {"val": val})

        assert _state(hass, entity_id).state == expected_state

    async def test_m3_missing_val_is_unknown(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """M3 逐实体信号 P2 没有 val 字段（只有 type）：状态为 unknown，实体保持
        可用。〔推论〕缺值不伪造为 0。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, MOTION_IO)
        await _push_entity_update(hass, device, MOTION_IO, {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, MOTION_IO, {"type": 0})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_m4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """M4 全局刷新：hub 整表替换，P2 先 {val 1} → on，再 {val 0} → off。
        〔基线〕0/1 定义；装载时交给 hub 的设备列表（夹具对象）不变（P2 仍为 0）：
        on 只可能来自 hub 当前表。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, MOTION_IO)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(MOTION_IO, {"val": 1})
        )
        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"][MOTION_IO]["val"] == 0

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(MOTION_IO, {"val": 0})
        )
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === sensor P3：环境光照 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestPorchLampIlluminance:
    """P3：val 表示原始光照值，单位 lux。"""

    async def test_i1_initial_value_and_attributes(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """I1 初始：工厂 val 250 → 250；单位 lx、device_class illuminance、
        state_class measurement。〔基线〕单位 lux；设备类与状态类〔配置〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        assert _float_state(hass, entity_id) == 250
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "lx"
        assert attributes.get("device_class") == "illuminance"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("val", [0, 1000], ids=["zero", "1000"])
    async def test_i2_entity_update(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list, val: int
    ):
        """I2 逐实体信号 P3 {val}：状态等于 val（0 也是有效光照）。〔基线〕val 为
        原始光照值。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        await _push_entity_update(hass, device, LUX_IO, {"val": val})

        assert _float_state(hass, entity_id) == val

    async def test_i3_missing_val_is_unknown(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """I3 逐实体信号 P3 没有 val 字段（只有 type）：状态为 unknown，实体保持
        可用。〔推论〕缺值不伪造为 0。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        await _push_entity_update(hass, device, LUX_IO, {"type": 0})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_i4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """I4 全局刷新：hub 整表替换，P3 改为 {val 640} → 640。〔基线〕val 为原始
        光照值；装载时交给 hub 的设备列表（夹具对象）不变（P3 仍为 250）。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_io(LUX_IO, {"val": 640}),
        )

        assert _float_state(hass, entity_id) == 640
        assert device["data"][LUX_IO]["val"] == 250


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：light 开灯带亮度；binary_sensor 检测到移动；sensor 光照 90。
PUSH_CASES = [
    (LIGHT_DOMAIN, LIGHT_IO, {"type": TYPE_ON, "val": 30}, STATE_ON),
    (BINARY_SENSOR_DOMAIN, MOTION_IO, {"val": 1}, STATE_ON),
    (SENSOR_DOMAIN, LUX_IO, {"val": 90}, "90"),
]


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestPorchLampAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 三个实体都 unavailable；表恢复后全局
        刷新 → 回到工厂状态（on、off、250）。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_ids = {
            sub_key: _entity_id(hass, domain, device, sub_key)
            for domain, sub_key in SPEC_ENTITIES
        }
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        for sub_key, entity_id in entity_ids.items():
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE, sub_key

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        assert _state(hass, entity_ids[LIGHT_IO]).state == STATE_ON
        assert _state(hass, entity_ids[MOTION_IO]).state == STATE_OFF
        assert _float_state(hass, entity_ids[LUX_IO]) == 250

    @pytest.mark.parametrize(
        ("domain", "sub_key", "io_data", "expected_state"),
        PUSH_CASES,
        ids=[sub_key for _, sub_key, _, _ in PUSH_CASES],
    )
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        domain: str,
        sub_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, domain, device, sub_key)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        actual = _state(hass, entity_id).state
        if domain == SENSOR_DOMAIN:
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("domain", "sub_key"),
        SPEC_ENTITIES,
        ids=[sub_key for _, sub_key in SPEC_ENTITIES],
    )
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        domain: str,
        sub_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的 IO → unknown（不是
        unavailable）；IO 重新出现后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, domain, device, sub_key)
        initial = _state(hass, entity_id).state
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(sub_key))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        assert _state(hass, entity_id).state == initial
