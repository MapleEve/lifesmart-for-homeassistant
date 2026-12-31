"""
规格基线 2.2.8 星玉开关系列逐 IO 测试（SL_SW_NS3、SL_SW_NS2、SL_SW_NS1）。

依据：规格基线 PDF p18-20（2.2.8 表：L 口开关与 dark*/bright* 指示灯）、
附录 3.1（p79 名称）、附录 3.2（p83 动态颜色 DYN 定义）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.2 动态颜色）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B4 工厂（经 setup_integration_switches_2_2_8_to_2_2_14 装载 8 个型号
  各一台，本文件取其中 SL_SW_NS3/NS2/NS1）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)；
- HA 在关灯时把 color_mode、rgb_color、brightness、effect 置 None，所以关灯态
  只断言 state == "off"，需要读关灯态内部值时读实体对象属性。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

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
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.config.effect_mappings import DYN_EFFECT_LIST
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
# === 规格基线 2.2.8 参数表 ===
# ============================================================================

# devtype -> (开关 IO, 指示灯 IO)。〔基线〕p18-20 的 IO idx 列。
SPEC_IOS_2_2_8: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "SL_SW_NS3": (
        ("L1", "L2", "L3"),
        ("dark1", "dark2", "dark3", "bright1", "bright2", "bright3"),
    ),
    "SL_SW_NS2": (("L1", "L2"), ("dark1", "dark2", "bright1", "bright2")),
    "SL_SW_NS1": (("L1",), ("dark", "bright")),
}
ALL_DEVTYPES_2_2_8 = list(SPEC_IOS_2_2_8)

# 每台设备应有的实体总数：NS3 为 3 个开关 + 6 个指示灯，NS2 为 2 + 4，NS1 为 1 + 2。
EXPECTED_ENTITY_COUNTS = {"SL_SW_NS3": 9, "SL_SW_NS2": 6, "SL_SW_NS1": 3}

# L 口开关：NS3 3 个、NS2 2 个、NS1 1 个，共 6 个 IO。
SWITCH_IOS = [
    (devtype, sub_key)
    for devtype in ALL_DEVTYPES_2_2_8
    for sub_key in SPEC_IOS_2_2_8[devtype][0]
]
SWITCH_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in SWITCH_IOS]

# 指示灯（RGB 模式）：NS3 6 个、NS2 4 个、NS1 2 个，共 12 个 IO。
LIGHT_IOS = [
    (devtype, sub_key)
    for devtype in ALL_DEVTYPES_2_2_8
    for sub_key in SPEC_IOS_2_2_8[devtype][1]
]
LIGHT_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in LIGHT_IOS]

# 可用性用例覆盖的全部 18 个 IO：(devtype, domain, sub_key)。
ALL_IOS = [(devtype, SWITCH_DOMAIN, sub_key) for devtype, sub_key in SWITCH_IOS] + [
    (devtype, LIGHT_DOMAIN, sub_key) for devtype, sub_key in LIGHT_IOS
]
ALL_IO_IDS = [f"{domain}-{devtype}-{sub_key}" for devtype, domain, sub_key in ALL_IOS]

# 附录 3.2 全表与逐 IO 命令用例各取一个代表 IO（每个型号一个）。〔推论〕
REPRESENTATIVE_IOS = [
    ("SL_SW_NS3", "dark1"),
    ("SL_SW_NS2", "bright2"),
    ("SL_SW_NS1", "dark"),
]
REPRESENTATIVE_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in REPRESENTATIVE_IOS]

# 规格基线下发命令字面值。〔基线〕p18
TYPE_ON = 0x81  # 打开 / 开灯：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭 / 关灯：type=0x80,val=0
TYPE_SET_ON = 0xFF  # 开灯并设置颜色或动态值：type=0xff,val=颜色或动态值
TYPE_SET_OFF = 0xFE  # 关灯并设置颜色值或动态值：type=0xfe,val=颜色或动态值

# 工厂初始值（tests/utils/typed_factories.py）。
FACTORY_COLOR_DARK = {"type": TYPE_OFF, "val": 0x000000FF}  # 关状态指示灯：静态蓝
FACTORY_COLOR_BRIGHT_RGB = (0, 255, 0)  # 开状态指示灯 0x0000FF00：静态绿

# 附录 3.2 动态颜色（DYN）定义：21 个 (效果, val)，按附录顺序。
# 名称为规格基线 PDF 文本按部首码位归一后的统一汉字。
SPEC_DYN_EFFECTS: list[tuple[str, int]] = [
    ("青草", 0x8218CC80),  # 〔附录〕p83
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
SPEC_DYN_EFFECT_IDS = [f"DYN-{index:02d}" for index in range(1, 22)]

# 附录 3.1 名称（p79；⽟→玉 按部首码位归一）。〔附录〕
SPEC_NAMES = {
    "SL_SW_NS3": "视界触摸开关三键/星玉开关/星雾开关",
    "SL_SW_NS2": "视界触摸开关二键/星玉开关/星雾开关",
    "SL_SW_NS1": "视界触摸开关一键/星玉开关/星雾开关",
}

# 恢复可用性用例推送的 IO 值：type 奇数，val 为静态绿（开关口忽略 val）。
RECOVERY_IO = {"type": TYPE_ON, "val": 0x0000FF00}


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


def _drop_io(devtype: str, sub_key: str):
    """返回 mutate 函数：从新表中去掉目标设备的目标 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        del _find_device(devices, devtype)["data"][sub_key]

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


def _assert_static_color_val(mock_client: AsyncMock) -> None:
    """静态颜色下发的 W 字节恒为 0。〔基线〕White>0 即表示动态模式。"""
    for sent in mock_client.async_send_single_command.call_args_list:
        assert sent.args[4] >> 24 == 0, f"静态颜色下发 W 字节应为 0：{sent.args[4]:#x}"


async def _service_call(
    hass: HomeAssistant, domain: str, service: str, entity_id: str, **service_data: Any
) -> None:
    """调用实体服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        domain,
        service,
        {ATTR_ENTITY_ID: entity_id, **service_data},
        blocking=True,
    )


def _factory_state(domain: str, sub_key: str) -> str:
    """工厂初始状态：L2 与 dark* 的 type 为偶数（关），其余 type 为奇数（开）。"""
    if domain == SWITCH_DOMAIN:
        return STATE_OFF if sub_key == "L2" else STATE_ON
    return STATE_OFF if sub_key.startswith("dark") else STATE_ON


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


def _expected_entities(device: dict[str, Any]) -> set[tuple[str, str]]:
    """按规格基线 IO 表算出该设备应有的 (domain, unique_id) 集合。"""
    switch_keys, light_keys = SPEC_IOS_2_2_8[device["devtype"]]
    expected = {(SWITCH_DOMAIN, _unique_id(device, key)) for key in switch_keys}
    expected |= {(LIGHT_DOMAIN, _unique_id(device, key)) for key in light_keys}
    return expected


# ============================================================================
# === L 口开关（switch，6 个 IO） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestNatureSwitchLIO:
    """L1/L2/L3：type%2==1 表示打开、type%2==0 表示关闭，均忽略 val 值。"""

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s1_initial_state(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
    ):
        """S1 初始：工厂 L2 为 {0x80, val 1} → off，其余为 {0x81, val 0} → on。

        〔基线〕type%2 且忽略 val：0x81 配 val 0 仍为打开、0x80 配 val 1 仍为关闭。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        assert _state(hass, entity_id).state == _factory_state(SWITCH_DOMAIN, sub_key)

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # S2〔基线〕type%2==0 表示关闭（忽略 val）：0x80 配 val 1
            ({"type": 0x80, "val": 1}, STATE_OFF),
            # S3〔基线〕type%2==1 表示打开（忽略 val）：0x81 配 val 0
            ({"type": 0x81, "val": 0}, STATE_ON),
            # S4〔基线〕下发值形态：0x81 配 val 1
            ({"type": 0x81, "val": 1}, STATE_ON),
            # S5〔基线〕下发值形态：0x80 配 val 0
            ({"type": 0x80, "val": 0}, STATE_OFF),
            # S6〔推论〕按 type%2 规则构造：奇数 0x01 → 打开（val 0 被忽略）
            ({"type": 0x01, "val": 0}, STATE_ON),
            # S6〔推论〕按 type%2 规则构造：偶数 0x00 → 关闭（val 1 被忽略）
            ({"type": 0x00, "val": 1}, STATE_OFF),
        ],
        ids=[
            "S2-even-off-val1",
            "S3-odd-on-val0",
            "S4-odd-on-val1",
            "S5-even-off-val0",
            "S6-type-0x01-on",
            "S6-type-0x00-off",
        ],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s2_s6_entity_update(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """S2–S6 逐实体信号：按 type 奇偶判定开关，忽略 val。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 1}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, sub_key, opposite_io)
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, sub_key, io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
    ):
        """S7 全局刷新：hub 整表替换，该 IO 先 {0x81, 0} → on，再 {0x80, 1} → off。

        〔基线〕type%2 且忽略 val；装载时交给 hub 的设备列表（夹具对象）不变。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, sub_key, {"type": 0x81, "val": 0})
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, sub_key, {"type": 0x80, "val": 1})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        # 夹具对象仍为工厂值（L2 为 0x80，其余 0x81）：两次状态只可能来自 hub 当前表。
        expected_loaded_type = TYPE_OFF if sub_key == "L2" else TYPE_ON
        assert device["data"][sub_key]["type"] == expected_loaded_type

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s8_turn_on_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """S8 打开下发：type=0x81,val=1。〔基线〕p18「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s9_turn_off_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """S9 关闭下发：type=0x80,val=0。〔基线〕p18「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)


# ============================================================================
# === dark*/bright* 指示灯（light RGB 模式，12 个 IO） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestNatureIndicatorIO:
    """dark*/bright*：type%2=1 打开、type%2=0 关闭；
    val：bit0~bit7 Blue、bit8~bit15 Green、bit16~bit23 Red、bit24~bit31 white，
    White>0 表示动态模式，动态值见附录 3.2（基线引作「附录 3.1」）。"""

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f1_initial_state(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
    ):
        """F1 初始：dark* {0x80, 0xFF} → off，实体内部为静态蓝 (0,0,255)；
        bright* {0x81, 0xFF00} → on、rgb_color 静态绿、brightness 255、无 effect。

        〔基线〕type%2；bit 位序与 White=0 为静态；归一与亮度取最大通道〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        state = _state(hass, entity_id)

        if sub_key.startswith("dark"):
            entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
            assert state.state == STATE_OFF
            assert entity.rgb_color == (0, 0, 255)
            assert entity.brightness == 255
            assert entity.effect is None
        else:
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.RGB
            assert state.attributes.get(ATTR_RGB_COLOR) == FACTORY_COLOR_BRIGHT_RGB
            assert state.attributes.get(ATTR_BRIGHTNESS) == 255
            assert state.attributes.get(ATTR_EFFECT) is None

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f2_capability_attributes(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
    ):
        """F2 能力：color_mode 与 supported_color_modes 为 rgb；支持 EFFECT 特性；
        effect_list 等于附录 3.2 的 21 个名称（按附录顺序）与生产 DYN_EFFECT_LIST。

        〔附录〕p83 效果表；色模式与特性〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        attributes = _state(hass, entity_id).attributes

        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES
        assert entity.color_mode == ColorMode.RGB
        assert entity.supported_features == LightEntityFeature.EFFECT
        assert entity.effect_list == DYN_EFFECT_LIST

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # F3〔基线〕type%2=1 表示打开
            ({"type": 0x81, "val": 0x00FF0000}, STATE_ON),
            # F3〔基线〕type%2=0 表示关闭
            ({"type": 0x80, "val": 0x00FF0000}, STATE_OFF),
        ],
        ids=["F3-odd-on", "F3-even-off"],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f3_entity_update_parity(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """F3 逐实体信号：按 type 奇偶判定开关。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 1}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, sub_key, opposite_io)
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, sub_key, io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(
        ("val", "expected"),
        [
            # F4 位序〔基线〕；归一到 max=255 与 brightness=max〔推论〕
            (
                0x00123456,
                {
                    ATTR_RGB_COLOR: (53, 154, 255),
                    ATTR_BRIGHTNESS: 86,
                    ATTR_EFFECT: None,
                },
            ),
            # F4b 静态全黑〔推论〕：没有颜色、亮度 0
            (
                0x00000000,
                {ATTR_RGB_COLOR: None, ATTR_BRIGHTNESS: 0, ATTR_EFFECT: None},
            ),
            # F5 静态满幅：位序〔基线〕+ 归一〔推论〕
            (
                0x00FF8000,
                {
                    ATTR_RGB_COLOR: (255, 128, 0),
                    ATTR_BRIGHTNESS: 255,
                    ATTR_EFFECT: None,
                },
            ),
            # F6 动态（已知）〔基线〕White>0 为动态 + 附录 3.2「海浪」0x8318cc80
            (
                0x8318CC80,
                {ATTR_EFFECT: "海浪", ATTR_RGB_COLOR: None, ATTR_BRIGHTNESS: 255},
            ),
            # F7 动态（未列值）：W>0 为动态〔基线〕；未列值 effect 为 None〔推论〕
            (
                0x01000000,
                {ATTR_EFFECT: None, ATTR_RGB_COLOR: None, ATTR_BRIGHTNESS: 255},
            ),
        ],
        ids=[
            "F4-static-bit-order",
            "F4b-static-black",
            "F5-static-full",
            "F6-dynamic-known",
            "F7-dynamic-unlisted",
        ],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f4_f7_color_and_effect_parsing(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
        val: int,
        expected: dict,
    ):
        """F4–F7 逐实体信号 {0x81, val}：静态 RGB 与动态效果解析（开灯态断言属性）。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        # 有动态效果时没有颜色，色彩模式报 brightness（HA 2026.8.0 light/__init__.py
        # 1006-1015 允许），场景才能恢复；未列值没有效果名，HA 只允许报 rgb
        assert state.attributes.get(ATTR_COLOR_MODE) == (
            ColorMode.BRIGHTNESS if expected.get(ATTR_EFFECT) else ColorMode.RGB
        )
        for attribute, expected_value in expected.items():
            assert (
                state.attributes.get(attribute) == expected_value
            ), f"{attribute}: {state.attributes.get(attribute)!r}"

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=SPEC_DYN_EFFECT_IDS
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), REPRESENTATIVE_IOS, ids=REPRESENTATIVE_IDS
    )
    async def test_f8_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
        effect_name: str,
        effect_val: int,
    ):
        """F8 附录 3.2 全表：推送 {0x81, val} → effect 为对应名称、rgb_color 为 None、
        brightness 为 255。〔附录〕p83 共 21 项。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(
            hass, device, sub_key, {"type": 0x81, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f9_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        sub_key: str,
    ):
        """F9 全局刷新：hub 整表替换，先 {0x81, 0x00FF0000} → on、rgb_color (255,0,0)；
        再 {0x80, 0x00FF0000} → off。〔基线〕；装载时的夹具对象不变。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, sub_key, {"type": 0x81, "val": 0x00FF0000})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(devtype, sub_key, {"type": 0x80, "val": 0x00FF0000})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert device["data"][sub_key]["val"] in (0x000000FF, 0x0000FF00)

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f10_turn_on_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F10 开灯下发：type=0x81；val=1。〔基线〕p18「开灯」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f11_set_color_from_initial_state_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F11 设颜色（工厂初始态：dark* 静态蓝 m=255 / bright* 静态绿 m=255）：
        turn_on(rgb_color=(255,0,0))，再 turn_on(rgb_color=(128,0,0))
        → 两次均 type=0xff；val=0x00FF0000。

        0xff〔基线〕p18「开灯并设置颜色或动态值」；编码〔基线〕位域；
        归一与取亮度〔推论〕；W 字节为 0〔基线〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, rgb_color=(255, 0, 0)
        )
        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, rgb_color=(128, 0, 0)
        )

        assert mock_client.async_send_single_command.call_args_list == [
            call(device["agt"], device["me"], sub_key, TYPE_SET_ON, 0x00FF0000),
            call(device["agt"], device["me"], sub_key, TYPE_SET_ON, 0x00FF0000),
        ]
        _assert_static_color_val(mock_client)

    @pytest.mark.parametrize(
        ("current_val", "service_data", "expected_val"),
        [
            # F12 设颜色保持亮度：当前静态 (128,0,0) 亮度 128 → (0,128,0)〔推论〕
            (0x00800000, {ATTR_RGB_COLOR: (0, 255, 0)}, 0x00008000),
            # F13 设颜色带亮度〔推论〕
            (
                0x00800000,
                {ATTR_RGB_COLOR: (255, 0, 0), ATTR_BRIGHTNESS: 128},
                0x00800000,
            ),
            # F14 只调亮度（当前静态 (255,0,0)）〔推论〕
            (0x00FF0000, {ATTR_BRIGHTNESS: 128}, 0x00800000),
            # F15 只调亮度（当前动态「青草」）→ 白 (128,128,128)〔推论〕
            (0x8218CC80, {ATTR_BRIGHTNESS: 128}, 0x00808080),
        ],
        ids=[
            "F12-color-keeps-brightness",
            "F13-color-with-brightness",
            "F14-brightness-static",
            "F15-brightness-dynamic",
        ],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f12_f15_set_color_and_brightness_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        current_val: int,
        service_data: dict,
        expected_val: int,
    ):
        """F12–F15 当前 {0x81, current_val} 时设颜色/亮度 → type=0xff；val=静态颜色值。

        0xff〔基线〕p18；W 字节为 0〔基线〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(
            hass, device, sub_key, {"type": 0x81, "val": current_val}
        )
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, **service_data
        )

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, expected_val)
        _assert_static_color_val(mock_client)

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f16_set_effect_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F16 设动态效果「高原」→ type=0xff；val=0x8020cc80。〔附录〕p83。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, effect="高原"
        )

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, 0x8020CC80)

    @pytest.mark.parametrize(
        ("effect_name", "effect_val"), SPEC_DYN_EFFECTS, ids=SPEC_DYN_EFFECT_IDS
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), REPRESENTATIVE_IOS, ids=REPRESENTATIVE_IDS
    )
    async def test_f17_appendix_effect_commands(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        effect_name: str,
        effect_val: int,
    ):
        """F17 附录 3.2 全表下发：turn_on(effect=名称) → type=0xff；val=对应动态值。

        〔基线〕p18「开灯并设置颜色或动态值」；〔附录〕p83 共 21 项。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, effect=effect_name
        )

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_ON, effect_val)

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f18_unknown_effect_raises_without_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F18 未知效果：抛 ServiceValidationError，未下发。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(ServiceValidationError):
            await _service_call(
                hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, effect="不存在"
            )

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        ("current_io", "expected_val"),
        [
            # F19 关灯（val 已知、静态）：0xfe〔基线〕；带当前值〔推论〕
            ({"type": 0x81, "val": 0x000000FF}, 0x000000FF),
            # F19b 关灯（val 已知、动态）〔基线〕「关灯并设置颜色值或动态值」
            ({"type": 0x81, "val": 0x8218CC80}, 0x8218CC80),
            # F19c 关灯（val 为 0）：0 是合法颜色值，仍带值下发〔推论〕
            ({"type": 0x81, "val": 0}, 0),
        ],
        ids=["F19-known-static", "F19b-known-dynamic", "F19c-known-zero"],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f19_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        current_io: dict,
        expected_val: int,
    ):
        """F19 关灯（val 已知）→ type=0xfe；val=当前颜色或动态值（含 0）。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, current_io)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_SET_OFF, expected_val)

    @pytest.mark.parametrize(
        "unknown_io",
        [
            # F20〔基线〕当前没有 val：普通关灯 type=0x80；val=0
            {"type": 0x81},
            # F20b 当前 val 不是整数：视为未知颜色〔推论〕
            {"type": 0x81, "val": "bad"},
            # F20c 当前 val 越出 32 位无符号范围：视为未知颜色〔推论〕
            {"type": 0x81, "val": -1},
            {"type": 0x81, "val": 0x1_0000_0000},
        ],
        ids=["F20-missing-val", "F20b-non-int", "F20c-negative", "F20c-over-32bit"],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f20_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        unknown_io: dict,
    ):
        """F20 关灯（val 未知）→ type=0x80；val=0。〔基线〕p18「关灯」。

        当前值经全局刷新整 IO 替换得到。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_8_to_2_2_14,
            _set_io(devtype, sub_key, unknown_io),
        )
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_OFF, 0)

    @pytest.mark.parametrize(("devtype", "sub_key"), LIGHT_IOS, ids=LIGHT_IDS)
    async def test_f21_optimistic_on_keeps_value(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F21 乐观开灯不改 val：当前 {0x80, 0xFF}，turn_on() 后 turn_off()
        → 先 (0x81, 1)，后 (0xfe, 0x000000FF)。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, FACTORY_COLOR_DARK)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id)
        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        assert mock_client.async_send_single_command.call_args_list == [
            call(device["agt"], device["me"], sub_key, TYPE_ON, 1),
            call(device["agt"], device["me"], sub_key, TYPE_SET_OFF, 0x000000FF),
        ]


# ============================================================================
# === 可用性（switch 与 light 全部 18 个 IO） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestNatureAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize(("devtype", "domain", "sub_key"), ALL_IOS, ids=ALL_IO_IDS)
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        domain: str,
        sub_key: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → unavailable；表恢复后全局刷新 →
        回到该 IO 的工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_8_to_2_2_14)
        assert _state(hass, entity_id).state == _factory_state(domain, sub_key)

    @pytest.mark.parametrize(("devtype", "domain", "sub_key"), ALL_IOS, ids=ALL_IO_IDS)
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        domain: str,
        sub_key: str,
    ):
        """A2 缺设备后该 IO 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_switches_2_2_8_to_2_2_14, _drop_device(devtype)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, RECOVERY_IO)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(("devtype", "domain", "sub_key"), ALL_IOS, ids=ALL_IO_IDS)
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
        domain: str,
        sub_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该 IO → unknown（不是 unavailable）；
        该 IO 重新出现后全局刷新 → 回到工厂状态。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)
        entity_id = _entity_id(hass, domain, device, sub_key)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_io(devtype, sub_key)
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_8_to_2_2_14)
        assert _state(hass, entity_id).state == _factory_state(domain, sub_key)


# ============================================================================
# === 设备层：实体注册表、model 与名称 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestNatureDeviceLevel:
    """SL_SW_NS3/NS2/NS1 各一台：实体注册表集合、设备注册表 model 与解析名称。"""

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_8)
    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
    ):
        """G1 实体注册表集合恰为 {(switch, 各 L 口)} ∪ {(light, 各 dark*/bright*)}，
        数量为 NS3 9 个、NS2 6 个、NS1 3 个。〔基线〕IO idx 列；unique_id 取生产公式。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)

        actual = _registry_entities(hass, device)

        assert actual == _expected_entities(device)
        assert len(actual) == EXPECTED_ENTITY_COUNTS[devtype]
        assert {domain for domain, _ in actual} == {SWITCH_DOMAIN, LIGHT_DOMAIN}

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_8)
    async def test_g2_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        devtype: str,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)

        assert _device_entry(hass, device).model == devtype


class TestNatureNames:
    """SL_SW_NS3/NS2/NS1：解析名称（不装载集成）。"""

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_8)
    def test_g3_resolved_name_matches_appendix(
        self, mock_switch_devices_2_2_8_to_2_2_14: list, devtype: str
    ):
        """G3 解析名称等于附录 3.1 名称，model 为 devtype。〔附录〕p79。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14, devtype)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[devtype]
        assert result.device_config.model == devtype
