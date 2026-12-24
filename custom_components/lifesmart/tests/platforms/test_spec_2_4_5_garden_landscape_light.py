"""
规格基线 2.4.5 花园地灯逐 IO 测试（SL_LI_UG1）。

依据：规格基线 PDF v2.32 p32（2.4.5 表：P1 开关/颜色设置、P2 环境光照、P3 充电指示、
P4 电量）、附录 3.1（p80 名称）、附录 3.2（p83 动态颜色 DYN 定义）、
附录 3.5.1（p86-88 IO 实际值换算）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.2 动态颜色、3.5.1 实际值换算）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B6 命名工厂（经 setup_integration_lights_spots_2_4_to_2_5 装载 12 个型号
  各一台，本文件取 SL_LI_UG1）；
- 实体恰为四个：light P1、sensor P2、binary_sensor P3、sensor P4，unique_id 带 IO
  后缀；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 颜色与亮度的下发直调实体的 async_turn_on（HA 服务层会把亮度 0 转为关灯，并换算
  颜色参数）；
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
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_RGBW_COLOR,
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
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart.core.const import (
    DOMAIN,
)
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart.core.resolver import get_device_resolver

from ..utils.helpers import get_attached_hub, get_loaded_entry_id

# ============================================================================
# === 规格基线 2.4.5 参数表 ===
# ============================================================================

DEVTYPE = "SL_LI_UG1"
SPEC_NAME = "花园地灯"  # 附录 3.1（p80）。〔附录〕

# 实体 (domain, 键)。〔基线〕IO idx 列；平台归属〔配置〕。
LIGHT_IO = "P1"
LUX_IO = "P2"
CHARGING_IO = "P3"
BATTERY_IO = "P4"
SPEC_ENTITIES = (
    (LIGHT_DOMAIN, LIGHT_IO),
    (SENSOR_DOMAIN, LUX_IO),
    (BINARY_SENSOR_DOMAIN, CHARGING_IO),
    (SENSOR_DOMAIN, BATTERY_IO),
)

# 规格基线下发命令字面值。〔基线〕p32
TYPE_ON = 0x81  # 开灯：type=0x81,val=1
TYPE_OFF = 0x80  # 关灯：type=0x80,val=0
TYPE_SET_ON = 0xFF  # 开灯并设置颜色值：type=0xff
TYPE_SET_OFF = 0xFE  # 关灯并设置颜色值：type=0xfe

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

# 工厂初始值：P1 开、纯白光亮度 80（White=80、RGB 全 0）；P4 v 为 85。〔配置〕
FACTORY_WHITE_80 = 80 << 24
SEA_WAVE = 0x8318CC80  # 附录 3.2「海浪」
FACTORY_BATTERY = 85


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_LI_UG1。"""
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


def _entity_object(hass: HomeAssistant, entity_id: str) -> Any:
    """取已加载的 light 实体对象。"""
    entity = hass.data["entity_components"][LIGHT_DOMAIN].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _loaded_entity(
    hass: HomeAssistant, domain: str, device: dict[str, Any], sub_key: str
) -> Any:
    """按 domain 与键取已加载的实体对象（任意平台）。"""
    entity_id = _entity_id(hass, domain, device, sub_key)
    entity = hass.data["entity_components"][domain].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


def _float_state(hass: HomeAssistant, entity_id: str) -> float:
    """取 sensor 状态并转成 float（状态字符串可能为 85 或 85.0）。"""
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
    """返回 mutate 函数：把新表中 SL_LI_UG1 的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices)["data"][sub_key] = dict(io_data)

    return _mutate


def _drop_ios(*sub_keys: str):
    """返回 mutate 函数：从新表中去掉 SL_LI_UG1 的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices)["data"]
        for sub_key in sub_keys:
            del data[sub_key]

    return _mutate


def _drop_device(devices: list[dict[str, Any]]) -> None:
    """mutate 函数：从新表中去掉 SL_LI_UG1。"""
    devices[:] = [device for device in devices if device["devtype"] != DEVTYPE]


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条 P1 命令，且 (agt, me, idx, type, val) 等于字面值、val 为
    int；多命令接口未被调用。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], LIGHT_IO, command_type, val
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
class TestGardenLightDeviceLevel:
    """SL_LI_UG1 一台：实体注册表恰为 light P1、sensor P2、binary_sensor P3、
    sensor P4。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G1 实体注册表集合恰为四个实体，不多不少，unique_id 带 IO 后缀。

        〔基线〕P1 开关/颜色、P2 光照、P3 充电、P4 电量；平台归属〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)

        expected = {
            (domain, _unique_id(device, sub_key)) for domain, sub_key in SPEC_ENTITIES
        }
        assert _registry_entities(hass, device) == expected
        assert len(expected) == 4

    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_LI_UG1。〔推论〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


    async def test_g4_entity_descriptions(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G4 四个实体的描述：light P1 为单 IO RGBW 灯（data_type
        single_io_rgbw_light、白光刻度 100、动态阈值 128，命令类型与固定值逐项等于
        规格字面值）；sensor P2 设备类 illuminance、单位 lx、状态类 measurement；
        binary_sensor P3 设备类 battery_charging；sensor P4 设备类 battery、单位 %、
        状态类 measurement。

        〔基线〕p32：开灯 0x81/1、关灯 0x80/0、开灯并设置颜色值 0xff、关灯并设置
        颜色值 0xfe；White 0~100 为白光、>=128 为动态；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        light = _loaded_entity(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        lux = _loaded_entity(hass, SENSOR_DOMAIN, device, LUX_IO)
        charging = _loaded_entity(hass, BINARY_SENSOR_DOMAIN, device, CHARGING_IO)
        battery = _loaded_entity(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        description = light.entity_description
        assert type(light).__name__ == "LifeSmartSingleIORGBWLight"
        assert description.key == LIGHT_IO
        assert description.data_type == "single_io_rgbw_light"
        assert description.is_device_level is False
        assert description.primary_io == LIGHT_IO
        assert description.secondary_io is None
        assert description.white_scale == 100
        assert description.dyn_white_threshold == 128
        assert set(description.ios) == {LIGHT_IO}
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios[LIGHT_IO].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_color_on": (TYPE_SET_ON, None),
            "set_color_off": (TYPE_SET_OFF, None),
        }
        assert lux.entity_description.device_class == "illuminance"
        assert lux.entity_description.native_unit_of_measurement == "lx"
        assert lux.entity_description.state_class == "measurement"
        assert charging.entity_description.device_class == "battery_charging"
        assert battery.entity_description.device_class == "battery"
        assert battery.entity_description.native_unit_of_measurement == "%"
        assert battery.entity_description.state_class == "measurement"


class TestGardenLightNames:
    """SL_LI_UG1：解析名称（不装载集成）。"""

    def test_g3_base_resolved_name(self, mock_light_spot_devices_2_4_to_2_5: list):
        """G3 基础码解析名称等于附录 3.1 名称，model 为 SL_LI_UG1。〔附录〕p80。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE


# ============================================================================
# === light P1：开关与颜色（White 0~100 白光、>=128 动态） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestGardenLightColor:
    """P1：type%2 判开关；val 为 4 字节颜色，bit24~31 为 White/DYN：
    [0~100] 为白光亮度，>=128 为动态模式。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 SL_LI_UG1 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5)

    async def test_p1_initial_state_and_capabilities(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """P1 初始：工厂 P1 {0x81, White=80} → on、亮度 204、rgbw (0,0,0,255)、无
        效果、color_mode rgbw；色模式只有 rgbw，支持 EFFECT，effect_list 等于附录 3.2
        的 21 个名称。

        〔基线〕p32 White 0~100 为白光亮度；换算与白光通道〔推论〕；色模式〔配置〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.RGBW
        assert attributes.get(ATTR_BRIGHTNESS) == 204
        assert attributes.get(ATTR_RGBW_COLOR) == (0, 0, 0, 255)
        assert attributes.get(ATTR_EFFECT) is None
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGBW}
        assert attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("val", "expected_brightness", "expected_rgbw"),
        [
            # 〔基线〕0x00FF0000 是红色；White=0 只表示不显示白光，灯仍以红色亮着
            (0x00FF0000, 255, (255, 0, 0, 0)),
            (0x00800000, 128, (255, 0, 0, 0)),
            # White 1~100 为白光：换算为 round(White*255/100)〔推论〕
            (0x01000000, 3, (0, 0, 0, 255)),
            # 彩色与白光同时存在：白光 20 → 51，最大通道是蓝 86，各通道按它归一
            (0x14123456, 86, (53, 154, 255, 151)),
            (0x64000000, 255, (0, 0, 0, 255)),
            # 全 0：没有颜色、亮度 0〔推论〕，与其余颜色灯一致
            (0x00000000, 0, None),
        ],
        ids=["red", "red-half", "white-1", "white-20", "white-100", "black"],
    )
    async def test_p2_white_range_decoding(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: int,
        expected_brightness: int,
        expected_rgbw: tuple[int, ...] | None,
    ):
        """P2 逐实体信号 P1 {0x81, val}（White 0~100）：亮度取红、绿、蓝与换算后白光
        中最大的一个，rgbw_color 按它归一，无效果。

        〔基线〕p32「当其值在 [0~100] 表示设置的是白光，0 表示不显示白光，100 表示白光
        最亮」，「红色：0x00FF0000」；没有单独的亮度口，明暗由各颜色字节决定。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_RGBW_COLOR) == expected_rgbw
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        "val",
        [0x65000000, 0x65FF0000, 0x7F000000],
        ids=["white-101", "white-101-red", "white-127"],
    )
    async def test_p3_gap_values_are_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """P3 逐实体信号 P1 {0x81, val}（White 101~127，既不是白光也不是动态）：
        开关仍为 on，亮度、rgbw_color、效果全为 None。

        〔基线〕p32 只定义 [0~100] 与 >=128；101~127 的空隙为未定义〔推论〕，不猜测。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    async def test_p4_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        effect_name: str,
        effect_val: int,
    ):
        """P4 附录 3.2 全表：推送 P1 {0x81, val}（White>=128）→ effect 为对应名称、
        rgbw_color 隐藏、亮度 255、color_mode brightness〔推论〕。〔附录〕p83，21 项；
        〔基线〕p32 White>=128 为动态模式。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert effect_val >> 24 >= 128

    async def test_p5_dynamic_boundary_unlisted_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """P5 White=128（动态下限）但 val 未列入附录 3.2：仍为动态模式，效果为 None、
        rgbw_color 隐藏、亮度 255。〔基线〕p32 >=128 为动态；未列值效果 None〔推论〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": 0x80FF0000}
        )

        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) is None
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 0x00FF0000}, STATE_ON),
            ({"type": 0x80, "val": 0x00FF0000}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    async def test_p6_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """P6 逐实体信号：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": opposite_type, "val": 0}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, LIGHT_IO, io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_p7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
    ):
        """P7 全局刷新：hub 整表替换，先 {0x81, White=100 红} → on、亮度 255；再
        {0x80, 海浪} → off。装载时交给 hub 的设备列表（夹具对象）不变（仍为
        White=80）。〔基线〕type%2、White 范围。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(LIGHT_IO, {"type": 0x81, "val": 0x64FF0000})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert state.attributes.get(ATTR_RGBW_COLOR) == (255, 0, 0, 255)
        assert device["data"][LIGHT_IO]["val"] == FACTORY_WHITE_80

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(LIGHT_IO, {"type": 0x80, "val": SEA_WAVE})
        )
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === light P1：下发命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestGardenLightCommands:
    """P1：全部为单 IO 单命令；白光夹取到 [0,100]，静态颜色不得进入动态区间。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 SL_LI_UG1 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5)

    async def test_k1_turn_on_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """K1 开灯：type=0x81；val=1。〔基线〕p32。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_OFF, "val": FACTORY_WHITE_80}
        )

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("rgbw_color", "expected_val"),
        [
            # HA 白光 0~255 换算到设备 0~100：round(w*100/255)〔推论〕
            ((255, 0, 0, 0), 0x00FF0000),
            ((10, 20, 30, 255), 0x640A141E),
            # 颜色先归一到最大通道 255，再乘当前亮度 255
            ((10, 20, 30, 128), 0x6414283C),
            ((255, 255, 255, 255), 0x64FFFFFF),
            # 非零白光至少为 1〔基线〕0 表示不显示白光
            ((255, 0, 0, 1), 0x01FF0000),
            # 越界输入：超上限与负数都不会越界，更不会进入 >=128 动态区
            ((0, 0, 0, 300), 0x64000000),
            ((1, 2, 3, -10), 0x0055AAFF),
        ],
        ids=[
            "no-white",
            "white-full",
            "white-half",
            "all-full",
            "white-minimum",
            "above",
            "below",
        ],
    )
    async def test_k2_turn_on_with_rgbw_color_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        rgbw_color: tuple[int, ...],
        expected_val: int,
    ):
        """K2 开灯并设置颜色值：type=0xff；val=颜色值，White 字节在 [0,100]。

        〔基线〕p32 开灯并设置颜色值；白光范围 [0~100] 与夹取〔推论〕。直调实体以便
        覆盖 HA 服务层不会给出的越界白光。当前亮度取 255（纯白 100）。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        entity = _entity_object(hass, entity_id)
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": 0x64000000}
        )

        await entity.async_turn_on(rgbw_color=rgbw_color)

        _assert_single_command(mock_client, device, TYPE_SET_ON, expected_val)
        assert expected_val >> 24 <= 100

    async def test_k3_state_after_color_command(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """K3 设颜色 (10,20,30,255) 成功后：on、保持原亮度 204、rgbw (10,20,30,255)、
        无效果。〔推论〕命令成功后本地状态与回读一致。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        entity = _entity_object(hass, entity_id)

        await entity.async_turn_on(rgbw_color=(10, 20, 30, 255))

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 204
        assert state.attributes.get(ATTR_RGBW_COLOR) == (10, 20, 30, 255)
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("current_type", "current_val", "expected_val"),
        [
            # 白光 25（亮度 64）：蓝色按亮度 64 下发
            (TYPE_ON, 0x19000000, 0x00000040),
            # 关灯状态保留着原亮度
            (TYPE_OFF, 0x19000000, 0x00000040),
            # 动态效果与全黑没有可保持的亮度，按 255
            (TYPE_ON, SEA_WAVE, 0x000000FF),
            (TYPE_ON, 0x00000000, 0x000000FF),
        ],
        ids=["white", "off", "dynamic", "black"],
    )
    async def test_k2b_color_only_keeps_current_brightness(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        current_type: int,
        current_val: int,
        expected_val: int,
    ):
        """K2b 只给颜色：保持灯当前亮度，与其他灯一致。〔PM〕"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": current_type, "val": current_val}
        )

        await _light_call(
            hass, SERVICE_TURN_ON, entity_id, rgbw_color=(0, 0, 255, 0)
        )

        _assert_single_command(mock_client, device, TYPE_SET_ON, expected_val)

    @pytest.mark.parametrize(
        ("brightness", "expected_val"),
        [
            # 工厂当前为纯白光：round(b*100/255) 放进 White〔推论〕
            (204, 0x50000000),
            (255, 0x64000000),
            (128, 0x32000000),
            # 非零亮度至少为 1〔基线〕White=0 表示不显示白光
            (1, 0x01000000),
            # 亮度 0 合法：White=0；HA 服务层会转关灯，所以直调实体
            (0, 0x00000000),
        ],
        ids=["204", "255", "128", "minimum", "zero"],
    )
    async def test_k4_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        brightness: int,
        expected_val: int,
    ):
        """K4 当前为白光时设置亮度：type=0xff；val=White 字节为白光亮度 [0,100]、RGB
        保持 0。

        〔基线〕p32 White 0~100 为白光亮度；换算〔推论〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        entity = _entity_object(hass, entity_id)

        await entity.async_turn_on(brightness=brightness)

        _assert_single_command(mock_client, device, TYPE_SET_ON, expected_val)

    @pytest.mark.parametrize(
        ("current_val", "expected_val", "expected_rgbw"),
        [
            # 红色调到一半仍是红色
            (0x00FF0000, 0x00800000, (255, 0, 0, 0)),
            # 彩色加白光：各字节等比缩放，白光 100 → 50
            (0x64FF8000, 0x32804000, (255, 128, 0, 255)),
            # 动态、全黑、未定义的 White：没有当前颜色，按白光处理〔推论〕
            (SEA_WAVE, 0x32000000, (0, 0, 0, 255)),
            (0x00000000, 0x32000000, (0, 0, 0, 255)),
            (0x65FF0000, 0x32000000, (0, 0, 0, 255)),
        ],
        ids=["red", "color-and-white", "dynamic", "black", "white-gap"],
    )
    async def test_k4b_brightness_scales_current_color(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        current_val: int,
        expected_val: int,
        expected_rgbw: tuple[int, ...],
    ):
        """K4b 只调亮度（128）：按当前颜色等比缩放，一条命令，颜色不变。

        〔基线〕p32 val 同时含红绿蓝与白光字节，没有说调亮度等于只设白光。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": current_val}
        )

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=128)

        _assert_single_command(mock_client, device, TYPE_SET_ON, expected_val)
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_RGBW_COLOR) == expected_rgbw

    @pytest.mark.parametrize(
        ("color", "expected_val"),
        [
            ({"rgbw_color": (255, 0, 0, 0)}, 0x00800000),
            ({"rgbw_color": (0, 0, 0, 255)}, 0x32000000),
            # HA 2026.8.0 把 rgb 白色换算成 (0,0,0,255)（light/__init__.py 397-398）
            ({"rgb_color": (255, 255, 255)}, 0x32000000),
        ],
        ids=["red", "white", "rgb-white"],
    )
    async def test_k4c_color_and_brightness_both_apply(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        color: dict[str, tuple[int, ...]],
        expected_val: int,
    ):
        """K4c 同时给颜色与亮度（128）：两者都体现在同一个颜色值里。

        〔基线〕p32 没有单独的亮度口，明暗由各颜色字节决定。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=128, **color)

        _assert_single_command(mock_client, device, TYPE_SET_ON, expected_val)

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    async def test_k5_turn_on_with_effect_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        effect_name: str,
        effect_val: int,
    ):
        """K5 开灯并设置动态值：type=0xff；val=动态值（White 字节 >=128），成功后
        状态为该效果。〔附录〕p83。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect_name)

        _assert_single_command(mock_client, device, TYPE_SET_ON, effect_val)
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == effect_name

    @pytest.mark.parametrize(
        "current_val",
        [FACTORY_WHITE_80, 0x00000000, SEA_WAVE],
        ids=["white", "zero", "dynamic"],
    )
    async def test_k6_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        current_val: int,
    ):
        """K6 关灯（val 已知，含 0 与动态值）：type=0xfe；val=当前颜色值，状态为
        off。〔基线〕p32 关灯并设置颜色值。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _push_entity_update(
            hass, device, LIGHT_IO, {"type": TYPE_ON, "val": current_val}
        )

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, TYPE_SET_OFF, current_val)
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0x81}, {"type": 0x81, "val": -1}, {"type": 0x81, "val": "x"}],
        ids=["no-val", "negative", "non-int"],
    )
    async def test_k7_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
    ):
        """K7 关灯（val 未知：缺失、负数或非整数）→ type=0x80；val=0。

        〔基线〕p32 关灯 type=0x80,val=0。当前值经全局刷新整 IO 替换得到。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _set_io(LIGHT_IO, io_data)
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, TYPE_OFF, 0)

    async def test_k8_unknown_effect_is_refused_without_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """K8 未列入附录 3.2 的效果：抛 ServiceValidationError，未下发，状态不变。
        〔配置〕直调实体绕开 HA 对 effect_list 的服务层校验。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, LIGHT_IO)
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
    async def test_k9_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        service_data: dict[str, Any],
    ):
        """K9 下发返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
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
# === sensor P2：环境光照 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestGardenLightIlluminance:
    """P2：val 表示光照值，单位 lux。"""

    async def test_i1_initial_value_and_attributes(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """I1 初始：工厂 val 150 → 150；单位 lx、device_class illuminance、
        state_class measurement。〔基线〕单位 lux；设备类与状态类〔配置〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        assert _float_state(hass, entity_id) == 150
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "lx"
        assert attributes.get("device_class") == "illuminance"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("val", [0, 1000], ids=["zero", "1000"])
    async def test_i2_entity_update(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list, val: int
    ):
        """I2 逐实体信号 P2 {val}：状态等于 val（0 也是有效光照）。〔基线〕val 为
        光照值。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        await _push_entity_update(hass, device, LUX_IO, {"val": val})

        assert _float_state(hass, entity_id) == val

    async def test_i3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """I3 全局刷新：hub 整表替换，P2 改为 {val 640} → 640。装载时交给 hub 的
        设备列表（夹具对象）不变（P2 仍为 150）。〔基线〕val 为光照值。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, LUX_IO)

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_io(LUX_IO, {"val": 640}),
        )

        assert _float_state(hass, entity_id) == 640
        assert device["data"][LUX_IO]["val"] == 150


# ============================================================================
# === binary_sensor P3：充电指示 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestGardenLightCharging:
    """P3：val 为 0 表示没有充电，1 表示正在充电。"""

    async def test_c1_initial_state_and_device_class(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """C1 初始：工厂 P3 {val 0} → off；device_class battery_charging。
        〔基线〕0 没有充电；设备类〔配置〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, CHARGING_IO)
        state = _state(hass, entity_id)

        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "battery_charging"

    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [
            # 〔基线〕0 没有充电，1 正在充电
            (1, STATE_ON),
            (0, STATE_OFF),
            # 〔推论〕val 不是数值：状态未知，不当作 0
            ("bad", STATE_UNKNOWN),
            (None, STATE_UNKNOWN),
        ],
        ids=["one", "zero", "string", "none"],
    )
    async def test_c2_entity_update(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        val: Any,
        expected_state: str,
    ):
        """C2 逐实体信号 P3 {val}：1 → on，0 → off，非法值 → unknown。

        先推送与期望不同的值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, CHARGING_IO)
        seed = 1 if expected_state != STATE_ON else 0
        await _push_entity_update(hass, device, CHARGING_IO, {"val": seed})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, CHARGING_IO, {"val": val})

        assert _state(hass, entity_id).state == expected_state

    async def test_c3_missing_val_is_unknown(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """C3 逐实体信号 P3 没有 val 字段（只有 type）：状态为 unknown，实体保持
        可用。〔推论〕缺值不伪造为 0。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, CHARGING_IO)
        await _push_entity_update(hass, device, CHARGING_IO, {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, CHARGING_IO, {"type": 0})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_c4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """C4 全局刷新：hub 整表替换，P3 先 {val 1} → on，再 {val 0} → off。
        〔基线〕0/1 定义；装载时交给 hub 的设备列表（夹具对象）不变（P3 仍为 0）：
        on 只可能来自 hub 当前表。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, CHARGING_IO)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(CHARGING_IO, {"val": 1})
        )
        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"][CHARGING_IO]["val"] == 0

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(CHARGING_IO, {"val": 0})
        )
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === sensor P4：电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestGardenLightBattery:
    """P4：val 为原始电压（4.2V 锂电池），v 为剩余电量百分比 [0,100]（由 val 换算）。"""

    async def test_b1_initial_value_and_attributes(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """B1 初始：工厂 {type 0, val 4100, v 85} → 85；单位 %、device_class battery、
        state_class measurement。〔基线〕p32 v 为百分比；单位与设备类〔配置〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        assert _float_state(hass, entity_id) == FACTORY_BATTERY
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("v", [0, 85, 100], ids=["v-0", "v-85", "v-100"])
    async def test_b2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        v: int,
    ):
        """B2 逐实体信号：有 v 时取 v（0 与 100 端点也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0 也算存在）。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)
        await _push_entity_update(
            hass, device, BATTERY_IO, {"type": 0, "val": 3900, "v": 50}
        )
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(
            hass, device, BATTERY_IO, {"type": 0, "val": 4100, "v": v}
        )

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：缺 v 时 IO.v = getIoFriendVal(type, val)；type 0 精度为
            # 1，真实锂电电压 4100 换算后仍为 4100.0。PDF p.32 的百分比只在后台给出
            # v 时才有，缺 v 时附录换算不会把电压折算成 [0,100] 百分比，此为已知
            # 缺口，仅按附录语义断言，不扩范围。
            ({"type": 0, "val": 4100}, 4100.0),
            # 〔附录〕3.5.1：getIoFriendVal 对 type=0x1E 返回 null，伪代码此时
            # IO.v = IO_VAL，取 val
            ({"type": 0x1E, "val": 4100}, 4100.0),
        ],
        ids=["no-v-precision-1", "invalid-type-uses-val"],
    )
    async def test_b3_entity_update_without_v_falls_back_to_appendix(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        io_data: dict[str, int],
        expected: float,
    ):
        """B3 逐实体信号：缺 v 时按附录 3.5.1 由 type、val 换算，换算不出取 val。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        await _push_entity_update(hass, device, BATTERY_IO, io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0}, {"type": 0x1E}],
        ids=["no-v-no-val", "invalid-type-no-val"],
    )
    async def test_b4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        io_data: dict[str, int],
    ):
        """B4 缺 v 也缺 val（含 type=0x1E 异常数据）：换算不出也无 val 可取 → unknown，
        实体保持可用。〔附录〕3.5.1：type=0x1E 为无效数据，用来表示异常。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        await _push_entity_update(hass, device, BATTERY_IO, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_b5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """B5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → 按附录由 val 换算。

        〔附录〕3.5.1；装载时交给 hub 的设备列表（夹具对象）不变（仍为 v 85）。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(BATTERY_IO, {"type": 0, "val": 4100, "v": 42})
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(BATTERY_IO, {"type": 0, "val": 4000})
        )
        assert _float_state(hass, entity_id) == 4000.0
        assert device["data"][BATTERY_IO]["v"] == FACTORY_BATTERY


# ============================================================================
# === 可用性 ===
# ============================================================================


# 推送恢复用例：(domain, 键, 推送值, 期望状态)。
PUSH_CASES = [
    (LIGHT_DOMAIN, LIGHT_IO, {"type": TYPE_OFF, "val": 0x00FF0000}, STATE_OFF),
    (SENSOR_DOMAIN, LUX_IO, {"val": 90}, "90"),
    (BINARY_SENSOR_DOMAIN, CHARGING_IO, {"val": 1}, STATE_ON),
    (SENSOR_DOMAIN, BATTERY_IO, {"type": 0, "val": 4100, "v": 33}, "33.0"),
]
PUSH_IDS = ["light-p1", "sensor-p2", "binary-sensor-p3", "sensor-p4"]


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestGardenLightAvailability:
    """缺设备 → unavailable，刷新或推送恢复；缺 IO → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 四个实体都 unavailable；表恢复后全局
        刷新 → 回到工厂状态（on、150、off、85）。〔配置〕设备缺失即不可用，刷新恢复。
        """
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
        assert _float_state(hass, entity_ids[LUX_IO]) == 150
        assert _state(hass, entity_ids[CHARGING_IO]).state == STATE_OFF
        assert _float_state(hass, entity_ids[BATTERY_IO]) == FACTORY_BATTERY

    @pytest.mark.parametrize(
        ("domain", "sub_key", "io_data", "expected_state"),
        PUSH_CASES,
        ids=PUSH_IDS,
    )
    async def test_a2_missing_device_push_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        domain: str,
        sub_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新。

        〔配置〕entity.py 的 _handle_push 先置可用再更新。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5)
        entity_id = _entity_id(hass, domain, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, io_data)

        actual = _state(hass, entity_id).state
        if domain == SENSOR_DOMAIN:
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("domain", "sub_key"),
        SPEC_ENTITIES,
        ids=PUSH_IDS,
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
