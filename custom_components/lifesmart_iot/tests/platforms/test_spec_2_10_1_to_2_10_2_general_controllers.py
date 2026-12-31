"""
规格基线 2.10.1、2.10.2 通用控制器逐 IO 测试（SL_P、SL_JEMA 的三种工作模式）。

依据：规格基线 PDF v2.32 p62（2.10.1 的工作模式 Note 与 SL_P 的 P2 至 P7）、p63
（P5 至 P7 的状态触发说明与 2.10.2 的 P2 至 P4）、p64（2.10.2 的 Note 与 SL_JEMA 的
P5 至 P10）、p65（P2 至 P4 的模式含义与 P8 至 P10 不受工作模式影响）、附录 3.1（p82
只列 SL_P 通用控制器，没有 SL_JEMA，设备名取 2.10.2 小节标题「通用控制器(HA)」）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B11 命名工厂（经 setup_integration_controllers_2_10_to_2_12 装载 10 台设备，
  本文件取其中 6 台通用控制器：SL_P 与 SL_JEMA 的自由、窗帘、开关模式各一台，共 29
  个 IO 实体，另有每台 6 个 P1 配置实体）；
- 〔基线〕p62-p65 P1 是 RW 的配置位段；工作模式位变化后重载条目、更换实体〔配置〕；
- 〔基线〕p62、p63 的 P2、P3、P4 为 Ctrl1 至 Ctrl3，RW，没有工作模式限制（只有 P5 至 P7
  写明仅自由模式有效），自由模式也出这 3 个 switch；
- 〔配置〕SL_P 与 SL_JEMA 的 P1 不出 sensor 实体，拆成配置实体；
- 〔基线〕SL_JEMA 的 P8、P9、P10 是独立的 HA 开关端口，不受 P1 工作模式影响（p65），
  自由、窗帘、开关三种模式都出这 3 个 switch；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.cover import (
    DOMAIN as COVER_DOMAIN,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
    CoverDeviceClass,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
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
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceNotSupported,
    ServiceValidationError,
)
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from custom_components.lifesmart_iot.core.platform.platform_detection import (
    get_device_platform_mapping,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
    patched_hub_setup,
)

# ============================================================================
# === 规格基线 2.10.1、2.10.2 参数表 ===
# ============================================================================

# 6 台通用控制器的 me（B11 命名工厂）。
SP_FREE = "controller_sl_p_free"
SP_COVER = "controller_sl_p_cover"
SP_SWITCH = "controller_sl_p_switch"
SJ_FREE = "controller_sl_jema_free"
SJ_COVER = "controller_sl_jema_cover"
SJ_SWITCH = "controller_sl_jema_switch"
CONTROLLERS = [SP_FREE, SP_COVER, SP_SWITCH, SJ_FREE, SJ_COVER, SJ_SWITCH]
CONTROLLER_IDS = [
    "sp-free",
    "sp-cover",
    "sp-switch",
    "sj-free",
    "sj-cover",
    "sj-switch",
]

DEVTYPES = ["SL_P", "SL_JEMA"]
DEVTYPE_IDS = ["sl-p", "sl-jema"]

# 规格基线下发命令字面值。〔基线〕p63 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# 窗帘模式的 P2、P3、P4 含义见 2.3 窗帘控制系列。
TYPE_ON = 0x81
TYPE_OFF = 0x80

# 工作模式 = (P1.val >>> 24) & 0xe。〔基线〕p62 0 自由、2 二线窗帘、4 三线窗帘、6 直流
# 电机、8 三路开关、10 三路开关（自复位）；bit0 为点动与保持，bit31 为可由软件设置。
# (P1 val, 期望模式)
MODE_CASES = [
    (0, "free_mode"),
    (1 << 24, "free_mode"),
    (1 << 31, "free_mode"),
    ((1 << 31) | (1 << 24), "free_mode"),
    (2 << 24, "cover_mode"),
    (4 << 24, "cover_mode"),
    ((4 << 24) | (1 << 24), "cover_mode"),
    (6 << 24, "cover_mode"),
    (8 << 24, "switch_mode"),
    (10 << 24, "switch_mode"),
    (12 << 24, "reserved_mode"),
    (14 << 24, "reserved_mode"),
]
MODE_IDS = [
    "free-0",
    "free-bit0-point",
    "free-bit31",
    "free-bit31-bit0",
    "two-wire-curtain",
    "three-wire-curtain",
    "three-wire-curtain-point",
    "dc-motor-mode-6",
    "three-way-switch",
    "three-way-switch-self-reset",
    "undocumented-12",
    "undocumented-14",
]
# P1.val 不是数字时读不出工作模式，解析报错。〔配置〕
UNMATCHED_DATA: list[dict[str, Any]] = [{"P1": {"val": "x"}}]
UNMATCHED_IDS = ["non-numeric-p1"]

# P1 拆出的配置实体 (domain, 实体键)，每台控制器都有。〔基线〕p62 位段定义。
CONFIG_ENTITIES: list[tuple[str, str]] = [
    ("select", "P1_work_mode"),
    ("select", "P1_switch_action"),
    (SWITCH_DOMAIN, "P1_auto_off_1"),
    (SWITCH_DOMAIN, "P1_auto_off_2"),
    (SWITCH_DOMAIN, "P1_auto_off_3"),
    ("number", "P1_auto_off_delay"),
]


def _with_config(mapping: dict[str, set[str]]) -> dict[str, set[str]]:
    """IO 平台映射加上 P1 配置实体。"""
    merged = {platform: set(ios) for platform, ios in mapping.items()}
    for domain, key in CONFIG_ENTITIES:
        merged.setdefault(domain, set()).add(key)
    return merged


# 每台控制器的 IO 平台与集合（不含 P1 配置实体）。〔基线〕p62-p65 P2
# 至 P10 的含义；平台归属与缺口〔配置〕。
EXPECTED_MAPPING: dict[str, dict[str, set[str]]] = {
    SP_FREE: {"binary_sensor": {"P5", "P6", "P7"}, "switch": {"P2", "P3", "P4"}},
    SP_COVER: {"cover": {"P2", "P3", "P4"}},
    SP_SWITCH: {"switch": {"P2", "P3", "P4"}},
    SJ_FREE: {
        "binary_sensor": {"P5", "P6", "P7"},
        "switch": {"P2", "P3", "P4", "P8", "P9", "P10"},
    },
    SJ_COVER: {"cover": {"P2", "P3", "P4"}, "switch": {"P8", "P9", "P10"}},
    SJ_SWITCH: {"switch": {"P2", "P3", "P4", "P8", "P9", "P10"}},
}

# 全部 29 个实体 (me, domain, IO 键, 工厂初始状态)。〔基线〕IO idx 列；cover 只有 P2 一个
# 实体（P3、P4 为其关闭与停止的下发口），平台归属〔配置〕。
ENTITIES: list[tuple[str, str, str, str]] = [
    (SP_FREE, BINARY_SENSOR_DOMAIN, "P5", STATE_OFF),
    (SP_FREE, BINARY_SENSOR_DOMAIN, "P6", STATE_ON),
    (SP_FREE, BINARY_SENSOR_DOMAIN, "P7", STATE_OFF),
    (SP_FREE, SWITCH_DOMAIN, "P2", STATE_ON),
    (SP_FREE, SWITCH_DOMAIN, "P3", STATE_OFF),
    (SP_FREE, SWITCH_DOMAIN, "P4", STATE_ON),
    (SP_COVER, COVER_DOMAIN, "P2", STATE_UNKNOWN),
    (SP_SWITCH, SWITCH_DOMAIN, "P2", STATE_ON),
    (SP_SWITCH, SWITCH_DOMAIN, "P3", STATE_OFF),
    (SP_SWITCH, SWITCH_DOMAIN, "P4", STATE_ON),
    (SJ_FREE, BINARY_SENSOR_DOMAIN, "P5", STATE_OFF),
    (SJ_FREE, BINARY_SENSOR_DOMAIN, "P6", STATE_ON),
    (SJ_FREE, BINARY_SENSOR_DOMAIN, "P7", STATE_OFF),
    (SJ_FREE, SWITCH_DOMAIN, "P2", STATE_ON),
    (SJ_FREE, SWITCH_DOMAIN, "P3", STATE_OFF),
    (SJ_FREE, SWITCH_DOMAIN, "P4", STATE_ON),
    (SJ_FREE, SWITCH_DOMAIN, "P8", STATE_ON),
    (SJ_FREE, SWITCH_DOMAIN, "P9", STATE_OFF),
    (SJ_FREE, SWITCH_DOMAIN, "P10", STATE_ON),
    (SJ_COVER, COVER_DOMAIN, "P2", STATE_UNKNOWN),
    (SJ_COVER, SWITCH_DOMAIN, "P8", STATE_ON),
    (SJ_COVER, SWITCH_DOMAIN, "P9", STATE_OFF),
    (SJ_COVER, SWITCH_DOMAIN, "P10", STATE_ON),
    (SJ_SWITCH, SWITCH_DOMAIN, "P2", STATE_ON),
    (SJ_SWITCH, SWITCH_DOMAIN, "P3", STATE_OFF),
    (SJ_SWITCH, SWITCH_DOMAIN, "P4", STATE_ON),
    (SJ_SWITCH, SWITCH_DOMAIN, "P8", STATE_ON),
    (SJ_SWITCH, SWITCH_DOMAIN, "P9", STATE_OFF),
    (SJ_SWITCH, SWITCH_DOMAIN, "P10", STATE_ON),
]


def _case_id(me: str, io_key: str) -> str:
    """用例 id：控制器简称加小写 IO 键。"""
    return f"{me.removeprefix('controller_').replace('_', '-')}-{io_key.lower()}"


ENTITY_IDS = [_case_id(me, io_key) for me, _, io_key, _ in ENTITIES]
BINARY_CASES = [
    (me, io_key, initial)
    for me, domain, io_key, initial in ENTITIES
    if domain == BINARY_SENSOR_DOMAIN
]
BINARY_IDS = [_case_id(me, io_key) for me, io_key, _ in BINARY_CASES]
BINARY_PAIRS = [(me, io_key) for me, io_key, _ in BINARY_CASES]
SWITCH_CASES = [
    (me, io_key, initial)
    for me, domain, io_key, initial in ENTITIES
    if domain == SWITCH_DOMAIN
]
SWITCH_IDS = [_case_id(me, io_key) for me, io_key, _ in SWITCH_CASES]
SWITCH_PAIRS = [(me, io_key) for me, io_key, _ in SWITCH_CASES]
ENTITY_KEYS = [(me, domain, io_key) for me, domain, io_key, _ in ENTITIES]
COVERS = [SP_COVER, SJ_COVER]
COVER_IDS = ["sp-cover", "sj-cover"]

# 与初始状态相反的 IO 数据与期望状态：每条用例都观察到一次变化。
FLIP = {
    STATE_ON: ({"type": TYPE_OFF, "val": 0}, STATE_OFF),
    STATE_OFF: ({"type": TYPE_ON, "val": 1}, STATE_ON),
}
# type 奇偶决定状态，与 val 无关。〔基线〕p62 type%2==1 打开或有状态触发，type%2==0
# 关闭或无触发。(type, val, 期望状态)
PARITY_CASES = [
    (TYPE_ON, 1, STATE_ON),
    (TYPE_OFF, 0, STATE_OFF),
    (1, 0, STATE_ON),
    (0, 1, STATE_OFF),
]
PARITY_IDS = ["type-0x81", "type-0x80", "odd-val-0", "even-val-1"]

# 缺设备期间发送的推送数据与期望状态。〔配置〕entity.py 的 _handle_push 先置可用
# 再更新；cover 的 P2 运行即 opening。
PUSH_ON = {"type": TYPE_ON, "val": 1}
AVAIL_PUSH_STATE = {
    BINARY_SENSOR_DOMAIN: STATE_ON,
    SWITCH_DOMAIN: STATE_ON,
    COVER_DOMAIN: CoverState.OPENING,
}


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], me: str) -> dict[str, Any]:
    """按 me 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["me"] == me]
    assert len(matched) == 1, f"设备列表中应恰有一台 {me}"
    return matched[0]


def _unique_id(device: dict[str, Any], io_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], io_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, io_key)
    )
    assert entity_id is not None, f"{device['me']} 的 {domain}.{io_key} 应已注册"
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
    io_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（按 IO 的 unique_id 拼信号名）。"""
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


def _set_ios(me: str, io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中目标设备的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, me)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

    return _mutate


def _drop_ios(me: str, io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, me)["data"]
        for io_key in io_keys:
            del data[io_key]

    return _mutate


def _drop_device(me: str):
    """返回 mutate 函数：从新表中去掉目标设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["me"] != me]

    return _mutate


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


def _assert_commands(
    mock_client: AsyncMock,
    device: dict[str, Any],
    expected: list[tuple[str, int, int]],
) -> None:
    """断言按顺序下发恰好 expected 列出的单命令 (IO 键, type, val)，每个 val 为
    int；多命令接口未被调用。"""
    sent = mock_client.async_send_single_command.await_args_list
    assert sent == [
        call(device["agt"], device["me"], io_key, cmd_type, val)
        for io_key, cmd_type, val in expected
    ]
    for item in sent:
        assert type(item.args[4]) is int, f"下发 val 应为 int，实际为 {item.args[4]!r}"
    mock_client.async_send_multi_command.assert_not_called()


async def _service_call(
    hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any
) -> None:
    """调用实体服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


@pytest.fixture
def devices(mock_controller_devices_2_10_to_2_12: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 10 台设备（夹具对象），本文件取其中 6 台通用控制器。"""
    return mock_controller_devices_2_10_to_2_12


@pytest.fixture
def entry(setup_integration_controllers_2_10_to_2_12: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_controllers_2_10_to_2_12


# ============================================================================
# === 动态工作模式（P1）：解析器与平台映射 ===
# ============================================================================


class TestDynamicMode:
    """P1 的 (val >>> 24) & 0xe 决定工作模式；SL_P 与 SL_JEMA 共用同一组条件。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(("p1_val", "expected_mode"), MODE_CASES, ids=MODE_IDS)
    def test_m1_mode_follows_p1_bits(
        self, devtype: str, p1_val: int, expected_mode: str
    ):
        """M1 P1.val 的 (val >>> 24) & 0xe 为 0 → free_mode（bit0 点动与 bit31 不影
        响），2、4、6 → cover_mode，8、10 → switch_mode。

        〔基线〕p62-p64 工作模式 0 自由、2 二线窗帘、4 三线窗帘、6 直流电机、8 三路开关、
        10 三路开关（自复位）；p63 直流电机按窗帘处理；模式名〔配置〕。
        """
        device = {"devtype": devtype, "data": {"P1": {"val": p1_val}}}

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode == expected_mode

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize("data", UNMATCHED_DATA, ids=UNMATCHED_IDS)
    def test_m2_unmatched_p1_is_resolver_error(
        self, devtype: str, data: dict[str, Any]
    ):
        """M2 P1.val 不是数字 → 没有匹配的动态模式，解析失败。

        〔配置〕读不出工作模式时不猜。
        """
        device = {"devtype": devtype, "data": data}

        result = get_device_resolver().resolve_device_config(device)

        assert not result.success
        assert result.device_config is None
        assert result.error_message == (
            f"No matching strict dynamic mode for device {devtype}"
        )

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    def test_m2b_missing_p1_resolves_to_free_mode(self, devtype: str):
        """M2b 缺 P1 → free_mode。

        PDF 没有定义缺 P1；main 把缺失当 0，仍建 P5 至 P7，沿用以保住老用户实体
        （PM 2026-12-22 要求拿不到判据时兜底，取代此前的解析失败）。
        """
        result = get_device_resolver().resolve_device_config(
            {"devtype": devtype, "data": {}}
        )

        assert result.success, result.error_message
        assert result.device_config.device_mode == "free_mode"

    @pytest.mark.parametrize(
        ("me", "expected"), list(EXPECTED_MAPPING.items()), ids=CONTROLLER_IDS
    )
    def test_m3_platform_mapping_per_mode(
        self, devices: list[dict[str, Any]], me: str, expected: dict[str, set[str]]
    ):
        """M3 每台控制器的平台映射恰为 EXPECTED_MAPPING：自由模式有 binary_sensor
        P5 至 P7 与 switch P2 至 P4，窗帘模式有 cover P2 至 P4，开关模式有 switch P2 至
        P4（SL_JEMA 在三种模式都另有 switch P8 至 P10）；任何模式都有 P1 配置实体，
        没有 sensor P1。

        〔基线〕p62-p65，p65 P8 至 P10 不受工作模式影响；〔配置〕P1 不出 sensor。
        """
        mapping = get_device_platform_mapping(_find_device(devices, me))

        assert {
            platform: set(ios) for platform, ios in mapping.items()
        } == _with_config(expected)
        assert SENSOR_DOMAIN not in mapping


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestDeviceLevel:
    """6 台控制器：实体注册表集合、设备注册表条目。"""

    @pytest.mark.parametrize("me", CONTROLLERS, ids=CONTROLLER_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """G1 实体注册表集合恰为 ENTITIES 中该控制器的实体，不多不少；P1 没有 sensor
        实体。

        〔基线〕p62-p65 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, me)
        expected = {
            (domain, _unique_id(device, io_key))
            for owner, domain, io_key, _ in ENTITIES
            if owner == me
        } | {(domain, _unique_id(device, key)) for domain, key in CONFIG_ENTITIES}

        assert _registry_entities(hass, device) == expected
        assert (
            er.async_get(hass).async_get_entity_id(
                SENSOR_DOMAIN, DOMAIN, _unique_id(device, "P1")
            )
            is None
        )

    async def test_g2_total_entity_count(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G2 6 台控制器共 65 个实体：29 个 IO 实体，加每台 6 个 P1 配置实体。
        SL_P 10 个 IO 实体（6 + 1 + 3），SL_JEMA 19 个（9 + 4 + 6）。

        〔基线〕p65 SL_JEMA 的 P8 至 P10 在三种模式都出 switch。
        """
        total = sum(
            len(_registry_entities(hass, _find_device(devices, me)))
            for me in CONTROLLERS
        )

        assert total == 65
        assert len(ENTITIES) == 29

    @pytest.mark.parametrize("me", CONTROLLERS, ids=CONTROLLER_IDS)
    async def test_g3_device_registry_model_and_name(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """G3 装载设备无 fullCls，设备注册表 model 为 devtype，name 为设备名。

        〔推论〕model 取 devtype；name 取工厂设备名。
        """
        device = _find_device(devices, me)
        device_entry = _device_entry(hass, device)

        assert "fullCls" not in device
        assert device_entry.model == device["devtype"]
        assert device_entry.name == device["name"]


# ============================================================================
# === 自由模式：binary_sensor P5、P6、P7 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestFreeBinarySensors:
    """P5 至 P7：type 为奇数表示有状态触发，为偶数表示没有，与 val 无关。"""

    @pytest.mark.parametrize(("me", "io_key", "initial"), BINARY_CASES, ids=BINARY_IDS)
    async def test_b1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        initial: str,
    ):
        """B1 实体描述：key 为 IO 键、没有 device_class、处理器 type_bit_0_switch；
        初始为工厂 type 的奇偶（P6 触发 → on，P5、P7 → off）。

        〔基线〕p62 type%2==1 表示有状态触发；p63 可接烟感、气感、红外栅栏、火焰等干
        触点，含义由所接设备决定，不设 device_class；处理器〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class is None
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert state.state == initial
        assert "device_class" not in state.attributes

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"), PARITY_CASES, ids=PARITY_IDS
    )
    @pytest.mark.parametrize(("me", "io_key"), BINARY_PAIRS, ids=BINARY_IDS)
    async def test_b2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        io_type: int,
        val: int,
        expected: str,
    ):
        """B2 逐实体信号 {type, val}：type 为奇数 → on，为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p62
        type%2==1 表示有状态触发，type%2==0 表示没有。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, io_key, {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, io_key, {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("me", "io_key", "initial"), BINARY_CASES, ids=BINARY_IDS)
    async def test_b3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        initial: str,
    ):
        """B3 全局刷新：hub 整表替换，IO 翻转为与初始相反的状态；去掉该 IO → unknown
        （不是 unavailable）；换回原表 → 回到初始状态。装载时交给 hub 的设备列表
        （夹具对象）不变。

        〔基线〕p62 type%2==1 表示有状态触发；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        flipped_io, flipped_state = FLIP[initial]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {io_key: flipped_io})
        )
        assert _state(hass, entity_id).state == flipped_state
        assert device["data"][io_key] != flipped_io
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial


# ============================================================================
# === 窗帘模式：cover P2（P2 打开、P3 关闭、P4 停止） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestCoverMode:
    """窗帘模式只有 cover.P2 一个实体：无位置反馈，乐观状态，状态由 P2、P3 的运行推断。"""

    @pytest.mark.parametrize("me", COVERS, ids=COVER_IDS)
    async def test_c1_capabilities_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """C1 属性：窗帘类、assumed_state 为真、特性恰为 OPEN|CLOSE|STOP（没有
        SET_POSITION），没有位置属性；初始 P2、P3 都静止且从未运行 → unknown。

        〔基线〕p63 P2 打开、P3 关闭、P4 停止窗帘，参见 2.3 窗帘控制系列；窗帘类与乐观
        状态〔配置〕。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, _find_device(devices, me), "P2")
        state = _state(hass, entity_id)

        assert state.state == STATE_UNKNOWN
        assert state.attributes.get("device_class") == CoverDeviceClass.CURTAIN
        assert state.attributes.get(ATTR_ASSUMED_STATE) is True
        assert state.attributes.get(ATTR_SUPPORTED_FEATURES) == (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        )
        assert "current_position" not in state.attributes

    @pytest.mark.parametrize("me", COVERS, ids=COVER_IDS)
    async def test_c2_entity_update_infers_state_from_p2_and_p3(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """C2 逐实体信号：P2 运行（type 0x81）→ opening，P2 停止 → open；P3 运行 →
        closing，P3 停止 → closed。

        〔推论〕停止后按最后一次运行方向判断是否关闭；〔配置〕P2、P3 的 type 奇偶表示
        运行与否（p63 引用 2.3 的窗帘控制含义）。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, "P2")
        moving = {"type": TYPE_ON, "val": 1}
        idle = {"type": TYPE_OFF, "val": 0}

        await _push_entity_update(hass, device, "P2", moving)
        assert _state(hass, entity_id).state == CoverState.OPENING
        await _push_entity_update(hass, device, "P2", idle)
        assert _state(hass, entity_id).state == CoverState.OPEN
        await _push_entity_update(hass, device, "P3", moving)
        assert _state(hass, entity_id).state == CoverState.CLOSING
        await _push_entity_update(hass, device, "P3", idle)

        assert _state(hass, entity_id).state == CoverState.CLOSED

    @pytest.mark.parametrize(
        ("io_key", "expected", "restored"),
        [
            ("P2", CoverState.OPENING, CoverState.OPEN),
            ("P3", CoverState.CLOSING, CoverState.CLOSED),
        ],
        ids=["p2-moving-opening", "p3-moving-closing"],
    )
    @pytest.mark.parametrize("me", COVERS, ids=COVER_IDS)
    async def test_c3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        expected: str,
        restored: str,
    ):
        """C3 全局刷新：hub 整表替换，P2 运行 → opening，P3 运行 → closing；去掉 P2、
        P3、P4 → unknown（不是 unavailable）；换回原表（P2、P3 静止）→ 按最后一次运行
        方向判断：打开过为 open，关闭过为 closed。装载时交给 hub 的设备列表（夹具
        对象）不变（P2、P3 仍静止）。

        〔推论〕停止后按最后一次运行方向判断；〔配置〕缺 IO 为未知，实体保持可用。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, "P2")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {io_key: {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == expected
        assert device["data"][io_key] == {"type": TYPE_OFF, "val": 0}
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, ("P2", "P3", "P4"))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == restored

    @pytest.mark.parametrize(
        ("service", "io_key", "expected"),
        [
            (SERVICE_OPEN_COVER, "P2", CoverState.OPENING),
            (SERVICE_CLOSE_COVER, "P3", CoverState.CLOSING),
            (SERVICE_STOP_COVER, "P4", STATE_UNKNOWN),
        ],
        ids=["open-p2", "close-p3", "stop-p4"],
    )
    @pytest.mark.parametrize("me", COVERS, ids=COVER_IDS)
    async def test_c4_commands_target_p2_p3_p4(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        service: str,
        io_key: str,
        expected: str,
    ):
        """C4 cover.open_cover 下发 (P2, 0x81, 1)，close_cover 下发 (P3, 0x81, 1)，
        stop_cover 下发 (P4, 0x81, 1)，各恰一条单命令，val 为 int；成功后状态为
        opening、closing，停止从未运行的窗帘保持 unknown。

        〔基线〕p63 P2 表示打开窗帘、P3 关闭窗帘、P4 停止窗帘，下发含义见 2.3；
        type=0x81,val=1 取设备配置〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, "P2")

        await _service_call(hass, COVER_DOMAIN, service, entity_id)

        _assert_commands(mock_client, device, [(io_key, TYPE_ON, 1)])
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize("me", COVERS, ids=COVER_IDS)
    async def test_c5_set_position_is_not_supported(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
    ):
        """C5 cover.set_cover_position 抛 ServiceNotSupported（没有 SET_POSITION 特
        性），不下发命令，状态保持 unknown。

        〔配置〕通用控制器的窗帘没有位置反馈，也没有按百分比下发的命令。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, _find_device(devices, me), "P2")

        with pytest.raises(ServiceNotSupported):
            await _service_call(
                hass, COVER_DOMAIN, SERVICE_SET_COVER_POSITION, entity_id, position=40
            )

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        "service",
        [SERVICE_OPEN_COVER, SERVICE_CLOSE_COVER, SERVICE_STOP_COVER],
        ids=["open", "close", "stop"],
    )
    @pytest.mark.parametrize("me", COVERS, ids=COVER_IDS)
    async def test_c6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        service: str,
    ):
        """C6 下发返回非 0：open、close、stop 都抛 command_failed，状态与属性保持原值
        （unknown），不伪造乐观更新。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, _find_device(devices, me), "P2")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(hass, COVER_DOMAIN, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state == STATE_UNKNOWN
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === switch：开关模式 P2、P3、P4 与 SL_JEMA 各模式的 P8、P9、P10 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestSwitchMode:
    """P2 至 P4（自由与开关模式）与 SL_JEMA 各模式的 P8 至 P10：type 为奇数表示打开，为偶数
    表示关闭。"""

    @pytest.mark.parametrize(("me", "io_key", "initial"), SWITCH_CASES, ids=SWITCH_IDS)
    async def test_s1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        initial: str,
    ):
        """S1 实体描述：key 为 IO 键、device_class switch、处理器 type_bit_0_switch；
        命令只有 on 为 (0x81, 1)、off 为 (0x80, 0)；初始为工厂 type 的奇偶。

        〔基线〕p63 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0；设备类与处理器
        〔配置〕。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, _find_device(devices, me), io_key)
        description = _entity_object(hass, SWITCH_DOMAIN, entity_id).entity_description
        commands = description.ios[io_key].commands
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class == "switch"
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert set(commands) == {"on", "off"}
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert state.state == initial
        assert state.attributes.get("device_class") == "switch"

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"), PARITY_CASES, ids=PARITY_IDS
    )
    @pytest.mark.parametrize(("me", "io_key"), SWITCH_PAIRS, ids=SWITCH_IDS)
    async def test_s2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        io_type: int,
        val: int,
        expected: str,
    ):
        """S2 逐实体信号 {type, val}：type 为奇数 → on，为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p63
        type%2==1 表示打开，type%2==0 表示关闭。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, io_key, {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, io_key, {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("me", "io_key", "initial"), SWITCH_CASES, ids=SWITCH_IDS)
    async def test_s3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        initial: str,
    ):
        """S3 全局刷新：hub 整表替换，IO 翻转为与初始相反的状态；去掉该 IO → unknown
        （不是 unavailable）；换回原表 → 回到初始状态。装载时交给 hub 的设备列表
        （夹具对象）不变。

        〔基线〕p63 type%2==1 表示打开；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        flipped_io, flipped_state = FLIP[initial]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {io_key: flipped_io})
        )
        assert _state(hass, entity_id).state == flipped_state
        assert device["data"][io_key] != flipped_io
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial

    @pytest.mark.parametrize(("me", "io_key"), SWITCH_PAIRS, ids=SWITCH_IDS)
    async def test_s4_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        io_key: str,
    ):
        """S4 经 HA switch.turn_on：下发恰一条单命令 (IO 键, 0x81, 1)，val 为 int，成功
        后状态为 on。

        先推送 type 0x80 使状态为 off。〔基线〕p63 打开下发 type=0x81,val=1。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == STATE_OFF

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, device, [(io_key, TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(("me", "io_key"), SWITCH_PAIRS, ids=SWITCH_IDS)
    async def test_s5_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        io_key: str,
    ):
        """S5 经 HA switch.turn_off：下发恰一条单命令 (IO 键, 0x80, 0)，val 为 int，成
        功后状态为 off。

        先推送 type 0x81 使状态为 on。〔基线〕p63 关闭下发 type=0x80,val=0。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, device, [(io_key, TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    @pytest.mark.parametrize(("me", "io_key"), SWITCH_PAIRS, ids=SWITCH_IDS)
    async def test_s6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        io_key: str,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """S6 下发返回非 0：turn_on（先推送 type 0x80 为 off）与 turn_off（先推送 type
        0x81 为 on）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(hass, SWITCH_DOMAIN, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性：缺设备 → unavailable，只有刷新恢复，推送不恢复 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAvailability:
    """缺设备 → 该设备的实体 unavailable，只有刷新恢复，推送不恢复；其他控制器不受影响。"""

    @pytest.mark.parametrize(
        ("me", "domain", "io_key", "initial"), ENTITIES, ids=ENTITY_IDS
    )
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        domain: str,
        io_key: str,
        initial: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到初始状态。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        entity_id = _entity_id(hass, domain, _find_device(devices, me), io_key)

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial

    @pytest.mark.parametrize(("me", "domain", "io_key"), ENTITY_KEYS, ids=ENTITY_IDS)
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        domain: str,
        io_key: str,
    ):
        """A2 缺设备后该 IO 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新：binary_sensor
        与 switch 为 on，cover 的 P2 运行为 opening。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, domain, device, io_key)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, PUSH_ON)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        assert _state(hass, entity_id).state == AVAIL_PUSH_STATE[domain]

    async def test_a3_missing_device_does_not_affect_other_controllers(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
    ):
        """A3 去掉 SL_P 开关模式控制器：它的 3 个 switch 都 unavailable，同一 hub 的
        SL_JEMA 开关模式控制器的 6 个 switch 保持工厂状态。

        〔配置〕可用性按设备判断。
        """
        gone = _find_device(devices, SP_SWITCH)
        kept = _find_device(devices, SJ_SWITCH)

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(SP_SWITCH))

        for owner, domain, io_key, initial in ENTITIES:
            if owner == SP_SWITCH:
                entity_id = _entity_id(hass, domain, gone, io_key)
                assert _state(hass, entity_id).state == STATE_UNAVAILABLE
            elif owner == SJ_SWITCH:
                entity_id = _entity_id(hass, domain, kept, io_key)
                assert _state(hass, entity_id).state == initial


# ============================================================================
# === P1 配置位段（PDF p62-p65） ===
# ============================================================================


def _p1(device: dict[str, Any]) -> tuple[int, int]:
    """工厂数据里 P1 的 (type, val)。"""
    return device["data"]["P1"]["type"], device["data"]["P1"]["val"]


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestConfigBits:
    """每次写入只改目标位段，type 取当前上报值（PDF 未写，待真机确认）。"""

    async def test_p1_delay_keeps_mode_and_enable_bits(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """改延迟秒数（bit0-15）时模式位、点动位、使能位与 bit31 不变。"""
        device = _find_device(devices, SJ_SWITCH)
        io_type, _ = _p1(device)
        current = (1 << 31) | (8 << 24) | (1 << 24) | (0b101 << 16) | 30
        await _push_entity_update(
            hass, device, "P1", {"type": io_type, "val": current}
        )
        entity_id = _entity_id(hass, "number", device, "P1_auto_off_delay")
        assert float(_state(hass, entity_id).state) == 30

        await _service_call(hass, "number", "set_value", entity_id, value=600)

        _assert_commands(
            mock_client, device, [("P1", io_type, (current & ~0xFFFF) | 600)]
        )

    @pytest.mark.parametrize("channel", [1, 2, 3])
    async def test_p2_auto_off_bit(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        channel: int,
    ):
        """第 n 路延迟关闭使能是 bit15+n（p62 16、17、18bit）。"""
        device = _find_device(devices, SP_SWITCH)
        io_type, val = _p1(device)
        entity_id = _entity_id(
            hass, SWITCH_DOMAIN, device, f"P1_auto_off_{channel}"
        )

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client, device, [("P1", io_type, val | (1 << (15 + channel)))]
        )
        assert _state(hass, entity_id).state == STATE_ON

    async def test_p3_switch_action_bit24(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """点动或保持是 bit24（p62），SL_P 的 bit31 为 0 时也可改。"""
        device = _find_device(devices, SP_SWITCH)
        io_type, val = _p1(device)
        entity_id = _entity_id(hass, "select", device, "P1_switch_action")

        await _service_call(
            hass, "select", "select_option", entity_id, option="momentary"
        )

        _assert_commands(mock_client, device, [("P1", io_type, val | (1 << 24))])

    async def test_p4_work_mode_rejected_when_dip_only(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """SL_P 的 bit31 为 0：工作模式只由拨码决定（p62），不下发。"""
        entity_id = _entity_id(
            hass, "select", _find_device(devices, SP_SWITCH), "P1_work_mode"
        )

        with pytest.raises(ServiceValidationError) as exc_info:
            await _service_call(
                hass,
                "select",
                "select_option",
                entity_id,
                option="two_wire_curtain",
            )

        assert exc_info.value.translation_key == "setting_locked_by_device"
        mock_client.async_send_single_command.assert_not_called()

    async def test_p5_jema_work_mode_writes_bits_25_to_27(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """SL_JEMA 的 bit31 一直为 1（p64）：工作模式写 bit25-27，最高位保留。"""
        device = _find_device(devices, SJ_SWITCH)
        io_type, _ = _p1(device)
        entity_id = _entity_id(hass, "select", device, "P1_work_mode")

        await _service_call(
            hass, "select", "select_option", entity_id, option="two_wire_curtain"
        )

        _assert_commands(
            mock_client, device, [("P1", io_type, (1 << 31) | (2 << 24))]
        )

    @pytest.mark.parametrize("mode", [12, 14])
    async def test_p6_undocumented_mode_is_unknown(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], mode: int
    ):
        """工作模式 12、14 没有定义（p62）：显示未知，也不提供选项。"""
        device = _find_device(devices, SJ_SWITCH)
        io_type, _ = _p1(device)
        entity_id = _entity_id(hass, "select", device, "P1_work_mode")

        await _push_entity_update(
            hass, device, "P1", {"type": io_type, "val": (1 << 31) | (mode << 24)}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_UNKNOWN
        assert len(state.attributes["options"]) == 6


# ============================================================================
# === 工作模式变化后的重载 ===
# ============================================================================


@pytest.fixture
async def real_hub_entry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    devices: list[dict[str, Any]],
):
    """真实 hub 装载同一批设备；重载后的新 hub 仍读这张设备表。"""
    mock_config_entry.add_to_hass(hass)
    with patched_hub_setup(devices, mock_client):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        yield mock_config_entry
        await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()


async def _push_p1(
    hub: Any,
    device: dict[str, Any],
    **io: Any,
) -> None:
    """经 hub 的推送入口送一条 P1 推送。"""
    await hub.data_update_handler(
        {
            "msg": {
                "agt": device["agt"],
                "me": device["me"],
                "devtype": device["devtype"],
                "idx": "P1",
                **io,
            }
        }
    )


class TestModeChangeReload:
    """工作模式位变化重载一次条目；其他位、无效数据、未加载完成时不重载。"""

    async def test_r1_switch_to_curtain_reloads_once(
        self,
        hass: HomeAssistant,
        real_hub_entry: ConfigEntry,
        devices: list[dict[str, Any]],
    ):
        """模式 8 → 2：只安排一次重载，三个开关换成一个窗帘。"""
        entry = real_hub_entry
        device = _find_device(devices, SP_SWITCH)
        switches = [
            _entity_id(hass, SWITCH_DOMAIN, device, io) for io in ("P2", "P3", "P4")
        ]
        io_type, _ = _p1(device)
        # 重载后的 hub 从同一设备表读到新模式
        device["data"]["P1"] = {"type": io_type, "val": 2 << 24}
        # 同一次变化的两条推送都交给重载前的 hub
        hub = get_attached_hub(entry)

        with patch.object(
            hass.config_entries,
            "async_schedule_reload",
            wraps=hass.config_entries.async_schedule_reload,
        ) as schedule:
            await _push_p1(hub, device, type=io_type, val=2 << 24)
            await _push_p1(hub, device, type=io_type, val=2 << 24)
            await hass.async_block_till_done()

        schedule.assert_called_once_with(entry.entry_id)
        _entity_id(hass, COVER_DOMAIN, device, "P2")
        for entity_id in switches:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        "io",
        [
            {"type": 0x81, "val": (8 << 24) | 600},
            {"type": 0x81, "val": "2"},
            {"type": 0x1E, "val": 2 << 24},
            {"v": 1},
        ],
        ids=["delay-only", "non-numeric", "invalid-type", "no-val"],
    )
    async def test_r2_no_reload(
        self,
        hass: HomeAssistant,
        real_hub_entry: ConfigEntry,
        devices: list[dict[str, Any]],
        io: dict[str, Any],
    ):
        """只改秒数、val 不是数字、无效数据或没有 val 时不重载。"""
        entry = real_hub_entry
        with patch.object(
            hass.config_entries, "async_schedule_reload"
        ) as schedule:
            await _push_p1(
                get_attached_hub(entry), _find_device(devices, SP_SWITCH), **io
            )

        schedule.assert_not_called()

    def test_r5_invalid_type_at_load_no_extra_reload(self):
        """装载时 P1 类型无效但 val 带模式：按 val 建实体，首条有效推送不重载。"""
        entry = MagicMock()
        entry.data, entry.options = {}, {}
        entry.state = ConfigEntryState.LOADED
        hub = LifeSmartHub(MagicMock(), entry)
        hub.devices = [
            {
                "agt": "hub_a",
                "me": "ctrl",
                "devtype": "SL_P",
                "data": {"P1": {"type": 0x1E, "val": 2 << 24}},
            }
        ]
        hub.resolve_devices()
        ((_, config),) = hub._resolved_devices
        assert "cover" in config.platforms

        hub._reload_if_mode_changed("hub_a", "ctrl", {"type": 0x81, "val": 2 << 24})

        hub.hass.config_entries.async_schedule_reload.assert_not_called()

    async def test_r3_periodic_refresh_detects_change(
        self,
        hass: HomeAssistant,
        real_hub_entry: ConfigEntry,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """定时刷新取到新模式时安排重载。"""
        entry = real_hub_entry
        _find_device(devices, SP_SWITCH)["data"]["P1"]["val"] = 2 << 24
        hub = get_attached_hub(entry)
        hub.client = mock_client
        mock_client.async_get_all_devices.return_value = devices

        with patch.object(
            hass.config_entries, "async_schedule_reload"
        ) as schedule:
            await hub._async_periodic_refresh()

        schedule.assert_called_once_with(entry.entry_id)

    async def test_r4_no_reload_while_unloading(
        self,
        hass: HomeAssistant,
        real_hub_entry: ConfigEntry,
        devices: list[dict[str, Any]],
    ):
        """条目卸载后到达的推送不触发重载。"""
        entry = real_hub_entry
        device = _find_device(devices, SP_SWITCH)
        hub = get_attached_hub(entry)
        assert await hass.config_entries.async_unload(entry.entry_id)

        with patch.object(
            hass.config_entries, "async_schedule_reload"
        ) as schedule:
            await hub.data_update_handler(
                {"msg": {**device, "idx": "P1", "val": 2 << 24}}
            )

        schedule.assert_not_called()
