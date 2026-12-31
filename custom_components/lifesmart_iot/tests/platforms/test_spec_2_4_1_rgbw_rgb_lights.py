"""
规格基线 2.4.1 灯光系列逐 IO 测试（SL_CT_RGBW、SL_LI_RGBW、SL_SC_RGB）。

依据：规格基线 PDF v2.32 p28-29（2.4.1 表）、附录 3.1（p80 名称）、
附录 3.2（p83 动态颜色 DYN 定义）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.2 动态颜色）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B6 命名工厂（经 setup_integration_lights_spots_2_4_to_2_5 装载 12 个型号
  各一台，本文件取 SL_CT_RGBW、SL_LI_RGBW、SL_SC_RGB）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- RGBW 灯是整机灯（key 为空串，unique_id 不含 IO 后缀），RGBW 与 DYN 两个 IO 的
  逐实体信号都会刷新它；SL_SC_RGB 为单 IO 灯，键为 RGB；
- 颜色、亮度、关灯下发直调实体的 async_turn_on / async_turn_off，避免 HA 服务层
  对亮度 0 与颜色参数的换算影响断言；
- 下发断言 mock_client 的 async_send_single_command 与 async_send_multi_command。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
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
# === 规格基线 2.4.1 参数表 ===
# ============================================================================

RGBW_DEVTYPES = ["SL_CT_RGBW", "SL_LI_RGBW"]
RGB_DEVTYPE = "SL_SC_RGB"
DEVTYPES = [*RGBW_DEVTYPES, RGB_DEVTYPE]

# 附录 3.1 名称（p80）。〔附录〕
SPEC_NAMES = {
    "SL_CT_RGBW": "幻彩灯带",
    "SL_LI_RGBW": "胶囊灯泡",
    "SL_SC_RGB": "幻彩灯带（不带白光）",
}

# 规格基线下发命令字面值。〔基线〕p28-29
TYPE_ON = 0x81  # 开灯、使能：type=0x81,val=1
TYPE_OFF = 0x80  # 关灯、关闭：type=0x80,val=0
TYPE_SET_ON = 0xFF  # 开灯并设置颜色或动态值：type=0xff
TYPE_SET_OFF = 0xFE  # 关灯并设置颜色或动态值：type=0xfe

# 附录 3.2 动态颜色（DYN）定义：21 个 (效果, val)，按附录顺序。
# 名称为 PDF 文本抽取后把部首码位归一的统一汉字。
SPEC_DYN_EFFECTS: list[tuple[str, int]] = [
    ("青草", 0x8218CC80),  # 〔附录〕
    ("海浪", 0x8318CC80),  # 〔附录〕
    ("深蓝山脉", 0x8418CC80),  # 〔附录〕p83，末字为简体「脉」
    ("紫色妖姬", 0x8518CC80),  # 〔附录〕
    ("树莓", 0x8618CC80),  # 〔附录〕
    ("橙光", 0x8718CC80),  # 〔附录〕
    ("秋实", 0x8818CC80),  # 〔附录〕
    ("冰淇淋", 0x8918CC80),  # 〔附录〕
    ("高原", 0x8020CC80),  # 〔附录〕
    ("披萨", 0x8120CC80),  # 〔附录〕
    ("果汁", 0x8A20CC80),  # 〔附录〕
    ("温暖小屋", 0x8B30CC80),  # 〔附录〕
    ("魔力红", 0x9318CC80),  # 〔附录〕
    ("光斑", 0x9518CC80),  # 〔附录〕
    ("蓝粉知己", 0x9718CC80),  # 〔附录〕
    ("晨曦", 0x9618CC80),  # 〔附录〕
    ("木槿", 0x9818CC80),  # 〔附录〕
    ("缤纷时代", 0x9918CC80),  # 〔附录〕
    ("天上人间", 0xA318CC80),  # 〔附录〕
    ("魅蓝", 0xA718CC80),  # 〔附录〕
    ("炫红", 0xA918CC80),  # 〔附录〕
]
SPEC_DYN_EFFECT_NAMES = [name for name, _ in SPEC_DYN_EFFECTS]
DYN_IDS = [f"dyn-{index:02d}" for index in range(1, len(SPEC_DYN_EFFECTS) + 1)]

# 工厂初始值：RGBW 为红色开，DYN 关闭；RGB 为绿色开。〔配置〕
RED = 0x00FF0000
RGBW_RED = {"type": TYPE_ON, "val": RED}
SEA_WAVE = 0x8318CC80  # 附录 3.2「海浪」


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    """按 devtype 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["devtype"] == devtype]
    assert len(matched) == 1, f"设备列表中应恰有一台 {devtype}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(hass: HomeAssistant, device: dict[str, Any], sub_key: str) -> str:
    """经实体注册表按 unique_id 取 light 的 entity_id；整机灯的 sub_key 为空串。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        LIGHT_DOMAIN, DOMAIN, _unique_id(device, sub_key)
    )
    assert entity_id is not None, f"{device['devtype']} 的 light 实体应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, entity_id: str) -> Any:
    """取已加载的 light 实体对象。"""
    entity = hass.data["entity_components"][LIGHT_DOMAIN].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    io_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（core/hub.py 按 IO 的 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, io_key)),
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


def _set_io(devtype: str, io_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, devtype)["data"][io_key] = dict(io_data)

    return _mutate


def _drop_ios(devtype: str, io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, devtype)["data"]
        for io_key in io_keys:
            del data[io_key]

    return _mutate


def _drop_device(devtype: str):
    """返回 mutate 函数：从新表中去掉目标设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["devtype"] != devtype]

    return _mutate


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    io_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条单命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int；
    多命令接口未被调用。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], io_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"
    mock_client.async_send_multi_command.assert_not_called()


def _assert_multi_command(
    mock_client: AsyncMock, device: dict[str, Any], io_list: list[dict[str, Any]]
) -> None:
    """断言恰好下发一次多命令，io_list 逐项等于字面值、val 均为 int；
    单命令接口未被调用。"""
    mock_client.async_send_multi_command.assert_called_once_with(
        device["agt"], device["me"], io_list
    )
    for io in mock_client.async_send_multi_command.call_args.args[2]:
        assert type(io["val"]) is int, f"下发 val 应为 int，实际为 {type(io['val'])!r}"
    mock_client.async_send_single_command.assert_not_called()


def _multi(io_key: str, command_type: int, val: int) -> dict[str, Any]:
    """多命令中的一项。"""
    return {"idx": io_key, "type": command_type, "val": val}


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
class TestRgbLightsDeviceLevel:
    """三个型号各一台：实体注册表集合与设备注册表 model。"""

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_g1_rgbw_single_device_level_entity(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """G1 RGBW 灯的实体注册表恰为一个整机 light，unique_id 不含 IO 后缀；
        RGBW、DYN 不单独成实体。

        〔基线〕RGBW 与 DYN 同属一盏灯；整机实体〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)

        actual = _registry_entities(hass, device)

        assert actual == {(LIGHT_DOMAIN, _unique_id(device, ""))}
        assert (LIGHT_DOMAIN, _unique_id(device, "RGBW")) not in actual
        assert (LIGHT_DOMAIN, _unique_id(device, "DYN")) not in actual

    async def test_g2_rgb_single_entity_keyed_by_rgb(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G2 SL_SC_RGB 的实体注册表恰为一个 light，键为 RGB。〔基线〕IO idx 为 RGB。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)

        assert _registry_entities(hass, device) == {
            (LIGHT_DOMAIN, _unique_id(device, "RGB"))
        }

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_g3_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """G3 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype


    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_g5_rgbw_entity_description(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """G5 RGBW 灯的实体描述：key 空串、data_type dual_rgbw_light、整机灯、主 IO
        RGBW、辅助 IO DYN；RGBW 与 DYN 的命令类型与固定值逐项等于规格字面值。

        〔基线〕p28-29：开灯 0x81/1、关灯 0x80/0、设置颜色或动态值 0xff、关闭并设置
        0xfe（设置类命令的 val 为运行时值）；描述形态〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity = _entity_object(hass, _entity_id(hass, device, ""))
        description = entity.entity_description

        assert type(entity).__name__ == "LifeSmartDualIORGBWLight"
        assert description.key == ""
        assert description.data_type == "dual_rgbw_light"
        assert description.is_device_level is True
        assert description.primary_io == "RGBW"
        assert description.secondary_io == "DYN"
        assert description.has_color is True
        assert set(description.ios) == {"RGBW", "DYN"}
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["RGBW"].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_color_on": (TYPE_SET_ON, None),
            "set_color_off": (TYPE_SET_OFF, None),
        }
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["DYN"].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_effect_on": (TYPE_SET_ON, None),
            "set_effect_off": (TYPE_SET_OFF, None),
        }

    async def test_g6_rgb_entity_description(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G6 SL_SC_RGB 的实体描述：key RGB、data_type spot_rgb_light、非整机灯、
        只有 RGB 一个 IO（没有 DYN 辅助口）、dyn_white_threshold 为 128；命令类型与
        固定值逐项等于规格字面值。

        〔基线〕p29：White>=128 为动态模式；开灯 0x81/1、关灯 0x80/0、设置 0xff、
        关灯并设置 0xfe；描述形态〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)
        entity = _entity_object(hass, _entity_id(hass, device, "RGB"))
        description = entity.entity_description

        assert type(entity).__name__ == "LifeSmartSPOTRGBLight"
        assert description.key == "RGB"
        assert description.data_type == "spot_rgb_light"
        assert description.is_device_level is False
        assert description.primary_io == "RGB"
        assert description.secondary_io is None
        assert description.has_color is True
        assert description.dyn_white_threshold == 128
        assert description.white_scale == 255
        assert set(description.ios) == {"RGB"}
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["RGB"].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_color_on": (TYPE_SET_ON, None),
            "set_color_off": (TYPE_SET_OFF, None),
        }


class TestRgbLightsNames:
    """三个型号：解析名称（不装载集成）。"""

    @pytest.mark.parametrize("devtype", DEVTYPES)
    def test_g4_base_resolved_name(
        self, mock_light_spot_devices_2_4_to_2_5: list, devtype: str
    ):
        """G4 基础码解析名称等于附录 3.1 名称，model 为 devtype。〔附录〕p80。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAMES[devtype]
        assert result.device_config.model == devtype


# ============================================================================
# === RGBW 灯（SL_CT_RGBW、SL_LI_RGBW）：状态解析 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestRgbwLightState:
    """RGBW：type%2 判开关，val 为 4 字节颜色；DYN 开启时优先于 RGBW 颜色显示。"""

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_s1_initial_state_and_capabilities(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """S1 初始：工厂 RGBW {0x81, 红}、DYN 关 → on、rgbw (255,0,0,0)、亮度 255、
        无效果、color_mode rgbw；色模式只有 rgbw，支持 EFFECT，effect_list 等于附录
        3.2 的 21 个名称（按附录顺序）。

        〔基线〕type%2、颜色位域；归一与亮度〔推论〕；色模式与效果列表〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.RGBW
        assert attributes.get(ATTR_RGBW_COLOR) == (255, 0, 0, 0)
        assert attributes.get(ATTR_BRIGHTNESS) == 255
        assert attributes.get(ATTR_EFFECT) is None
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGBW}
        assert attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("val", "expected_rgbw", "expected_brightness"),
        [
            # 位序〔基线〕；各通道（含 White）归一到最大通道 255、亮度取最大通道〔推论〕
            (0x00123456, (53, 154, 255, 0), 86),
            (0x00FF8000, (255, 128, 0, 0), 255),
            # 〔基线〕白色 0xFF000000：只有 White 通道
            (0xFF000000, (0, 0, 0, 255), 255),
            # 全黑：没有颜色、亮度 0〔推论〕
            (0x00000000, None, 0),
        ],
        ids=["bit-order", "full-brightness", "white", "black"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_s2_static_color_decoding(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        val: int,
        expected_rgbw: tuple[int, ...] | None,
        expected_brightness: int,
    ):
        """S2 逐实体信号 RGBW {0x81, val}（DYN 关闭）：rgbw_color 归一、亮度为最大
        通道、无效果。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")

        await _push_entity_update(
            hass, device, "RGBW", {"type": TYPE_ON, "val": val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGBW_COLOR) == expected_rgbw
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_s3_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        effect_name: str,
        effect_val: int,
    ):
        """S3 附录 3.2 全表：逐实体信号 DYN {0x81, val} → effect 为对应名称，DYN 优先
        于 RGBW 颜色：rgbw_color 隐藏、亮度 255，RGBW 仍为开。

        〔附录〕p83，21 项；优先级〔基线〕p28；color_mode 报 brightness〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")

        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_s4_dyn_unlisted_value_and_disable(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """S4 DYN 开启但 val 未列入附录 3.2 → 效果为 None，仍隐藏 RGBW 颜色；DYN
        type 为偶数（关闭）时无论 val 为何都不显示效果，RGBW 颜色恢复显示。

        〔基线〕type%2==0 表示关闭动态；未列值的效果为 None〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")

        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": 0x01000000}
        )
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_OFF, "val": SEA_WAVE}
        )
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) == (255, 0, 0, 0)

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": RED}, STATE_ON),
            ({"type": 0x80, "val": RED}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_s5_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """S5 逐实体信号 RGBW：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "RGBW", {"type": opposite_type, "val": 0}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "RGBW", io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_s6_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """S6 全局刷新：hub 整表替换，先 RGBW {0x80, 绿} → off；再 RGBW {0x81, 绿}
        并 DYN {0x81, 海浪} → on、效果海浪。

        〔基线〕type%2、DYN 优先；装载时交给 hub 的设备列表（夹具对象）不变（RGBW 仍
        为红色开）：新状态只可能来自 hub 当前表。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, "RGBW", {"type": 0x80, "val": 0xFF00})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert device["data"]["RGBW"] == RGBW_RED

        def _enable_dynamic(devices: list[dict[str, Any]]) -> None:
            data = _find_device(devices, devtype)["data"]
            data["RGBW"] = {"type": 0x81, "val": 0xFF00}
            data["DYN"] = {"type": 0x81, "val": SEA_WAVE}

        await _global_refresh_with_replaced_table(hass, entry, _enable_dynamic)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == "海浪"


# ============================================================================
# === RGBW 灯：下发命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestRgbwLightCommands:
    """RGBW 灯：裸开单发；设效果、设颜色（含亮度）、关灯均为 RGBW+DYN 多命令。"""

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c1_turn_on_is_single_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C1 裸开灯：恰下发一条单命令 (RGBW, 0x81, 1)，不发 DYN。

        〔基线〕p28 开灯 type=0x81,val=1。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        await _push_entity_update(hass, device, "RGBW", {"type": TYPE_OFF, "val": RED})
        assert _state(hass, entity_id).state == STATE_OFF
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "RGBW", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c2_turn_on_with_effect_is_multi_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        effect_name: str,
        effect_val: int,
    ):
        """C2 设效果：多命令 [(RGBW, 0x81, 1), (DYN, 0xff, 动态值)]，成功后状态为
        该效果、rgbw_color 隐藏、亮度 255。

        〔基线〕p28-29：DYN 不能单独下发，须与 RGBW 一起下发，RGBW 须处于打开状态；
        动态值〔附录〕p83。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect_name)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_ON, 1), _multi("DYN", TYPE_SET_ON, effect_val)],
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize(
        ("current_val", "rgbw_color", "expected_val"),
        [
            # 当前红色满亮：只给颜色，亮度保持 255〔推论〕
            (RED, (0, 255, 0, 0), 0x0000FF00),
            # 当前 0x00123456 亮度 86：只给颜色，保留亮度 86 → G 通道 86〔推论〕
            (0x00123456, (0, 255, 0, 0), 0x00005600),
            # 白光通道也参与归一与缩放：(0,0,0,255) 满亮度〔基线〕p28 白色
            (RED, (0, 0, 0, 255), 0xFF000000),
        ],
        ids=["keep-full", "keep-brightness", "white"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c3_turn_on_with_color_is_multi_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        current_val: int,
        rgbw_color: tuple[int, ...],
        expected_val: int,
    ):
        """C3 设颜色：多命令 [(RGBW, 0xff, 颜色值), (DYN, 0x80, 0)]——设置颜色时必须
        同时关闭 DYN；成功后 rgbw_color 为归一后的新颜色、无效果。

        〔基线〕p28：只想显示颜色则关闭 DYN；开灯并设置颜色值 type=0xff。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entity = _entity_object(hass, entity_id)
        await _push_entity_update(
            hass, device, "RGBW", {"type": TYPE_ON, "val": current_val}
        )

        await entity.async_turn_on(rgbw_color=rgbw_color)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_ON, expected_val), _multi("DYN", TYPE_OFF, 0)],
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) is not None

    @pytest.mark.parametrize(
        ("brightness", "expected_val"),
        [
            # 当前红色 (255,0,0,0)：亮度 128 → (128,0,0,0)〔推论〕
            (128, 0x00800000),
            # 亮度 0 是合法取值：颜色全 0，val 为 0
            (0, 0x00000000),
        ],
        ids=["brightness-128", "brightness-0"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c4_turn_on_with_brightness_is_multi_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        brightness: int,
        expected_val: int,
    ):
        """C4 设亮度：保留当前颜色按亮度缩放，多命令 [(RGBW, 0xff, 缩放后颜色值),
        (DYN, 0x80, 0)]。

        HA 的 light.turn_on 服务层把 brightness=0 转为关灯，所以这里直接调实体方法，
        覆盖生产代码对 0 值的处理。〔基线〕p28 设置颜色值；缩放〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entity = _entity_object(hass, entity_id)

        await entity.async_turn_on(brightness=brightness)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_ON, expected_val), _multi("DYN", TYPE_OFF, 0)],
        )

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c5_brightness_keeps_stored_color_during_effect(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C5 只给亮度 128：当前 0x00123456（归一 (53,154,255,0)）→ 缩放为
        (27,77,128,0) 即 0x001b4d80；动态效果中沿用 RGBW 口存的颜色，同样得
        0x001b4d80；RGBW 口为 0 时按全白缩放为 0x80808080。

        〔基线〕p28 动态只覆盖颜色显示；〔推论〕颜色缩放与全白默认值。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entity = _entity_object(hass, entity_id)
        await _push_entity_update(
            hass, device, "RGBW", {"type": TYPE_ON, "val": 0x00123456}
        )

        await entity.async_turn_on(brightness=128)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_ON, 0x001B4D80), _multi("DYN", TYPE_OFF, 0)],
        )
        mock_client.async_send_multi_command.reset_mock()
        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": SEA_WAVE}
        )
        assert _state(hass, entity_id).attributes.get(ATTR_RGBW_COLOR) is None

        await entity.async_turn_on(brightness=128)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_ON, 0x001B4D80), _multi("DYN", TYPE_OFF, 0)],
        )
        mock_client.async_send_multi_command.reset_mock()
        await _push_entity_update(hass, device, "RGBW", {"type": TYPE_ON, "val": 0})
        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": SEA_WAVE}
        )

        await entity.async_turn_on(brightness=128)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_ON, 0x80808080), _multi("DYN", TYPE_OFF, 0)],
        )

    @pytest.mark.parametrize(
        "current_val", [RED, 0x00000000], ids=["red", "zero-val"]
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c6_turn_off_keeps_known_color(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        current_val: int,
    ):
        """C6 关灯（颜色已知，含 val=0）：多命令 [(RGBW, 0xfe, 当前颜色值),
        (DYN, 0x80, 0)]，状态为 off，实体保留当前颜色以便再次开灯。

        〔基线〕p28 关灯并设置颜色值 type=0xfe；保留已知值〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        await _push_entity_update(
            hass, device, "RGBW", {"type": TYPE_ON, "val": current_val}
        )

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_OFF, current_val), _multi("DYN", TYPE_OFF, 0)],
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert _entity_object(hass, entity_id).rgbw_color == (
            None if current_val == 0 else (255, 0, 0, 0)
        )

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c7_turn_off_keeps_active_effect(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C7 关灯（效果开启中）：多命令 [(RGBW, 0xfe, 当前颜色值),
        (DYN, 0xfe, 当前动态值)]，状态为 off、效果清空。

        〔基线〕p29 关闭并设置动态值 type=0xfe；保留已知值〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": SEA_WAVE}
        )
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == "海浪"

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_multi_command(
            mock_client,
            device,
            [
                _multi("RGBW", TYPE_SET_OFF, RED),
                _multi("DYN", TYPE_SET_OFF, SEA_WAVE),
            ],
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert _entity_object(hass, entity_id).effect is None

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": TYPE_ON},
            {"type": TYPE_ON, "val": -1},
            {"type": TYPE_ON, "val": "x"},
        ],
        ids=["no-val", "negative", "non-int"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c8_turn_off_with_unknown_color(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        io_data: dict[str, Any],
    ):
        """C8 关灯（颜色未知：缺 val、负数或非整数）：多命令 [(RGBW, 0x80, 0),
        (DYN, 0x80, 0)]。〔基线〕p28 关灯 type=0x80,val=0；未知值发普通关灯〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_io(devtype, "RGBW", io_data),
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_OFF, 0), _multi("DYN", TYPE_OFF, 0)],
        )

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c9_unknown_effect_is_refused_without_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C9 未列入附录 3.2 的效果：抛 ServiceValidationError，两个下发接口都未调用，
        状态不变。〔配置〕直调实体绕开 HA 对 effect_list 的服务层校验。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entity = _entity_object(hass, entity_id)
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError):
            await entity.async_turn_on(effect="不存在")

        mock_client.async_send_single_command.assert_not_called()
        mock_client.async_send_multi_command.assert_not_called()
        assert _state(hass, entity_id) is before

    @pytest.mark.parametrize(
        ("service", "service_data"),
        [
            (SERVICE_TURN_ON, {"effect": "海浪"}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["turn-on-effect", "turn-off"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c10_multi_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        service: str,
        service_data: dict[str, Any],
    ):
        """C10 多命令返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不
        伪造乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        before = _state(hass, entity_id)
        mock_client.async_send_multi_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_c11_single_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C11 裸开灯的单命令返回非 0：抛 command_failed，状态保持 off。
        〔配置〕命令成功之后才更新本地状态。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        await _push_entity_update(hass, device, "RGBW", {"type": TYPE_OFF, "val": RED})
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, SERVICE_TURN_ON, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === RGBW 灯：可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestRgbwLightAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → unavailable；表恢复后全局刷新 → 回到
        工厂状态（on、红色）。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGBW_COLOR) == (255, 0, 0, 0)

    @pytest.mark.parametrize(
        ("io_key", "io_data"),
        [("RGBW", {"type": TYPE_ON, "val": 0x0000FF00}), ("DYN", RGBW_RED)],
        ids=["rgbw-signal", "dyn-signal"],
    )
    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """A2 缺设备后 RGBW 或 DYN 任一 IO 的逐实体推送不让整机灯恢复可用；回到设备表后整机灯可用：RGBW 推送
        {0x81, 绿} → on、rgbw (0,255,0,0)；DYN 推送 {0x81, 0x00ff0000} → 恢复可用
        （DYN 开启、val 未列入附录 → 效果为 None，状态为 RGBW 缓存值）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _drop_device(devtype)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        if io_key == "RGBW":
            assert state.attributes.get(ATTR_RGBW_COLOR) == (0, 255, 0, 0)
        else:
            assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_a3_missing_rgbw_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """A3 缺 RGBW：设备仍在表中但数据里没有 RGBW → unknown（不是 unavailable）；
        RGBW 重新出现后全局刷新 → 回到 on。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, ("RGBW",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize("devtype", RGBW_DEVTYPES)
    async def test_a4_missing_dyn_io_keeps_color_state(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """A4 缺 DYN：数据里没有 DYN → 仍按 RGBW 显示（on、红色、无效果），实体保持
        可用。〔配置〕DYN 缺失视为动态未开启。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, device, "")
        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": SEA_WAVE}
        )
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == "海浪"

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _drop_ios(devtype, ("DYN",)),
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) == (255, 0, 0, 0)


# ============================================================================
# === SL_SC_RGB：状态解析（White >= 128 为动态模式） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestScRgbState:
    """SL_SC_RGB：键为 RGB，val 为 4 字节颜色，White>=128 表示动态模式。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 SL_SC_RGB 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)

    async def test_r1_initial_state_and_capabilities(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """R1 初始：工厂 RGB {0x81, 绿} → on、rgb (0,255,0)、亮度 255、无效果、
        color_mode rgb；色模式只有 rgb，支持 EFFECT，effect_list 等于附录 3.2 的 21 个
        名称。〔基线〕p29；归一与亮度〔推论〕；色模式与效果列表〔配置〕。"""
        entity_id = _entity_id(hass, device, "RGB")
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.RGB
        assert attributes.get(ATTR_RGB_COLOR) == (0, 255, 0)
        assert attributes.get(ATTR_BRIGHTNESS) == 255
        assert attributes.get(ATTR_EFFECT) is None
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}
        assert attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("val", "expected_rgb", "expected_brightness", "expected_effect"),
        [
            # 〔基线〕White<128 为静态颜色；RGB 归一、亮度取最大通道〔推论〕
            (0x00123456, (53, 154, 255), 86, None),
            # 边界 White=127 仍为静态，White 字节不参与 RGB
            (0x7F00FF00, (0, 255, 0), 255, None),
            # 边界 White=128 为动态；val 未列入附录 3.2 → 效果 None，亮度 255
            (0x80FF0000, None, 255, None),
            # 低 White 值（1）在本型号仍是静态颜色（对照 OD_WE_IRCTL/SL_SPOT）
            (0x01FF0000, (255, 0, 0), 255, None),
            # 全黑：没有颜色、亮度 0〔推论〕
            (0x00000000, None, 0, None),
            # 附录 3.2「青草」White=0x82 为动态
            (0x8218CC80, None, 255, "青草"),
        ],
        ids=["bit-order", "white-127", "white-128", "white-1", "black", "dynamic"],
    )
    async def test_r2_threshold_decoding(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: int,
        expected_rgb: tuple[int, ...] | None,
        expected_brightness: int,
        expected_effect: str | None,
    ):
        """R2 逐实体信号 RGB {0x81, val}：White<128 为静态颜色，White>=128 为动态。

        〔基线〕p29「当 White>=128 时，表示动态模式」。
        """
        entity_id = _entity_id(hass, device, "RGB")

        await _push_entity_update(hass, device, "RGB", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == expected_rgb
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_EFFECT) == expected_effect

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    async def test_r3_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        effect_name: str,
        effect_val: int,
    ):
        """R3 附录 3.2 全表：推送 RGB {0x81, val} → effect 为对应名称、rgb_color 隐藏、
        亮度 255、color_mode brightness。〔附录〕p83，21 项（White 字节均
        >=128）；色彩模式〔推论〕。"""
        entity_id = _entity_id(hass, device, "RGB")

        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_ON, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 0x0000FF00}, STATE_ON),
            ({"type": 0x80, "val": 0x0000FF00}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    async def test_r4_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """R4 逐实体信号：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        entity_id = _entity_id(hass, device, "RGB")
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "RGB", {"type": opposite_type, "val": 0}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "RGB", io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_r5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
    ):
        """R5 全局刷新：hub 整表替换，先 {0x81, 红} → on、rgb (255,0,0)；再
        {0x80, 0x8318cc80}（动态、关）→ off。装载时交给 hub 的设备列表（夹具对象）
        不变（仍为绿色）。〔基线〕type%2、White 阈值。"""
        entity_id = _entity_id(hass, device, "RGB")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(RGB_DEVTYPE, "RGB", {"type": 0x81, "val": RED})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)
        assert device["data"]["RGB"]["val"] == 0x0000FF00

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_io(RGB_DEVTYPE, "RGB", {"type": 0x80, "val": SEA_WAVE}),
        )
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === SL_SC_RGB：下发命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestScRgbCommands:
    """SL_SC_RGB：全部为单 IO 单命令，没有 DYN 辅助口。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 SL_SC_RGB 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)

    async def test_k1_turn_on_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """K1 开灯：type=0x81；val=1。〔基线〕p29。"""
        entity_id = _entity_id(hass, device, "RGB")
        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_OFF, "val": 0x0000FF00}
        )
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "RGB", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("current_val", "kwargs", "expected_val"),
        [
            # 当前绿色满亮：设红色保持亮度 255〔推论〕
            (0x0000FF00, {"rgb_color": (255, 0, 0)}, 0x00FF0000),
            # 当前 0x00123456 亮度 86：设绿色保留亮度 → (0,86,0)〔推论〕
            (0x00123456, {"rgb_color": (0, 255, 0)}, 0x00005600),
            # 只给亮度 128：保留当前颜色 (0,255,0) 缩放〔推论〕
            (0x0000FF00, {"brightness": 128}, 0x00008000),
            # 当前为动态：没有颜色，亮度按全白缩放〔推论〕
            (0x8218CC80, {"brightness": 128}, 0x00808080),
            # 亮度 0 合法：颜色全 0
            (0x0000FF00, {"brightness": 0}, 0x00000000),
        ],
        ids=["rgb-red", "rgb-keep-brightness", "brightness", "dynamic", "zero"],
    )
    async def test_k2_turn_on_with_color_or_brightness_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        current_val: int,
        kwargs: dict[str, Any],
        expected_val: int,
    ):
        """K2 开灯并设置颜色：type=0xff；val=颜色值，White 字节恒为 0（静态颜色）。

        HA 的 light.turn_on 服务层把 brightness=0 转为关灯，且会换算颜色参数，所以
        这里直接调实体方法。〔基线〕p29 开灯并设置颜色或动态值；缩放〔推论〕。
        """
        entity_id = _entity_id(hass, device, "RGB")
        entity = _entity_object(hass, entity_id)
        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_ON, "val": current_val}
        )

        await entity.async_turn_on(**kwargs)

        _assert_single_command(mock_client, device, "RGB", TYPE_SET_ON, expected_val)
        assert expected_val >> 24 == 0
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    async def test_k3_turn_on_with_effect_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        effect_name: str,
        effect_val: int,
    ):
        """K3 开灯并设置动态值：type=0xff；val=动态值（White 字节 >=128），成功后
        状态为该效果。〔附录〕p83。"""
        entity_id = _entity_id(hass, device, "RGB")

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect_name)

        _assert_single_command(mock_client, device, "RGB", TYPE_SET_ON, effect_val)
        assert effect_val >> 24 >= 128
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == effect_name

    @pytest.mark.parametrize(
        "current_val",
        [0x0000FF00, 0x00000000, 0x8218CC80],
        ids=["static", "zero", "dynamic"],
    )
    async def test_k4_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        current_val: int,
    ):
        """K4 关灯（val 已知，含 0 与动态值）：type=0xfe；val=当前颜色或动态值，
        状态为 off。〔基线〕p29 关灯并设置颜色值或动态值。"""
        entity_id = _entity_id(hass, device, "RGB")
        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_ON, "val": current_val}
        )

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "RGB", TYPE_SET_OFF, current_val)
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0x81}, {"type": 0x81, "val": -1}, {"type": 0x81, "val": "x"}],
        ids=["no-val", "negative", "non-int"],
    )
    async def test_k5_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
    ):
        """K5 关灯（val 未知：缺失、负数或非整数）→ type=0x80；val=0。

        〔基线〕p29 关灯 type=0x80,val=0。当前值经全局刷新整 IO 替换得到。
        """
        entity_id = _entity_id(hass, device, "RGB")
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_io(RGB_DEVTYPE, "RGB", io_data),
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "RGB", TYPE_OFF, 0)

    async def test_k6_unknown_effect_is_refused_without_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """K6 未列入附录 3.2 的效果：抛 ServiceValidationError，未下发，状态不变。
        〔配置〕直调实体绕开 HA 对 effect_list 的服务层校验。"""
        entity_id = _entity_id(hass, device, "RGB")
        entity = _entity_object(hass, entity_id)
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError):
            await entity.async_turn_on(effect="不存在")

        mock_client.async_send_single_command.assert_not_called()
        mock_client.async_send_multi_command.assert_not_called()
        assert _state(hass, entity_id) is before

    @pytest.mark.parametrize(
        ("service", "service_data"),
        [
            (SERVICE_TURN_ON, {"effect": "海浪"}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["turn-on-effect", "turn-off"],
    )
    async def test_k7_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        service_data: dict[str, Any],
    ):
        """K7 下发返回非 0：抛 command_failed，状态与属性保持原值。
        〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, device, "RGB")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_SC_RGB：可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestScRgbAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    async def test_a5_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A5 缺设备：hub 整表替换去掉该设备 → unavailable；表恢复后全局刷新 → 回到
        工厂状态（on、绿色）。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)
        entity_id = _entity_id(hass, device, "RGB")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_device(RGB_DEVTYPE)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (0, 255, 0)

    async def test_a6_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A6 缺设备后 RGB 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（红色 on）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)
        entity_id = _entity_id(hass, device, "RGB")
        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _drop_device(RGB_DEVTYPE),
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, "RGB", RGBW_RED)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)

    async def test_a7_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A7 缺 RGB：设备仍在表中但数据里没有 RGB → unknown（不是 unavailable）；
        RGB 重新出现后全局刷新 → 回到 on。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, RGB_DEVTYPE)
        entity_id = _entity_id(hass, device, "RGB")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(RGB_DEVTYPE, ("RGB",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        assert _state(hass, entity_id).state == STATE_ON
