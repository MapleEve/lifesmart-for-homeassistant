"""
规格基线 2.4.2 量子灯逐 IO 测试（OD_WE_QUAN）。

依据：规格基线 PDF v2.32 p29-30（2.4.2 表）、附录 3.1（p80 名称）、
附录 3.2（p83 动态颜色 DYN 定义）、附录 3.3（p83-84 量子灯特殊 DYN 定义）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.2 与 3.3 动态颜色）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B6 命名工厂（经 setup_integration_lights_spots_2_4_to_2_5 装载 12 个型号
  各一台，本文件取 OD_WE_QUAN）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 量子灯是整机灯（key 为空串，unique_id 不含 IO 后缀），P1 与 P2 两个 IO 的逐实体
  信号都会刷新它，P1 不单独成实体；
- 亮度、颜色、效果的下发直调实体的 async_turn_on（HA 服务层会把亮度 0 转为关灯，
  并换算颜色参数）；设备下发顺序用 side_effect 记录，断言先多命令再单命令。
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
# === 规格基线 2.4.2 参数表 ===
# ============================================================================

DEVTYPE = "OD_WE_QUAN"
SPEC_NAME = "量子灯"  # 附录 3.1（p80）。〔附录〕

# 规格基线下发命令字面值。〔基线〕p29-30
TYPE_ON = 0x81  # 开灯：type=0x81,val=1
TYPE_OFF = 0x80  # 关灯：type=0x80,val=0
TYPE_SET_VAL = 0xCF  # 设置亮度：type=0xcf,val=亮度值 [0,100]
TYPE_SET_ON = 0xFF  # 设置颜色或动态值：type=0xff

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

# 附录 3.3 量子灯特殊（DYN）定义：12 个 (效果, val)，按附录顺序。
SPEC_QUANTUM_EFFECTS: list[tuple[str, int]] = [
    ("马戏团", 0x04810130),  # 〔附录〕
    ("北极光", 0x04C40600),  # 〔附录〕
    ("黑凤梨", 0x03BC0190),  # 〔附录〕
    ("十里桃花", 0x04940800),  # 〔附录〕
    ("彩虹糖", 0x05BD0690),  # 〔附录〕
    ("云起", 0x04970400),  # 〔附录〕
    ("日出印象", 0x01C10A00),  # 〔附录〕
    ("马卡龙", 0x049A0E00),  # 〔附录〕
    ("光盘时代", 0x049A0000),  # 〔附录〕
    ("动感光波", 0x0213A400),  # 〔附录〕
    ("圣诞节", 0x068B0900),  # 〔附录〕
    # 〔附录〕p84 的名称自带适用说明，本集成不区分代际
    # p84 写作“听音变色(第二代量子灯才支持)”，名称沿用 main
    ("听音变色(二代专属)", 0x07BD0990),
]
ALL_EFFECTS = [*SPEC_DYN_EFFECTS, *SPEC_QUANTUM_EFFECTS]
ALL_EFFECT_NAMES = [name for name, _ in ALL_EFFECTS]
EFFECT_IDS = [f"effect-{index:02d}" for index in range(1, len(ALL_EFFECTS) + 1)]

# 工厂初始值：P1 开、亮度 80（换算为 HA 亮度 204）；P2 红色静态值。〔配置〕
SEA_WAVE = 0x8318CC80  # 附录 3.2「海浪」
# main 对「听音变色」用的名称（main const.py:583），老自动化与场景按它下发和判断
MAIN_SOUND_EFFECT = "听音变色(二代专属)"
SOUND_EFFECT_VAL = 0x07BD0990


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


def _entity_id(hass: HomeAssistant, device: dict[str, Any]) -> str:
    """经实体注册表按整机灯 unique_id（无 IO 后缀）取 light 的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        LIGHT_DOMAIN, DOMAIN, _unique_id(device, "")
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


def _set_ios(io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中量子灯的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, DEVTYPE)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

    return _mutate


def _drop_ios(io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉量子灯的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, DEVTYPE)["data"]
        for io_key in io_keys:
            del data[io_key]

    return _mutate


def _drop_device(devices: list[dict[str, Any]]) -> None:
    """mutate 函数：从新表中去掉量子灯。"""
    devices[:] = [device for device in devices if device["devtype"] != DEVTYPE]


def _record_order(mock_client: AsyncMock) -> list[str]:
    """让两个下发接口各自记录调用顺序（返回码仍为 0），返回该顺序列表。"""
    order: list[str] = []

    async def _multi_effect(*_args: Any) -> int:
        order.append("multi")
        return 0

    async def _single_effect(*_args: Any, **_kwargs: Any) -> int:
        order.append("single")
        return 0

    mock_client.async_send_multi_command.side_effect = _multi_effect
    mock_client.async_send_single_command.side_effect = _single_effect
    return order


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    io_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条单命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], io_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"


def _assert_multi_command(
    mock_client: AsyncMock, device: dict[str, Any], io_list: list[dict[str, Any]]
) -> None:
    """断言恰好下发一次多命令，io_list 逐项等于字面值、val 均为 int。"""
    mock_client.async_send_multi_command.assert_called_once_with(
        device["agt"], device["me"], io_list
    )
    for io in mock_client.async_send_multi_command.call_args.args[2]:
        assert type(io["val"]) is int, f"下发 val 应为 int，实际为 {type(io['val'])!r}"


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
class TestQuantumDeviceLevel:
    """OD_WE_QUAN 一台：实体注册表只有一个整机 light，P1 不单独成实体。"""

    async def test_g1_single_device_level_light_entity(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G1 实体注册表恰为一个 light，unique_id 不含 IO 后缀；P1、P2 都不生成
        独立实体。〔基线〕P1 与 P2 合为一盏灯；整机实体〔配置〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)

        actual = _registry_entities(hass, device)

        assert actual == {(LIGHT_DOMAIN, _unique_id(device, ""))}
        assert (LIGHT_DOMAIN, _unique_id(device, "P1")) not in actual
        assert (LIGHT_DOMAIN, _unique_id(device, "P2")) not in actual

    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 OD_WE_QUAN。〔推论〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


    async def test_g4_entity_description(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G4 实体描述：key 空串、data_type quantum_light、整机灯、主 IO P1、辅助 IO
        P2、亮度上限 100；P1 与 P2 的命令类型与固定值逐项等于规格字面值。

        〔基线〕p29-30：开灯 0x81/1、关灯 0x80/0、设置亮度 0xcf（val 为运行时值）、
        设置颜色或动态值 0xff；描述形态〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)
        entity = _entity_object(hass, _entity_id(hass, device))
        description = entity.entity_description

        assert type(entity).__name__ == "LifeSmartQuantumLight"
        assert description.key == ""
        assert description.data_type == "quantum_light"
        assert description.is_device_level is True
        assert description.primary_io == "P1"
        assert description.secondary_io == "P2"
        assert description.brightness_max == 100
        assert set(description.ios) == {"P1", "P2"}
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["P1"].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_brightness": (TYPE_SET_VAL, None),
        }
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["P2"].commands.items()
        } == {"set_scene": (TYPE_SET_ON, None)}


class TestQuantumNames:
    """OD_WE_QUAN：解析名称（不装载集成）。"""

    def test_g3_base_resolved_name(self, mock_light_spot_devices_2_4_to_2_5: list):
        """G3 基础码解析名称等于附录 3.1 名称，model 为 OD_WE_QUAN。〔附录〕p80。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE


# ============================================================================
# === 状态解析 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestQuantumState:
    """P1：type%2 判开关、val 为亮度 [0,100]；P2：val 为颜色，White>0 为动态模式。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 OD_WE_QUAN 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)

    async def test_s1_initial_state_and_capabilities(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S1 初始：工厂 P1 {0x81, 80}、P2 {0x81, 红} → on、亮度 204、rgb (255,0,0)、
        无效果、color_mode rgb；色模式只有 rgb，支持 EFFECT，effect_list 为附录 3.2
        的 21 个名称加附录 3.3 的 12 个名称共 33 项（按附录顺序）。

        〔基线〕type%2、亮度 [0,100]、颜色位域；换算与列表〔推论〕；色模式〔基线〕p30：
        White>0 即动态模式，没有独立白光。
        """
        entity_id = _entity_id(hass, device)
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.RGB
        assert attributes.get(ATTR_BRIGHTNESS) == 204
        assert attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)
        assert attributes.get(ATTR_EFFECT) is None
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}
        assert attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert list(attributes.get(ATTR_EFFECT_LIST)) == ALL_EFFECT_NAMES
        assert len(ALL_EFFECT_NAMES) == 33

    @pytest.mark.parametrize(
        ("val", "expected_brightness"),
        [
            # 〔基线〕亮度范围 [0,100]；换算 round(val*255/100)〔推论〕
            (0, 0),
            (20, 51),
            (80, 204),
            (100, 255),
            # 〔推论〕区间外、非整数（含浮点）不夹取，亮度未知
            (101, None),
            (-1, None),
            ("bad", None),
            (80.0, None),
        ],
        ids=["zero", "20", "80", "100", "above-100", "below-0", "string", "float"],
    )
    async def test_s2_brightness_scaling(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: Any,
        expected_brightness: int | None,
    ):
        """S2 逐实体信号 P1 {0x81, val}：on，亮度按 [0,100] → [0,255] 线性换算，
        区间外或非整数时亮度为 None。"""
        entity_id = _entity_id(hass, device)

        await _push_entity_update(hass, device, "P1", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness

    @pytest.mark.parametrize(
        ("val", "expected_rgb"),
        [
            # 〔基线〕White=0 为静态颜色：rgb_color 取原值（不归一，亮度另由 P1 表示）
            (0x00FF0000, (255, 0, 0)),
            (0x00123456, (18, 52, 86)),
            (0x00000000, (0, 0, 0)),
            # 边界：White=0 的最小非零颜色（Blue=1）仍是静态
            (0x00000001, (0, 0, 1)),
        ],
        ids=["red", "bit-order", "black", "static-blue-1"],
    )
    async def test_s3_static_color_decoding(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: int,
        expected_rgb: tuple[int, ...],
    ):
        """S3 逐实体信号 P2 {0x81, val}（White=0）：rgb_color 为 (R,G,B) 原值、
        无效果。〔基线〕p30 bit 位域；White>0 才是动态模式。"""
        entity_id = _entity_id(hass, device)

        await _push_entity_update(hass, device, "P2", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == expected_rgb
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), ALL_EFFECTS, ids=EFFECT_IDS
    )
    async def test_s4_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        effect_name: str,
        effect_val: int,
    ):
        """S4 附录 3.2 与 3.3 全表共 33 项：推送 P2 {0x81, val}（White>0）→ effect 为
        对应名称；动态值不是颜色，rgb_color 为 None；color_mode 报 brightness，亮度
        仍取 P1。

        〔附录〕p83-84；〔基线〕p30 White>0 为动态模式；色彩模式〔推论〕，HA 只在
        有效果时允许报 brightness（2026.8.0 light/__init__.py 1006-1015）。
        """
        entity_id = _entity_id(hass, device)

        await _push_entity_update(
            hass, device, "P2", {"type": TYPE_ON, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 204
        assert effect_val >> 24 > 0

    async def test_s5_unlisted_dynamic_value_is_named_by_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S5 White>0 但 val 未列入附录 → effect 为带原值的名称、color_mode 为
        brightness，不把动态值当成颜色显示；该名称不进入效果列表。

        〔基线〕p30；名称〔配置〕：HA 场景要靠它存下并恢复这个动态值。"""
        entity_id = _entity_id(hass, device)

        await _push_entity_update(
            hass, device, "P2", {"type": TYPE_ON, "val": 0x01000000}
        )

        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) == "自定义动态 0x01000000"
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert list(state.attributes.get(ATTR_EFFECT_LIST)) == ALL_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 80}, STATE_ON),
            ({"type": 0x80, "val": 80}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    async def test_s6_type_parity_of_p1_decides_power(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """S6 逐实体信号 P1：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        entity_id = _entity_id(hass, device)
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "P1", {"type": opposite_type, "val": 80}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "P1", io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_s7_p2_type_does_not_decide_power(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S7 P2 的 type 不参与开关判定：P1 为开时推送 P2 {0x80, 绿} 仍为 on，只更新
        颜色。〔基线〕P1 的 type%2 表示开关；P2 只有设置颜色或动态值的命令。"""
        entity_id = _entity_id(hass, device)

        await _push_entity_update(
            hass, device, "P2", {"type": TYPE_OFF, "val": 0x0000FF00}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (0, 255, 0)

    async def test_s8_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
    ):
        """S8 全局刷新：hub 整表替换，先 P1 {0x81, 20}、P2 {0x81, 绿} → on、亮度 51、
        rgb (0,255,0)；再 P1 {0x80, 20} → off。

        〔基线〕type%2、亮度范围；装载时交给 hub 的设备列表（夹具对象）不变（P1 仍为
        80）：新状态只可能来自 hub 当前表。
        """
        entity_id = _entity_id(hass, device)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                {
                    "P1": {"type": 0x81, "val": 20},
                    "P2": {"type": 0x81, "val": 0x0000FF00},
                }
            ),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 51
        assert state.attributes.get(ATTR_RGB_COLOR) == (0, 255, 0)
        assert device["data"]["P1"]["val"] == 80

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P1": {"type": 0x80, "val": 20}})
        )
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === 下发命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestQuantumCommands:
    """裸开与关灯只发 P1 单命令；设颜色、效果先发多命令，再发 P1 单命令开灯；灯开着
    时只调亮度只发 P1 亮度。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 OD_WE_QUAN 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)

    async def test_c1_turn_on_is_single_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C1 裸开灯：恰下发一条单命令 (P1, 0x81, 1)，不发多命令。

        〔基线〕p29 开灯 type=0x81,val=1。
        """
        entity_id = _entity_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 80})
        assert _state(hass, entity_id).state == STATE_OFF

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        mock_client.async_send_multi_command.assert_not_called()
        assert _state(hass, entity_id).state == STATE_ON

    async def test_c2_turn_off_is_single_command_and_keeps_color(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C2 关灯：恰下发一条单命令 (P1, 0x80, 0)，不发 P2 也不发多命令；状态
        off，P2 颜色保持。〔基线〕p29 关灯 type=0x80,val=0；P2 没有关灯命令。"""
        entity_id = _entity_id(hass, device)

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_OFF, 0)
        mock_client.async_send_multi_command.assert_not_called()
        assert _state(hass, entity_id).state == STATE_OFF
        assert _entity_object(hass, entity_id).rgb_color == (255, 0, 0)

    @pytest.mark.parametrize(
        ("brightness", "scaled", "expected_brightness"),
        [
            # 〔推论〕HA 亮度 0..255 → 设备 0..100：round(b*100/255)
            (255, 100, 255),
            (204, 80, 204),
            (51, 20, 51),
            # 非零亮度至少为 1，不会被舍成 0；1 回读为 round(255/100)=3
            (1, 1, 3),
            # 亮度 0 是合法的 [0,100] 取值；HA 服务层会转关灯，所以直调实体
            (0, 0, 0),
        ],
        ids=["255", "204", "51", "minimum", "zero"],
    )
    async def test_c3_brightness_while_on_sends_only_brightness(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        brightness: int,
        scaled: int,
        expected_brightness: int,
    ):
        """C3 灯开着时只设亮度：只发多命令 [(P1, 0xcf, 亮度 0~100)]，不发 P2，也不
        补发打开命令；颜色不变，亮度按设备值换算回 HA 值。

        〔基线〕p29 设置亮度 type=0xcf,val=[0,100]，只涉及 P1。
        """
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)

        await entity.async_turn_on(brightness=brightness)

        _assert_multi_command(mock_client, device, [_multi("P1", TYPE_SET_VAL, scaled)])
        mock_client.async_send_single_command.assert_not_called()
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)

    async def test_c3b_brightness_while_off_also_turns_on(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C3b 关灯态只设亮度：先多命令 [(P1, 0xcf, 50)]，再单命令 (P1, 0x81, 1)。
        〔基线〕p29；先后顺序〔配置〕，与 main 一致。"""
        entity_id = _entity_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 80})
        order = _record_order(mock_client)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=128)

        _assert_multi_command(mock_client, device, [_multi("P1", TYPE_SET_VAL, 50)])
        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        assert order == ["multi", "single"]
        assert _state(hass, entity_id).state == STATE_ON

    async def test_c3c_brightness_keeps_active_effect(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C3c 动态效果下只设亮度：只发 P1 亮度，效果保持。〔基线〕p29-30 亮度与颜色
        （动态值）是两个 IO。"""
        entity_id = _entity_id(hass, device)
        await _push_entity_update(
            hass, device, "P2", {"type": TYPE_ON, "val": SEA_WAVE}
        )

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=128)

        _assert_multi_command(mock_client, device, [_multi("P1", TYPE_SET_VAL, 50)])
        mock_client.async_send_single_command.assert_not_called()
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) == "海浪"
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128

    @pytest.mark.parametrize(
        ("color", "expected_val", "expected_rgb"),
        [
            ({"rgb_color": (10, 20, 30)}, 0x000A141E, (10, 20, 30)),
            # 不饱和颜色由红绿蓝合成，White 字节为 0，不会变成动态模式
            ({"rgb_color": (255, 255, 255)}, 0x00FFFFFF, (255, 255, 255)),
            ({"rgb_color": (255, 128, 128)}, 0x00FF8080, (255, 128, 128)),
            # 老自动化的 rgbw_color：HA 2026.8.0 light/__init__.py 432-436 先换算成
            # rgb_color（util/color.py 426-433：白光加到三个通道，再缩回原最大值）
            ({"rgbw_color": (255, 0, 0, 0)}, 0x00FF0000, (255, 0, 0)),
            ({"rgbw_color": (0, 0, 0, 255)}, 0x00FFFFFF, (255, 255, 255)),
            ({"rgbw_color": (10, 20, 30, 40)}, 0x001D2228, (29, 34, 40)),
        ],
        ids=["rgb", "white", "pink", "rgbw-red", "rgbw-white", "rgbw-mixed"],
    )
    async def test_c4_turn_on_with_color_multi_then_single(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        color: dict[str, tuple[int, ...]],
        expected_val: int,
        expected_rgb: tuple[int, ...],
    ):
        """C4 经 light.turn_on 设颜色：先多命令 [(P2, 0xff, 颜色值)]（不含 P1），再
        单命令 (P1, 0x81, 1)；White 字节恒为 0；成功后 rgb_color 为所设颜色、无效果。

        〔基线〕p30 设置颜色或动态值 type=0xff,val=颜色值；White>0 为动态模式。
        """
        entity_id = _entity_id(hass, device)
        order = _record_order(mock_client)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, **color)

        _assert_multi_command(
            mock_client, device, [_multi("P2", TYPE_SET_ON, expected_val)]
        )
        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        assert order == ["multi", "single"]
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_RGB_COLOR) == expected_rgb
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), ALL_EFFECTS, ids=EFFECT_IDS
    )
    async def test_c5_turn_on_with_effect_multi_then_single(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        effect_name: str,
        effect_val: int,
    ):
        """C5 设效果（33 项）：先多命令 [(P2, 0xff, 动态值)]，再单命令 (P1, 0x81, 1)；
        成功后状态为该效果，亮度保持 204。

        〔附录〕p83-84 动态值；〔基线〕p30 设置颜色或动态值 type=0xff。
        """
        entity_id = _entity_id(hass, device)
        order = _record_order(mock_client)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect_name)

        _assert_multi_command(
            mock_client, device, [_multi("P2", TYPE_SET_ON, effect_val)]
        )
        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        assert order == ["multi", "single"]
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_BRIGHTNESS) == 204

    async def test_c5b_main_effect_name_is_kept(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C5b main 的「听音变色(二代专属)」可下发，效果列表与状态也用这个名称。
        〔PM〕保住老用户的自动化。"""
        entity_id = _entity_id(hass, device)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=MAIN_SOUND_EFFECT)

        _assert_multi_command(
            mock_client, device, [_multi("P2", TYPE_SET_ON, SOUND_EFFECT_VAL)]
        )
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_EFFECT) == MAIN_SOUND_EFFECT
        assert MAIN_SOUND_EFFECT in attributes.get(ATTR_EFFECT_LIST)

    async def test_c5c_unlisted_dynamic_value_by_name(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C5c 经 light.turn_on 给出带原值的效果名：P2 原样下发该动态值，状态为同一
        名称。〔基线〕p30 设置动态值 type=0xff；名称〔配置〕。"""
        entity_id = _entity_id(hass, device)
        effect = "自定义动态 0x03810690"

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect)

        _assert_multi_command(
            mock_client, device, [_multi("P2", TYPE_SET_ON, 0x03810690)]
        )
        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == effect

    async def test_c6_brightness_and_color_share_one_multi_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C6 同时设亮度与颜色：一次多命令 [(P1, 0xcf, 80), (P2, 0xff, 颜色值)]，
        再单命令 (P1, 0x81, 1)。〔基线〕p29-30；多命令顺序先 P1 后 P2〔配置〕。"""
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)
        order = _record_order(mock_client)

        await entity.async_turn_on(brightness=204, rgb_color=(0, 255, 0))

        _assert_multi_command(
            mock_client,
            device,
            [_multi("P1", TYPE_SET_VAL, 80), _multi("P2", TYPE_SET_ON, 0x0000FF00)],
        )
        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        assert order == ["multi", "single"]

    async def test_c7_effect_takes_priority_over_color(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C7 同时给效果与颜色：P2 取效果的动态值，颜色被忽略。〔配置〕。"""
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)

        await entity.async_turn_on(effect="海浪", rgb_color=(0, 255, 0))

        _assert_multi_command(
            mock_client, device, [_multi("P2", TYPE_SET_ON, SEA_WAVE)]
        )

    @pytest.mark.parametrize(
        "effect",
        [
            "不存在",
            # White 为 0 是静态颜色，不是动态值〔基线〕p30
            "自定义动态 0x00FF0000",
            # 必须恰好 8 位十六进制
            "自定义动态 0x381069",
            "自定义动态 0x038106900",
        ],
        ids=["unknown-name", "static-color", "too-short", "too-long"],
    )
    async def test_c8_unknown_effect_is_refused_before_any_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        effect: str,
    ):
        """C8 不认识的效果名（即使同时给了亮度）：抛 ServiceValidationError，两个
        下发接口都未调用，状态不变。〔配置〕。"""
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError):
            await entity.async_turn_on(brightness=128, effect=effect)

        mock_client.async_send_multi_command.assert_not_called()
        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id) is before

    @pytest.mark.parametrize(
        "kwargs",
        [{"brightness": 255}, {"effect": "海浪"}],
        ids=["brightness", "effect"],
    )
    async def test_c9_multi_failure_skips_single_and_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        kwargs: dict[str, Any],
    ):
        """C9 多命令返回非 0：抛 command_failed，不再发 P1 单命令，状态与属性保持
        原值（不回滚也不伪造乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)
        before = _state(hass, entity_id)
        mock_client.async_send_multi_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await entity.async_turn_on(**kwargs)

        assert exc_info.value.translation_key == "command_failed"
        mock_client.async_send_single_command.assert_not_called()
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_c10_single_failure_after_multi_keeps_state(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """C10 多命令成功但随后的 P1 开灯单命令返回非 0：抛 command_failed，状态与
        属性保持原值（本地状态在两条命令都成功后才更新）。〔配置〕。"""
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await entity.async_turn_on(rgb_color=(0, 255, 0))

        assert exc_info.value.translation_key == "command_failed"
        mock_client.async_send_multi_command.assert_called_once()
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    @pytest.mark.parametrize(
        "service", [SERVICE_TURN_ON, SERVICE_TURN_OFF], ids=["turn-on", "turn-off"]
    )
    async def test_c11_bare_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
    ):
        """C11 裸开、关灯的单命令返回非 0：抛 command_failed，状态与属性保持原值。
        〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, device)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestQuantumAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → unavailable；表恢复后全局刷新 → 回到
        工厂状态（on、亮度 204）。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 204

    @pytest.mark.parametrize(
        ("io_key", "io_data"),
        [
            ("P1", {"type": TYPE_OFF, "val": 20}),
            ("P2", {"type": TYPE_ON, "val": 0x0000FF00}),
        ],
        ids=["p1-signal", "p2-signal"],
    )
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """A2 缺设备后 P1 或 P2 任一 IO 的逐实体推送不让整机灯恢复可用；回到设备表后整机灯可用并按推送值更新：
        P1 {0x80, 20} → off；P2 {0x81, 绿} → on、rgb (0,255,0)。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)
        entity_id = _entity_id(hass, device)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        state = _state(hass, entity_id)
        if io_key == "P1":
            assert state.state == STATE_OFF
        else:
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_RGB_COLOR) == (0, 255, 0)

    async def test_a3_missing_p1_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A3 缺 P1：设备仍在表中但数据里没有 P1（开关与亮度来源）→ unknown（不是
        unavailable）；P1 重新出现后全局刷新 → 回到 on、亮度 204。
        〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(("P1",)))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 204

    async def test_a4_missing_p2_keeps_power_and_drops_color(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A4 缺 P2：数据里没有 P2 → 仍按 P1 显示 on 与亮度 204，颜色与效果为 None，
        实体保持可用；P2 重新出现后全局刷新 → 颜色恢复。
        〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, DEVTYPE)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(("P2",)))
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 204
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_EFFECT) is None

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        restored = _state(hass, entity_id).attributes.get(ATTR_RGB_COLOR)
        assert restored == (255, 0, 0)
