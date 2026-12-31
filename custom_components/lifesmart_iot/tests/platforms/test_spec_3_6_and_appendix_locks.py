"""
规格基线附录 3.1 门锁与附录 3.6 第三方温控逐 IO 测试。

门锁：SL_LK_SWIFTE、OD_JIUWANLI_LOCK1、SL_P_BDLK、V_DUNJIA_P；温控：V_SZJSXR_P、
V_T8600_P。

依据：规格基线 PDF v2.32 p50（2.8.1 的 ALM、EVTLO、EVTOP 与开锁方式取值）、p51
（HISLK）、p82（附录 3.1 的 4 个门锁名称）、p54（2.9.1 V_AIR_P 表）、p90-91
（附录 3.6：V_SZJSXR_P、V_T8600_P 标注「该规格属性参考 V_AIR_P」）、附录 3.5.1
（IO 实际值，p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 C3 命名工厂（经 setup_integration_appendix_c3 装载 4 个门锁与 2 个温控各
  一台，共 30 个实体：门锁 8 个 binary_sensor 与 20 个 sensor，温控 2 个 climate）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 〔配置〕附录门锁沿用 2.8.1 的 IO 表，只出 5 个 sensor（BAT、ALM、EVTLO、HISLK、
  EVTOP）与 2 个 binary_sensor（EVTLO、ALM），没有 lock 实体；
- 〔基线〕p50 EVTLO 与 p51 HISLK 的 val：bit0-11 为用户编号，bit12-15 为开锁方式
  （0 未定义、1 密码、2 指纹、3 NFC、4 机械钥匙、5 远程开锁、6 一键开启（12V 开锁
  信号开锁）、7 APP 开启、8 蓝牙开锁、9 手动开锁、15 出错），双开时 bit16-27 与
  bit28-31 为第二组；
- 〔基线〕附录 3.6 的温控与 V_AIR_P 同表：O 为开关（type 奇数打开、偶数关闭），MODE
  的 val 为 1 自动、2 吹风、3 制冷、4 制热、5 除湿；F 的 val 小于 30 低档、小于 65 中
  档、大于等于 65 高档，下发 15、45、75；tT 下发 type 0x88、val 为目标温度乘 10；
- 〔附录〕温度缺 v 时 type 0x08 的 val 按 16 位有符号数除以 10（0xFFE7 为 -2.5），
  type 0x1E 为异常数据，没有温度。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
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

from custom_components.lifesmart_iot.core.config.specs import locks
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
# === 附录 3.1 门锁参数表 ===
# ============================================================================

LOCK_DEVTYPES = ["SL_LK_SWIFTE", "OD_JIUWANLI_LOCK1", "SL_P_BDLK", "V_DUNJIA_P"]
LOCK_IDS = ["sl-lk-swifte", "od-jiuwanli-lock1", "sl-p-bdlk", "v-dunjia-p"]

# 〔基线〕p82 附录 3.1 的名称。
PDF_LOCK_NAMES = {
    "SL_LK_SWIFTE": "SWIFTE门锁模块",
    "OD_JIUWANLI_LOCK1": "九万里门锁",
    "SL_P_BDLK": "必达门锁模块",
    "V_DUNJIA_P": "X100人脸识别可视门锁",
}

# 〔基线〕p50 EVTLO bit12-15 开锁方式取值。
PDF_UNLOCK_METHOD = {
    0: "未定义",
    1: "密码",
    2: "指纹",
    3: "NFC",
    4: "机械钥匙",
    5: "远程开锁",
    6: "一键开启(12V开锁信号开锁)",
    7: "APP开启",
    8: "蓝牙开锁",
    9: "手动开锁",
    15: "出错",
}

# 5 个 sensor IO。〔基线〕pp.49-51 IO idx 列；平台归属与设备类〔配置〕。
SENSOR_IO_KEYS = ("BAT", "ALM", "EVTLO", "HISLK", "EVTOP")
NON_NUMERIC_IO_KEYS = SENSOR_IO_KEYS[1:]

# 工厂 BAT 与 ALM 的 val。〔配置〕只有 OD_JIUWANLI_LOCK1 的 ALM 为 4。
FACTORY_BAT = {
    "SL_LK_SWIFTE": 84,
    "OD_JIUWANLI_LOCK1": 78,
    "SL_P_BDLK": 91,
    "V_DUNJIA_P": 72,
}
FACTORY_ALM = {
    "SL_LK_SWIFTE": 0,
    "OD_JIUWANLI_LOCK1": 4,
    "SL_P_BDLK": 0,
    "V_DUNJIA_P": 0,
}


def _unlock_info(method: int, user: int) -> int:
    """16 位开锁信息：bit0-11 为用户编号，bit12-15 为开锁方式。"""
    return (method << 12) | user


def _dual_unlock(first: tuple[int, int], second: tuple[int, int]) -> int:
    """双开 val：bit0-15 为第一组 (方式, 用户)，bit16-31 为第二组。"""
    return (_unlock_info(*second) << 16) | _unlock_info(*first)


# 〔基线〕p50 EVTLO：单开时 bit0-15 为开锁信息；开锁方式 2 为指纹，用户编号 42。
SINGLE_UNLOCK = _unlock_info(2, 42)
# 〔基线〕p51 HISLK：开锁方式 1 为密码，用户编号 5；双开时第二组为指纹（2）用户 9。
HISLK_SINGLE = _unlock_info(1, 5)
HISLK_DUAL = _dual_unlock((1, 5), (2, 9))

# 〔基线〕p50 EVTLO 的开锁方式：NFC、12V 开锁、APP、蓝牙、手动与出错各一条单开。
SINGLE_METHODS = [3, 6, 7, 8, 9, 15]
SINGLE_METHOD_IDS = ["nfc", "12v", "app", "bluetooth", "manual", "error"]
# 〔基线〕p50 EVTLO 双开：bit0-15 与 bit16-31 分别为一组开锁信息。
DUAL_METHODS = [(3, 6), (7, 8), (9, 15)]
DUAL_METHOD_IDS = ["nfc-12v", "app-bluetooth", "manual-error"]

# 〔基线〕p50 ALM 的 bit 位：bit0-8 与 bit11。
ALM_BITS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 11]
ALM_BIT_VALUES = [1 << bit for bit in ALM_BITS]
ALM_BIT_IDS = [f"bit{bit}" for bit in ALM_BITS]
# 全部已定义的告警位同时置位。
ALM_ALL_DEFINED = sum(ALM_BIT_VALUES)

# 〔基线〕p50 EVTOP：type=0x40+(位数-1)*2；val 编码为 [1 字节记录类型][2 字节用户 id]
# [1 字节用户 flag]，flag 的 bit0-1 为 11 表示管理员。
EVTOP_CASES = [
    (8, 0x40 + (8 - 1) * 2, 0x01),
    (16, 0x40 + (16 - 1) * 2, 0x0102),
    (32, 0x40 + (32 - 1) * 2, 0x01000203),
]
EVTOP_IDS = ["8-bit", "16-bit", "32-bit"]

# 每个 sensor IO 的一条推送（与工厂值不同）。〔配置〕
CANON_IO_DATA: dict[str, dict[str, Any]] = {
    "ALM": {"type": 0, "val": 16},
    "EVTLO": {"type": 1, "val": SINGLE_UNLOCK},
    "HISLK": {"type": 1, "val": HISLK_DUAL},
    "EVTOP": {"type": 0x7E, "val": 0x02000103},
}

# sensor IO → (推送值, 推送后的期望状态)。〔基线〕IO idx 列。
AVAIL_PUSH: dict[str, tuple[dict[str, Any], str]] = {
    "BAT": ({"val": 70}, "70"),
    "ALM": ({"val": 4}, "4"),
    "EVTLO": ({"type": 1, "val": SINGLE_UNLOCK}, str(SINGLE_UNLOCK)),
    "HISLK": ({"type": 1, "val": HISLK_DUAL}, str(HISLK_DUAL)),
    "EVTOP": ({"type": 0x7E, "val": 0x02000103}, str(0x02000103)),
}

# 全部 20 个门锁 sensor 实体 (devtype, IO 键)。
LOCK_ENTITY_CASES = [
    (devtype, io_key) for devtype in LOCK_DEVTYPES for io_key in SENSOR_IO_KEYS
]
LOCK_ENTITY_IDS = [
    f"{devtype.lower()}-{io_key.lower()}".replace("_", "-")
    for devtype, io_key in LOCK_ENTITY_CASES
]
LOCK_PUSH_CASES = [(*case, *AVAIL_PUSH[case[1]]) for case in LOCK_ENTITY_CASES]

# 非数值 sensor (devtype, IO 键)，4 个型号 × ALM、EVTLO、HISLK、EVTOP。
NON_NUMERIC_CASES = [
    (devtype, io_key) for devtype in LOCK_DEVTYPES for io_key in NON_NUMERIC_IO_KEYS
]
NON_NUMERIC_IDS = [
    f"{devtype.lower()}-{io_key.lower()}".replace("_", "-")
    for devtype, io_key in NON_NUMERIC_CASES
]

# 无效的 BAT 推送。〔推论〕非数值与缺值不伪造为 0。
BAT_INVALID_IO_DATA = [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}]
BAT_INVALID_IDS = ["string", "bool", "none", "no-val"]


def _factory_value(devtype: str, io_key: str) -> int:
    """工厂数据里非数值 sensor 的 val。〔配置〕"""
    return {
        "ALM": FACTORY_ALM[devtype],
        "EVTLO": 4121,
        "HISLK": 4101,
        "EVTOP": 0x01000203,
    }[io_key]


# ============================================================================
# === 附录 3.6 温控参数表 ===
# ============================================================================

SZJSXR = "V_SZJSXR_P"
T8600 = "V_T8600_P"
THERMOSTATS = [SZJSXR, T8600]
THERMO_IDS = ["v-szjsxr-p", "v-t8600-p"]

# 〔基线〕p90-91 附录 3.6：V_SZJSXR_P 的 ver 为 0.0.0.4，V_T8600_P 的 ver 为 0.0.0.5。
THERMO_VER = {SZJSXR: "0.0.0.4", T8600: "0.0.0.5"}
# 工厂数据：MODE 为 3（制冷）或 4（制热），F 为 45 或 15，tT 与 T。〔配置〕
INITIAL_MODE = {SZJSXR: HVACMode.COOL, T8600: HVACMode.HEAT}
INITIAL_FAN = {SZJSXR: "medium", T8600: "low"}
INITIAL_TARGET = {SZJSXR: 24.0, T8600: 22.0}
INITIAL_CURRENT = {SZJSXR: 26.5, T8600: 19.5}
INITIAL_MODE_CODE = {SZJSXR: 3, T8600: 4}
INITIAL_FAN_VAL = {SZJSXR: 45, T8600: 15}

# 规格基线下发命令字面值。〔基线〕p54 O 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# MODE 与 F 的 type 为 0xCE；tT 的 type 为 0x88。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_CONFIG = 0xCE
TYPE_SET_TEMP = 0x88

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 〔基线〕p54 MODE：1 自动、2 吹风、3 制冷、4 制热、5 除湿。
MODE_CASES = [
    (1, HVACMode.AUTO),
    (2, HVACMode.FAN_ONLY),
    (3, HVACMode.COOL),
    (4, HVACMode.HEAT),
    (5, HVACMode.DRY),
]
MODE_IDS = ["auto", "fan-only", "cool", "heat", "dry"]
MODE_BY_CODE = dict(MODE_CASES)

# 〔基线〕p54 F：val 小于 30 低档（含 0，没有停止档）、小于 65 中档、大于等于 65 高档。
FAN_RANGE_CASES = [
    (0, "low"),
    (1, "low"),
    (15, "low"),
    (29, "low"),
    (30, "medium"),
    (45, "medium"),
    (64, "medium"),
    (65, "high"),
    (75, "high"),
    (99, "high"),
    (100, "high"),
    (101, "high"),
]
FAN_RANGE_IDS = [f"val-{val}" for val, _ in FAN_RANGE_CASES]
# 〔基线〕p54 F 下发：低档 val=15、中档 val=45、高档 val=75。
FAN_SET_CASES = [("low", 15), ("medium", 45), ("high", 75)]
FAN_SET_IDS = ["low", "medium", "high"]

# 温度 IO 的推送 (IO 键, 状态属性, IO 数据, 期望值)。〔附录〕3.5.1：有 v 取 v；缺 v
# 时 type 0x08 的 val 按 16 位有符号数除以 10；type 0x1E 为异常数据，没有温度。
TEMP_CASES = [
    ("tT", "temperature", {"type": TYPE_SET_TEMP, "val": 260, "v": 26.0}, 26.0),
    ("T", "current_temperature", {"type": 0x08, "val": 185, "v": 18.5}, 18.5),
    ("tT", "temperature", {"type": 0x08, "val": 999, "v": 25.5}, 25.5),
    ("tT", "temperature", {"type": TYPE_SET_TEMP, "val": 250}, 25.0),
    ("T", "current_temperature", {"type": 0x08, "val": 185}, 18.5),
    ("T", "current_temperature", {"type": 0x08, "val": 0xFFE7}, -2.5),
    ("tT", "temperature", {"val": 0xFFE7}, -2.5),
    ("T", "current_temperature", {"type": 0x1E, "val": 100}, None),
    ("tT", "temperature", {"type": 0x1E, "val": 100}, None),
]
TEMP_IDS = [
    "target-with-v",
    "current-with-v",
    "target-v-wins-over-val",
    "target-val-only",
    "current-val-only",
    "current-negative-16-bit",
    "target-negative-no-type",
    "current-exception-0x1e",
    "target-exception-0x1e",
]

# 设备回到表中并带新值的全局刷新 (IO 替换表, climate 期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    SZJSXR: {
        "MODE": {"type": TYPE_SET_CONFIG, "val": 4},
        "F": {"type": TYPE_SET_CONFIG, "val": 75},
        "tT": {"type": TYPE_SET_TEMP, "val": 260, "v": 26.0},
        "T": {"type": 0x08, "val": 185, "v": 18.5},
    },
    T8600: {
        "MODE": {"type": TYPE_SET_CONFIG, "val": 3},
        "F": {"type": TYPE_SET_CONFIG, "val": 45},
        "tT": {"type": TYPE_SET_TEMP, "val": 260, "v": 26.0},
        "T": {"type": 0x08, "val": 185, "v": 18.5},
    },
}
REFRESHED_MODE = {SZJSXR: HVACMode.HEAT, T8600: HVACMode.COOL}
REFRESHED_FAN = {SZJSXR: "high", T8600: "medium"}


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    """按 devtype 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["devtype"] == devtype]
    assert len(matched) == 1, f"设备列表中应恰有一台 {devtype}"
    return matched[0]


def _unique_id(device: dict[str, Any], io_key: str | None) -> str:
    """按生产公式生成实体 unique_id（io_key 为 None 表示设备级 climate）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], io_key: str | None
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, io_key)
    )
    assert entity_id is not None, f"{device['devtype']} 的 {domain}.{io_key} 应已注册"
    return entity_id


def _climate_id(hass: HomeAssistant, device: dict[str, Any]) -> str:
    """取设备级 climate 实体的 entity_id。"""
    return _entity_id(hass, CLIMATE_DOMAIN, device, None)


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
    """取 sensor 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
    return float(_state(hass, entity_id).state)


def _attr(hass: HomeAssistant, entity_id: str, name: str) -> Any:
    """取实体状态属性；没有该属性时为 None。"""
    return _state(hass, entity_id).attributes.get(name)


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


def _table_with(
    devices: list[dict[str, Any]], mutate: Callable[[list[dict[str, Any]]], None]
) -> list[dict[str, Any]]:
    """返回 devices 深拷贝后经 mutate 修改的新表，夹具列表保持不动。"""
    new_devices = copy.deepcopy(devices)
    mutate(new_devices)
    return new_devices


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


def _empty_data(devtype: str):
    """返回 mutate 函数：把新表中目标设备的 data 换成空字典。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, devtype)["data"] = {}

    return _mutate


def _drop_device(devtype: str):
    """返回 mutate 函数：从新表中去掉目标设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["devtype"] != devtype]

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


async def _climate_call(
    hass: HomeAssistant, service: str, entity_id: str, **data: Any
) -> None:
    """调用 climate 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


def _spec_unlock_mapping(lock_features: dict[str, Any]) -> dict[int, str]:
    """取 lock_features 里 evtlo_data 的 unlock_method 映射表。"""
    definitions = lock_features["virtual_entities"]["evtlo_data"]["data_definitions"]
    return definitions["unlock_method"]["extraction_params"]["mapping"]


def _resolved_unlock_mapping(device: dict[str, Any]) -> dict[int, str]:
    """经解析器取设备解析后的 unlock_method 映射表。"""
    result = get_device_resolver().resolve_device_config(device)
    assert result.success
    return _spec_unlock_mapping(result.source_mapping["lock_features"])


@pytest.fixture
def devices(mock_appendix_devices_c3: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 6 台设备（夹具对象）。"""
    return mock_appendix_devices_c3


@pytest.fixture
def entry(setup_integration_appendix_c3: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_appendix_c3


@pytest.fixture(params=THERMOSTATS, ids=THERMO_IDS)
def thermo(request: pytest.FixtureRequest, devices: list[dict[str, Any]]):
    """按型号参数化的温控设备，返回 (devtype, 设备)。"""
    return request.param, _find_device(devices, request.param)


# ============================================================================
# === 规格数据：unlock_method 映射与附录门锁名称 ===
# ============================================================================


class TestUnlockMethodSpecData:
    """p50 开锁方式取值在 §2.8.1 全部 9 个门锁型号与 EVTLO 位掩码配置里一致。"""

    def test_s1_door_lock_2_8_1_has_nine_lock_models(self):
        """S1 §2.8.1 共 9 个门锁型号：2.8.1 的 5 个加附录 3.1 的 4 个，附录
        门锁排在末尾。〔配置〕附录门锁沿用 2.8.1 的规格（PM 2026-12-21 裁定）。"""
        devtypes = list(locks.DOOR_LOCK_2_8_1_DEVTYPES)

        assert len(devtypes) == 9
        assert devtypes[-4:] == LOCK_DEVTYPES
        assert all(devtype in locks.DEVICES for devtype in devtypes)

    @pytest.mark.parametrize("devtype", list(locks.DOOR_LOCK_2_8_1_DEVTYPES))
    def test_s2_unlock_method_mapping_matches_pdf(self, devtype: str):
        """S2 每个型号的 lock_features unlock_method 映射恰为 p50 的 0-9 与 15，
        位段为 bit12-15。〔基线〕p50 EVTLO 开锁方式取值。"""
        spec = locks.DEVICES[devtype]
        definition = spec["lock_features"]["virtual_entities"]["evtlo_data"][
            "data_definitions"
        ]["unlock_method"]

        assert _spec_unlock_mapping(spec["lock_features"]) == PDF_UNLOCK_METHOD
        assert definition["extraction_params"]["start_bit"] == 12
        assert definition["extraction_params"]["end_bit"] == 15

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    def test_s4_appendix_lock_names_match_pdf(self, devtype: str):
        """S4 附录门锁的规格名称、类别与平台：名称取 p82 原文，类别为 lock，
        binary_sensor 为 EVTLO、ALM，sensor 为 5 个 IO。〔基线〕p82 附录 3.1
        名称；平台归属〔配置〕。"""
        spec = locks.DEVICES[devtype]

        assert spec["name"] == PDF_LOCK_NAMES[devtype]
        assert spec["category"] == "lock"
        assert set(spec["platforms"]) == {BINARY_SENSOR_DOMAIN, SENSOR_DOMAIN}
        assert set(spec["platforms"][BINARY_SENSOR_DOMAIN]["io_configs"]) == {
            "EVTLO",
            "ALM",
        }
        assert tuple(spec["platforms"][SENSOR_DOMAIN]["io_configs"]) == SENSOR_IO_KEYS

    def test_s5_appendix_locks_do_not_share_containers(self):
        """S5 4 个附录门锁的 lock_features 与 sensor io_configs 是各自独立的 dict，
        改动一个不会影响其他型号。〔配置〕每个型号取全新的 dict。"""
        features = [
            locks.DEVICES[devtype]["lock_features"] for devtype in LOCK_DEVTYPES
        ]
        sensors = [
            locks.DEVICES[devtype]["platforms"][SENSOR_DOMAIN]["io_configs"]
            for devtype in LOCK_DEVTYPES
        ]

        assert len({id(item) for item in features}) == len(LOCK_DEVTYPES)
        assert len({id(item) for item in sensors}) == len(LOCK_DEVTYPES)


# ============================================================================
# === 设备层：门锁实体集合、model 与 lock_features ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestAppendixLockDeviceLevel:
    """4 个附录门锁各一台：实体注册表集合、设备注册表条目、lock_features。"""

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 7 个：sensor BAT、ALM、EVTLO、HISLK、EVTOP 与
        binary_sensor EVTLO、ALM，没有 lock。

        〔基线〕pp.49-51 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)
        expected = {
            (SENSOR_DOMAIN, _unique_id(device, io_key)) for io_key in SENSOR_IO_KEYS
        } | {
            (BINARY_SENSOR_DOMAIN, _unique_id(device, io_key))
            for io_key in ("EVTLO", "ALM")
        }

        registry = _registry_entities(hass, device)

        assert registry == expected

    async def test_g2_total_entity_count(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G2 4 个门锁共 28 个实体，2 个温控共 2 个 climate 实体。

        〔配置〕门锁 4×(5 个 sensor + 2 个 binary_sensor)；温控每台一个设备级 climate。
        """
        lock_total = sum(
            len(_registry_entities(hass, _find_device(devices, devtype)))
            for devtype in LOCK_DEVTYPES
        )
        thermo_registry = [
            _registry_entities(hass, _find_device(devices, devtype))
            for devtype in THERMOSTATS
        ]

        assert lock_total == 28
        assert [len(items) for items in thermo_registry] == [1, 1]

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_g3_device_registry_model_and_name(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G3 装载设备无 fullCls，设备注册表 model 为 devtype，name 为设备名。

        〔推论〕model 取 devtype；name 取工厂设备名。
        """
        device = _find_device(devices, devtype)
        device_entry = _device_entry(hass, device)

        assert "fullCls" not in device
        assert device_entry.model == devtype
        assert device_entry.name == device["name"]

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_g4_lock_features_in_resolved_source_mapping(
        self, devices: list[dict[str, Any]], devtype: str
    ):
        """G4 解析后的 source_mapping 带 lock_features，含 alm_bitmask 与
        evtlo_data 两组虚拟实体定义；alm_bitmask 的位号恰为 p50 定义的 0-8 与 11，
        unlock_method 映射恰为 p50 的 0-9 与 15。

        〔配置〕lock_features 是平台级元数据，运行时实体不消费；〔基线〕p50 ALM 位
        与开锁方式。
        """
        device = _find_device(devices, devtype)
        result = get_device_resolver().resolve_device_config(device)

        assert result.success
        virtual = result.source_mapping["lock_features"]["virtual_entities"]
        assert set(virtual) == {"alm_bitmask", "evtlo_data"}
        assert set(virtual["alm_bitmask"]["bit_definitions"]) == set(ALM_BITS)
        assert _resolved_unlock_mapping(device) == PDF_UNLOCK_METHOD


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestAppendixLockBinary:
    """附录门锁的二元 EVTLO、ALM 与 2.8.1 同一套解码。"""

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_e1_push_updates_binary_entities(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """E1 EVTLO {type 1, val 8234} → on，指纹用户 42；ALM 64 → 门铃。〔基线〕p50。
        复位包 EVTLO {type 1, val 0} → off；ALM {type 30, val 0} → off。〔配置〕实机行为。
        """
        device = _find_device(devices, devtype)
        lock_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")
        alarm_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": SINGLE_UNLOCK}
        )
        await _push_entity_update(hass, device, "ALM", {"val": 64})

        assert _state(hass, lock_id).state == STATE_ON
        assert _state(hass, lock_id).attributes["unlocking_method"] == "Fingerprint"
        assert _state(hass, lock_id).attributes["unlocking_user"] == 42
        assert _state(hass, alarm_id).state == STATE_ON
        assert _state(hass, alarm_id).attributes["doorbell"] is True
        assert _state(hass, alarm_id).attributes["tamper_alarm"] is False

        await _push_entity_update(hass, device, "EVTLO", {"type": 1, "val": 0})
        await _push_entity_update(hass, device, "ALM", {"type": 30, "val": 0})

        assert _state(hass, lock_id).state == STATE_OFF
        assert _state(hass, alarm_id).state == STATE_OFF
        assert _state(hass, alarm_id).attributes["doorbell"] is False


# ============================================================================
# === sensor BAT（4 个门锁）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestAppendixLockBattery:
    """BAT：val 表示电量值，单位 %。"""

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_b1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """B1 实体描述：key BAT、device_class battery、单位 %、state_class
        measurement、处理器 direct_value；初始：工厂 val（84、78、91、72）。

        〔基线〕p49 val 表示电量值，单位为 %；设备类与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "BAT"
        assert description.device_class == "battery"
        assert description.native_unit_of_measurement == "%"
        assert description.state_class == "measurement"
        assert description.ios["BAT"].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == FACTORY_BAT[devtype]
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    @pytest.mark.parametrize("val", [0, 50, 100], ids=["val-0", "val-50", "val-100"])
    async def test_b2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
    ):
        """B2 逐实体信号 BAT {val}：0、50、100 原样读出（0 也是有效读数）。

        先推送 30 使状态不同于期望。〔基线〕p49 val 表示电量值。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")
        await _push_entity_update(hass, device, "BAT", {"val": 30})
        assert _float_state(hass, entity_id) == 30

        await _push_entity_update(hass, device, "BAT", {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    @pytest.mark.parametrize("io_data", BAT_INVALID_IO_DATA, ids=BAT_INVALID_IDS)
    async def test_b3_non_numeric_or_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """B3 逐实体信号 BAT 的 val 为非数值（字符串、bool）、None 或缺失：状态为
        unknown，不当作 0。

        〔推论〕非数值与缺值不伪造为 0；先推送 val 30 使状态为 30。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")
        await _push_entity_update(hass, device, "BAT", {"val": 30})
        assert _float_state(hass, entity_id) == 30

        await _push_entity_update(hass, device, "BAT", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_b4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """B4 全局刷新：hub 整表替换，BAT 改为 {val 55} → 55。装载时交给 hub 的
        设备列表（夹具对象）不变（val 仍为工厂值）。〔基线〕p49 val 表示电量值。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"BAT": {"val": 55}})
        )

        assert _float_state(hass, entity_id) == 55
        assert device["data"]["BAT"]["val"] == FACTORY_BAT[devtype]


# ============================================================================
# === sensor ALM、EVTLO、HISLK、EVTOP（4 个门锁）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestAppendixLockNonNumericSensors:
    """ALM、EVTLO、HISLK、EVTOP：没有设备类、单位与状态类，val 原样显示。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N1 实体描述：key 为 IO 键、没有设备类、单位与状态类、处理器 ALM 为
        bitmask_alarm_value、其余为 direct_value；初始：工厂 val 原样显示。

        〔基线〕pp.50-51 val 为位域定义，没有数值单位；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.state_class is None
        assert description.ios[io_key].processor_type == (
            "bitmask_alarm_value" if io_key == "ALM" else "direct_value"
        )
        assert state.state == str(_factory_value(devtype, io_key))
        assert ATTR_UNIT_OF_MEASUREMENT not in state.attributes
        assert "device_class" not in state.attributes
        assert "state_class" not in state.attributes

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N2 逐实体信号 {type, val}：状态为 val 的整数字符串，type 不参与。

        〔基线〕pp.50-51 val 为位域；先推送 val 1 使状态不同于期望。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        io_data = CANON_IO_DATA[io_key]
        await _push_entity_update(hass, device, io_key, {"val": 1})
        assert _state(hass, entity_id).state == "1"

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == str(io_data["val"])

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n3_string_value_passes_through(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N3 逐实体信号 val 为字符串：原样显示，不经数值过滤。

        〔配置〕没有设备类、单位与状态类的 sensor 不要求数值状态。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, {"val": "raw-text"})

        assert _state(hass, entity_id).state == "raw-text"

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    @pytest.mark.parametrize(
        "io_data", [{"val": None}, {"type": 0}], ids=["none", "no-val"]
    )
    async def test_n4_none_or_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """N4 逐实体信号 val 为 None 或缺失：状态为 unknown，不当作 0。

        〔推论〕缺值不伪造为 0；先推送一条有效值使状态不是 unknown。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, CANON_IO_DATA[io_key])
        assert _state(hass, entity_id).state == str(CANON_IO_DATA[io_key]["val"])

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N5 全局刷新：hub 整表替换，目标 IO 改为推送值 → 状态为推送的 val。
        装载时交给 hub 的设备列表（夹具对象）不变（仍为工厂 val）。
        〔基线〕pp.50-51 val 为位域。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        io_data = CANON_IO_DATA[io_key]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: io_data})
        )

        assert _state(hass, entity_id).state == str(io_data["val"])
        assert device["data"][io_key]["val"] == _factory_value(devtype, io_key)


# ============================================================================
# === 门锁位域样例（PDF pp.50-51）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestAppendixLockBitfields:
    """附录门锁的 sensor 收到 PDF 位域样例：整数值不截断、不改写。"""

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    @pytest.mark.parametrize("val", ALM_BIT_VALUES, ids=ALM_BIT_IDS)
    async def test_f1_alm_single_bits(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
    ):
        """F1 sensor.ALM 收到 bit0-8、bit11 单独置位的 val：原样显示，且只有该位
        被置位。〔基线〕p50 ALM 位定义。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "ALM")

        await _push_entity_update(hass, device, "ALM", {"val": val})

        shown = int(_state(hass, entity_id).state)
        assert shown == val
        assert shown.bit_count() == 1

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_f2_alm_all_defined_bits(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """F2 sensor.ALM 收到 bit0-8 与 bit11 同时置位的 val：原样显示，不截断。
        〔基线〕p50 ALM 位定义。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "ALM")

        await _push_entity_update(hass, device, "ALM", {"val": ALM_ALL_DEFINED})

        assert int(_state(hass, entity_id).state) == ALM_ALL_DEFINED

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    @pytest.mark.parametrize("method", SINGLE_METHODS, ids=SINGLE_METHOD_IDS)
    async def test_f3_evtlo_single_unlock_methods(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        method: int,
    ):
        """F3 sensor.EVTLO 单开：NFC（3）、12V 开锁（6）、APP（7）、蓝牙（8）、手动
        （9）、出错（15）各一条，用户编号 42，bit16-31 为 0；32 位值原样显示，开锁
        方式在解析后的 unlock_method 映射里取 p50 原文。

        〔基线〕p50 单开时 bit0-15 为开锁信息，其他位为 0；开锁方式取值。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTLO")
        val = _unlock_info(method, 42)

        await _push_entity_update(hass, device, "EVTLO", {"type": 1, "val": val})

        shown = int(_state(hass, entity_id).state)
        assert shown == val
        assert (shown & 0xFFF, (shown >> 12) & 0xF, shown >> 16) == (42, method, 0)
        mapping = _resolved_unlock_mapping(device)
        assert mapping[(shown >> 12) & 0xF] == PDF_UNLOCK_METHOD[method]

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    @pytest.mark.parametrize(("first", "second"), DUAL_METHODS, ids=DUAL_METHOD_IDS)
    async def test_f4_evtlo_dual_unlock_methods(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        first: int,
        second: int,
    ):
        """F4 sensor.EVTLO 双开：bit0-15 为第一组（用户 42）、bit16-31 为第二组
        （用户 7），三组方式 NFC 与 12V、APP 与蓝牙、手动与出错；32 位值不截断，两组
        开锁方式在解析后的 unlock_method 映射里取 p50 原文。

        〔基线〕p50 双开时 bit0-15 和 bit16-31 分别为相应的开锁信息。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTLO")
        val = _dual_unlock((first, 42), (second, 7))

        await _push_entity_update(hass, device, "EVTLO", {"type": 1, "val": val})

        shown = int(_state(hass, entity_id).state)
        assert shown == val
        assert (shown & 0xFFF, (shown >> 12) & 0xF) == (42, first)
        assert ((shown >> 16) & 0xFFF, (shown >> 28) & 0xF) == (7, second)
        mapping = _resolved_unlock_mapping(device)
        assert mapping[first] == PDF_UNLOCK_METHOD[first]
        assert mapping[second] == PDF_UNLOCK_METHOD[second]

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    @pytest.mark.parametrize(("bits", "io_type", "val"), EVTOP_CASES, ids=EVTOP_IDS)
    async def test_f5_evtop_record_lengths(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        bits: int,
        io_type: int,
        val: int,
    ):
        """F5 sensor.EVTOP 收到 8、16、32 位记录：type 为 0x40+(位数-1)*2，状态为
        val 原样，type 不参与。

        〔基线〕p50 EVTOP 的 val 长度由 type 决定；先推送 val 0 使状态不同于期望。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTOP")
        await _push_entity_update(hass, device, "EVTOP", {"type": io_type, "val": 0})
        assert _state(hass, entity_id).state == "0"

        await _push_entity_update(hass, device, "EVTOP", {"type": io_type, "val": val})

        assert io_type == 0x40 + (bits - 1) * 2
        assert int(_state(hass, entity_id).state) == val

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_f6_evtop_admin_record(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """F6 sensor.EVTOP 32 位记录 0x01000203：记录类型 1、用户 id 2、用户 flag
        的 bit0-1 为 11（管理员）。

        〔基线〕p50 val 编码为 [1 字节记录类型][2 字节用户 id][1 字节用户 flag]。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTOP")
        await _push_entity_update(hass, device, "EVTOP", {"type": 0x7E, "val": 0})

        await _push_entity_update(
            hass, device, "EVTOP", {"type": 0x7E, "val": 0x01000203}
        )

        shown = int(_state(hass, entity_id).state)
        assert (shown >> 24, (shown >> 8) & 0xFFFF, shown & 0x3) == (1, 2, 0b11)

    @pytest.mark.parametrize("devtype", LOCK_DEVTYPES, ids=LOCK_IDS)
    async def test_f7_hislk_single_and_dual(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """F7 sensor.HISLK 单开（密码 1、用户 5）与双开（第二组指纹 2、用户 9）：
        原样显示，双开的 32 位值不截断。〔基线〕p51 HISLK 的 val 定义。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "HISLK")

        await _push_entity_update(
            hass, device, "HISLK", {"type": 1, "val": HISLK_SINGLE}
        )
        single = int(_state(hass, entity_id).state)
        await _push_entity_update(hass, device, "HISLK", {"type": 1, "val": HISLK_DUAL})
        dual = int(_state(hass, entity_id).state)

        assert (single & 0xFFF, (single >> 12) & 0xF, single >> 16) == (5, 1, 0)
        assert dual == HISLK_DUAL
        assert ((dual >> 16) & 0xFFF, (dual >> 28) & 0xF) == (9, 2)


# ============================================================================
# === 门锁可用性（20 个实体）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestAppendixLockAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key"), LOCK_ENTITY_CASES, ids=LOCK_ENTITY_IDS
    )
    async def test_v1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """V1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
        assert io_key in device["data"]

    @pytest.mark.parametrize(
        ("devtype", "io_key", "io_data", "expected_state"),
        LOCK_PUSH_CASES,
        ids=LOCK_ENTITY_IDS,
    )
    async def test_v2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """V2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（BAT 取推送
        的数值，其余 sensor 取推送的 val 字符串）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        actual = _state(hass, entity_id).state
        if io_key == "BAT":
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("devtype", "io_key"), LOCK_ENTITY_CASES, ids=LOCK_ENTITY_IDS
    )
    async def test_v3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """V3 缺 IO：设备仍在表中但数据里没有该实体的 IO → unknown（不是
        unavailable）；IO 重新出现后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial


# ============================================================================
# === 附录 3.6 温控：设备层 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestThermostatDeviceLevel:
    """V_SZJSXR_P、V_T8600_P 各一台：实体注册表集合、设备注册表条目、climate 属性。"""

    async def test_g1_entity_registry_set(self, hass: HomeAssistant, thermo):
        """G1 实体注册表集合恰为 1 个设备级 climate，没有 sensor、switch 等实体。

        〔基线〕p54 V_AIR_P 表、p90-91 附录 3.6 参考 V_AIR_P；平台归属〔配置〕：O、
        MODE、F、tT、T 全部并入 climate。
        """
        _, device = thermo

        registry = _registry_entities(hass, device)

        assert registry == {(CLIMATE_DOMAIN, _unique_id(device, None))}

    async def test_g2_device_registry_model_name_and_version(
        self, hass: HomeAssistant, thermo
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype，name 为设备名，
        sw_version 为附录 3.6 的 ver（V_SZJSXR_P 为 0.0.0.4，V_T8600_P 为 0.0.0.5）。

        〔基线〕p90-91 附录 3.6 的 ver 列；model 与 name〔推论〕。
        """
        devtype, device = thermo
        device_entry = _device_entry(hass, device)

        assert "fullCls" not in device
        assert device_entry.model == devtype
        assert device_entry.name == device["name"]
        assert device["ver"] == THERMO_VER[devtype]
        assert device_entry.sw_version == THERMO_VER[devtype]

    async def test_g3_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, thermo
    ):
        """G3 climate：hvac_modes 为 off 加 PDF 5 个模式，fan_modes 为 low、medium、
        high，温度范围 10 至 35，精度 0.1，特性为开关机加风速加目标温度；IO 为 O、
        MODE、F、tT、T；初始状态取工厂的 MODE、F、tT、T。

        〔基线〕p54 MODE 取值、F 档位、tT 与 T 的 v；hvac_modes 顺序、温度范围、精度
        与特性〔配置〕。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        description = entity.entity_description
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.DRY,
        ]
        state = _state(hass, entity_id)

        assert set(description.ios) == {"O", "MODE", "F", "tT", "T"}
        assert description.ios["tT"].processor_type == "v_field"
        assert description.ios["T"].processor_type == "v_field"
        assert list(entity.hvac_modes) == expected_modes
        assert list(entity.fan_modes) == ["low", "medium", "high"]
        assert (entity.min_temp, entity.max_temp) == (10.0, 35.0)
        assert entity.precision == 0.1
        assert entity.supported_features == features
        assert state.state == INITIAL_MODE[devtype]
        assert state.attributes["fan_mode"] == INITIAL_FAN[devtype]
        assert state.attributes["temperature"] == INITIAL_TARGET[devtype]
        assert state.attributes["current_temperature"] == INITIAL_CURRENT[devtype]
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert list(state.attributes["fan_modes"]) == ["low", "medium", "high"]
        assert state.attributes["min_temp"] == 10.0
        assert state.attributes["max_temp"] == 35.0
        assert state.attributes["supported_features"] == features

    async def test_g4_resolved_climate_config_matches_v_air_p(self, thermo):
        """G4 解析后的 climate_config 与 V_AIR_P 的一致：模式码 1 至 5、风速码 15、
        45、75、tT 与 T 的 IO、温度范围 10 至 35、精度 0.1。

        〔基线〕p90-91 该规格属性参考 V_AIR_P；p54 的取值。
        """
        _, device = thermo
        air_config = get_device_resolver().resolve_device_config(
            {**device, "devtype": "V_AIR_P"}
        )
        result = get_device_resolver().resolve_device_config(device)

        assert result.success
        assert air_config.success
        assert result.source_mapping["climate_config"] == (
            air_config.source_mapping["climate_config"]
        )
        config = result.source_mapping["climate_config"]
        assert config["hvac_modes"]["modes"] == {
            code: mode.value for code, mode in MODE_BY_CODE.items()
        }
        assert config["fan_modes"]["modes"] == {15: "low", 45: "medium", 75: "high"}
        assert config["temperature"] == {
            "target_io": "tT",
            "current_io": "T",
            "range": [10, 35],
            "precision": 0.1,
        }


# ============================================================================
# === 附录 3.6 温控 O：开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestThermostatPower:
    """O：type 为奇数表示打开，为偶数表示关闭，与 val 无关；打开后状态取 MODE。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "powered_on"),
        [
            (TYPE_ON, 1, True),
            (0x01, 0, True),
            (TYPE_OFF, 0, False),
            (0x00, 1, False),
        ],
        ids=["type-0x81", "odd-val-0", "type-0x80", "even-val-1"],
    )
    async def test_o1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        thermo,
        io_type: int,
        val: int,
        powered_on: bool,
    ):
        """O1 逐实体信号 O {type, val}：type 为奇数 → 按 MODE 解析（工厂的制冷或
        制热），type 为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p54
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        expected = INITIAL_MODE[devtype] if powered_on else HVACMode.OFF
        seed_type = TYPE_OFF if powered_on else TYPE_ON
        await _push_entity_update(hass, device, "O", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, "O", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": "bad", "val": 1},
            {"type": True, "val": 1},
            {"type": 1.0, "val": 1},
            {"type": None, "val": 1},
            {"val": 1},
        ],
        ids=["string-type", "bool-type", "float-type", "none-type", "missing-type"],
    )
    async def test_o2_invalid_type_is_unknown(
        self, hass: HomeAssistant, thermo, io_data: dict[str, Any]
    ):
        """O2 逐实体信号 O 的 type 不是 int（字符串、bool、浮点、None）或缺 type →
        unknown，实体保持可用，不当作关闭。

        〔推论〕开关机只信任 int 的 type；初始为工厂模式，推送后必须变化。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

        await _push_entity_update(hass, device, "O", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_o3_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, thermo
    ):
        """O3 全局刷新：hub 整表替换，O 改为 {type 0x80, val 0} → off；再改回
        {type 0x81, val 1} → 工厂模式。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p54 type%2==0 表示关闭。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"O": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == HVACMode.OFF
        assert device["data"]["O"]["type"] == TYPE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"O": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

    async def test_o4_turn_off_sends_off_command(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """O4 经 climate.turn_off：下发恰一条单命令 (O, 0x80, 0)，成功后状态为 off。

        〔基线〕p54 关闭空调下发 type=0x80,val=0。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_o5_turn_on_sends_on_command(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """O5 经 climate.turn_on：下发恰一条单命令 (O, 0x81, 1)，成功后状态按 MODE
        回到工厂模式。

        〔基线〕p54 打开空调下发 type=0x81,val=1；先推送 type 0x80 使状态为 off。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "O", {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, device, [("O", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

    @pytest.mark.parametrize(
        ("service", "powered_on"),
        [(SERVICE_TURN_ON, False), (SERVICE_TURN_OFF, True)],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_o6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        thermo,
        mock_client: AsyncMock,
        service: str,
        powered_on: bool,
    ):
        """O6 下发返回非 0：turn_on（初始 off）与 turn_off（初始为工厂模式）都抛
        command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        start_type = TYPE_ON if powered_on else TYPE_OFF
        start_state = INITIAL_MODE[devtype] if powered_on else HVACMode.OFF
        await _push_entity_update(hass, device, "O", {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 附录 3.6 温控 MODE：模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestThermostatMode:
    """MODE：val 为 1 自动、2 吹风、3 制冷、4 制热、5 除湿；没有映射的 val 为未知。"""

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m1_entity_update_decodes_pdf_modes(
        self, hass: HomeAssistant, thermo, code: int, expected: str
    ):
        """M1 逐实体信号 MODE {type 0xCE, val}：5 个 PDF 取值依次解析为 auto、
        fan_only、cool、heat、dry。

        先推送另一个模式（制热，目标为制热时推送自动），确保每条用例都观察到一次
        状态变化。〔基线〕p54 MODE 取值定义。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)
        seed = 4 if code != 4 else 1
        await _push_entity_update(
            hass, device, "MODE", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _state(hass, entity_id).state == MODE_BY_CODE[seed]
        assert MODE_BY_CODE[seed] != expected

        await _push_entity_update(
            hass, device, "MODE", {"type": TYPE_SET_CONFIG, "val": code}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m2_global_refresh_decodes_pdf_modes(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        thermo,
        code: int,
        expected: str,
    ):
        """M2 全局刷新：hub 整表替换，先 MODE 取另一个模式，再取目标模式 → 按 PDF
        取值解析。装载时交给 hub 的设备列表（夹具对象）不变（val 仍为工厂值）。

        〔基线〕p54 MODE 取值定义。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        seed = 4 if code != 4 else 1

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {"MODE": {"type": TYPE_SET_CONFIG, "val": seed}}),
        )
        assert _state(hass, entity_id).state == MODE_BY_CODE[seed]
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {"MODE": {"type": TYPE_SET_CONFIG, "val": code}}),
        )

        assert _state(hass, entity_id).state == expected
        assert device["data"]["MODE"]["val"] == INITIAL_MODE_CODE[devtype]

    @pytest.mark.parametrize("val", [0, 6, 99], ids=["val-0", "val-6", "val-99"])
    async def test_m3_unmapped_val_is_unknown(
        self, hass: HomeAssistant, thermo, val: int
    ):
        """M3 MODE 的 val 不在 1 至 5 内（0、6、99）→ unknown，实体保持可用。

        〔基线〕p54 MODE 只定义 1 至 5；〔推论〕其余取值不伪造为任何模式。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

        await _push_entity_update(
            hass, device, "MODE", {"type": TYPE_SET_CONFIG, "val": val}
        )

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("powered_on", [True, False], ids=["from-on", "from-off"])
    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m4_set_hvac_mode_sends_power_on_then_mode(
        self,
        hass: HomeAssistant,
        thermo,
        mock_client: AsyncMock,
        code: int,
        expected: str,
        powered_on: bool,
    ):
        """M4 经 climate.set_hvac_mode：无论当前为开机还是 off，都先下发开机
        (O, 0x81, 1)，再下发 (MODE, 0xCE, 模式码)，成功后状态为目标模式。

        先推送另一个模式使状态变化可见；从 off 起步时先推送 type 0x80。〔基线〕p54
        打开下发 type=0x81,val=1，MODE 下发 type 为 0xCE、val 为模式码。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)
        seed = 4 if code != 4 else 1
        await _push_entity_update(
            hass, device, "MODE", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        if not powered_on:
            await _push_entity_update(hass, device, "O", {"type": TYPE_OFF, "val": 0})
            assert _state(hass, entity_id).state == HVACMode.OFF
        else:
            assert _state(hass, entity_id).state == MODE_BY_CODE[seed]

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=expected.value
        )

        _assert_commands(
            mock_client,
            device,
            [("O", TYPE_ON, 1), ("MODE", TYPE_SET_CONFIG, code)],
        )
        assert _state(hass, entity_id).state == expected

    async def test_m5_set_hvac_mode_off_sends_off_command(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """M5 经 climate.set_hvac_mode(off)：只下发 (O, 0x80, 0)，不下发 MODE，状态
        为 off。

        〔基线〕p54 关闭空调下发 type=0x80,val=0。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.OFF.value
        )

        _assert_commands(mock_client, device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_m6_set_hvac_mode_command_failure_keeps_state(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """M6 set_hvac_mode(auto) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（工厂模式）。

        〔配置〕命令成功之后才更新本地状态。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)
        assert before.state == INITIAL_MODE[devtype]
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 附录 3.6 温控 F：风速 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestThermostatFan:
    """F：val 小于 30 低档、小于 65 中档、大于等于 65 高档；下发 15、45、75。"""

    @pytest.mark.parametrize(("val", "expected"), FAN_RANGE_CASES, ids=FAN_RANGE_IDS)
    async def test_f1_entity_update_decodes_ranges(
        self, hass: HomeAssistant, thermo, val: int, expected: str | None
    ):
        """F1 逐实体信号 F {type 0xCE, val}：0、1、15、29 → low，30、45、
        64 → medium，65、75、99、100、101 → high（风速档位里没有自动，大于等于 100
        也取高档）。

        先推送另一档（目标为高档时推送低档，其余推送高档），确保每条用例都观察到
        一次变化。〔基线〕p54 F 的区间：val<30 低档、val>=65 高档。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)
        seed = 15 if expected == "high" else 75
        await _push_entity_update(
            hass, device, "F", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _push_entity_update(
            hass, device, "F", {"type": TYPE_SET_CONFIG, "val": val}
        )

        assert _attr(hass, entity_id, "fan_mode") == expected

    @pytest.mark.parametrize(("val", "expected"), FAN_RANGE_CASES, ids=FAN_RANGE_IDS)
    async def test_f2_global_refresh_decodes_ranges(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        thermo,
        val: int,
        expected: str | None,
    ):
        """F2 全局刷新：hub 整表替换，先 F 取另一档，再取目标值 → 按 p54 区间解析。
        装载时交给 hub 的设备列表（夹具对象）不变（val 仍为工厂值）。

        〔基线〕p54 F 的区间。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        seed = 15 if expected == "high" else 75

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {"F": {"type": TYPE_SET_CONFIG, "val": seed}}),
        )
        assert _attr(hass, entity_id, "fan_mode") != expected
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {"F": {"type": TYPE_SET_CONFIG, "val": val}}),
        )

        assert _attr(hass, entity_id, "fan_mode") == expected
        assert device["data"]["F"]["val"] == INITIAL_FAN_VAL[devtype]

    @pytest.mark.parametrize(("fan_mode", "val"), FAN_SET_CASES, ids=FAN_SET_IDS)
    async def test_f3_set_fan_mode_sends_pdf_values(
        self,
        hass: HomeAssistant,
        thermo,
        mock_client: AsyncMock,
        fan_mode: str,
        val: int,
    ):
        """F3 经 climate.set_fan_mode：下发恰一条单命令 (F, 0xCE, 15 或 45 或 75)，
        成功后 fan_mode 为目标档位，不下发开机命令。

        先推送另一档使状态变化可见。〔基线〕p54 低档 val=15、中档 val=45、高档
        val=75，type 保持原样。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)
        seed = 75 if fan_mode != "high" else 15
        await _push_entity_update(
            hass, device, "F", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _attr(hass, entity_id, "fan_mode") != fan_mode

        await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode)

        _assert_commands(mock_client, device, [("F", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode

    async def test_f4_unsupported_auto_fan_mode_rejected(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """F4 climate.set_fan_mode(auto)：fan_modes 没有 auto → 抛
        ServiceValidationError，不下发命令，fan_mode 保持工厂档位。

        〔配置〕规格书没有自动档的下发值。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="auto")

        mock_client.async_send_single_command.assert_not_called()
        assert _attr(hass, entity_id, "fan_mode") == INITIAL_FAN[devtype]

    async def test_f5_set_fan_mode_command_failure_keeps_state(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """F5 set_fan_mode(high) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（工厂档位）。

        〔配置〕命令成功之后才更新本地状态。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)
        assert before.attributes["fan_mode"] == INITIAL_FAN[devtype]
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="high")

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 附录 3.6 温控 tT 与 T：目标温度与当前温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestThermostatTemperature:
    """tT：目标温度，type 0x88，v 为实际值，val 为实际值乘 10；T：当前温度，只读。"""

    @pytest.mark.parametrize(
        ("io_key", "attribute", "io_data", "expected"), TEMP_CASES, ids=TEMP_IDS
    )
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        thermo,
        io_key: str,
        attribute: str,
        io_data: dict[str, Any],
        expected: float | None,
    ):
        """T1 逐实体信号 tT 与 T：有 v 取 v（v 优先于 val）；缺 v 时 type 0x08 的
        val 除以 10（185 → 18.5），val 大于 0x7FFF 按 16 位有符号数取负（0xFFE7 →
        -2.5）；type 0x1E 为异常数据 → None。

        工厂值为 tT 24.0 或 22.0、T 26.5 或 19.5，推送值均不同。〔基线〕p54 v 为
        实际温度值，val 为原始温度值；〔附录〕3.5.1 有符号与异常数据。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)
        assert _attr(hass, entity_id, attribute) != expected

        await _push_entity_update(hass, device, io_key, io_data)

        assert _attr(hass, entity_id, attribute) == expected

    async def test_t2_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, thermo
    ):
        """T2 全局刷新：hub 整表替换，tT、T 带 v 时取 v；去掉 v 后按 val 除以 10。
        装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p54 v 与 val 的关系。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                devtype,
                {
                    "tT": {"type": TYPE_SET_TEMP, "val": 260, "v": 26.0},
                    "T": {"type": 0x08, "val": 185, "v": 18.5},
                },
            ),
        )
        assert _attr(hass, entity_id, "temperature") == 26.0
        assert _attr(hass, entity_id, "current_temperature") == 18.5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                devtype,
                {
                    "tT": {"type": TYPE_SET_TEMP, "val": 250},
                    "T": {"type": 0x08, "val": 0xFFE7},
                },
            ),
        )
        assert _attr(hass, entity_id, "temperature") == 25.0
        assert _attr(hass, entity_id, "current_temperature") == -2.5
        assert device["data"]["tT"]["v"] == INITIAL_TARGET[devtype]

    @pytest.mark.parametrize(
        ("io_key", "attribute"),
        [("tT", "temperature"), ("T", "current_temperature")],
        ids=["target", "current"],
    )
    async def test_t3_missing_io_is_none_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        thermo,
        io_key: str,
        attribute: str,
    ):
        """T3 缺 IO：设备仍在表中但数据里没有 tT 或 T → 该温度属性为 None，实体保持
        可用（状态仍为工厂模式）。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _attr(hass, entity_id, attribute) is not None

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )

        assert _attr(hass, entity_id, attribute) is None
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(25.0, 250), (10.0, 100), (35.0, 350)],
        ids=["25", "min-10", "max-35"],
    )
    async def test_t4_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        thermo,
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """T4 经 climate.set_temperature：下发恰一条单命令 (tT, 0x88, 实际值乘 10)，
        val 为 int，成功后目标温度为设定值。

        〔基线〕p54 下发设定温度 25 摄氏度时 val=250，type 为 0x88；范围 10 至 35
        〔配置〕。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, device, [("tT", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == temperature

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(5.0, 100, 10.0), (40.0, 350, 35.0)],
        ids=["below-min", "above-max"],
    )
    async def test_t5_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        thermo,
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """T5 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：5.0 夹到
        10.0 下发 100，40.0 夹到 35.0 下发 350，目标温度为夹取后的值。

        〔配置〕温度范围 10 至 35（main 的范围，PDF 没有给出），越界值夹取。
        """
        _, device = thermo
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, device, [("tT", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    async def test_t6_set_temperature_command_failure_keeps_state(
        self, hass: HomeAssistant, thermo, mock_client: AsyncMock
    ):
        """T6 set_temperature(25.0) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（工厂目标温度）。

        〔配置〕命令成功之后才更新本地状态。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)
        assert before.attributes["temperature"] == INITIAL_TARGET[devtype]
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 25.0},
                blocking=True,
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 附录 3.6 温控可用性：设备缺失、缺 IO、推送恢复、刷新恢复 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_appendix_c3")
class TestThermostatAvailability:
    """缺设备 → climate unavailable，只有刷新恢复，推送不恢复；缺 IO 或 data 为空 → unknown。"""

    async def test_a1_missing_device_makes_climate_unavailable(
        self, hass: HomeAssistant, entry: ConfigEntry, thermo
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → climate unavailable。

        〔配置〕设备缺失即不可用。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state != STATE_UNAVAILABLE

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))

        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        ("push_io", "io_data", "expected_state"),
        [
            ("O", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
            ("MODE", {"type": TYPE_SET_CONFIG, "val": 5}, HVACMode.DRY),
        ],
        ids=["power-off", "mode-dry"],
    )
    async def test_a2_push_while_missing_climate(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        thermo,
        push_io: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后任一 IO 的逐实体推送不让 climate 恢复可用；回到设备表后 climate 可用并按推送值更新（O 为
        type 0x80 → off，MODE 为 5 → dry）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用；climate 订阅设备全部 IO 的信号。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        assert _state(hass, entity_id).state == expected_state

    async def test_a3_device_back_refresh_restores_climate(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        thermo,
    ):
        """A3 设备回到表中并带新值的全局刷新：先去掉设备（unavailable），再换成带
        新值的表 → climate 可用且取刷新后的模式、风速、tT 与 T。装载时的设备列表
        （夹具对象）不变。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(
            hass, entry, _table_with(devices, _set_ios(devtype, REFRESHED_IOS[devtype]))
        )

        assert _state(hass, entity_id).state == REFRESHED_MODE[devtype]
        assert _attr(hass, entity_id, "fan_mode") == REFRESHED_FAN[devtype]
        assert _attr(hass, entity_id, "temperature") == 26.0
        assert _attr(hass, entity_id, "current_temperature") == 18.5
        assert device["data"]["MODE"]["val"] == INITIAL_MODE_CODE[devtype]

    @pytest.mark.parametrize("io_key", ["O", "MODE"])
    async def test_a4_missing_power_or_mode_is_unknown(
        self, hass: HomeAssistant, entry: ConfigEntry, thermo, io_key: str
    ):
        """A4 缺 IO：设备仍在表中但数据里没有 O 或 MODE → climate 状态为 unknown
        （不是 unavailable）。

        〔配置〕IO 缺失值为未知，实体保持可用；开关机与模式都取不到时不伪造状态。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_a5_missing_fan_io_is_none_and_stays_available(
        self, hass: HomeAssistant, entry: ConfigEntry, thermo
    ):
        """A5 缺 F：设备仍在表中但数据里没有 F → fan_mode 为 None，状态仍为工厂
        模式。〔配置〕IO 缺失值为未知，实体保持可用。"""
        devtype, device = thermo
        entity_id = _climate_id(hass, device)
        assert _attr(hass, entity_id, "fan_mode") == INITIAL_FAN[devtype]

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, ("F",))
        )

        assert _attr(hass, entity_id, "fan_mode") is None
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]

    async def test_a6_empty_device_data_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        thermo,
    ):
        """A6 设备仍在表中但 data 为空字典 → climate unknown（不是 unavailable）；
        换回原表后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        devtype, device = thermo
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(hass, entry, _empty_data(devtype))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == INITIAL_MODE[devtype]
