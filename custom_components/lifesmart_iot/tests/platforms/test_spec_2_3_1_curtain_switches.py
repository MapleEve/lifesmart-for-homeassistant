"""
规格基线 2.3.1 窗帘控制开关逐 IO 测试（SL_SW_WIN、SL_CN_IF、SL_CN_FE）。

依据：规格基线 PDF v2.32 p25-26（2.3.1 表）、附录 3.1（p79 名称）、
附录 3.2（p83 动态颜色 DYN 定义）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.2 动态颜色）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B5 命名工厂（经 setup_integration_curtains_2_3 装载 5 个型号各一台，
  本文件取 SL_SW_WIN、SL_CN_IF、SL_CN_FE）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- cover 实体只有一个，键为「开窗帘」IO，描述含该型号全部 cover IO；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.cover import (
    DOMAIN as COVER_DOMAIN,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_STOP_COVER,
    CoverDeviceClass,
    CoverEntityFeature,
    CoverState,
)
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
    ATTR_ASSUMED_STATE,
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
# === 规格基线 2.3.1 参数表 ===
# ============================================================================

DEVTYPES = ["SL_SW_WIN", "SL_CN_IF", "SL_CN_FE"]

# devtype -> (开窗帘 IO, 关窗帘 IO, 停止 IO)。〔基线〕p25-26 的 IO idx 与名称列。
COVER_IOS: dict[str, tuple[str, str, str]] = {
    "SL_SW_WIN": ("OP", "CL", "ST"),
    "SL_CN_IF": ("P1", "P3", "P2"),
    "SL_CN_FE": ("P1", "P3", "P2"),
}

WIN_LIGHT_IOS = ("dark", "bright")
CN_IF_LIGHT_IOS = ("P4", "P5", "P6")

# devtype -> 实体 (domain, 键)。cover 实体的键为开窗帘 IO。〔基线〕IO idx 列；〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    "SL_SW_WIN": (
        (COVER_DOMAIN, "OP"),
        *((LIGHT_DOMAIN, key) for key in WIN_LIGHT_IOS),
    ),
    "SL_CN_IF": (
        (COVER_DOMAIN, "P1"),
        *((LIGHT_DOMAIN, key) for key in CN_IF_LIGHT_IOS),
    ),
    "SL_CN_FE": ((COVER_DOMAIN, "P1"),),
}
ENTITY_CASES = [
    (devtype, domain, sub_key)
    for devtype, entities in SPEC_ENTITIES.items()
    for domain, sub_key in entities
]
ENTITY_IDS = [f"{devtype}-{sub_key}" for devtype, _, sub_key in ENTITY_CASES]

# 附录 3.1 名称（p79）。〔附录〕
SPEC_NAMES = {
    "SL_SW_WIN": "窗帘控制器",
    "SL_CN_IF": "流光窗帘控制器",
    "SL_CN_FE": "格致/塞纳三键窗帘",
}

# 规格基线下发命令字面值。〔基线〕p25-26
TYPE_ON = 0x81  # 开窗帘/关窗帘/停止、开灯：type=0x81,val=1
TYPE_OFF = 0x80  # 关灯：type=0x80,val=0
TYPE_SET_ON = 0xFF  # 开灯并设置亮度值/颜色或动态值：type=0xff
TYPE_SET_OFF = 0xFE  # 关灯并设置颜色或动态值（SL_SW_WIN 字面为「开灯并设置亮度值」）

# cover IO 上报：运行中 type%2==1，停止 type%2==0。〔基线〕p25-26
RUNNING = {"type": TYPE_ON, "val": 1}
IDLE = {"type": TYPE_OFF, "val": 0}

# cover 动作：(服务, 在 (开, 关, 停) IO 元组中的位置, 下发成功后的乐观状态)。
# 停止时没有任何运行记录，仍为 unknown。〔配置〕
COVER_ACTIONS = [
    (SERVICE_OPEN_COVER, 0, CoverState.OPENING),
    (SERVICE_CLOSE_COVER, 1, CoverState.CLOSING),
    (SERVICE_STOP_COVER, 2, STATE_UNKNOWN),
]
COVER_ACTION_IDS = ["open", "close", "stop"]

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
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, sub_key)
    )
    assert (
        entity_id is not None
    ), f"{device['devtype']}/{device['me']} 的 {domain}.{sub_key} 实体应已注册"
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


def _set_io(devtype: str, sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, devtype)["data"][sub_key] = dict(io_data)

    return _mutate


def _drop_ios(devtype: str, sub_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, devtype)["data"]
        for sub_key in sub_keys:
            del data[sub_key]

    return _mutate


def _drop_device(devtype: str):
    """返回 mutate 函数：从新表中去掉目标设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["devtype"] != devtype]

    return _mutate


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


async def _cover_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 cover 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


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


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainSwitchDeviceLevel:
    """三个型号各一台：实体注册表集合、设备注册表 model 与解析名称。"""

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：SL_SW_WIN 为 cover OP + light
        dark/bright，SL_CN_IF 为 cover P1 + light P4/P5/P6，SL_CN_FE 为 cover P1。

        〔基线〕IO idx 列；cover 只取开窗帘 IO 为键，其余 IO 并入同一实体〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)

        expected = {
            (domain, _unique_id(device, sub_key))
            for domain, sub_key in SPEC_ENTITIES[devtype]
        }
        assert _registry_entities(hass, device) == expected

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_g2_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(mock_curtain_devices_2_3, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype


class TestCurtainSwitchNames:
    """三个型号：解析名称（不装载集成）。"""

    @pytest.mark.parametrize("devtype", DEVTYPES)
    def test_g3_base_resolved_name(self, mock_curtain_devices_2_3: list, devtype: str):
        """G3 基础码解析名称等于附录 3.1 名称，model 为 devtype。〔附录〕p79。"""
        device = _find_device(mock_curtain_devices_2_3, devtype)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAMES[devtype]
        assert result.device_config.model == devtype


# ============================================================================
# === cover：开窗帘 / 关窗帘 / 停止 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainCover:
    """cover 无位置反馈：运行中 type%2==1，下发均为 type=0x81,val=1。"""

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_c1_capabilities(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """C1 属性：窗帘类、OPEN|CLOSE|STOP（无 SET_POSITION）、assumed_state。

        〔基线〕只有开、关、停三个下发；窗帘类与乐观状态〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, COVER_IOS[devtype][0])
        attributes = _state(hass, entity_id).attributes

        assert attributes.get("device_class") == CoverDeviceClass.CURTAIN
        assert attributes.get(ATTR_SUPPORTED_FEATURES) == (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        )
        assert attributes.get(ATTR_ASSUMED_STATE) is True

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_c2_state_follows_pushes(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """C2 逐实体信号：初始全停且无运行记录 → unknown；开 IO 运行 → opening；
        开 IO 停止 → open；关 IO 运行 → closing；关 IO 停止 → closed。

        〔基线〕type%2==1 表示运行；停止后按最后一次运行方向判断〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        open_io, close_io, _ = COVER_IOS[devtype]
        entity_id = _entity_id(hass, COVER_DOMAIN, device, open_io)
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        for io_key, io_data, expected_state in (
            (open_io, RUNNING, CoverState.OPENING),
            (open_io, IDLE, CoverState.OPEN),
            (close_io, RUNNING, CoverState.CLOSING),
            (close_io, IDLE, CoverState.CLOSED),
        ):
            await _push_entity_update(hass, device, io_key, io_data)
            assert _state(hass, entity_id).state == expected_state, (io_key, io_data)

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_c2b_stop_io_push_stops_movement(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """C2b 墙上按停止：设备只上报停止 IO，开、关 IO 仍为奇数。打开、停止、再打开、
        停止、关闭、停止依次推送，以最后到达的为准。

        〔基线〕p25-27 停止 IO 的 type%2==1 表示停止当前动作；停止后按最后一次运行
        方向判断〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        open_io, close_io, stop_io = COVER_IOS[devtype]
        entity_id = _entity_id(hass, COVER_DOMAIN, device, open_io)

        for io_key, expected_state in (
            (open_io, CoverState.OPENING),
            (stop_io, CoverState.OPEN),
            (open_io, CoverState.OPENING),
            (stop_io, CoverState.OPEN),
            (close_io, CoverState.CLOSING),
            (stop_io, CoverState.CLOSED),
        ):
            await _push_entity_update(hass, device, io_key, RUNNING)
            assert _state(hass, entity_id).state == expected_state, io_key

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_c3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """C3 全局刷新：hub 整表替换，开 IO 先运行 → opening，再停止 → open。

        〔基线〕type%2；装载时交给 hub 的设备列表（夹具对象）不变（开 IO 仍为停止）：
        opening 只可能来自 hub 当前表。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        open_io = COVER_IOS[devtype][0]
        entity_id = _entity_id(hass, COVER_DOMAIN, device, open_io)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, open_io, RUNNING)
        )
        assert _state(hass, entity_id).state == CoverState.OPENING
        assert device["data"][open_io] == IDLE

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, open_io, IDLE)
        )
        assert _state(hass, entity_id).state == CoverState.OPEN

    @pytest.mark.parametrize(
        ("service", "position", "expected_state"),
        COVER_ACTIONS,
        ids=COVER_ACTION_IDS,
    )
    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_c4_command_is_single_type_0x81(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        devtype: str,
        service: str,
        position: int,
        expected_state: str,
    ):
        """C4 开/关/停各恰下发一条 (idx, 0x81, 1)：SL_SW_WIN 为 OP/CL/ST，
        SL_CN_IF 与 SL_CN_FE 为 P1/P3/P2；成功后乐观状态为 opening/closing/unknown。

        〔基线〕p25-26：执行打开/关闭/停止窗帘均下发 type=0x81,val=1。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        io_keys = COVER_IOS[devtype]
        entity_id = _entity_id(hass, COVER_DOMAIN, device, io_keys[0])
        mock_client.async_send_single_command.reset_mock()

        await _cover_call(hass, service, entity_id)

        _assert_single_command(mock_client, device, io_keys[position], TYPE_ON, 1)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(
        "service",
        [SERVICE_OPEN_COVER, SERVICE_CLOSE_COVER, SERVICE_STOP_COVER],
        ids=COVER_ACTION_IDS,
    )
    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_c5_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        devtype: str,
        service: str,
    ):
        """C5 下发返回非 0：抛 command_failed，状态保持推送得到的 opening。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        open_io = COVER_IOS[devtype][0]
        entity_id = _entity_id(hass, COVER_DOMAIN, device, open_io)
        await _push_entity_update(hass, device, open_io, RUNNING)
        assert _state(hass, entity_id).state == CoverState.OPENING
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _cover_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        assert _state(hass, entity_id).state == CoverState.OPENING


# ============================================================================
# === SL_SW_WIN dark / bright 指示灯（亮度模式，0～1023） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestWinIndicatorLight:
    """dark/bright：type%2 判开关，val 为指示灯亮度 [0,1023]，与 HA 亮度线性换算。"""

    @pytest.fixture
    def device(self, mock_curtain_devices_2_3: list) -> dict[str, Any]:
        """装载的 SL_SW_WIN 设备。"""
        return _find_device(mock_curtain_devices_2_3, "SL_SW_WIN")

    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w1_initial_state_and_capabilities(
        self, hass: HomeAssistant, device: dict[str, Any], sub_key: str
    ):
        """W1 初始：dark {0x80, 512} → off；bright {0x81, 1023} → on、亮度 255、
        color_mode brightness；色模式只有 brightness，无 effect_list。

        开关〔基线〕type%2；1023→255〔推论〕线性换算；色模式〔配置〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        state = _state(hass, entity_id)

        if sub_key == "dark":
            assert state.state == STATE_OFF
        else:
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_BRIGHTNESS) == 255
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert set(state.attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {
            ColorMode.BRIGHTNESS
        }
        assert ATTR_EFFECT_LIST not in state.attributes

    @pytest.mark.parametrize(
        ("val", "expected_brightness"),
        [
            # 〔基线〕取值范围 0～1023；换算〔推论〕：0→0、512→128、1023→255
            (0, 0),
            (512, 128),
            (1023, 255),
            # 〔推论〕区间外与非整数不夹取，亮度未知
            (1024, None),
            (-1, None),
            ("bad", None),
            (512.5, None),
        ],
        ids=[
            "low-0",
            "mid-512",
            "high-1023",
            "above-1024",
            "below--1",
            "string",
            "float",
        ],
    )
    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w2_brightness_scaling(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        sub_key: str,
        val: Any,
        expected_brightness: int | None,
    ):
        """W2 逐实体信号 {0x81, val}：on，亮度按 [0,1023] → [0,255] 线性换算，
        区间外或非整数时亮度为 None。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS

    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w3_type_parity_decides_power(
        self, hass: HomeAssistant, device: dict[str, Any], sub_key: str
    ):
        """W3 type 奇偶：{0x81, 341} → on；{0x80, 341} → off。〔基线〕type%2。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 341})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, sub_key, {"type": 0x80, "val": 341})
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        device: dict[str, Any],
        sub_key: str,
    ):
        """W4 全局刷新：hub 整表替换，先 {0x81, 341} → on、亮度 85；再
        {0x80, 0} → off。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("SL_SW_WIN", sub_key, {"type": 0x81, "val": 341})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 85

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("SL_SW_WIN", sub_key, {"type": 0x80, "val": 0})
        )
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w5_turn_on_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """W5 开灯下发：type=0x81；val=1。〔基线〕p25。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_ON, 1)

    @pytest.mark.parametrize(
        ("brightness", "expected_val"),
        [(85, 341), (255, 1023)],
        ids=["brightness-85", "brightness-255"],
    )
    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w6_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        brightness: int,
        expected_val: int,
    ):
        """W6 开灯并设置亮度值：type=0xff；val=亮度值（HA 0～255 换算到 0～1023）。

        0xff〔基线〕p25；换算〔推论〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=brightness)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, expected_val)

    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w7_turn_on_with_zero_brightness_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """W7 亮度 0 是合法的 0～1023 取值：实体 turn_on(brightness=0) 下发
        type=0xff；val=0。

        HA 的 light.turn_on 服务层把 brightness=0 转为关灯，所以这里直接调实体方法，
        覆盖生产代码对 0 值的处理。〔基线〕取值范围 0～1023。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        mock_client.async_send_single_command.reset_mock()

        await entity.async_turn_on(brightness=0)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, 0)

    @pytest.mark.parametrize("raw", [341, 1023, 0], ids=["341", "1023", "zero"])
    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w8_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        raw: int,
    ):
        """W8 关灯（val 已知）：当前 {0x81, raw} → type=0xfe；val=raw（含 raw=0）。

        0xfe 字面〔基线〕p25；语义「关灯并设亮度」〔推论〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": raw})
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_OFF, raw)

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0x81}, {"type": 0x81, "val": 1024}, {"type": 0x81, "val": "bad"}],
        ids=["no-val", "out-of-range", "non-int"],
    )
    @pytest.mark.parametrize("sub_key", WIN_LIGHT_IOS)
    async def test_w9_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        io_data: dict[str, Any],
    ):
        """W9 关灯（val 未知：缺失、越界或非整数）→ type=0x80；val=0。

        〔基线〕p25 关灯 type=0x80,val=0；未知值发普通关灯〔推论〕。当前值经全局刷新
        整 IO 替换得到。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _set_io("SL_SW_WIN", sub_key, io_data)
        )
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_OFF, 0)

    @pytest.mark.parametrize(
        ("sub_key", "service", "expected_state"),
        [
            ("dark", SERVICE_TURN_ON, STATE_OFF),
            ("bright", SERVICE_TURN_OFF, STATE_ON),
        ],
        ids=["dark-turn-on", "bright-turn-off"],
    )
    async def test_w10_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        service: str,
        expected_state: str,
    ):
        """W10 下发返回非 0：抛 command_failed，状态与亮度保持原值。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == expected_state
        assert after.attributes.get(ATTR_BRIGHTNESS) == before.attributes.get(
            ATTR_BRIGHTNESS
        )


# ============================================================================
# === SL_CN_IF P4 / P5 / P6 指示灯（RGB 模式，单 IO 颜色值） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCnIfIndicatorLight:
    """P4/P5/P6：type%2 判开关；val 为 4 字节颜色（bit0~7 Blue、bit8~15 Green、
    bit16~23 Red、bit24~31 White），White>0 表示动态模式（附录 3.2），没有独立白光，
    所以是 RGB 灯。"""

    @pytest.fixture
    def device(self, mock_curtain_devices_2_3: list) -> dict[str, Any]:
        """装载的 SL_CN_IF 设备。"""
        return _find_device(mock_curtain_devices_2_3, "SL_CN_IF")

    @pytest.mark.parametrize(
        ("sub_key", "expected_state", "expected_rgb"),
        [
            # 工厂 P4 {0x81, 红}、P5 {0x80, 绿}、P6 {0x81, 蓝}；静态 White=0
            ("P4", STATE_ON, (255, 0, 0)),
            ("P5", STATE_OFF, None),
            ("P6", STATE_ON, (0, 0, 255)),
        ],
        ids=list(CN_IF_LIGHT_IOS),
    )
    async def test_r1_initial_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        sub_key: str,
        expected_state: str,
        expected_rgb: tuple[int, ...] | None,
    ):
        """R1 初始：按工厂值开关取 type%2；开灯态 rgb_color 为归一后的静态颜色、
        亮度 255、无效果。〔基线〕type%2、位域；归一与亮度〔推论〕。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        state = _state(hass, entity_id)

        assert state.state == expected_state
        if expected_state == STATE_ON:
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.RGB
            assert state.attributes.get(ATTR_RGB_COLOR) == expected_rgb
            assert state.attributes.get(ATTR_BRIGHTNESS) == 255
            assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r2_capability_attributes(
        self, hass: HomeAssistant, device: dict[str, Any], sub_key: str
    ):
        """R2 属性：supported_color_modes {rgb}、支持 EFFECT，effect_list 等于附录
        3.2 的 21 个名称（按附录顺序）。〔附录〕p83；色模式〔基线〕p26：White>0 即
        动态模式，没有独立白光。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        attributes = _state(hass, entity_id).attributes

        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}
        assert attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("val", "expected_rgb", "expected_brightness"),
        [
            # 位序〔基线〕；各通道归一到最大通道 255、亮度取最大通道〔推论〕
            (0x00123456, (53, 154, 255), 86),
            (0x00FF8000, (255, 128, 0), 255),
            # 静态全黑：没有颜色、亮度 0〔推论〕
            (0x00000000, None, 0),
        ],
        ids=["bit-order", "full-brightness", "black"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r3_static_color_decoding(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        sub_key: str,
        val: int,
        expected_rgb: tuple[int, ...] | None,
        expected_brightness: int,
    ):
        """R3 逐实体信号 {0x81, val}（White=0）：静态 rgb_color、
        亮度为最大通道、无效果。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.RGB
        assert state.attributes.get(ATTR_RGB_COLOR) == expected_rgb
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(
        ("val", "expected_effect"),
        [
            # White>0 为动态模式〔基线〕；已知值取附录 3.2 名称，未列值效果为 None〔推论〕
            (0x8318CC80, "海浪"),
            (0x01000000, None),
        ],
        ids=["known-dynamic", "unlisted-dynamic"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r4_dynamic_decoding(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        sub_key: str,
        val: int,
        expected_effect: str | None,
    ):
        """R4 逐实体信号 {0x81, val}（White>0）：动态模式隐藏 rgb_color，亮度 255；有
        效果名时 color_mode 报 brightness，HA 场景才能恢复。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == expected_effect
        assert state.attributes.get(ATTR_COLOR_MODE) == (
            ColorMode.BRIGHTNESS if expected_effect else ColorMode.RGB
        )
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"),
        SPEC_DYN_EFFECTS,
        ids=[f"R5-{index:02d}" for index in range(1, len(SPEC_DYN_EFFECTS) + 1)],
    )
    async def test_r5_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        effect_name: str,
        effect_val: int,
    ):
        """R5 附录 3.2 全表（代表 IO P5）：推送 {0x81, val} → effect 为对应名称。
        〔附录〕p83，21 项。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P5")

        await _push_entity_update(hass, device, "P5", {"type": 0x81, "val": effect_val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 0x00FF0000}, STATE_ON),
            ({"type": 0x80, "val": 0x00FF0000}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r6_type_parity_decides_power(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        sub_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """R6 逐实体信号：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的下发值，确保每条用例都观察到一次状态变化。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, sub_key, {"type": opposite_type, "val": 0}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, sub_key, io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        device: dict[str, Any],
        sub_key: str,
    ):
        """R7 全局刷新：hub 整表替换，先 {0x81, 0x00FF0000} → on、rgb (255,0,0)；
        再 {0x80, 0x00FF0000} → off。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_io("SL_CN_IF", sub_key, {"type": 0x81, "val": 0x00FF0000}),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_io("SL_CN_IF", sub_key, {"type": 0x80, "val": 0x00FF0000}),
        )
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r8_turn_on_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """R8 开灯下发：type=0x81；val=1。〔基线〕p26。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_ON, 1)

    @pytest.mark.parametrize(
        ("color", "expected_val"),
        [
            # 白色由红绿蓝合成，不再变黑；粉色不再变成纯红
            ({"rgb_color": (255, 255, 255)}, 0x00FFFFFF),
            ({"rgb_color": (255, 128, 128)}, 0x00FF8080),
            # rgbw_color 由 HA 2026.8.0 换算（light/__init__.py 432-436、
            # util/color.py 426-433）：白光加到三个通道，再缩回原来的最大值
            ({"rgbw_color": (0, 0, 0, 255)}, 0x00FFFFFF),
            # (50,60,70)*40/70 → (29,34,40)，归一后按当前亮度 255 下发
            ({"rgbw_color": (10, 20, 30, 40)}, 0x00B9D9FF),
        ],
        ids=["white", "pink", "rgbw-white", "rgbw-mixed"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r9_turn_on_with_color_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        color: dict[str, tuple[int, ...]],
        expected_val: int,
    ):
        """R9 经 light.turn_on 设置颜色：type=0xff；val=颜色值，W 字节恒为 0。
        〔基线〕p26：White>0 表示动态模式。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, **color)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, expected_val)
        assert mock_client.async_send_single_command.call_args.args[4] >> 24 == 0

    @pytest.mark.parametrize(
        ("current_val", "expected_val"),
        [
            # 当前静态红 (255,0,0)：亮度 128 → (128,0,0)〔推论〕
            (0x00FF0000, 0x00800000),
            # 当前动态「青草」：没有颜色，按白 (255,255,255) 缩放〔推论〕
            (0x8218CC80, 0x00808080),
        ],
        ids=["static-current", "dynamic-current"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r10_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        current_val: int,
        expected_val: int,
    ):
        """R10 开灯并设置亮度：type=0xff；val=按亮度缩放后的静态颜色（W 恒为 0）。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(
            hass, device, sub_key, {"type": 0x81, "val": current_val}
        )
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=128)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, expected_val)

    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r11_turn_on_with_effect_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """R11 开灯并设置动态值「高原」：type=0xff；val=0x8020cc80。〔附录〕p83。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect="高原")

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, 0x8020CC80)

    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r12_invalid_effect_is_refused_without_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """R12 未列入附录 3.2 的效果：抛 ServiceValidationError，未下发。〔配置〕。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(ServiceValidationError):
            await _light_call(hass, SERVICE_TURN_ON, entity_id, effect="不存在")

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        "current_val",
        [0x000000FF, 0x00000000, 0x8218CC80],
        ids=["static", "zero", "dynamic"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r13_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        current_val: int,
    ):
        """R13 关灯（val 已知）：当前 {0x81, val} → type=0xfe；val=当前颜色或动态值
        （含 val=0）。〔基线〕p26「关灯并设置颜色值或动态值」。"""
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(
            hass, device, sub_key, {"type": 0x81, "val": current_val}
        )
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_OFF, current_val)

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0x81}, {"type": 0x81, "val": -1}, {"type": 0x81, "val": "bad"}],
        ids=["no-val", "negative", "non-int"],
    )
    @pytest.mark.parametrize("sub_key", CN_IF_LIGHT_IOS)
    async def test_r14_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        io_data: dict[str, Any],
    ):
        """R14 关灯（val 未知：缺失、负数或非整数）→ type=0x80；val=0。

        〔基线〕p26 关灯 type=0x80,val=0。当前值经全局刷新整 IO 替换得到。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _set_io("SL_CN_IF", sub_key, io_data)
        )
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_OFF, 0)

    async def test_r15_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """R15 下发返回非 0：抛 command_failed，P4 保持 on 与原颜色。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P4")
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)


# ============================================================================
# === 可用性 ===
# ============================================================================


def _push_case(domain: str) -> tuple[dict[str, Any], str]:
    """缺设备推送用例：cover 开 IO 运行 → opening；light 开灯带值 → on。"""
    if domain == COVER_DOMAIN:
        return RUNNING, CoverState.OPENING
    return {"type": TYPE_ON, "val": 341}, STATE_ON


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainSwitchAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize("devtype", DEVTYPES)
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
        devtype: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 该设备全部实体 unavailable；表恢复
        后全局刷新 → 回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_curtain_devices_2_3, devtype)
        entity_ids = {
            sub_key: _entity_id(hass, domain, device, sub_key)
            for domain, sub_key in SPEC_ENTITIES[devtype]
        }
        initial = {
            sub_key: _state(hass, entity_id).state
            for sub_key, entity_id in entity_ids.items()
        }
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        for sub_key, entity_id in entity_ids.items():
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE, sub_key

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        for sub_key, entity_id in entity_ids.items():
            assert _state(hass, entity_id).state == initial[sub_key], sub_key

    @pytest.mark.parametrize(
        ("devtype", "domain", "sub_key"), ENTITY_CASES, ids=ENTITY_IDS
    )
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
        devtype: str,
        domain: str,
        sub_key: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        io_data, expected_state = _push_case(domain)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _drop_device(devtype)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(
        ("devtype", "domain", "sub_key"), ENTITY_CASES, ids=ENTITY_IDS
    )
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
        devtype: str,
        domain: str,
        sub_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的 IO（cover 为开、关、停全部
        IO）→ unknown（不是 unavailable）；IO 重新出现后全局刷新 → light 回到工厂
        状态，cover 回到 open（先推送开 IO 运行，最后一次运行方向为开）。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        device = _find_device(mock_curtain_devices_2_3, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        entry = setup_integration_curtains_2_3
        if domain == COVER_DOMAIN:
            dropped = COVER_IOS[devtype]
            await _push_entity_update(hass, device, sub_key, RUNNING)
            assert _state(hass, entity_id).state == CoverState.OPENING
            restored_state = CoverState.OPEN
        else:
            dropped = (sub_key,)
            restored_state = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, dropped)
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        assert _state(hass, entity_id).state == restored_state
