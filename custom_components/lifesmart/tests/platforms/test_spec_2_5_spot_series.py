"""
规格基线 2.5 超级碗系列逐 IO 测试（MSL_IRCTL、OD_WE_IRCTL、SL_SPOT、SL_LI_IR、
SL_P_IR）。

依据：规格基线 PDF v2.32 p33-35（2.5 表与 SL_P_IR Note）、附录 3.1（p80 名称）、
附录 3.2（p83 动态颜色 DYN 定义）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.2 动态颜色）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B6 命名工厂（经 setup_integration_lights_spots_2_4_to_2_5 装载 12 个型号
  各一台，本文件取 2.5 的 5 个型号）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- MSL_IRCTL 与 SL_LI_IR 的灯是整机灯（key 为空串，unique_id 不含 IO 后缀），其
  各 IO 的逐实体信号都会刷新它；OD_WE_IRCTL、SL_SPOT 为单 IO 灯，键为 RGB；
- 颜色、亮度、色温的下发直调实体的 async_turn_on（HA 服务层会把亮度 0 转为关灯，
  并换算颜色参数）；number 的夹取直调 async_set_native_value（HA 服务层会拦截
  越界值）；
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
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
    LightEntityFeature,
)
from homeassistant.components.number import NumberMode
from homeassistant.components.number.const import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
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

from custom_components.lifesmart.core.config.device_specs import DEVICE_SPECS_DATA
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
# === 规格基线 2.5 参数表 ===
# ============================================================================

RGBW_DEVTYPE = "MSL_IRCTL"
RGB_DEVTYPES = ["OD_WE_IRCTL", "SL_SPOT"]
IR_DEVTYPE = "SL_LI_IR"
REMOTE_DEVTYPE = "SL_P_IR"
SC_RGB_DEVTYPE = "SL_SC_RGB"  # 2.4.1 的 RGB 灯，White>=128 才是动态，用于对照

# 附录 3.1 名称（p80）。〔附录〕
# MSL_IRCTL 的 PDF 抽取文本为「超级碗（基础版,蓝牙版）」（半角逗号），生产名称为
# 全角逗号，标点差异不改变语义，沿用生产字形。
SPEC_NAMES = {
    "MSL_IRCTL": "超级碗（基础版，蓝牙版）",
    "OD_WE_IRCTL": "超级碗（闪联版）",
    "SL_SPOT": "超级碗（CoSS版）",
    "SL_LI_IR": "红外吸顶灯",
    "SL_P_IR": "红外模块",
}

# 实体 (domain, 键)；整机灯的键为空串。〔基线〕IO idx 列；平台归属〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    "MSL_IRCTL": ((LIGHT_DOMAIN, ""),),
    "OD_WE_IRCTL": ((LIGHT_DOMAIN, "RGB"),),
    "SL_SPOT": ((LIGHT_DOMAIN, "RGB"),),
    "SL_LI_IR": ((LIGHT_DOMAIN, ""), (NUMBER_DOMAIN, "P3")),
    "SL_P_IR": (),
}
ENTITY_DEVTYPES = [
    devtype for devtype, entities in SPEC_ENTITIES.items() if entities
]

# 规格基线下发命令字面值。〔基线〕p33-35
TYPE_ON = 0x81  # 开灯、使能：type=0x81,val=1
TYPE_OFF = 0x80  # 关灯、关闭：type=0x80,val=0
TYPE_SET_VAL = 0xCF  # 设置亮度、色温、夜灯亮度：type=0xcf,val=亮度值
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

RED = 0x00FF0000
GREEN = 0x0000FF00
SEA_WAVE = 0x8318CC80  # 附录 3.2「海浪」
# 工厂初始 RGB：OD_WE_IRCTL 为红色、SL_SPOT 为蓝色，均为 White=0 的静态颜色。〔配置〕
FACTORY_RGB = {"OD_WE_IRCTL": (255, 0, 0), "SL_SPOT": (0, 0, 255)}
FACTORY_RGB_VAL = {"OD_WE_IRCTL": RED, "SL_SPOT": 0x000000FF}

# 夜灯亮度共 5 档，val 取 0、63、127、195、255。〔基线〕p35
NIGHT_LEVELS = [0, 63, 127, 195, 255]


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


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], sub_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id；整机灯的 sub_key 为空串。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, sub_key)
    )
    assert (
        entity_id is not None
    ), f"{device['devtype']} 的 {domain}.{sub_key or '(整机)'} 实体应已注册"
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
    """取 number 状态并转成 float（状态字符串可能为 127 或 127.0）。"""
    return float(_state(hass, entity_id).state)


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


def _set_ios(devtype: str, io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中目标设备的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, devtype)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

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


async def _number_set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """调用 number.set_value 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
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
# === 设备层：实体集合、model、名称与 SL_P_IR ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestSpotDeviceLevel:
    """五个型号各一台：实体注册表集合、设备注册表 model。"""

    @pytest.mark.parametrize("devtype", ENTITY_DEVTYPES)
    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：MSL_IRCTL 为整机 light；OD_WE_IRCTL
        与 SL_SPOT 为 light RGB；SL_LI_IR 为整机 light 加 number P3。

        〔基线〕IO idx 列；整机灯合并 RGBW+DYN 或 P1+P2，P3 为独立 number〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)

        expected = {
            (domain, _unique_id(device, sub_key))
            for domain, sub_key in SPEC_ENTITIES[devtype]
        }
        assert _registry_entities(hass, device) == expected

    @pytest.mark.parametrize("devtype", ENTITY_DEVTYPES)
    async def test_g2_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype

    async def test_g3_remote_module_creates_no_entities(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """G3 SL_P_IR 装载后创建 0 个实体：实体注册表里没有任何 unique_id 属于它的
        条目，也没有任何实体状态。

        〔基线〕p35 Note：红外模块没有灯光控制，不需要关注 IO 属性，不映射 HA 灯光
        实体。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, REMOTE_DEVTYPE)
        prefix = _unique_id(device, "")

        owned = [
            entry
            for entry in er.async_get(hass).entities.values()
            if entry.platform == DOMAIN and entry.unique_id.startswith(prefix)
        ]

        assert owned == []


class TestSpotNames:
    """五个型号：解析名称与 SL_P_IR 的解析结果（不装载集成）。"""

    @pytest.mark.parametrize("devtype", list(SPEC_NAMES))
    def test_n1_base_resolved_name(
        self, mock_light_spot_devices_2_4_to_2_5: list, devtype: str
    ):
        """N1 基础码解析名称等于附录 3.1 名称，model 为 devtype。〔附录〕p80。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAMES[devtype]
        assert result.device_config.model == devtype

    def test_n2_remote_module_resolves_without_platforms(
        self, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """N2 SL_P_IR 解析成功，没有任何平台映射，类别为 remote。

        〔基线〕p35 Note：红外模块没有灯光控制；类别 remote〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, REMOTE_DEVTYPE)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.platforms == {}
        assert DEVICE_SPECS_DATA[REMOTE_DEVTYPE]["category"] == "remote"
        assert DEVICE_SPECS_DATA[REMOTE_DEVTYPE]["platforms"] == {}


# ============================================================================
# === MSL_IRCTL：RGBW + DYN 双 IO 整机灯 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestBasicSpotRgbw:
    """MSL_IRCTL：与 SL_CT_RGBW 同协议，RGBW 为颜色，DYN 优先于 RGBW 颜色显示。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 MSL_IRCTL 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, RGBW_DEVTYPE)

    async def test_w1_description_and_capabilities(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """W1 实体描述为整机灯：key 空串、data_type spot_rgbw_light、主 IO RGBW、
        辅助 IO DYN；实体类为超级碗 RGBW 灯。初始：on、rgbw (255,0,0,0)、亮度 255、
        无效果、color_mode rgbw；色模式只有 rgbw，支持 EFFECT，effect_list 等于附录
        3.2 的 21 个名称。

        〔基线〕p33；归一与亮度〔推论〕；色模式与实体形态〔配置〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert type(entity).__name__ == "LifeSmartSPOTRGBWLight"
        assert description.key == ""
        assert description.data_type == "spot_rgbw_light"
        assert description.is_device_level is True
        assert description.primary_io == "RGBW"
        assert description.secondary_io == "DYN"
        assert set(description.ios) == {"RGBW", "DYN"}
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
            # 〔基线〕白色 0xFF000000：只有 White 通道
            (0xFF000000, (0, 0, 0, 255), 255),
            # 全黑：没有颜色、亮度 0〔推论〕
            (0x00000000, None, 0),
        ],
        ids=["bit-order", "white", "black"],
    )
    async def test_w2_static_color_decoding(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: int,
        expected_rgbw: tuple[int, ...] | None,
        expected_brightness: int,
    ):
        """W2 逐实体信号 RGBW {0x81, val}（DYN 关闭）：rgbw_color 归一、亮度为最大
        通道、无效果。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")

        await _push_entity_update(hass, device, "RGBW", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGBW_COLOR) == expected_rgbw
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    async def test_w3_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        effect_name: str,
        effect_val: int,
    ):
        """W3 附录 3.2 全表：逐实体信号 DYN {0x81, val} → effect 为对应名称，DYN 优先
        于 RGBW 颜色：rgbw_color 隐藏、亮度 255。〔附录〕p83，21 项；优先级〔基线〕
        p33；color_mode 报 brightness〔推论〕。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")

        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGBW_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    async def test_w4_dyn_disabled_restores_color(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """W4 DYN type 为偶数（关闭）时无论 val 为何都不显示效果，RGBW 颜色恢复显示。
        〔基线〕type%2==0 表示关闭动态。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": SEA_WAVE}
        )
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == "海浪"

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
    async def test_w5_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """W5 逐实体信号 RGBW：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "RGBW", {"type": opposite_type, "val": 0}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "RGBW", io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_w6_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
    ):
        """W6 全局刷新：hub 整表替换，先 RGBW {0x80, 绿} → off；再 RGBW {0x81, 绿}
        并 DYN {0x81, 海浪} → on、效果海浪。

        〔基线〕type%2、DYN 优先；装载时交给 hub 的设备列表（夹具对象）不变（RGBW 仍
        为红色开）：新状态只可能来自 hub 当前表。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(RGBW_DEVTYPE, {"RGBW": {"type": 0x80, "val": GREEN}}),
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert device["data"]["RGBW"]["val"] == RED

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                RGBW_DEVTYPE,
                {
                    "RGBW": {"type": 0x81, "val": GREEN},
                    "DYN": {"type": 0x81, "val": SEA_WAVE},
                },
            ),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == "海浪"

    async def test_w7_turn_on_is_single_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """W7 裸开灯：恰下发一条单命令 (RGBW, 0x81, 1)，不发 DYN。

        〔基线〕p33 开灯 type=0x81,val=1。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        await _push_entity_update(hass, device, "RGBW", {"type": TYPE_OFF, "val": RED})

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "RGBW", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    async def test_w8_turn_on_with_effect_is_multi_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        effect_name: str,
        effect_val: int,
    ):
        """W8 设效果：多命令 [(RGBW, 0x81, 1), (DYN, 0xff, 动态值)]，成功后状态为
        该效果。〔基线〕p33：DYN 不能单独下发，须与 RGBW 一起下发；动态值〔附录〕
        p83。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect_name)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_ON, 1), _multi("DYN", TYPE_SET_ON, effect_val)],
        )
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGBW_COLOR) is None

    @pytest.mark.parametrize(
        ("kwargs", "expected_val"),
        [
            # 当前红色满亮：设绿色保持亮度 255〔推论〕
            ({"rgbw_color": (0, 255, 0, 0)}, 0x0000FF00),
            # 只给亮度 128：保留红色缩放〔推论〕
            ({"brightness": 128}, 0x00800000),
            # 亮度 0 合法：颜色全 0；HA 服务层会转关灯，所以直调实体
            ({"brightness": 0}, 0x00000000),
        ],
        ids=["color", "brightness", "brightness-zero"],
    )
    async def test_w9_turn_on_with_color_or_brightness_is_multi_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        kwargs: dict[str, Any],
        expected_val: int,
    ):
        """W9 设颜色或亮度：多命令 [(RGBW, 0xff, 颜色值), (DYN, 0x80, 0)]——设置
        颜色时必须同时关闭 DYN。〔基线〕p33：只想显示颜色则关闭 DYN；缩放〔推论〕。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)

        await entity.async_turn_on(**kwargs)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_ON, expected_val), _multi("DYN", TYPE_OFF, 0)],
        )

    async def test_w10_turn_off_keeps_known_color_and_effect(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """W10 关灯：颜色已知时多命令 [(RGBW, 0xfe, 当前颜色值), (DYN, 0x80, 0)]；
        效果开启中时 DYN 项为 (DYN, 0xfe, 当前动态值)。

        〔基线〕p33 关灯并设置颜色值、p33 关闭并设置动态值；保留已知值〔推论〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_SET_OFF, RED), _multi("DYN", TYPE_OFF, 0)],
        )
        assert _state(hass, entity_id).state == STATE_OFF
        mock_client.async_send_multi_command.reset_mock()
        await _push_entity_update(
            hass, device, "RGBW", {"type": TYPE_ON, "val": RED}
        )
        await _push_entity_update(
            hass, device, "DYN", {"type": TYPE_ON, "val": SEA_WAVE}
        )

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_multi_command(
            mock_client,
            device,
            [
                _multi("RGBW", TYPE_SET_OFF, RED),
                _multi("DYN", TYPE_SET_OFF, SEA_WAVE),
            ],
        )

    async def test_w11_turn_off_with_unknown_color(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """W11 关灯（颜色未知：RGBW 缺 val）：多命令 [(RGBW, 0x80, 0), (DYN, 0x80,
        0)]。〔基线〕p33 关灯 type=0x80,val=0；未知值发普通关灯〔推论〕。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_ios(RGBW_DEVTYPE, {"RGBW": {"type": 0x81}}),
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_multi_command(
            mock_client,
            device,
            [_multi("RGBW", TYPE_OFF, 0), _multi("DYN", TYPE_OFF, 0)],
        )

    async def test_w12_unknown_effect_is_refused_without_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """W12 未列入附录 3.2 的效果：抛 ServiceValidationError，两个下发接口都未
        调用，状态不变。〔配置〕直调实体绕开 HA 对 effect_list 的服务层校验。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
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
    async def test_w13_multi_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        service_data: dict[str, Any],
    ):
        """W13 多命令返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不
        伪造乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        before = _state(hass, entity_id)
        mock_client.async_send_multi_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === OD_WE_IRCTL、SL_SPOT：RGB 单 IO 灯（White>0 为动态模式） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestSpotRgb:
    """RGB：键为 RGB，val 为 4 字节颜色，White>0 表示动态模式（dyn_white_threshold
    为 1），区别于 SL_SC_RGB 的 White>=128。"""

    async def test_r1_description_threshold_differs_from_sc_rgb(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """R1 实体描述：OD_WE_IRCTL 与 SL_SPOT 的 key 为 RGB、data_type
        spot_rgb_light、非整机灯、dyn_white_threshold 为 1；同一实体类下 SL_SC_RGB 的
        阈值为 128。

        〔基线〕p34 OD_WE_IRCTL、SL_SPOT 为 White>0；p29 SL_SC_RGB 为 White>=128。
        """
        for devtype in RGB_DEVTYPES:
            device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
            entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
            entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
            description = entity.entity_description

            assert description.key == "RGB"
            assert description.data_type == "spot_rgb_light"
            assert description.is_device_level is False
            assert description.primary_io == "RGB"
            assert description.secondary_io is None
            assert description.dyn_white_threshold == 1
        sc_device = _find_device(mock_light_spot_devices_2_4_to_2_5, SC_RGB_DEVTYPE)
        sc_id = _entity_id(hass, LIGHT_DOMAIN, sc_device, "RGB")
        sc_description = _entity_object(hass, LIGHT_DOMAIN, sc_id).entity_description
        assert sc_description.dyn_white_threshold == 128

    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r2_initial_state_and_capabilities(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """R2 初始：工厂 RGB {0x81, 静态颜色} → on、rgb 为工厂颜色（OD_WE_IRCTL 红、
        SL_SPOT 蓝）、亮度 255、无效果、color_mode rgb；色模式只有 rgb，支持 EFFECT，
        effect_list 等于附录 3.2 的 21 个名称。

        〔基线〕p34；归一与亮度〔推论〕；色模式与效果列表〔配置〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.RGB
        assert attributes.get(ATTR_RGB_COLOR) == FACTORY_RGB[devtype]
        assert attributes.get(ATTR_BRIGHTNESS) == 255
        assert attributes.get(ATTR_EFFECT) is None
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}
        assert attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("val", "expected_rgb", "expected_brightness"),
        [
            # 〔基线〕White=0 为静态颜色；RGB 归一、亮度取最大通道〔推论〕
            (0x00123456, (53, 154, 255), 86),
            # 全黑：没有颜色、亮度 0〔推论〕
            (0x00000000, None, 0),
            # 〔基线〕White>0 即动态：White=1 已是动态（SL_SC_RGB 同值仍是静态），
            # val 未列入附录 3.2 → 效果 None，rgb 隐藏、亮度 255
            (0x01FF0000, None, 255),
            # White=127 在本型号同样是动态（SL_SC_RGB 同值为静态）
            (0x7F00FF00, None, 255),
            (0xFF000000, None, 255),
        ],
        ids=["bit-order", "black", "white-1", "white-127", "white-255"],
    )
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r3_threshold_decoding(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        val: int,
        expected_rgb: tuple[int, ...] | None,
        expected_brightness: int,
    ):
        """R3 逐实体信号 RGB {0x81, val}：White=0 为静态颜色，White>=1 为动态。

        〔基线〕p34「当 White>0 时，表示动态模式」。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")

        await _push_entity_update(hass, device, "RGB", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == expected_rgb
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_EFFECT) is None

    async def test_r4_same_value_differs_from_sc_rgb(
        self, hass: HomeAssistant, mock_light_spot_devices_2_4_to_2_5: list
    ):
        """R4 同一个 val（White=1、红色）：SL_SC_RGB 解析为静态红色 (255,0,0)，
        OD_WE_IRCTL 与 SL_SPOT 解析为动态（rgb 隐藏）。

        〔基线〕p29 SL_SC_RGB White>=128 才是动态；p34 其余 White>0 即动态。
        """
        val = 0x01FF0000
        for devtype in [SC_RGB_DEVTYPE, *RGB_DEVTYPES]:
            device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
            entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")

            await _push_entity_update(
                hass, device, "RGB", {"type": TYPE_ON, "val": val}
            )

            rgb = _state(hass, entity_id).attributes.get(ATTR_RGB_COLOR)
            assert rgb == ((255, 0, 0) if devtype == SC_RGB_DEVTYPE else None)

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r5_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        effect_name: str,
        effect_val: int,
    ):
        """R5 附录 3.2 全表：推送 RGB {0x81, val} → effect 为对应名称、rgb_color
        隐藏、亮度 255、color_mode brightness〔推论〕。〔附录〕p83，21 项。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")

        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_ON, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": GREEN}, STATE_ON),
            ({"type": 0x80, "val": GREEN}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r6_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """R6 逐实体信号：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "RGB", {"type": opposite_type, "val": 0}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "RGB", io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
    ):
        """R7 全局刷新：hub 整表替换，先 {0x81, 绿} → on、rgb (0,255,0)；再
        {0x80, 海浪}（动态、关）→ off。装载时交给 hub 的设备列表（夹具对象）不变
        （仍为工厂颜色）。〔基线〕type%2、White 阈值。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"RGB": {"type": 0x81, "val": GREEN}})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (0, 255, 0)
        assert device["data"]["RGB"]["val"] == FACTORY_RGB_VAL[devtype]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"RGB": {"type": 0x80, "val": SEA_WAVE}})
        )
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r8_turn_on_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """R8 开灯：type=0x81；val=1。〔基线〕p34。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_OFF, "val": FACTORY_RGB_VAL[devtype]}
        )

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "RGB", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("current_val", "kwargs", "expected_val"),
        [
            # 当前绿色满亮：设红色保持亮度 255〔推论〕
            (GREEN, {"rgb_color": (255, 0, 0)}, 0x00FF0000),
            # 当前 0x00123456 亮度 86：设绿色保留亮度 → (0,86,0)〔推论〕
            (0x00123456, {"rgb_color": (0, 255, 0)}, 0x00005600),
            # 只给亮度 128：保留当前颜色 (0,255,0) 缩放〔推论〕
            (GREEN, {"brightness": 128}, 0x00008000),
            # 当前为动态：没有颜色，亮度按全白缩放〔推论〕
            (0x8218CC80, {"brightness": 128}, 0x00808080),
            # 亮度 0 合法：颜色全 0
            (GREEN, {"brightness": 0}, 0x00000000),
            # 暗色加极低亮度会全部舍成 0：最大通道保底为 1，不下发全黑〔推论〕
            (GREEN, {"rgb_color": (40, 0, 0), "brightness": 3}, 0x00010000),
        ],
        ids=[
            "rgb-red",
            "rgb-keep-brightness",
            "brightness",
            "dynamic",
            "zero",
            "dim-floor",
        ],
    )
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r9_turn_on_with_color_or_brightness_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        current_val: int,
        kwargs: dict[str, Any],
        expected_val: int,
    ):
        """R9 开灯并设置颜色：type=0xff；val=颜色值，White 字节恒为 0（静态颜色，
        不会落入 White>0 的动态区）。

        HA 的 light.turn_on 服务层把 brightness=0 转为关灯，且会换算颜色参数，所以
        这里直接调实体方法。〔基线〕p34 开灯并设置颜色或动态值；缩放〔推论〕。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        await _push_entity_update(
            hass, device, "RGB", {"type": TYPE_ON, "val": current_val}
        )

        await entity.async_turn_on(**kwargs)

        _assert_single_command(mock_client, device, "RGB", TYPE_SET_ON, expected_val)
        assert expected_val >> 24 == 0

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=DYN_IDS
    )
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r10_turn_on_with_effect_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        effect_name: str,
        effect_val: int,
    ):
        """R10 开灯并设置动态值：type=0xff；val=动态值，成功后状态为该效果。
        〔附录〕p83。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect=effect_name)

        _assert_single_command(mock_client, device, "RGB", TYPE_SET_ON, effect_val)
        assert _state(hass, entity_id).attributes.get(ATTR_EFFECT) == effect_name

    @pytest.mark.parametrize(
        "current_val",
        [GREEN, 0x00000000, 0x8218CC80],
        ids=["static", "zero", "dynamic"],
    )
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r11_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        current_val: int,
    ):
        """R11 关灯（val 已知，含 0 与动态值）：type=0xfe；val=当前颜色或动态值，
        状态为 off。〔基线〕p34 关灯并设置颜色值或动态值。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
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
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r12_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        io_data: dict[str, Any],
    ):
        """R12 关灯（val 未知：缺失、负数或非整数）→ type=0x80；val=0。

        〔基线〕p34 关灯 type=0x80,val=0。当前值经全局刷新整 IO 替换得到。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_ios(devtype, {"RGB": io_data}),
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "RGB", TYPE_OFF, 0)

    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r13_unknown_effect_is_refused_without_command(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """R13 未列入附录 3.2 的效果：抛 ServiceValidationError，未下发，状态不变。
        〔配置〕直调实体绕开 HA 对 effect_list 的服务层校验。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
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
    @pytest.mark.parametrize("devtype", RGB_DEVTYPES)
    async def test_r14_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_light_spot_devices_2_4_to_2_5: list,
        mock_client: AsyncMock,
        devtype: str,
        service: str,
        service_data: dict[str, Any],
    ):
        """R14 下发返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "RGB")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_LI_IR：色温灯（P1 亮度 + P2 色温，整机灯） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestInfraredCeilingLight:
    """P1：type%2 判开关、val 为亮度 [0,255]；P2：val 为色温 [0,255]（0 暖 255 冷），
    2700K~6500K 线性换算。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 SL_LI_IR 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, IR_DEVTYPE)

    async def test_l1_description_and_capabilities(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """L1 实体描述为整机灯：key 空串、data_type dimmer_light、主 IO P1、辅助 IO
        P2、ios 仅 P1 与 P2。初始：工厂 P1 {0x81, 200}、P2 {0, 100} → on、亮度 200、
        色温 4190K、color_mode color_temp；色模式只有 color_temp，不支持效果；色温
        范围 2700K~6500K。

        〔基线〕p34 范围 [0,255]；换算与范围〔推论〕；色模式与整机实体〔配置〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == ""
        assert description.data_type == "dimmer_light"
        assert description.is_device_level is True
        assert description.primary_io == "P1"
        assert description.secondary_io == "P2"
        assert set(description.ios) == {"P1", "P2"}
        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.COLOR_TEMP
        assert attributes.get(ATTR_BRIGHTNESS) == 200
        assert attributes.get(ATTR_COLOR_TEMP_KELVIN) == 4190
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {
            ColorMode.COLOR_TEMP
        }
        assert not attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert ATTR_EFFECT_LIST not in attributes
        assert entity.min_color_temp_kelvin == 2700
        assert entity.max_color_temp_kelvin == 6500

    @pytest.mark.parametrize(
        ("io_key", "val", "attribute", "expected"),
        [
            # 〔基线〕亮度范围 [0,255]，直接取原值
            ("P1", 0, ATTR_BRIGHTNESS, 0),
            ("P1", 255, ATTR_BRIGHTNESS, 255),
            # 〔基线〕0 暖光 255 冷光；线性换算 2700K~6500K〔推论〕
            ("P2", 0, ATTR_COLOR_TEMP_KELVIN, 2700),
            ("P2", 255, ATTR_COLOR_TEMP_KELVIN, 6500),
            ("P2", 128, ATTR_COLOR_TEMP_KELVIN, 4607),
            # 〔推论〕区间外、非整数不夹取，值未知
            ("P1", 256, ATTR_BRIGHTNESS, None),
            ("P1", "bad", ATTR_BRIGHTNESS, None),
            ("P2", -1, ATTR_COLOR_TEMP_KELVIN, None),
            ("P2", 12.5, ATTR_COLOR_TEMP_KELVIN, None),
        ],
        ids=[
            "p1-0",
            "p1-255",
            "p2-warm",
            "p2-cold",
            "p2-128",
            "p1-above",
            "p1-string",
            "p2-below",
            "p2-float",
        ],
    )
    async def test_l2_value_scaling(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_key: str,
        val: Any,
        attribute: str,
        expected: int | None,
    ):
        """L2 逐实体信号 P1 或 P2：亮度直接取 val，色温按 [0,255] → 2700K~6500K 线性
        换算，区间外或非整数时为 None；开关状态保持 on。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")

        await _push_entity_update(hass, device, io_key, {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(attribute) == expected

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 200}, STATE_ON),
            ({"type": 0x80, "val": 200}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    async def test_l3_type_parity_of_p1_decides_power(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """L3 逐实体信号 P1：按 type 奇偶判定开关，忽略 val；P2 的 type 不参与。
        〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "P1", {"type": opposite_type, "val": 200}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "P1", io_data)
        assert _state(hass, entity_id).state == expected_state

        await _push_entity_update(hass, device, "P2", {"type": 0x80, "val": 0})
        assert _state(hass, entity_id).state == expected_state

    async def test_l4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
    ):
        """L4 全局刷新：hub 整表替换，先 P1 {0x81, 255}、P2 {0, 0} → on、亮度 255、
        色温 2700K；再 P1 {0x80, 0} → off。装载时交给 hub 的设备列表（夹具对象）不变
        （P1 仍为 200）。〔基线〕type%2、范围。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                IR_DEVTYPE,
                {"P1": {"type": 0x81, "val": 255}, "P2": {"type": 0, "val": 0}},
            ),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == 2700
        assert device["data"]["P1"]["val"] == 200

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(IR_DEVTYPE, {"P1": {"type": 0x80, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF

    async def test_l5_turn_on_and_off_single_commands(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """L5 关灯 (P1, 0x80, 0)、开灯 (P1, 0x81, 1)：各恰一条单命令，不发 P2、不发
        多命令；状态随之切换，亮度与色温保持。

        〔基线〕p34 打开 type=0x81,val=1；关闭 type=0x80,val=0。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_OFF, 0)
        assert _state(hass, entity_id).state == STATE_OFF
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 200
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == 4190

    @pytest.mark.parametrize(
        ("kwargs", "sent_brightness", "sent_temp", "expected_kelvin"),
        [
            # 亮度与色温都给：5000K → round(2300*255/3800)=154，回读 4995K〔推论〕
            ({"brightness": 100, "color_temp_kelvin": 5000}, 100, 154, 4995),
            # 只给亮度：不发 P2〔基线〕p34 设置亮度只对 P1 下发
            ({"brightness": 64}, 64, None, 4190),
            # 只给色温：不发 P1〔基线〕p34 设置色温只对 P2 下发；端点 6500K → 255
            ({"color_temp_kelvin": 6500}, None, 255, 6500),
            # 超出范围夹取到 2700K~6500K〔推论〕
            ({"color_temp_kelvin": 1000}, None, 0, 2700),
            # 亮度 0 合法；HA 服务层会转关灯，所以直调实体
            ({"brightness": 0}, 0, None, 4190),
        ],
        ids=["both", "brightness-only", "coldest", "below-min", "brightness-zero"],
    )
    async def test_l6_turn_on_with_brightness_or_color_temp_multi_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        kwargs: dict[str, Any],
        sent_brightness: int | None,
        sent_temp: int | None,
        expected_kelvin: int,
    ):
        """L6 灯开着时设亮度或色温：一次多命令，只含用户给出的项（P1、P2 均为
        0xcf），无单命令；没给的一项保持原值。

        〔基线〕p34 设置亮度、设置色温均为 type=0xcf,val=[0,255]；换算与夹取〔推论〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)

        await entity.async_turn_on(**kwargs)

        _assert_multi_command(
            mock_client,
            device,
            [
                _multi(io_key, TYPE_SET_VAL, val)
                for io_key, val in (("P1", sent_brightness), ("P2", sent_temp))
                if val is not None
            ],
        )
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_BRIGHTNESS) == (
            200 if sent_brightness is None else sent_brightness
        )
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == expected_kelvin

    @pytest.mark.parametrize(
        "kwargs",
        [{"brightness": 100, "color_temp_kelvin": 5000}, {"brightness": 64}],
        ids=["both", "brightness-only"],
    )
    async def test_l7_multi_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        kwargs: dict[str, Any],
    ):
        """L7 多命令返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        before = _state(hass, entity_id)
        mock_client.async_send_multi_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await entity.async_turn_on(**kwargs)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    @pytest.mark.parametrize(
        "service", [SERVICE_TURN_ON, SERVICE_TURN_OFF], ids=["turn-on", "turn-off"]
    )
    async def test_l8_single_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
    ):
        """L8 裸开、关灯的单命令返回非 0：抛 command_failed，状态与属性保持原值。
        〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_LI_IR P3：夜灯亮度（number，5 档） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestInfraredNightLight:
    """P3：val 为夜灯亮度，共 5 档 0、63、127、195、255；0 为关闭，255 最亮。"""

    @pytest.fixture
    def device(self, mock_light_spot_devices_2_4_to_2_5: list) -> dict[str, Any]:
        """装载的 SL_LI_IR 设备。"""
        return _find_device(mock_light_spot_devices_2_4_to_2_5, IR_DEVTYPE)

    async def test_n1_description_and_attributes(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """N1 实体描述与属性：key P3；min 0、max 255、step 1、mode slider；无设备类
        与单位；初始工厂 val 127 → 127。

        〔基线〕p35 val 为 0~255 的 5 档；min/max/step/mode 为〔配置〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P3"
        assert description.native_min_value == 0
        assert description.native_max_value == 255
        assert description.native_step == 1
        assert description.mode == NumberMode.SLIDER
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert attributes.get("min") == 0
        assert attributes.get("max") == 255
        assert attributes.get("step") == 1
        assert attributes.get("mode") == "slider"
        assert _float_state(hass, entity_id) == 127

    @pytest.mark.parametrize("level", NIGHT_LEVELS, ids=[str(v) for v in NIGHT_LEVELS])
    async def test_n2_entity_update_for_each_level(
        self, hass: HomeAssistant, device: dict[str, Any], level: int
    ):
        """N2 逐实体信号 P3 {val}：5 档 0、63、127、195、255 逐一读出（0 为关闭档，
        也是有效值）。〔基线〕p35。

        PDF 另给出非档位值的归档规则（>=196 最亮、>=128 次亮、>=64 第三亮、>0 第四亮），
        本集成不做归档，直接透传设备上报的数值〔推论〕；此处只断言规格列出的 5 档。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")
        if level == 127:
            await _push_entity_update(hass, device, "P3", {"type": 0, "val": 63})

        await _push_entity_update(hass, device, "P3", {"type": 0, "val": level})

        assert _float_state(hass, entity_id) == level

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0, "val": "bad"},
            {"type": 0, "val": True},
            {"type": 0, "val": False},
            {"type": 0},
        ],
        ids=["string", "bool-true", "bool-false", "no-val"],
    )
    async def test_n3_invalid_values_are_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """N3 逐实体信号 P3 的 val 非数值（字符串、布尔）或缺失：状态为 unknown，实体
        保持可用，不当作 0。〔推论〕布尔不是数值。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")
        await _push_entity_update(hass, device, "P3", {"type": 0, "val": 195})
        assert _float_state(hass, entity_id) == 195

        await _push_entity_update(hass, device, "P3", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_n4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        device: dict[str, Any],
    ):
        """N4 全局刷新：hub 整表替换，P3 改为 {val 195} → 195。装载时交给 hub 的
        设备列表（夹具对象）不变（P3 仍为 127）。〔基线〕p35。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_lights_spots_2_4_to_2_5,
            _set_ios(IR_DEVTYPE, {"P3": {"type": 0, "val": 195}}),
        )

        assert _float_state(hass, entity_id) == 195
        assert device["data"]["P3"]["val"] == 127

    @pytest.mark.parametrize("level", NIGHT_LEVELS, ids=[str(v) for v in NIGHT_LEVELS])
    async def test_n5_set_value_command_for_each_level(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        level: int,
    ):
        """N5 设置夜灯亮度：每档下发恰一条单命令 (P3, 0xcf, 档位值)，val 为 int。
        〔基线〕p35 设置亮度 type=0xcf，亮度取值 0、63、127、195、255。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")

        await _number_set(hass, entity_id, level)

        _assert_single_command(mock_client, device, "P3", TYPE_SET_VAL, level)

    @pytest.mark.parametrize(
        ("value", "expected_val"),
        [(-5, 0), (300, 255)],
        ids=["below-min", "above-max"],
    )
    async def test_n6_set_value_is_clamped(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        value: float,
        expected_val: int,
    ):
        """N6 越界值夹取到 [0,255] 后下发：-5 → 0，300 → 255。

        HA 的 number.set_value 服务层会拦截越界值，所以这里直接调实体的
        async_set_native_value，覆盖生产代码的夹取。〔推论〕范围 [0,255]。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)

        await entity.async_set_native_value(value)

        _assert_single_command(mock_client, device, "P3", TYPE_SET_VAL, expected_val)

    async def test_n7_command_failure_keeps_state(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """N7 下发返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P3")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _number_set(hass, entity_id, 255)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性 ===
# ============================================================================


# (devtype, domain, 键, 主 IO)：每个实体取开关或数值的来源 IO。
AVAILABILITY_CASES = [
    ("MSL_IRCTL", LIGHT_DOMAIN, "", "RGBW"),
    ("OD_WE_IRCTL", LIGHT_DOMAIN, "RGB", "RGB"),
    ("SL_SPOT", LIGHT_DOMAIN, "RGB", "RGB"),
    ("SL_LI_IR", LIGHT_DOMAIN, "", "P1"),
    ("SL_LI_IR", NUMBER_DOMAIN, "P3", "P3"),
]
# 推送恢复用例：与 AVAILABILITY_CASES 同序的 (推送值, 期望状态)；灯推送关灯、
# number 推送 255。
PUSH_EXPECTATIONS = [
    ({"type": 0x80, "val": RED}, STATE_OFF),
    ({"type": 0x80, "val": RED}, STATE_OFF),
    ({"type": 0x80, "val": RED}, STATE_OFF),
    ({"type": 0x80, "val": 30}, STATE_OFF),
    ({"type": 0, "val": 255}, "255"),
]
PUSH_CASES = [
    (*case, *expectation)
    for case, expectation in zip(AVAILABILITY_CASES, PUSH_EXPECTATIONS)
]
AVAILABILITY_IDS = [
    "msl-irctl-light",
    "od-we-irctl-light",
    "sl-spot-light",
    "sl-li-ir-light",
    "sl-li-ir-number",
]


@pytest.mark.usefixtures("setup_integration_lights_spots_2_4_to_2_5")
class TestSpotAvailability:
    """缺设备 → unavailable，刷新或推送恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize(
        ("devtype", "domain", "sub_key", "io_key"),
        AVAILABILITY_CASES,
        ids=AVAILABILITY_IDS,
    )
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        domain: str,
        sub_key: str,
        io_key: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        initial = _state(hass, entity_id).state
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        assert _state(hass, entity_id).state == initial
        assert io_key in device["data"]

    @pytest.mark.parametrize(
        ("devtype", "domain", "sub_key", "io_key", "io_data", "expected_state"),
        PUSH_CASES,
        ids=AVAILABILITY_IDS,
    )
    async def test_a2_missing_device_push_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        domain: str,
        sub_key: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新（灯为 off，
        number 为 255）。

        〔配置〕entity.py 的 _handle_push 先置可用再更新。
        """
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_lights_spots_2_4_to_2_5, _drop_device(devtype)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)

        actual = _state(hass, entity_id).state
        if domain == NUMBER_DOMAIN:
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("devtype", "domain", "sub_key", "io_key"),
        AVAILABILITY_CASES,
        ids=AVAILABILITY_IDS,
    )
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_lights_spots_2_4_to_2_5: ConfigEntry,
        mock_light_spot_devices_2_4_to_2_5: list,
        devtype: str,
        domain: str,
        sub_key: str,
        io_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的主 IO（灯为 RGBW、RGB 或 P1，
        number 为 P3）→ unknown（不是 unavailable）；IO 重新出现后全局刷新 → 回到
        工厂状态。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_light_spot_devices_2_4_to_2_5, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        initial = _state(hass, entity_id).state
        entry = setup_integration_lights_spots_2_4_to_2_5

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_light_spot_devices_2_4_to_2_5)
        assert _state(hass, entity_id).state == initial
