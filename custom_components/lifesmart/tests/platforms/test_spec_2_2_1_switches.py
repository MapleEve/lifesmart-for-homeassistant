"""
规格基线 2.2.1 传统开关系列逐 IO 测试（17 个型号，子表 A、B、C、D）。

依据：规格基线 2.2.1（经仓库规格 md）与附录 3.1、3.2，
计划 tmp/2026-11-27-gen2-b2/plan-b2-v2.md 第 6 节。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线字面值；
- 〔推论〕编排层或计划节点推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源；
- 〔PM〕PM 原话。

通用做法：
- 设备取自测试工厂（经 setup_integration_switches_2_2_1 装载 17 个型号各一台；
  版本用例经 setup_integration_switches_2_2_1_versions 装载 SL_SW_IF3/IF2/IF1 的 12 台变体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动（对应 core/hub.py 中
  self.devices = new_devices 的整表替换）；
- 状态与属性一律读 hass.states；HA 在关灯时把 color_mode、rgb_color、brightness、
  effect 置 None，所以关灯态只断言 state == "off"；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val) 等于字面值。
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
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart.core.config.third_party_mapping import (
    get_versioned_device_info,
    is_versioned_device,
    validate_device_mapping,
)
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
from ..utils.typed_factories import GEN2_DEVICE_FACTORIES

# ============================================================================
# === 规格基线 2.2.1 参数表 ===
# ============================================================================

# 规格基线 2.2.1 各子表的 Devtype/Cls 列（合并单元格按表内顺序展开）与 IO 列。
SUBTABLE_A = ["SL_SF_RC", "SL_SW_RC"]
SUBTABLE_B = ["SL_SW_IF3", "SL_SF_IF3", "SL_SW_CP3", "SL_SW_RC3"]
SUBTABLE_C = ["SL_SW_IF2", "SL_SF_IF2", "SL_SW_CP2", "SL_SW_FE2", "SL_SW_RC2"]
SUBTABLE_D = [
    "SL_SW_IF1",
    "SL_SF_IF1",
    "SL_SW_CP1",
    "SL_SW_FE1",
    "SL_OL_W",
    "SL_SW_RC1",
]

# devtype -> (L 口开关 IO, 指示灯 IO)。〔基线〕各子表 IO idx 列。
SPEC_IOS_2_2_1: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    **{devtype: (("L1", "L2", "L3"), ("dark", "bright")) for devtype in SUBTABLE_A},
    **{
        devtype: (
            ("L1", "L2", "L3"),
            ("dark1", "dark2", "dark3", "bright1", "bright2", "bright3"),
        )
        for devtype in SUBTABLE_B
    },
    **{
        devtype: (("L1", "L2"), ("dark1", "dark2", "bright1", "bright2"))
        for devtype in SUBTABLE_C
    },
    **{devtype: (("L1",), ("dark", "bright")) for devtype in SUBTABLE_D},
}
ALL_DEVTYPES_2_2_1 = SUBTABLE_A + SUBTABLE_B + SUBTABLE_C + SUBTABLE_D

# L 口开关：A 2×3、B 4×3、C 5×2、D 6×1，共 34 个 IO。
SWITCH_IOS = [
    (devtype, sub_key)
    for devtype in ALL_DEVTYPES_2_2_1
    for sub_key in SPEC_IOS_2_2_1[devtype][0]
]
SWITCH_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in SWITCH_IOS]

# 子表 A 指示灯（亮度模式）：SL_SF_RC、SL_SW_RC × dark、bright，共 4 个 IO。
BRIGHTNESS_INDICATOR_IOS = [
    (devtype, sub_key)
    for devtype in SUBTABLE_A
    for sub_key in SPEC_IOS_2_2_1[devtype][1]
]
BRIGHTNESS_INDICATOR_IDS = [
    f"{devtype}-{sub_key}" for devtype, sub_key in BRIGHTNESS_INDICATOR_IOS
]

# 子表 B/C/D 指示灯（RGB 模式）：B 4×6、C 5×4、D 6×2，共 56 个 IO。
RGB_INDICATOR_IOS = [
    (devtype, sub_key)
    for devtype in SUBTABLE_B + SUBTABLE_C + SUBTABLE_D
    for sub_key in SPEC_IOS_2_2_1[devtype][1]
]
RGB_INDICATOR_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in RGB_INDICATOR_IOS]

# F5b 附录 3.2 全表：每个子表取一个代表 IO（计划 6.3 F5b）。
RGB_REPRESENTATIVE_IOS = [
    ("SL_SW_IF3", "dark1"),
    ("SL_SW_IF2", "bright2"),
    ("SL_SW_IF1", "dark"),
    ("SL_SW_RC1", "bright"),
]

# 规格基线下发命令字面值。
TYPE_ON = 0x81  # 打开 / 开灯：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭 / 关灯：type=0x80,val=0
TYPE_SET_ON = 0xFF  # 开灯并设置亮度值 / 颜色或动态值：type=0xff
TYPE_SET_OFF = (
    0xFE  # 子表 A 字面「开灯并设置亮度值」；B/C/D「关灯并设置颜色值或动态值」
)

# 工厂初始值（tests/utils/typed_factories.py，计划 5.2）。
FACTORY_BRIGHTNESS_DARK = {"type": TYPE_OFF, "val": 341}  # BRd
FACTORY_BRIGHTNESS_BRIGHT = {"type": TYPE_ON, "val": 1023}  # BRb
FACTORY_COLOR_DARK = {"type": TYPE_OFF, "val": 0x000000FF}  # Cd：静态蓝
FACTORY_COLOR_BRIGHT = {"type": TYPE_ON, "val": 0x8218CC80}  # Cb：附录 3.2「青草」

# 附录 3.2 动态颜色（DYN）定义：21 个 (效果, val)，按附录顺序。
# 名称为规格基线 pdftotext 输出按 R1 把部首码位归一后的统一汉字，不含部首码位。
SPEC_DYN_EFFECTS: list[tuple[str, int]] = [
    ("青草", 0x8218CC80),  # 〔基线〕raw:4693，⻘ U+2ED8 → 青
    ("海浪", 0x8318CC80),  # 〔基线〕raw:4694
    ("深蓝山脉", 0x8418CC80),  # 〔基线〕raw:4695，PDF p83 末字为简体「脉」
    ("紫色妖姬", 0x8518CC80),  # 〔基线〕⾊ U+2F8A → 色
    ("树莓", 0x8618CC80),  # 〔基线〕
    ("橙光", 0x8718CC80),  # 〔基线〕
    ("秋实", 0x8818CC80),  # 〔基线〕
    ("冰淇淋", 0x8918CC80),  # 〔基线〕
    ("高原", 0x8020CC80),  # 〔基线〕raw:4701，⾼ U+2FBC → 高
    ("披萨", 0x8120CC80),  # 〔基线〕
    ("果汁", 0x8A20CC80),  # 〔基线〕
    ("温暖小屋", 0x8B30CC80),  # 〔基线〕⼩ U+2F29 → 小
    ("魔力红", 0x9318CC80),  # 〔基线〕⼒ U+2F12 → 力
    ("光斑", 0x9518CC80),  # 〔基线〕
    ("蓝粉知己", 0x9718CC80),  # 〔基线〕⼰ U+2F30 → 己
    ("晨曦", 0x9618CC80),  # 〔基线〕
    ("木槿", 0x9818CC80),  # 〔基线〕⽊ U+2F4A → 木
    ("缤纷时代", 0x9918CC80),  # 〔基线〕
    ("天上人间", 0xA318CC80),  # 〔基线〕⼈ U+2F08 → 人
    ("魅蓝", 0xA718CC80),  # 〔基线〕
    ("炫红", 0xA918CC80),  # 〔基线〕raw:4713
]
SPEC_DYN_EFFECT_NAMES = [name for name, _ in SPEC_DYN_EFFECTS]

# 附录 3.1 版本名称（raw:4484–4513，按 R1 归一：⼀→一、⼆→二、⼩→小）。〔基线〕
VERSIONED_CODES = ["SL_SW_IF3", "SL_SW_IF2", "SL_SW_IF1"]
VERSIONS = ["V2", "V3", "V4"]
SPEC_VERSION_NAMES: dict[str, dict[str, str]] = {
    "SL_SW_IF1": {
        "base": "流光开关一键",
        "V2": "流光开关PRO一键",
        "V3": "小云智能开关一键",
        "V4": "铂悦开关一键",
    },
    "SL_SW_IF2": {
        "base": "流光开关二键",
        "V2": "流光开关PRO二键",
        "V3": "小云智能开关二键",
        "V4": "铂悦开关二键",
    },
    "SL_SW_IF3": {
        "base": "流光开关三键",
        "V2": "流光开关PRO三键",
        "V3": "小云智能开关三键",
        "V4": "铂悦开关三键",
    },
}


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
    loaded_devices: list[dict[str, Any]],
    mutate: Callable[[list[dict[str, Any]]], None],
) -> list[dict[str, Any]]:
    """
    模拟 hub 整表替换后发全局刷新信号。

    对应 core/hub.py 两处 ``self.devices = new_devices`` 之后的全局刷新：
    hub 当前表换成新列表（深拷贝后由 mutate 修改目标 IO），装载时交给 hub 的
    设备列表（夹具对象 loaded_devices）保持不动。返回该列表供断言。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()
    return loaded_devices


def _set_io(devtype: str, sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, devtype)["data"][sub_key] = dict(io_data)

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
    """F18：静态颜色下发的 W 字节恒为 0。〔基线〕White>0 即表示动态模式。"""
    for sent in mock_client.async_send_single_command.call_args_list:
        assert sent.args[4] >> 24 == 0, f"静态颜色下发 W 字节应为 0：{sent.args[4]:#x}"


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


# ============================================================================
# === 6.1 L 口开关（switch；34 个 IO） ===
# ============================================================================


class TestSwitchLIO:
    """L1/L2/L3：type%2==1 表示打开、type%2==0 表示关闭，均忽略 val 值。"""

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """S1 初始装载：工厂 L1/L3 为 0x81 → on，L2 为 0x80 → off。〔基线〕type%2。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        expected = STATE_OFF if sub_key == "L2" else STATE_ON
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # S2〔基线〕type%2==0,表示关闭（raw:309）
            ({"type": 0x80, "val": 0}, STATE_OFF),
            # S3〔基线〕type%2==1,表示打开（raw:307）
            ({"type": 0x81, "val": 1}, STATE_ON),
            # S4〔基线〕打开时忽略val值
            ({"type": 0x81, "val": 0}, STATE_ON),
            # S5〔基线〕关闭时忽略val值
            ({"type": 0x80, "val": 1}, STATE_OFF),
            # S6〔推论〕按 raw:307/309 规则构造：奇数 0x01 → 打开（val 0 被忽略）
            ({"type": 0x01, "val": 0}, STATE_ON),
            # S6〔推论〕按 raw:307/309 规则构造：偶数 0x00 → 关闭（val 1 被忽略）
            ({"type": 0x00, "val": 1}, STATE_OFF),
        ],
        ids=[
            "S2-even-off",
            "S3-odd-on",
            "S4-ignore-val-on",
            "S5-ignore-val-off",
            "S6-type-0x01-on",
            "S6-type-0x00-off",
        ],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s2_s6_entity_update_parity(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """S2–S6 逐实体信号：按 type 奇偶判定开关，忽略 val。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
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
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """S7 全局刷新：hub 整表替换，该 IO 先 0x81 → on，再 0x80 → off。〔基线〕；I6。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x81, "val": 1}),
        )
        assert _state(hass, entity_id).state == STATE_ON

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF
        # 装载时交给 hub 的设备列表（夹具对象）未变（仍为工厂值：L2 为 0x80，其余 0x81）：
        # 两次状态都只可能来自 hub 当前表。
        expected_loaded_type = TYPE_OFF if sub_key == "L2" else TYPE_ON
        assert (
            _find_device(loaded_devices, devtype)["data"][sub_key]["type"]
            == expected_loaded_type
        )

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s8_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """S8 打开下发：type=0x81,val=1。〔基线〕raw:315–316。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s9_turn_off_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """S9 关闭下发：type=0x80,val=0。〔基线〕raw:317–318。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s10_device_class_switch(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """S10 设备类 switch。

        SL_OL_W〔PM〕「当开关」（I9，未声明 device_class 走默认 SWITCH）；
        其余型号〔配置〕默认值。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        assert _state(hass, entity_id).attributes.get("device_class") == "switch"


# ============================================================================
# === 6.2 子表 A 指示灯（light 亮度模式；4 个 IO） ===
# ============================================================================


class TestBrightnessIndicatorIO:
    """SL_SF_RC、SL_SW_RC 的 dark/bright：type%2=1 打开、type%2=0 关闭；
    val 表示指示灯亮度值，取值范围 0～1023。"""

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """E1 初始：dark {0x80, 341} → off；bright {0x81, 1023} → on、brightness 255。

        开关〔基线〕type%2；1023→255〔推论〕I4 线性换算。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        state = _state(hass, entity_id)

        if sub_key == "dark":
            assert state.state == STATE_OFF
        else:
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_BRIGHTNESS) == 255
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_brightness"),
        [
            # E2 type〔基线〕奇 → 开；341→85〔推论〕I4
            ({"type": 0x81, "val": 341}, STATE_ON, 85),
            # E3〔基线〕raw:329 type%2=0 表示关闭（关灯态只断言 state）
            ({"type": 0x80, "val": 341}, STATE_OFF, None),
            # E4 区间端点〔基线〕0～1023；换算〔推论〕I4
            ({"type": 0x81, "val": 0}, STATE_ON, 0),
            ({"type": 0x81, "val": 1023}, STATE_ON, 255),
            # E5 区间外〔推论〕D1：不夹取，brightness 未知
            ({"type": 0x81, "val": 2000}, STATE_ON, None),
            # E6 设备上报 0xff/0xfe〔PM〕「按奇偶读」
            ({"type": 0xFF, "val": 341}, STATE_ON, 85),
            ({"type": 0xFE, "val": 341}, STATE_OFF, None),
        ],
        ids=[
            "E2-odd-on-341",
            "E3-even-off",
            "E4-range-low-0",
            "E4-range-high-1023",
            "E5-out-of-range-2000",
            "E6-report-0xff-on",
            "E6-report-0xfe-off",
        ],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e2_e6_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
        expected_brightness: int | None,
    ):
        """E2–E6 逐实体信号：开关按 type 奇偶，亮度按 0～1023 线性换算。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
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
        state = _state(hass, entity_id)
        assert state.state == expected_state
        if expected_state == STATE_ON:
            assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """E7 全局刷新：hub 整表替换，先 {0x81, 341} → on、brightness 85；
        再 {0x80, 0} → off。〔基线〕；I6。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x81, "val": 341}),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 85

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e8_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """E8 开灯下发：type=0x81；val=1。〔基线〕raw:333–334。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(
        ("brightness", "expected_val"),
        [(85, 341), (255, 1023)],
        ids=["E9-brightness-85", "E9-brightness-255"],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e9_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        brightness: int,
        expected_val: int,
    ):
        """E9 开灯并设置亮度值：type=0xff；val=亮度值。

        0xff〔基线〕raw:337–339；HA 亮度 → 0～1023 换算〔推论〕I4。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, brightness=brightness)

        _assert_single_command(mock_client, device, sub_key, 0xFF, expected_val)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e10_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """E10 关灯（val 已知）：当前 {0x81, 341} → type=0xfe；val=341。

        0xfe 字面〔基线〕raw:341；语义〔PM〕「关灯并设亮度」。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 341})
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0xFE, 341)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e11_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """E11 关灯（val 未知）：当前 {0x81}（无 val）→ type=0x80；val=0。

        〔基线〕raw:335–336；〔PM〕未知发 0x80/0。当前值经全局刷新整 IO 替换得到
        （逐实体信号是字段合并，去不掉已有 val）。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x81}),
        )
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e11b_turn_off_with_out_of_range_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """E11b 关灯（val 越界）：当前 {0x81, 2000} → type=0x80；val=0。〔推论〕D1。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 2000})
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e12_capability_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """E12 属性：supported_color_modes {brightness}，无 effect_list。〔配置〕D1。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        attributes = _state(hass, entity_id).attributes

        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.BRIGHTNESS}
        assert ATTR_EFFECT_LIST not in attributes

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e13_optimistic_on_keeps_value(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """E13 乐观 on 不改 val：当前 {0x80, 341}，turn_on() 后 turn_off()
        → 先 (0x81, 1)，后 (0xfe, 341)。〔推论〕D1（B2-LOC-05）。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"type": 0x80, "val": 341})
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)
        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        assert mock_client.async_send_single_command.call_args_list == [
            call(device["agt"], device["me"], sub_key, 0x81, 1),
            call(device["agt"], device["me"], sub_key, 0xFE, 341),
        ]

    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        BRIGHTNESS_INDICATOR_IOS,
        ids=BRIGHTNESS_INDICATOR_IDS,
    )
    async def test_e13b_device_reported_value_used_on_turn_off(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """E13b 设备回推 val：turn_on() 后收到 {0x81, 1}，再 turn_off() → (0xfe, 1)。

        〔推论〕设备上报值即当前值。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"type": 0x80, "val": 341})

        await _light_call(hass, SERVICE_TURN_ON, entity_id)
        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 1})
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0xFE, 1)


# ============================================================================
# === 6.3 子表 B/C/D 指示灯（light RGB 模式；56 个 IO） ===
# ============================================================================


class TestRGBIndicatorIO:
    """子表 B/C/D 的 dark*/bright*：type%2=1 打开、type%2=0 关闭；
    val：bit0~bit7 Blue、bit8~bit15 Green、bit16~bit23 Red、bit24~bit31 white，
    White>0 表示动态模式，动态值见附录 3.2（基线引作「附录3.1」，I13）。"""

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """F1 初始：dark* {0x80, 0xFF} → off（只断言 state）；
        bright* {0x81, 0x8218CC80} → on、effect「青草」、rgb_color None。

        〔基线〕White>0 为动态模式、附录 3.2「青草」0x8218cc80。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        state = _state(hass, entity_id)

        if sub_key.startswith("dark"):
            assert state.state == STATE_OFF
        else:
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_EFFECT) == "青草"
            assert state.attributes.get(ATTR_RGB_COLOR) is None

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # F2〔基线〕raw:389 type%2=1 表示打开
            ({"type": 0x81, "val": 0x00FF0000}, STATE_ON),
            # F2〔基线〕raw:390 type%2=0 表示关闭
            ({"type": 0x80, "val": 0x00FF0000}, STATE_OFF),
        ],
        ids=["F2-odd-on", "F2-even-off"],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f2_entity_update_parity(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """F2 逐实体信号：按 type 奇偶判定开关。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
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
            # F3 位序〔基线〕raw:393–396；归一到 max=255 与 brightness=max〔推论〕D1
            (
                0x00123456,
                {
                    ATTR_RGB_COLOR: (53, 154, 255),
                    ATTR_BRIGHTNESS: 86,
                    ATTR_EFFECT: None,
                },
            ),
            # F3b 静态全黑〔推论〕D1
            (
                0x00000000,
                {ATTR_RGB_COLOR: None, ATTR_BRIGHTNESS: 0, ATTR_EFFECT: None},
            ),
            # F4 静态满幅：位序〔基线〕+ 归一〔推论〕
            (
                0x00FF8000,
                {
                    ATTR_RGB_COLOR: (255, 128, 0),
                    ATTR_BRIGHTNESS: 255,
                    ATTR_EFFECT: None,
                },
            ),
            # F5a 动态（已知）〔基线〕raw:397–399 + 附录 3.2「海浪」0x8318cc80
            (
                0x8318CC80,
                {ATTR_EFFECT: "海浪", ATTR_RGB_COLOR: None, ATTR_BRIGHTNESS: 255},
            ),
            # F6 动态（未列值）：W>0 为动态〔基线〕；未列值 effect None〔推论〕D1
            (
                0x01000000,
                {ATTR_EFFECT: None, ATTR_RGB_COLOR: None},
            ),
        ],
        ids=[
            "F3-static-bit-order",
            "F3b-static-black",
            "F4-static-full",
            "F5a-dynamic-known",
            "F6-dynamic-unlisted",
        ],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f3_f6_color_and_effect_parsing(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
        val: int,
        expected: dict,
    ):
        """F3–F6 逐实体信号 {0x81, val}：静态 RGB 与动态效果解析（开灯态断言属性）。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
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
        ("effect_name", "effect_val"),
        SPEC_DYN_EFFECTS,
        ids=[f"F5b-{index:02d}" for index in range(1, len(SPEC_DYN_EFFECTS) + 1)],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"),
        RGB_REPRESENTATIVE_IOS,
        ids=[f"{devtype}-{sub_key}" for devtype, sub_key in RGB_REPRESENTATIVE_IOS],
    )
    async def test_f5b_appendix_dynamic_effects(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
        effect_name: str,
        effect_val: int,
    ):
        """F5b 附录 3.2 全表：推送 {0x81, val} → effect 为对应名称。

        21 项〔基线〕raw:4693–4713（PDF p83）。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _push_entity_update(
            hass, device, sub_key, {"type": 0x81, "val": effect_val}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_EFFECT) == effect_name
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert state.attributes.get(ATTR_RGB_COLOR) is None

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """F7 全局刷新：hub 整表替换，先 {0x81, 0x00FF0000} → on、rgb_color (255,0,0)；
        再 {0x80, 0x00FF0000} → off。〔基线〕；I6。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x81, "val": 0x00FF0000}),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_RGB_COLOR) == (255, 0, 0)

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x80, "val": 0x00FF0000}),
        )
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f8_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F8 开灯下发：type=0x81；val=1。〔基线〕raw:401–402。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f9_set_color_from_initial_state_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F9 设颜色（工厂初始态：dark* 静态蓝 m=255 / bright* 动态）：
        turn_on(rgb_color=(255,0,0))，再 turn_on(rgb_color=(128,0,0))
        → 两次均 type=0xff；val=0x00FF0000。

        0xff〔基线〕raw:405–408；编码〔基线〕位域；归一与取亮度〔推论〕D1；
        F18 W 字节为 0〔基线〕。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, rgb_color=(255, 0, 0))
        await _light_call(hass, SERVICE_TURN_ON, entity_id, rgb_color=(128, 0, 0))

        assert mock_client.async_send_single_command.call_args_list == [
            call(device["agt"], device["me"], sub_key, 0xFF, 0x00FF0000),
            call(device["agt"], device["me"], sub_key, 0xFF, 0x00FF0000),
        ]
        _assert_static_color_val(mock_client)

    @pytest.mark.parametrize(
        ("current_val", "service_data", "expected_val"),
        [
            # F9b 设颜色保持亮度：当前静态 (128,0,0) 亮度 128 → (0,128,0)〔推论〕D1
            (0x00800000, {ATTR_RGB_COLOR: (0, 255, 0)}, 0x00008000),
            # F10 设颜色带亮度〔推论〕D1
            (
                0x00800000,
                {ATTR_RGB_COLOR: (255, 0, 0), ATTR_BRIGHTNESS: 128},
                0x00800000,
            ),
            # F11 只调亮度（当前静态 (255,0,0)）〔推论〕D1
            (0x00FF0000, {ATTR_BRIGHTNESS: 128}, 0x00800000),
            # F12 只调亮度（当前动态 Cb）→ 白 (128,128,128)〔推论〕D1
            (FACTORY_COLOR_BRIGHT["val"], {ATTR_BRIGHTNESS: 128}, 0x00808080),
        ],
        ids=[
            "F9b-color-keeps-brightness",
            "F10-color-with-brightness",
            "F11-brightness-static",
            "F12-brightness-dynamic",
        ],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f9b_f12_set_color_and_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        current_val: int,
        service_data: dict,
        expected_val: int,
    ):
        """F9b–F12 当前 {0x81, current_val} 时设颜色/亮度 → type=0xff；val=静态颜色值。

        0xff〔基线〕raw:405–408；F18 W 字节为 0〔基线〕。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(
            hass, device, sub_key, {"type": 0x81, "val": current_val}
        )
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, **service_data)

        _assert_single_command(mock_client, device, sub_key, 0xFF, expected_val)
        _assert_static_color_val(mock_client)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f13_set_effect_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F13 设动态效果「高原」→ type=0xff；val=0x8020cc80。

        〔基线〕raw:4701。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id, effect="高原")

        _assert_single_command(mock_client, device, sub_key, 0xFF, 0x8020CC80)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f14_unknown_effect_raises_without_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F14 未知效果：抛 HomeAssistantError，未下发。〔推论〕D1。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(HomeAssistantError):
            await _light_call(hass, SERVICE_TURN_ON, entity_id, effect="不存在")

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        ("current_io", "expected_type", "expected_val"),
        [
            # F15 关灯（val 已知）：0xfe〔基线〕raw:409–412；带当前值〔推论〕D1
            ({"type": 0x81, "val": 0x000000FF}, 0xFE, 0x000000FF),
            # F15b 关灯（动态值）〔基线〕「关灯并设置颜色值或动态值」
            (dict(FACTORY_COLOR_BRIGHT), 0xFE, 0x8218CC80),
        ],
        ids=["F15-known-static", "F15b-known-dynamic"],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f15_turn_off_with_known_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
        current_io: dict,
        expected_type: int,
        expected_val: int,
    ):
        """F15/F15b 关灯（val 已知）→ type=0xfe；val=当前颜色或动态值。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, current_io)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(
            mock_client, device, sub_key, expected_type, expected_val
        )

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f16_turn_off_with_unknown_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F16 关灯（val 未知）：当前 {0x81}（无 val）→ type=0x80；val=0。

        〔基线〕raw:403–404。当前值经全局刷新整 IO 替换得到
        （逐实体信号是字段合并，去不掉已有 val）。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_1,
            mock_switch_devices_2_2_1,
            _set_io(devtype, sub_key, {"type": 0x81}),
        )
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f17_capability_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """F17 属性：supported_color_modes {rgb}；effect_list 等于附录 3.2 的
        21 个名称（按附录顺序）。

        效果表 21 项〔基线〕；色模式〔推论〕I3。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        attributes = _state(hass, entity_id).attributes

        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {ColorMode.RGB}
        assert list(attributes.get(ATTR_EFFECT_LIST)) == SPEC_DYN_EFFECT_NAMES

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f19_optimistic_on_keeps_value(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F19 乐观 on 不改 val：当前 Cd {0x80, 0xFF}，turn_on() 后 turn_off()
        → 先 (0x81, 1)，后 (0xfe, 0x000000FF)。〔推论〕D1（B2-LOC-05）。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, FACTORY_COLOR_DARK)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)
        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        assert mock_client.async_send_single_command.call_args_list == [
            call(device["agt"], device["me"], sub_key, 0x81, 1),
            call(device["agt"], device["me"], sub_key, 0xFE, 0x000000FF),
        ]

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), RGB_INDICATOR_IOS, ids=RGB_INDICATOR_IDS
    )
    async def test_f19b_device_reported_value_used_on_turn_off(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """F19b 设备回推 val：turn_on() 后收到 {0x81, 1}，再 turn_off() → (0xfe, 1)。

        〔推论〕设备上报值即当前值。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, FACTORY_COLOR_DARK)

        await _light_call(hass, SERVICE_TURN_ON, entity_id)
        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 1})
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0xFE, 1)


# ============================================================================
# === 6.4 设备层与版本 ===
# ============================================================================


def _device_entity_sub_keys(
    hass: HomeAssistant, device: dict[str, Any]
) -> tuple[str, dict[str, set[str]]]:
    """
    取设备注册表中 (lifesmart, agt, me) 对应的唯一设备条目，
    返回 (device_id, {实体 domain: sub_key 集合})。

    sub_key 由 unique_id 反查：候选为 2.2.1 全部 IO 名，按生产公式
    generate_unique_id(devtype, agt, me, sub_key) 匹配；匹配不到的实体判失败。
    """
    device_registry = dr.async_get(hass)
    identifier = (DOMAIN, device["agt"], device["me"])
    matched_devices = [
        entry
        for entry in device_registry.devices.values()
        if identifier in entry.identifiers
    ]
    assert len(matched_devices) == 1, f"{identifier} 应恰有一个设备条目"
    device_id = matched_devices[0].id

    candidate_keys = {
        sub_key
        for switch_keys, light_keys in SPEC_IOS_2_2_1.values()
        for sub_key in (*switch_keys, *light_keys)
    }
    unique_id_to_key = {
        _unique_id(device, sub_key): sub_key for sub_key in candidate_keys
    }

    by_domain: dict[str, set[str]] = {}
    for entity_entry in er.async_entries_for_device(er.async_get(hass), device_id):
        assert (
            entity_entry.unique_id in unique_id_to_key
        ), f"{entity_entry.entity_id} 的 unique_id 不对应任何 2.2.1 IO"
        by_domain.setdefault(entity_entry.domain, set()).add(
            unique_id_to_key[entity_entry.unique_id]
        )
    return device_id, by_domain


# G2：17 台装载设备的设备注册表 model。I16 后 model 取 resolver 解析结果：
# 16 个型号工厂无 fullCls（非版本化或解析到根级），model 等于 devtype；
# 既有工厂 create_switch_if3 带 fullCls「SL_SW_IF3_V2」（既有真实设备数据，不删），
# 解析到 V2 版本配置，model 为「SL_SW_IF3_V2」（计划 5.2 第 3 条）。
EXPECTED_MODEL_2_2_1 = {
    devtype: ("SL_SW_IF3_V2" if devtype == "SL_SW_IF3" else devtype)
    for devtype in ALL_DEVTYPES_2_2_1
}


class TestSwitchDeviceLevel2_2_1:
    """17 个型号各一台：实体集合与设备归属。"""

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_1)
    async def test_g1_entity_sets_match_spec_ios(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
    ):
        """G1 switch 实体恰为其 L 口、light 实体恰为其 dark*/bright*。〔基线〕IO idx 列。"""
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        switch_keys, light_keys = SPEC_IOS_2_2_1[devtype]

        _, by_domain = _device_entity_sub_keys(hass, device)

        assert by_domain == {
            SWITCH_DOMAIN: set(switch_keys),
            LIGHT_DOMAIN: set(light_keys),
        }

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_1)
    async def test_g2_entities_share_one_device_with_model(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1: ConfigEntry,
        mock_switch_devices_2_2_1: list,
        devtype: str,
    ):
        """G2 同一型号的 switch 与 light 实体属同一设备 (lifesmart, agt, me)；
        该设备注册表条目只有一个，model 见 EXPECTED_MODEL_2_2_1。

        〔推论〕core/entity.py:389–390、I16。
        """
        device = _find_device(mock_switch_devices_2_2_1, devtype)
        switch_keys, light_keys = SPEC_IOS_2_2_1[devtype]
        entity_registry = er.async_get(hass)

        device_id, _ = _device_entity_sub_keys(hass, device)
        for domain, sub_keys in (
            (SWITCH_DOMAIN, switch_keys),
            (LIGHT_DOMAIN, light_keys),
        ):
            for sub_key in sub_keys:
                entry = entity_registry.async_get(
                    _entity_id(hass, domain, device, sub_key)
                )
                assert entry is not None
                assert entry.device_id == device_id, f"{domain}.{sub_key} 应属同一设备"

        device_entry = dr.async_get(hass).async_get(device_id)
        assert device_entry is not None
        assert device_entry.model == EXPECTED_MODEL_2_2_1[devtype]

    @pytest.mark.parametrize("sub_key", ["dark", "bright"])
    def test_g4_sl_sw_rc1_indicator_has_no_range(self, sub_key: str):
        """G4 SL_SW_RC1 dark/bright 归子表 D（RGB 模式，F 用例已覆盖），
        io_config 无 range。〔基线〕raw:532；RC13。"""
        io_config = DEVICE_SPECS_DATA["SL_SW_RC1"]["platforms"]["light"]["io_configs"][
            sub_key
        ]

        assert "range" not in io_config
        assert io_config["has_color"] is True


def _variant_of(device: dict[str, Any]) -> str:
    """版本变体名：无 fullCls 为 base，否则取 fullCls 的 `_Vn` 后缀。"""
    full_cls = device.get("fullCls")
    if full_cls is None:
        return "base"
    return full_cls.rsplit("_", 1)[1]


class TestSwitchIFVersions2_2_1:
    """SL_SW_IF3/IF2/IF1 的基础码与 V2/V3/V4（PM「加 version_modes」）。"""

    async def test_g3a_variant_entities_and_unique_ids(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1_versions: ConfigEntry,
        mock_switch_if_version_devices_2_2_1: list,
    ):
        """G3a 12 台变体：每台 switch/light 的 sub_key 集合与 base 变体相同；
        每个实体 unique_id == generate_unique_id(码, agt, me, sub_key)（与 fullCls 无关）。

        〔推论〕ADR-0005、ADR-0004（IO 同表）。
        """
        assert len(mock_switch_if_version_devices_2_2_1) == 12

        sub_keys_by_code: dict[str, dict[str, dict[str, set[str]]]] = {}
        for device in mock_switch_if_version_devices_2_2_1:
            devtype = device["devtype"]
            switch_keys, light_keys = SPEC_IOS_2_2_1[devtype]

            _, by_domain = _device_entity_sub_keys(hass, device)
            assert by_domain == {
                SWITCH_DOMAIN: set(switch_keys),
                LIGHT_DOMAIN: set(light_keys),
            }, f"{device['me']} 的实体集合"

            entity_registry = er.async_get(hass)
            for domain, sub_keys in (
                (SWITCH_DOMAIN, switch_keys),
                (LIGHT_DOMAIN, light_keys),
            ):
                for sub_key in sub_keys:
                    entry = entity_registry.async_get(
                        _entity_id(hass, domain, device, sub_key)
                    )
                    assert entry is not None
                    assert entry.unique_id == generate_unique_id(
                        devtype, device["agt"], device["me"], sub_key
                    )

            sub_keys_by_code.setdefault(devtype, {})[_variant_of(device)] = by_domain

        assert set(sub_keys_by_code) == set(VERSIONED_CODES)
        for devtype, variants in sub_keys_by_code.items():
            assert set(variants) == {"base", *VERSIONS}
            for variant in VERSIONS:
                assert variants[variant] == variants["base"], f"{devtype} {variant}"

    async def test_g3b_variant_device_registry_model(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_1_versions: ConfigEntry,
        mock_switch_if_version_devices_2_2_1: list,
    ):
        """G3b 设备注册表 model：base 为「<码>」，V2/V3/V4 为「<码>_V2/_V3/_V4」；
        switch 与 light 实体的 device_info model 相同。

        〔PM〕「model 随之变化，测试验证」；I16。
        """
        for device in mock_switch_if_version_devices_2_2_1:
            devtype = device["devtype"]
            variant = _variant_of(device)
            expected_model = devtype if variant == "base" else f"{devtype}_{variant}"
            switch_keys, light_keys = SPEC_IOS_2_2_1[devtype]

            device_id, _ = _device_entity_sub_keys(hass, device)
            device_entry = dr.async_get(hass).async_get(device_id)
            assert device_entry is not None
            assert device_entry.model == expected_model, device["me"]

            switch_entity = _entity_object(
                hass,
                SWITCH_DOMAIN,
                _entity_id(hass, SWITCH_DOMAIN, device, switch_keys[0]),
            )
            light_entity = _entity_object(
                hass,
                LIGHT_DOMAIN,
                _entity_id(hass, LIGHT_DOMAIN, device, light_keys[0]),
            )
            assert switch_entity.device_info["model"] == expected_model
            assert light_entity.device_info["model"] == expected_model

    @pytest.mark.parametrize("devtype", VERSIONED_CODES)
    def test_g3c_resolver_base_fallback_and_versions(self, devtype: str):
        """G3c resolver 解析（无 hass），设备取工厂深拷贝只改 fullCls：
        删 fullCls、fullCls=<码>、<码>_V1、<码>_V5 → 基础码（device_mode None，
        name 为基础码名称，model「<码>」）；<码>_V2/_V3/_V4 → 对应版本
        （device_mode、name、model「<码>_Vn」）；所有情况 platforms 相同。

        名称〔基线〕raw:4484–4513（R1）；回退〔推论〕I14；V4〔推论〕I15；model〔PM〕。
        """
        resolver = get_device_resolver()
        factory_device = GEN2_DEVICE_FACTORIES[devtype]()

        def _resolve(full_cls: str | None):
            device = copy.deepcopy(factory_device)
            device.pop("fullCls", None)
            if full_cls is not None:
                device["fullCls"] = full_cls
            result = resolver.resolve_device_config(device)
            assert result.success, f"{full_cls}: {result.error_message}"
            return result.device_config

        base_config = _resolve(None)
        assert base_config.device_mode is None
        assert base_config.name == SPEC_VERSION_NAMES[devtype]["base"]
        assert base_config.model == devtype

        for full_cls in (devtype, f"{devtype}_V1", f"{devtype}_V5"):
            config = _resolve(full_cls)
            assert config.device_mode is None, full_cls
            assert config.name == SPEC_VERSION_NAMES[devtype]["base"], full_cls
            assert config.model == devtype, full_cls
            assert config.platforms == base_config.platforms, full_cls

        for version in VERSIONS:
            config = _resolve(f"{devtype}_{version}")
            assert config.device_mode == version
            assert config.name == SPEC_VERSION_NAMES[devtype][version]
            assert config.model == f"{devtype}_{version}"
            assert config.platforms == base_config.platforms, version

    def test_g3d_dm1_falls_back_to_v1_and_version_model(self):
        """G3d SL_SW_DM1（"default_version": "V1"）兜底：无版本证据与未登记的
        SL_SW_DM1_V3 都回到动态调光开关（V1）的 IO 表，model 为 SL_SW_DM1、没有
        device_mode；V1/V2 解析到对应版本，model 为「SL_SW_DM1_V1」「SL_SW_DM1_V2」。

        兜底依 PM 2026-12-22（对全部型号生效，取代 r4 裁决 3D 的严格报错）；IO 表与
        不带版本的名称〔基线〕PDF p14、p78；model〔PM〕Q3「通用生效」，值由
        preprocessor 推导为 `<devtype>_<Vn>`（PM「版本模式改差异覆盖」，plan-a1 §3.1）。
        此处用最小输入（同 test_strict_version_resolution.py）。
        """
        resolver = get_device_resolver()
        v1_config = resolver.resolve_device_config(
            {"devtype": "SL_SW_DM1", "fullCls": "SL_SW_DM1_V1", "data": {}}
        ).device_config

        for extra in ({}, {"fullCls": "SL_SW_DM1_V3"}):
            fallback = resolver.resolve_device_config(
                {"devtype": "SL_SW_DM1", "data": {}, **extra}
            )
            assert fallback.success, fallback.error_message
            assert fallback.device_config.device_mode is None
            assert fallback.device_config.model == "SL_SW_DM1"
            assert fallback.device_config.platforms == v1_config.platforms

        for version in ("V1", "V2"):
            result = resolver.resolve_device_config(
                {"devtype": "SL_SW_DM1", "fullCls": f"SL_SW_DM1_{version}", "data": {}}
            )
            assert result.success, result.error_message
            assert result.device_config.device_mode == version
            assert result.device_config.model == f"SL_SW_DM1_{version}"

    @pytest.mark.parametrize("devtype", VERSIONED_CODES)
    def test_g3e_version_platforms_equal_root(self, devtype: str):
        """G3e DEVICE_SPECS 中三码按差异覆盖书写：没有 versioned 标志，
        version_required 为假（基础码可单独解析），每个版本项只有 name（差异为空，
        即每个版本解析后的 platforms 等于根级）。

        〔PM〕「版本模式改差异覆盖」；〔推论〕ADR-0004（IO 同表）。
        """
        spec = DEVICE_SPECS_DATA[devtype]

        assert "versioned" not in spec
        assert spec["version_required"] is False
        assert set(spec["version_modes"]) == set(VERSIONS)
        for version in VERSIONS:
            assert spec["version_modes"][version] == {
                "name": SPEC_VERSION_NAMES[devtype][version]
            }

    @pytest.mark.parametrize("devtype", VERSIONED_CODES)
    def test_g3f_versioned_device_registration(self, devtype: str):
        """G3f 版本登记：is_versioned_device 为 True；V2/V3/V4 的 description 为
        附录 3.1 名称；validate_device_mapping()["valid"] 为 True。

        〔PM〕「三码加入 VERSIONED_DEVICE_TYPES」；名称〔基线〕raw:4487–4513（R1）。
        """
        assert is_versioned_device(devtype) is True
        for version in VERSIONS:
            info = get_versioned_device_info(devtype, version)
            assert info is not None, version
            assert info["description"] == SPEC_VERSION_NAMES[devtype][version]
        assert validate_device_mapping()["valid"] is True
