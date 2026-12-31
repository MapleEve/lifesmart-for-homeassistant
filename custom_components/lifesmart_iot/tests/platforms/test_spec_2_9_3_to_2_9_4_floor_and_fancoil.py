"""
规格基线 2.9.3、2.9.4 温控器逐 IO 测试（SL_CP_DN、SL_CP_AIR）。

依据：规格基线 PDF v2.32 p55（2.9.3 SL_CP_DN 表）、p56（表 2-17-1 的 P5 与位定义）、
p57（2.9.4 SL_CP_AIR 表与表 2-18-1）、附录 3.1（p81 名称）、附录 3.5.1（p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B10 命名工厂（经 setup_integration_thermostats_2_9 装载 8 个型号各一台，
  本文件取 2.9.3 与 2.9.4 的 2 个型号，共 20 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 目标温度越界由 HA 服务层拦截，夹取直调实体的 async_set_temperature；下发断言
  mock_client 的 async_send_single_command；
- 〔基线〕SL_CP_DN 的 P1 的 type 最低位为开关，val 的 bit31 为模式（0 手动、1 自动）；
  〔配置〕手动映射为 heat；写模式时 type 保持当前值，保留 val 的其余位，已开机时只发
  一条，关机时先开机；
- 〔基线〕两个型号 P1 的其余位段（表 2-17-1、2-18-1）是各自独立的配置，按位段建数值
  与开关实体，写入时其余位保留；SL_CP_DN 的 bit18-17、bit16-15 没有取值定义，不建实体；
- 〔基线〕p55 SL_CP_DN 的 P2 继电器开关为 RW，但下发命令一栏为空；〔推论〕命令按附录 3.5
  （p86）的开关量定义取 (0x81, 1) 与 (0x80, 0)，待真机确认；
- 〔基线〕SL_CP_AIR 的 P1 的 type 最低位为开关，val 的 bit13-14 为模式（0 制冷、1 制热、
  2 通风），bit15-16 为风速（0 自动、1 至 3 为 1 至 3 档）；〔配置〕通风映射为
  fan_only，模式 3 没有映射，状态为 unknown；
- 〔配置〕SL_CP_DN 的室内温度 P4 与 SL_CP_AIR 的室内温度 P5 同时是 sensor 和 climate
  当前温度的来源，两者订阅同一个逐实体信号，一次推送同时更新两个实体；
- 〔基线〕p55 与 p57 目标温度的精度为 0.5，步长与下发值按 0.5 取整，val 为实际值乘
  10；目标温度范围 SL_CP_DN 为 5 至 40，SL_CP_AIR 为 10 至 35〔配置〕。
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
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
    EntityCategory,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceNotSupported,
    ServiceValidationError,
)
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.client.protocol import (
    LifeSmartPacketFactory,
    LifeSmartProtocol,
)
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.9.3、2.9.4 参数表 ===
# ============================================================================

FLOOR = "SL_CP_DN"
COIL = "SL_CP_AIR"
DEVTYPES = [FLOOR, COIL]
DEVTYPE_IDS = ["sl-cp-dn", "sl-cp-air"]

# 规格基线下发命令字面值。〔基线〕p55、p57 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# 修改 val 配置时 type 保持当前值。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_CONFIG = 0xCE
# 推送用的当前 type，故意不同于 0xCE 与 0x81，用来验证「type 保持当前值」。〔配置〕
TYPE_P1_ON = 0xFF
TYPE_P1_OFF = 0xFE
TYPE_TEMP = 0x88

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    FLOOR: (
        (CLIMATE_DOMAIN, None),
        (SWITCH_DOMAIN, "P2"),
        (NUMBER_DOMAIN, "P1_limit_temp"),
        (NUMBER_DOMAIN, "P1_outer_probe_diff"),
        (NUMBER_DOMAIN, "P1_inner_probe_diff"),
        (NUMBER_DOMAIN, "P1_temp_correction"),
        (SWITCH_DOMAIN, "P1_anti_freeze"),
        (SWITCH_DOMAIN, "P1_power_restore"),
        (SWITCH_DOMAIN, "P1_backlight"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P5"),
    ),
    COIL: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P2"),
        (NUMBER_DOMAIN, "P1_outer_probe_diff"),
        (NUMBER_DOMAIN, "P1_temp_correction"),
        (SWITCH_DOMAIN, "P1_power_restore"),
        (SWITCH_DOMAIN, "P1_backlight"),
        (SWITCH_DOMAIN, "P1_fan_fn"),
        (SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P5"),
    ),
}

# sensor (devtype, IO 键, 设备类, 单位, 状态类)。〔基线〕p55 P4、P5 与 p57 P3、P5；设备
# 类、单位与状态类〔配置〕：SL_CP_AIR 的 P3 是风速状态，为枚举，没有单位与状态类。
SENSOR_META = [
    (FLOOR, "P4", "temperature", "°C", "measurement"),
    (FLOOR, "P5", "temperature", "°C", "measurement"),
    (COIL, "P3", "enum", None, None),
    (COIL, "P5", "temperature", "°C", "measurement"),
]
SENSOR_META_IDS = ["floor-p4", "floor-p5", "coil-p3", "coil-p5"]

# SL_CP_DN P1：bit31 为模式。〔基线〕表 2-17-1 bit31 0 为手动、1 为自动；工厂低位为 0x05。
FLOOR_AUTO_VAL = (1 << 31) | 0x05
FLOOR_HEAT_VAL = 0x05
# (val, 期望状态)；自动期望先推送制热，制热期望从工厂的自动直接变化。
FLOOR_MODE_CASES = [
    (FLOOR_HEAT_VAL, HVACMode.HEAT),
    (0x00, HVACMode.HEAT),
    (FLOOR_AUTO_VAL, HVACMode.AUTO),
    (1 << 31, HVACMode.AUTO),
]
FLOOR_MODE_IDS = ["bit31-0-low-5", "bit31-0-low-0", "bit31-1-low-5", "bit31-1-low-0"]

# SL_CP_AIR P1：bit13-14 为模式，bit15-16 为风速，低位 0x03 原样保留。〔基线〕表 2-18-1；
# 〔配置〕通风为 fan_only，模式 3 没有映射。
COIL_MODES = {
    0: HVACMode.COOL,
    1: HVACMode.HEAT,
    2: HVACMode.FAN_ONLY,
    3: STATE_UNKNOWN,
}
COIL_FANS = {0: "auto", 1: "low", 2: "medium", 3: "high"}
# 4 种模式乘 4 档风速，去掉工厂值（制热、低速）共 15 种。
COIL_COMBO_CASES = [
    (mode, fan) for mode in range(4) for fan in range(4) if (mode, fan) != (1, 1)
]
COIL_COMBO_IDS = [f"mode{mode}-fan{fan}" for mode, fan in COIL_COMBO_CASES]
COIL_REFRESH_COMBOS = [(0, 0), (2, 3), (3, 2)]
COIL_REFRESH_IDS = ["mode0-fan0", "mode2-fan3", "mode3-fan2"]

# climate 用到的 IO（一次推送会同时更新 climate）。〔配置〕当前温度来自 sensor 的 IO。
CLIMATE_IOS = {FLOOR: {"P1", "P3", "P4"}, COIL: {"P1", "P4", "P5"}}

# 〔基线〕表 2-17-1：SL_CP_DN 的 P1 各位段。自动、限温 45、控温模式 2、时段模式 1、
# 外置探头差 (10-10)/5、内置探头差 (3-10)/5、温度修正 4/2+5、停电后来电状态 1。
FLOOR_CONFIG_VAL = (
    (1 << 31)
    | (5 << 19)
    | (2 << 17)
    | (1 << 15)
    | (10 << 11)
    | (3 << 8)
    | (4 << 3)
    | 0b010
)
# 〔基线〕表 2-18-1：SL_CP_AIR 的 P1 各位段。风速 1、模式 1、外置探头回差 4/2、温度修正
# 2/2+5、背光 1。
COIL_CONFIG_VAL = (1 << 15) | (1 << 13) | (4 << 8) | (2 << 3) | 0b010
CONFIG_VALS = {FLOOR: FLOOR_CONFIG_VAL, COIL: COIL_CONFIG_VAL}
# (型号, 实体键, 起始位, 掩码, 上面配置的读数, 设定值, 设定值的位段码, 下限, 上限, 步长)。
CONFIG_NUMBERS = [
    (FLOOR, "P1_limit_temp", 19, 0x3F, 45.0, 60.0, 20, 40, 103, 1),
    (FLOOR, "P1_outer_probe_diff", 11, 0xF, 0.0, -1.2, 4, -2.0, 1.0, 0.2),
    (FLOOR, "P1_inner_probe_diff", 8, 0x7, -1.4, -0.6, 7, -2.0, -0.6, 0.2),
    (FLOOR, "P1_temp_correction", 3, 0x1F, 7.0, 20.5, 31, 5, 20.5, 0.5),
    (COIL, "P1_outer_probe_diff", 8, 0x1F, 2.0, 15.5, 31, 0, 15.5, 0.5),
    (COIL, "P1_temp_correction", 3, 0x1F, 6.0, 5.0, 0, 5, 20.5, 0.5),
]
CONFIG_NUMBER_IDS = [f"{case[0]}-{case[1]}" for case in CONFIG_NUMBERS]
# (型号, 实体键, 位, 上面配置的状态)。
CONFIG_SWITCHES = [
    (FLOOR, "P1_anti_freeze", 2, STATE_OFF),
    (FLOOR, "P1_power_restore", 1, STATE_ON),
    (FLOOR, "P1_backlight", 0, STATE_OFF),
    (COIL, "P1_power_restore", 2, STATE_OFF),
    (COIL, "P1_backlight", 1, STATE_ON),
    (COIL, "P1_fan_fn", 0, STATE_OFF),
]
CONFIG_SWITCH_IDS = [f"{case[0]}-{case[1]}" for case in CONFIG_SWITCHES]

# 全部实体 (devtype, domain, IO 键)。
ENTITY_CASES = [
    (devtype, domain, io_key)
    for devtype in DEVTYPES
    for domain, io_key in SPEC_ENTITIES[devtype]
]
ENTITY_IDS = [
    f"{devtype.lower()}-{domain}-{(io_key or 'device').lower()}".replace("_", "-")
    for devtype, domain, io_key in ENTITY_CASES
]

# 缺设备期间发送的推送 (推送 IO 键, 推送值, 期望状态)。浮点期望按数值比较。
AVAIL_PUSH: dict[tuple[str, str, str | None], tuple[str, dict[str, Any], Any]] = {
    (FLOOR, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (FLOOR, SWITCH_DOMAIN, "P2"): (
        "P2",
        {"type": TYPE_OFF, "val": 0},
        STATE_OFF,
    ),
    (FLOOR, SENSOR_DOMAIN, "P4"): (
        "P4",
        {"type": 0x08, "val": 199, "v": 19.9},
        19.9,
    ),
    (FLOOR, SENSOR_DOMAIN, "P5"): ("P5", {"type": 0x08, "val": 270}, 27.0),
    (COIL, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (COIL, BINARY_SENSOR_DOMAIN, "P2"): ("P2", {"type": TYPE_OFF, "val": 0}, STATE_OFF),
    (COIL, SENSOR_DOMAIN, "P3"): ("P3", {"val": 2}, "medium"),
    (COIL, SENSOR_DOMAIN, "P5"): ("P5", {"type": 0x08, "val": 186}, 18.6),
}
for _devtype, _key, _, _, _value, *_ in CONFIG_NUMBERS:
    AVAIL_PUSH[(_devtype, NUMBER_DOMAIN, _key)] = (
        "P1",
        {"type": TYPE_ON, "val": CONFIG_VALS[_devtype]},
        _value,
    )
for _devtype, _key, _, _switch_state in CONFIG_SWITCHES:
    AVAIL_PUSH[(_devtype, SWITCH_DOMAIN, _key)] = (
        "P1",
        {"type": TYPE_ON, "val": CONFIG_VALS[_devtype]},
        _switch_state,
    )
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    FLOOR: {
        "P1": {"type": TYPE_ON, "val": FLOOR_HEAT_VAL},
        "P2": {"type": TYPE_OFF, "val": 0},
        "P4": {"type": 0x08, "val": 199},
        "P5": {"type": 0x08, "val": 270},
    },
    COIL: {
        "P1": {"type": TYPE_ON, "val": (2 << 15) | 0x03},
        "P2": {"type": TYPE_OFF, "val": 0},
        "P3": {"val": 2},
        "P5": {"type": 0x08, "val": 186},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (FLOOR, CLIMATE_DOMAIN, None): HVACMode.HEAT,
    (FLOOR, SWITCH_DOMAIN, "P2"): STATE_OFF,
    # P1 val 为 0x05：防冻与背光为 1，其余位段为 0
    (FLOOR, NUMBER_DOMAIN, "P1_limit_temp"): 40.0,
    (FLOOR, NUMBER_DOMAIN, "P1_outer_probe_diff"): -2.0,
    (FLOOR, NUMBER_DOMAIN, "P1_inner_probe_diff"): -2.0,
    (FLOOR, NUMBER_DOMAIN, "P1_temp_correction"): 5.0,
    (FLOOR, SWITCH_DOMAIN, "P1_anti_freeze"): STATE_ON,
    (FLOOR, SWITCH_DOMAIN, "P1_power_restore"): STATE_OFF,
    (FLOOR, SWITCH_DOMAIN, "P1_backlight"): STATE_ON,
    (FLOOR, SENSOR_DOMAIN, "P4"): 19.9,
    (FLOOR, SENSOR_DOMAIN, "P5"): 27.0,
    (COIL, CLIMATE_DOMAIN, None): HVACMode.COOL,
    (COIL, BINARY_SENSOR_DOMAIN, "P2"): STATE_OFF,
    # P1 val 的低位为 0x03：背光与风机 Fn 为 1，其余配置位为 0
    (COIL, NUMBER_DOMAIN, "P1_outer_probe_diff"): 0.0,
    (COIL, NUMBER_DOMAIN, "P1_temp_correction"): 5.0,
    (COIL, SWITCH_DOMAIN, "P1_power_restore"): STATE_OFF,
    (COIL, SWITCH_DOMAIN, "P1_backlight"): STATE_ON,
    (COIL, SWITCH_DOMAIN, "P1_fan_fn"): STATE_ON,
    (COIL, SENSOR_DOMAIN, "P3"): "medium",
    (COIL, SENSOR_DOMAIN, "P5"): 18.6,
}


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


def _entity_ios(devtype: str, io_key: str | None) -> set[str]:
    """实体用到的 IO：climate 见 CLIMATE_IOS，其余为实体键里的 IO 键。"""
    return CLIMATE_IOS[devtype] if io_key is None else {io_key.partition("_")[0]}


def _coil_val(mode_bits: int, fan_bits: int) -> int:
    """SL_CP_AIR P1 的 val：bit15-16 为风速，bit13-14 为模式，低位 0x03 原样保留。"""
    return (fan_bits << 15) | (mode_bits << 13) | 0x03


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """浮点期望按数值比较（状态字符串可能为 19.9 或 19.90），其余按字符串比较。"""
    if isinstance(expected, float):
        assert _float_state(hass, entity_id) == expected
    else:
        assert _state(hass, entity_id).state == expected


@pytest.fixture
def devices(mock_thermostat_devices_2_9: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 8 台设备（夹具对象）。"""
    return mock_thermostat_devices_2_9


@pytest.fixture
def entry(setup_integration_thermostats_2_9: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_thermostats_2_9


@pytest.fixture
def floor_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_CP_DN 设备。"""
    return _find_device(devices, FLOOR)


@pytest.fixture
def coil_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_CP_AIR 设备。"""
    return _find_device(devices, COIL)


# ============================================================================
# === 设备层：实体集合、model、climate 与 sensor 属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestDeviceLevel:
    """SL_CP_DN、SL_CP_AIR 各一台：实体注册表集合、设备注册表条目、实体属性。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：SL_CP_DN 为 climate、switch P2、P1 的 4
        个数值与 3 个开关、sensor P4、P5 共 11 个；SL_CP_AIR 为 climate、binary_sensor
        P2、P1 的 2 个数值与 3 个开关、sensor P3、P5 共 9 个，不多不少。

        〔基线〕p55、p57 IO idx 列与 RW 列、表 2-17-1、表 2-18-1；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)
        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }

        assert _registry_entities(hass, device) == expected
        assert len(expected) == {FLOOR: 11, COIL: 9}[devtype]

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g2_device_registry_model_and_name(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype，name 为设备名。

        〔推论〕model 取 devtype；name 取工厂设备名。
        """
        device = _find_device(devices, devtype)
        device_entry = _device_entry(hass, device)

        assert "fullCls" not in device
        assert device_entry.model == devtype
        assert device_entry.name == device["name"]

    async def test_g3_floor_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, floor_device: dict[str, Any]
    ):
        """G3 SL_CP_DN climate：hvac_modes 为 off、heat、auto，没有风速，温度范围 5
        至 40，特性为开关机加目标温度；初始：工厂 P1 的 bit31 为 1、P3 的 v 为 23.5、
        P4 的 v 为 21.5 → auto、目标 23.5、当前 21.5。

        〔基线〕表 2-17-1 bit31 模式、p55 P3、P4 的 v；hvac_modes 顺序、温度范围与
        特性〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == expected_modes
        assert entity.entity_description.fan_modes == ()
        assert "fan_modes" not in state.attributes
        assert (entity.min_temp, entity.max_temp) == (5.0, 40.0)
        assert entity.supported_features == features
        assert state.state == HVACMode.AUTO
        assert state.attributes["temperature"] == 23.5
        assert state.attributes["current_temperature"] == 21.5
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert state.attributes["min_temp"] == 5.0
        assert state.attributes["max_temp"] == 40.0
        assert state.attributes["supported_features"] == features

    async def test_g4_coil_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, coil_device: dict[str, Any]
    ):
        """G4 SL_CP_AIR climate：hvac_modes 为 off、cool、heat、fan_only，fan_modes
        为 auto、low、medium、high，温度范围 10 至 35，特性为开关机加风速加目标温度；
        初始：工厂 P1 为开、模式 1、风速 1，P4 的 v 为 25.0，P5 的 v 为 22.5 → heat、
        low、目标 25.0、当前 22.5。

        〔基线〕表 2-18-1 bit13-14 与 bit15-16、p57 P4、P5 的 v；hvac_modes 顺序、
        温度范围与特性〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = [
            HVACMode.OFF,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.FAN_ONLY,
        ]
        expected_fans = ["auto", "low", "medium", "high"]
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == expected_modes
        assert list(entity.fan_modes) == expected_fans
        assert (entity.min_temp, entity.max_temp) == (10.0, 35.0)
        assert entity.supported_features == features
        assert state.state == HVACMode.HEAT
        assert state.attributes["fan_mode"] == "low"
        assert state.attributes["temperature"] == 25.0
        assert state.attributes["current_temperature"] == 22.5
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert list(state.attributes["fan_modes"]) == expected_fans
        assert state.attributes["min_temp"] == 10.0
        assert state.attributes["max_temp"] == 35.0
        assert state.attributes["supported_features"] == features

    @pytest.mark.parametrize(
        ("devtype", "step"), [(FLOOR, 0.5), (COIL, 0.5)], ids=DEVTYPE_IDS
    )
    async def test_g7_target_temperature_step(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        step: float,
    ):
        """G7 目标温度步长为 0.5，当前温度仍按 0.1 显示。

        〔基线〕p55、p57 目标温度精度为 0.5，室内温度精度为 0.1。
        """
        entity_id = _climate_id(hass, _find_device(devices, devtype))
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        assert _attr(hass, entity_id, "target_temp_step") == step
        assert entity.precision == 0.1

    async def test_g5_binary_sensor_description_and_initial_state(
        self, hass: HomeAssistant, coil_device: dict[str, Any]
    ):
        """G5 SL_CP_AIR 的 binary_sensor P2：key P2、device_class opening、处理器
        type_bit_0_switch；初始：工厂 type 0x81 → on。

        〔基线〕p57 P2 阀门状态（R）按 type 最低位表示开关；设备类与处理器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, coil_device, "P2")
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description
        state = _state(hass, entity_id)

        assert description.key == "P2"
        assert description.device_class == "opening"
        assert description.ios["P2"].processor_type == "type_bit_0_switch"
        assert state.state == STATE_ON
        assert state.attributes.get("device_class") == "opening"

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "state_class"),
        SENSOR_META,
        ids=SENSOR_META_IDS,
    )
    async def test_g6_sensor_description_and_metadata(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str | None,
        unit: str | None,
        state_class: str | None,
    ):
        """G6 sensor 实体描述与状态属性：key 为 IO 键、device_class、单位、
        state_class；SL_CP_AIR 的 P3 为风速状态枚举，没有单位与状态类。

        〔基线〕p55 P4、P5 与 p57 P5 的单位为摄氏度；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == state_class
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == state_class


# ============================================================================
# === SL_CP_DN climate：P1 开关与模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFloorPower:
    """P1：type 最低位为开关，val 的 bit31 为模式（0 手动、1 自动）。"""

    @pytest.mark.parametrize(("val", "expected"), FLOOR_MODE_CASES, ids=FLOOR_MODE_IDS)
    async def test_p1_entity_update_decodes_bit31(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        val: int,
        expected: str,
    ):
        """P1 逐实体信号 P1 {type 0x81, val}：bit31 为 0 → heat，bit31 为 1 → auto，
        低位不影响解析。

        自动期望先推送制热；制热期望从工厂的自动直接变化。〔基线〕表 2-17-1 bit31
        0 为手动、1 为自动；手动映射为 heat〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)
        if expected == HVACMode.AUTO:
            await _push_entity_update(
                hass, floor_device, "P1", {"type": TYPE_ON, "val": FLOOR_HEAT_VAL}
            )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_ON, "val": val}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("val", "expected"), FLOOR_MODE_CASES, ids=FLOOR_MODE_IDS)
    async def test_p2_global_refresh_decodes_bit31(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        floor_device: dict[str, Any],
        val: int,
        expected: str,
    ):
        """P2 全局刷新：hub 整表替换，自动期望先刷成制热，再刷成目标 val → 按 bit31
        解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕表 2-17-1 bit31。
        """
        entity_id = _climate_id(hass, floor_device)
        if expected == HVACMode.AUTO:
            await _global_refresh_with_replaced_table(
                hass,
                entry,
                _set_ios(FLOOR, {"P1": {"type": TYPE_ON, "val": FLOOR_HEAT_VAL}}),
            )
        assert _state(hass, entity_id).state != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P1": {"type": TYPE_ON, "val": val}})
        )

        assert _state(hass, entity_id).state == expected
        assert floor_device["data"]["P1"]["val"] == FLOOR_AUTO_VAL

    async def test_p3_power_type_decides_off_and_unknown(
        self, hass: HomeAssistant, floor_device: dict[str, Any]
    ):
        """P3 逐实体信号 P1：type 为偶数 → off（与 val 无关）；缺 type 或 type 非
        int（字符串、bool）→ unknown，实体保持可用。

        〔基线〕p55 type 最低位表示开机状态；非 int 的 type〔推论〕。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _state(hass, entity_id).state == HVACMode.AUTO

        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_OFF, "val": FLOOR_AUTO_VAL}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF

        for bad_io in (
            {"val": FLOOR_AUTO_VAL},
            {"type": "bad", "val": FLOOR_AUTO_VAL},
            {"type": True, "val": FLOOR_AUTO_VAL},
        ):
            await _push_entity_update(
                hass, floor_device, "P1", {"type": TYPE_OFF, "val": 0}
            )
            assert _state(hass, entity_id).state == HVACMode.OFF
            await _push_entity_update(hass, floor_device, "P1", bad_io)
            assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_p4_set_hvac_mode_heat_preserves_low_bits(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P4 已开机时经 climate.set_hvac_mode(heat)：只下发一条 (P1, 当前 type, 0x05)
        （bit31 清零，低位 0x05 原样保留），成功后状态为 heat。

        〔基线〕p55 修改 val 配置时 type 保持当前值，val 等于要配置的值。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_P1_ON, "val": FLOOR_AUTO_VAL}
        )
        assert _state(hass, entity_id).state == HVACMode.AUTO

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
        )

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_P1_ON, 0x05)],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_p5_set_hvac_mode_auto_sets_bit31(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P5 关机时经 climate.set_hvac_mode(auto)：先下发 (P1, 0x81, 1)，再下发
        (P1, 最低位已变为 1 的当前 type, bit31 置位且低位 0x05 原样保留)，成功后状态为
        auto。第二条命令不会把设备重新关掉。

        〔基线〕表 2-17-1 bit31 为 1 表示自动，type 最低位为开机状态。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_P1_OFF, "val": FLOOR_HEAT_VAL}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
        )

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_ON, 1), ("P1", TYPE_P1_ON, FLOOR_AUTO_VAL)],
        )
        assert _state(hass, entity_id).state == HVACMode.AUTO

    async def test_p6_turn_off_then_turn_on(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P6 经 climate.turn_off 下发 (P1, 0x80, 0) → off；再 turn_on 下发
        (P1, 0x81, 1) → 按保留的 val 回到 auto。

        〔基线〕p55 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, floor_device)

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_OFF, 0), ("P1", TYPE_ON, 1)],
        )
        assert _state(hass, entity_id).state == HVACMode.AUTO

    async def test_p7_unsupported_cool_and_fan_mode_rejected(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P7 climate.set_hvac_mode(cool) 抛 ServiceValidationError（hvac_modes 只有
        off、heat、auto）；climate.set_fan_mode 抛 ServiceNotSupported（没有风速
        特性）；都不下发命令，状态保持 auto。

        〔基线〕表 2-17-1 的模式只有手动与自动，p55 没有风速。
        """
        entity_id = _climate_id(hass, floor_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.COOL.value
            )
        with pytest.raises(ServiceNotSupported):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="low")

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.AUTO

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.HEAT.value}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["set-hvac-mode", "turn-off"],
    )
    async def test_p8_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """P8 下发返回非 0：set_hvac_mode(heat) 与 turn_off 都抛 command_failed，
        状态与属性保持原值（auto）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, floor_device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.AUTO
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


    @pytest.mark.parametrize(
        "io_data",
        [{"val": FLOOR_AUTO_VAL}, {"type": TYPE_P1_OFF}],
        ids=["type-unknown", "val-unknown"],
    )
    async def test_p9_nothing_sent_when_type_or_val_unknown(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
    ):
        """P9 P1 的当前 type 或 val 未知时设模式：抛 io_state_unknown，一条命令都不发
        （含开机），状态不变。

        〔基线〕p55 type 保持当前值；PDF 没有给出数值，不能猜。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(hass, floor_device, "P1", io_data)
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
            )

        assert exc_info.value.translation_key == "io_state_unknown"
        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id) == before

    async def test_p10_config_failure_after_power_on_shows_powered_on(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P10 关机时设自动：开机成功而模式命令失败 → 抛 command_failed，状态为开机且
        保持原模式 heat，不显示成自动。

        〔配置〕状态只反映已经成功的命令。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_P1_OFF, "val": FLOOR_HEAT_VAL}
        )
        mock_client.async_send_single_command.side_effect = [0, 1]

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
            )

        assert exc_info.value.translation_key == "command_failed"
        assert _state(hass, entity_id).state == HVACMode.HEAT

    def test_p11_auto_mode_value_encodes_for_8888(self):
        """P11 自动模式的 P1（bit31 为 1，超出有符号 32 位）能编码成 8888 下发包，解回来
        的值与类型不变。

        〔基线〕表 2-17-1 bit31 为 1 表示自动。
        """
        packet = LifeSmartPacketFactory("AGT/me", "AGT").build_epset_packet(
            "floor", "P1", TYPE_P1_ON, FLOOR_AUTO_VAL
        )

        _, decoded = LifeSmartProtocol().decode(packet)

        args = decoded[1]["args"]
        assert (args["key"], args["type"], args["val"]) == (
            "P1",
            TYPE_P1_ON,
            FLOOR_AUTO_VAL,
        )


# ============================================================================
# === SL_CP_DN climate：P3 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFloorTarget:
    """P3：目标温度，val 除以 10 为实际值，v 为实际值；范围 5 至 40。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": TYPE_SET_CONFIG, "val": 255, "v": 25.5}, 25.5),
            ({"type": TYPE_SET_CONFIG, "val": 260}, 26.0),
            ({"type": TYPE_SET_CONFIG, "val": 260, "v": 25.5}, 25.5),
        ],
        ids=["with-v", "val-only", "v-wins-over-val"],
    )
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 P3：有 v 取 v（v 与 val 不一致时以 v 为准）；缺 v 时 val
        除以 10（260 → 26.0）。

        工厂值为 23.5，推送值均不同。〔基线〕p55 val 为原始温度值，真实温度为原始值
        除以 10，v 为实际值。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _attr(hass, entity_id, "temperature") == 23.5

        await _push_entity_update(hass, floor_device, "P3", io_data)

        assert _attr(hass, entity_id, "temperature") == expected

    async def test_t2_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, floor_device: dict[str, Any]
    ):
        """T2 全局刷新：hub 整表替换，P3 带 v 取 v；去掉 v 后按 val 除以 10。装载时
        交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p55 v 与 val 的关系。
        """
        entity_id = _climate_id(hass, floor_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                FLOOR, {"P3": {"type": TYPE_SET_CONFIG, "val": 255, "v": 25.5}}
            ),
        )
        assert _attr(hass, entity_id, "temperature") == 25.5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FLOOR, {"P3": {"type": TYPE_SET_CONFIG, "val": 260}}),
        )
        assert _attr(hass, entity_id, "temperature") == 26.0
        assert floor_device["data"]["P3"]["v"] == 23.5

    async def test_t3_missing_io_is_none_and_stays_available(
        self, hass: HomeAssistant, entry: ConfigEntry, floor_device: dict[str, Any]
    ):
        """T3 缺 IO：设备仍在表中但数据里没有 P3 → 目标温度为 None，实体保持可用
        （状态仍为 auto）。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _attr(hass, entity_id, "temperature") == 23.5

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P3",))
        )

        assert _attr(hass, entity_id, "temperature") is None
        assert _state(hass, entity_id).state == HVACMode.AUTO

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(25.5, 255), (5.0, 50), (40.0, 400), (25.3, 255), (25.7, 255)],
        ids=["25-5", "min-5", "max-40", "round-up", "round-down"],
    )
    async def test_t4_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """T4 经 climate.set_temperature：下发恰一条单命令 (P3, 当前 type, 实际值乘
        10)，按 0.5 取整，val 为 int，成功后目标温度为下发的值。

        〔基线〕p55 修改 val 时 type 保持当前值，val 为原始温度值，精度为 0.5；范围 5 至
        40〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P3", {"type": TYPE_TEMP, "val": 200, "v": 20.0}
        )

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, floor_device, [("P3", TYPE_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == val / 10

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(2.0, 50, 5.0), (45.0, 400, 40.0)],
        ids=["below-min", "above-max"],
    )
    async def test_t5_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """T5 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：2.0 夹到
        5.0 下发 50，45.0 夹到 40.0 下发 400，目标温度为夹取后的值。

        〔配置〕温度范围 5 至 40，越界值夹取。
        """
        entity_id = _climate_id(hass, floor_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, floor_device, [("P3", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    async def test_t6_set_temperature_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T6 set_temperature(25.5) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（目标 23.5）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, floor_device)
        before = _state(hass, entity_id)
        assert before.attributes["temperature"] == 23.5
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 25.5},
                blocking=True,
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


    async def test_t7_not_sent_when_current_type_unknown(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T7 P3 的推送不带 type 时设温：抛 io_state_unknown，不下发，目标温度不变；
        同时带 hvac_mode 时模式命令也不发。

        〔基线〕p55 type 保持当前值；PDF 没有给出数值，不能猜。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(hass, floor_device, "P3", {"val": 200, "v": 20.0})

        for extra in ({}, {"hvac_mode": HVACMode.HEAT.value}):
            with pytest.raises(ServiceValidationError) as exc_info:
                await _climate_call(
                    hass,
                    SERVICE_SET_TEMPERATURE,
                    entity_id,
                    **{ATTR_TEMPERATURE: 25.0, **extra},
                )
            assert exc_info.value.translation_key == "io_state_unknown"

        mock_client.async_send_single_command.assert_not_called()
        assert _attr(hass, entity_id, "temperature") == 20.0
        assert _state(hass, entity_id).state == HVACMode.AUTO

    async def test_t8_set_temperature_with_hvac_mode(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T8 climate.set_temperature 同时带 hvac_mode：先设模式，再设温度。"""
        entity_id = _climate_id(hass, floor_device)

        await _climate_call(
            hass,
            SERVICE_SET_TEMPERATURE,
            entity_id,
            **{ATTR_TEMPERATURE: 25.0, "hvac_mode": HVACMode.HEAT.value},
        )

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_ON, FLOOR_HEAT_VAL), ("P3", TYPE_SET_CONFIG, 250)],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert _attr(hass, entity_id, "temperature") == 25.0


# ============================================================================
# === P1 的配置位：数值与开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestConfigBits:
    """表 2-17-1、表 2-18-1 的配置位段：读写、保留其余位、同一 IO 的实体互相同步。"""

    async def _push_config(self, hass, device, io_type: int) -> int:
        val = CONFIG_VALS[device["devtype"]]
        await _push_entity_update(hass, device, "P1", {"type": io_type, "val": val})
        return val

    @staticmethod
    async def _set_number(hass, entity_id: str, value: float) -> None:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, "value": value},
            blocking=True,
        )

    @pytest.mark.parametrize(
        "io_type", [TYPE_P1_ON, TYPE_P1_OFF], ids=["powered-on", "powered-off"]
    )
    @pytest.mark.parametrize("case", CONFIG_NUMBERS, ids=CONFIG_NUMBER_IDS)
    async def test_b1_number_reads_and_writes_its_bits(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        case: tuple,
        io_type: int,
    ):
        """B1 按表内公式读数；设值只下发一条 (P1, 当前 type, 只改该位段的 val)，不改变
        开关机；配置类实体，范围与步长由位段宽度和公式得出。

        〔基线〕表 2-17-1、表 2-18-1 的公式；p55、p57 type 保持当前值。
        """
        devtype, key, shift, mask, value, new_value, code, low, high, step = case
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, key)
        val = await self._push_config(hass, device, io_type)
        attributes = _state(hass, entity_id).attributes

        assert _float_state(hass, entity_id) == value
        assert (attributes["min"], attributes["max"], attributes["step"]) == (
            low,
            high,
            step,
        )
        assert (
            er.async_get(hass).async_get(entity_id).entity_category
            is EntityCategory.CONFIG
        )

        await self._set_number(hass, entity_id, new_value)

        expected = (val & ~(mask << shift)) | (code << shift)
        _assert_commands(mock_client, device, [("P1", io_type, expected)])
        assert _float_state(hass, entity_id) == new_value

    @pytest.mark.parametrize("case", CONFIG_SWITCHES, ids=CONFIG_SWITCH_IDS)
    async def test_b2_switch_reads_and_writes_its_bit(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        case: tuple,
    ):
        """B2 位为 1 即开；开与关都下发 (P1, 当前 type, 只改该位的 val)。

        〔基线〕表 2-17-1 bit2-0、表 2-18-1 bit2-0；位的含义 PDF 只有名称〔推论〕。
        """
        devtype, key, bit, state = case
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, key)
        val = await self._push_config(hass, device, TYPE_P1_OFF)
        assert _state(hass, entity_id).state == state

        for service, new_state, new_val in (
            (SERVICE_TURN_ON, STATE_ON, val | (1 << bit)),
            (SERVICE_TURN_OFF, STATE_OFF, val & ~(1 << bit)),
        ):
            mock_client.async_send_single_command.reset_mock()
            await hass.services.async_call(
                SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
            )
            _assert_commands(mock_client, device, [("P1", TYPE_P1_OFF, new_val)])
            assert _state(hass, entity_id).state == new_state

    async def test_b3_entities_on_the_same_io_stay_in_sync(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """B3 设备没有回推时，一个实体写入后同一 IO 的其他实体用的是新值：先改限温值，
        再改外置探头差，再设手动模式，每条命令都带上之前的修改；climate 开机后，配置
        实体下发的 type 最低位也为 1。

        〔配置〕命令成功后把新的 type 与 val 发给同一 IO 的实体。
        """
        climate_id = _climate_id(hass, floor_device)
        val = await self._push_config(hass, floor_device, TYPE_P1_OFF)
        limit = _entity_id(hass, NUMBER_DOMAIN, floor_device, "P1_limit_temp")
        outer = _entity_id(hass, NUMBER_DOMAIN, floor_device, "P1_outer_probe_diff")

        await self._set_number(hass, limit, 40)
        await _climate_call(hass, SERVICE_TURN_ON, climate_id)
        await self._set_number(hass, outer, 1.0)
        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, climate_id, hvac_mode=HVACMode.HEAT.value
        )

        first = val & ~(0x3F << 19)
        second = first | (15 << 11)
        _assert_commands(
            mock_client,
            floor_device,
            [
                ("P1", TYPE_P1_OFF, first),
                ("P1", TYPE_ON, 1),
                ("P1", TYPE_P1_ON, second),
                ("P1", TYPE_P1_ON, second & ~(1 << 31)),
            ],
        )

    async def test_b4_parallel_writes_do_not_overwrite_each_other(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """B4 两个配置并行写入（如场景）：写入按 IO 串行，最后一条命令含两处修改。"""
        val = await self._push_config(hass, floor_device, TYPE_P1_ON)
        limit = _entity_id(hass, NUMBER_DOMAIN, floor_device, "P1_limit_temp")
        backlight = _entity_id(hass, SWITCH_DOMAIN, floor_device, "P1_backlight")

        async def _slow_send(*args):
            await asyncio.sleep(0)
            return 0

        mock_client.async_send_single_command.side_effect = _slow_send

        await asyncio.gather(
            self._set_number(hass, limit, 40),
            hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: backlight},
                blocking=True,
            ),
        )

        sent = mock_client.async_send_single_command.await_args_list
        assert len(sent) == 2
        assert sent[-1].args[4] == (val & ~(0x3F << 19)) | 1

    @pytest.mark.parametrize(
        ("io_data", "return_value", "key"),
        [
            ({"val": FLOOR_CONFIG_VAL}, 0, "io_state_unknown"),
            ({"type": TYPE_P1_ON}, 0, "io_state_unknown"),
            ({"type": TYPE_P1_ON, "val": FLOOR_CONFIG_VAL}, 1, "command_failed"),
        ],
        ids=["type-unknown", "val-unknown", "command-failed"],
    )
    async def test_b5_not_sent_or_failed_keeps_state(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
        return_value: int,
        key: str,
    ):
        """B5 当前 type 或 val 未知时不下发；命令返回非 0 时抛错；状态都不变。"""
        await _push_entity_update(hass, floor_device, "P1", io_data)
        limit = _entity_id(hass, NUMBER_DOMAIN, floor_device, "P1_limit_temp")
        backlight = _entity_id(hass, SWITCH_DOMAIN, floor_device, "P1_backlight")
        before = [_state(hass, entity_id) for entity_id in (limit, backlight)]
        mock_client.async_send_single_command.return_value = return_value

        with pytest.raises(HomeAssistantError) as number_error:
            await self._set_number(hass, limit, 50)
        with pytest.raises(HomeAssistantError) as switch_error:
            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: backlight},
                blocking=True,
            )

        assert number_error.value.translation_key == key
        assert switch_error.value.translation_key == key
        assert mock_client.async_send_single_command.await_count == (
            0 if key == "io_state_unknown" else 2
        )
        assert [_state(hass, entity_id) for entity_id in (limit, backlight)] == before


# ============================================================================
# === SL_CP_DN switch P2、sensor P4（与 climate 共用）、sensor P5 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFloorRelayAndSensors:
    """P2 继电器开关（type 最低位）、P4 室内温度（同时是 climate 当前温度）、P5 底板
    温度。"""

    @pytest.mark.parametrize(
        ("io_type", "expected"),
        [(TYPE_OFF, STATE_OFF), (TYPE_ON, STATE_ON)],
        ids=["type-0x80-off", "type-0x81-on"],
    )
    async def test_r1_relay_entity_update_follows_type(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_type: int,
        expected: str,
    ):
        """R1 逐实体信号 P2：type 0x80 → off，type 0x81 → on，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p55 P2
        type%2==1 表示打开，type%2==0 表示关闭。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, floor_device, "P2")
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, floor_device, "P2", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, floor_device, "P2", {"type": io_type, "val": 1}
        )

        assert _state(hass, entity_id).state == expected

    async def test_r2_relay_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        floor_device: dict[str, Any],
    ):
        """R2 全局刷新：P2 改为 type 0x80 → off；去掉 P2 → unknown（不是
        unavailable）；换回原表 → 回到 on。装载时交给 hub 的设备列表不变。

        〔基线〕p55 type%2==0 表示关闭；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, floor_device, "P2")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P2": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P2",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("service", "command", "seed_type", "expected"),
        [
            (SERVICE_TURN_ON, ("P2", TYPE_ON, 1), TYPE_OFF, STATE_ON),
            (SERVICE_TURN_OFF, ("P2", TYPE_OFF, 0), TYPE_ON, STATE_OFF),
        ],
        ids=["turn-on", "turn-off"],
    )
    async def test_r3_relay_switch_sends_command(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        command: tuple[str, int, int],
        seed_type: int,
        expected: str,
    ):
        """R3 switch.turn_on 下发 (P2, 0x81, 1)，turn_off 下发 (P2, 0x80, 0)；失败时
        抛 command_failed，状态不变。

        〔基线〕p55 P2 为 RW；〔附录〕p86 bit7 为 1 表示输出、bit6-1 为 0 表示开关量、
        bit0 为开关状态。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, floor_device, "P2")
        await _push_entity_update(
            hass, floor_device, "P2", {"type": seed_type, "val": 0}
        )
        before = _state(hass, entity_id)
        assert before.state != expected

        mock_client.async_send_single_command.return_value = 1
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
            )
        assert _state(hass, entity_id) == before

        mock_client.async_send_single_command.reset_mock()
        mock_client.async_send_single_command.return_value = 0
        await hass.services.async_call(
            SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )
        _assert_commands(mock_client, floor_device, [command])
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 199, "v": 19.9}, 19.9),
            ({"type": 0x08, "val": 186}, 18.6),
        ],
        ids=["with-v", "val-only"],
    )
    async def test_s1_p4_push_updates_sensor_and_climate_current(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """S1 对 P4 的一次逐实体推送同时更新 sensor.P4（val 除以 10）与 climate 的
        当前温度（有 v 取 v，缺 v 取 val 除以 10）。

        工厂值为 21.5，推送值均不同。〔配置〕两个实体订阅同一个逐实体信号；〔基线〕p55
        P4 val 为原始温度值，v 为实际值。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P4")
        climate_id = _climate_id(hass, floor_device)
        assert _float_state(hass, sensor_id) == 21.5
        assert _attr(hass, climate_id, "current_temperature") == 21.5

        await _push_entity_update(hass, floor_device, "P4", io_data)

        assert _float_state(hass, sensor_id) == expected
        assert _attr(hass, climate_id, "current_temperature") == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s2_p4_invalid_push_is_unknown_and_none(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """S2 对 P4 推送 {} 或 val 为非数值字符串：sensor.P4 为 unknown 且保持可用，
        climate 的当前温度为 None 且状态不变，不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P4")
        climate_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P4", {"type": 0x08, "val": 199, "v": 19.9}
        )
        assert _float_state(hass, sensor_id) == 19.9

        await _push_entity_update(hass, floor_device, "P4", io_data)

        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        assert _state(hass, climate_id).state == HVACMode.AUTO

    async def test_s3_p4_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        floor_device: dict[str, Any],
    ):
        """S3 全局刷新：P4 改为 val 199 → sensor 与 climate 当前温度同为 19.9；去掉
        P4 → sensor 为 unknown、当前温度为 None；换回原表 → 回到 21.5。

        〔基线〕p55 P4；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P4")
        climate_id = _climate_id(hass, floor_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P4": {"type": 0x08, "val": 199}})
        )
        assert _float_state(hass, sensor_id) == 19.9
        assert _attr(hass, climate_id, "current_temperature") == 19.9
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P4",))
        )
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, sensor_id) == 21.5
        assert _attr(hass, climate_id, "current_temperature") == 21.5

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 270, "v": 27.0}, 27.0),
            ({"type": 0x08, "val": 0}, 0.0),
            ({"type": 0x08, "val": -25}, -2.5),
        ],
        ids=["val-270", "val-0", "val-negative"],
    )
    async def test_s4_p5_entity_update_values(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """S4 sensor.P5（底板温度）逐实体信号：val 除以 10（270 → 27.0，0 → 0.0，
        -25 → -2.5）。0 不是缺值。

        工厂值为 24.5，推送值均不同。〔基线〕p56 表 2-17-1 的 P5 val 除以 10。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P5")
        assert _float_state(hass, entity_id) == 24.5

        await _push_entity_update(hass, floor_device, "P5", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s5_p5_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """S5 sensor.P5 推送 {} 或 val 为非数值字符串 → unknown，实体保持可用。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P5")
        await _push_entity_update(
            hass, floor_device, "P5", {"type": 0x08, "val": 270}
        )
        assert _float_state(hass, entity_id) == 27.0

        await _push_entity_update(hass, floor_device, "P5", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_s6_p5_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        floor_device: dict[str, Any],
    ):
        """S6 全局刷新：P5 改为 val 270 → 27.0；去掉 P5 → unknown（不是
        unavailable）；换回原表 → 回到 24.5。

        〔基线〕p56 P5；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P5")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P5": {"type": 0x08, "val": 270}})
        )
        assert _float_state(hass, entity_id) == 27.0
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P5",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, entity_id) == 24.5


# ============================================================================
# === SL_CP_AIR climate：P1 开关、模式与风速 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestCoilPower:
    """P1：type 最低位为开关，val 的 bit13-14 为模式，bit15-16 为风速。"""

    @pytest.mark.parametrize(
        ("mode_bits", "fan_bits"), COIL_COMBO_CASES, ids=COIL_COMBO_IDS
    )
    async def test_p1_entity_update_decodes_mode_and_fan(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mode_bits: int,
        fan_bits: int,
    ):
        """P1 逐实体信号 P1 {type 0x81, val}：模式 0 → cool、1 → heat、2 →
        fan_only、3 → unknown；风速 0 → auto、1 → low、2 → medium、3 → high；
        低位 0x03 不影响解析。共 15 种组合（不含工厂的制热加低速）。

        〔基线〕表 2-18-1 bit13-14 模式、bit15-16 风速；通风映射为 fan_only〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)

        await _push_entity_update(
            hass,
            coil_device,
            "P1",
            {"type": TYPE_ON, "val": _coil_val(mode_bits, fan_bits)},
        )

        assert _state(hass, entity_id).state == COIL_MODES[mode_bits]
        assert _attr(hass, entity_id, "fan_mode") == COIL_FANS[fan_bits]

    @pytest.mark.parametrize(
        ("mode_bits", "fan_bits"), COIL_REFRESH_COMBOS, ids=COIL_REFRESH_IDS
    )
    async def test_p2_global_refresh_decodes_mode_and_fan(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coil_device: dict[str, Any],
        mode_bits: int,
        fan_bits: int,
    ):
        """P2 全局刷新：hub 整表替换，P1 的模式与风速组合 → 按位段解析。装载时交给
        hub 的设备列表（夹具对象）不变（仍为制热加低速）。

        〔基线〕表 2-18-1。
        """
        entity_id = _climate_id(hass, coil_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                COIL,
                {"P1": {"type": TYPE_ON, "val": _coil_val(mode_bits, fan_bits)}},
            ),
        )

        assert _state(hass, entity_id).state == COIL_MODES[mode_bits]
        assert _attr(hass, entity_id, "fan_mode") == COIL_FANS[fan_bits]
        assert coil_device["data"]["P1"]["val"] == _coil_val(1, 1)

    async def test_p3_power_type_decides_off_and_unknown(
        self, hass: HomeAssistant, coil_device: dict[str, Any]
    ):
        """P3 逐实体信号 P1：type 为偶数 → off（风速仍按 val 解析为 low）；缺 type
        或 type 非 int（字符串、bool）→ unknown，实体保持可用。

        〔基线〕p57 type 最低位表示开机状态；非 int 的 type〔推论〕。
        """
        entity_id = _climate_id(hass, coil_device)
        factory_val = _coil_val(1, 1)
        assert _state(hass, entity_id).state == HVACMode.HEAT

        await _push_entity_update(
            hass, coil_device, "P1", {"type": TYPE_OFF, "val": factory_val}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF
        assert _attr(hass, entity_id, "fan_mode") == "low"

        for bad_io in (
            {"val": factory_val},
            {"type": "bad", "val": factory_val},
            {"type": True, "val": factory_val},
        ):
            await _push_entity_update(
                hass, coil_device, "P1", {"type": TYPE_OFF, "val": 0}
            )
            assert _state(hass, entity_id).state == HVACMode.OFF
            await _push_entity_update(hass, coil_device, "P1", bad_io)
            assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("hvac_mode", "mode_bits", "seed_bits"),
        [
            (HVACMode.COOL, 0, 2),
            (HVACMode.HEAT, 1, 0),
            (HVACMode.FAN_ONLY, 2, 0),
        ],
        ids=["cool", "heat", "fan-only"],
    )
    async def test_p4_set_hvac_mode_preserves_fan_and_low_bits(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        hvac_mode: HVACMode,
        mode_bits: int,
        seed_bits: int,
    ):
        """P4 已开机时经 climate.set_hvac_mode：只下发一条 (P1, 当前 type, 新模式位段，
        风速位段与低位 0x03 原样保留)，成功后状态为目标模式、风速仍为 low。

        先推送另一个模式使状态变化可见。〔基线〕p57 修改 val 配置时 type 保持当前值，
        val 等于要配置的值。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass,
            coil_device,
            "P1",
            {"type": TYPE_P1_ON, "val": _coil_val(seed_bits, 1)},
        )
        assert _state(hass, entity_id).state == COIL_MODES[seed_bits]

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=hvac_mode.value
        )

        _assert_commands(
            mock_client,
            coil_device,
            [("P1", TYPE_P1_ON, _coil_val(mode_bits, 1))],
        )
        assert _state(hass, entity_id).state == hvac_mode
        assert _attr(hass, entity_id, "fan_mode") == "low"

    @pytest.mark.parametrize(
        ("fan_mode", "fan_bits", "seed_bits"),
        [("auto", 0, 2), ("low", 1, 2), ("medium", 2, 0), ("high", 3, 0)],
        ids=["auto", "low", "medium", "high"],
    )
    async def test_p5_set_fan_mode_preserves_mode_and_low_bits(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        fan_mode: str,
        fan_bits: int,
        seed_bits: int,
    ):
        """P5 经 climate.set_fan_mode：下发恰一条单命令 (P1, 当前 type, 新风速位段，模式
        位段与低位 0x03 原样保留)，成功后 fan_mode 为目标档位、状态仍为 heat，不下发
        开机命令。

        先推送另一档风速使状态变化可见。〔基线〕p57 bit15-16 风速 0 自动、1 至 3 为
        1 至 3 档；保留其余位〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass,
            coil_device,
            "P1",
            {"type": TYPE_P1_ON, "val": _coil_val(1, seed_bits)},
        )
        assert _attr(hass, entity_id, "fan_mode") == COIL_FANS[seed_bits]

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(
            mock_client,
            coil_device,
            [("P1", TYPE_P1_ON, _coil_val(1, fan_bits))],
        )
        assert _attr(hass, entity_id, "fan_mode") == fan_mode
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_p6_turn_off_then_turn_on(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P6 经 climate.turn_off 下发 (P1, 0x80, 0) → off；再 turn_on 下发
        (P1, 0x81, 1) → 按保留的 val 回到 heat。

        〔基线〕p57 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, coil_device)

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client,
            coil_device,
            [("P1", TYPE_OFF, 0), ("P1", TYPE_ON, 1)],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_p7_unsupported_auto_mode_rejected(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P7 climate.set_hvac_mode(auto)：SL_CP_AIR 的 hvac_modes 只有 off、cool、
        heat、fan_only → 抛 ServiceValidationError，不下发命令，状态保持 heat。

        〔基线〕表 2-18-1 的模式只有制冷、制热、通风。
        """
        entity_id = _climate_id(hass, coil_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
            )

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.HEAT

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.COOL.value}),
            (SERVICE_SET_FAN_MODE, {"fan_mode": "high"}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["set-hvac-mode", "set-fan-mode", "turn-off"],
    )
    async def test_p8_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """P8 下发返回非 0：set_hvac_mode(cool)、set_fan_mode(high) 与 turn_off 都抛
        command_failed，状态与属性保持原值（heat、low）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, coil_device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.HEAT
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


    async def test_p9_set_hvac_mode_when_off_powers_on_first(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P9 关机时设制冷：先下发 (P1, 0x81, 1)，再下发 (P1, 最低位已变为 1 的当前
        type, 新模式)；关机时设风速只下发一条，不开机。

        〔基线〕表 2-18-1 type 最低位为开机状态。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, "P1", {"type": TYPE_P1_OFF, "val": _coil_val(1, 1)}
        )

        await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="high")
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.COOL.value
        )

        _assert_commands(
            mock_client,
            coil_device,
            [
                ("P1", TYPE_P1_OFF, _coil_val(1, 3)),
                ("P1", TYPE_ON, 1),
                ("P1", TYPE_P1_ON, _coil_val(0, 3)),
            ],
        )
        assert _state(hass, entity_id).state == HVACMode.COOL

    @pytest.mark.parametrize(
        ("service", "data", "io_key"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.COOL.value}, "P1"),
            (SERVICE_SET_FAN_MODE, {"fan_mode": "high"}, "P1"),
            (SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: 25.0}, "P4"),
        ],
        ids=["hvac-mode", "fan-mode", "temperature"],
    )
    async def test_p10_not_sent_when_current_type_unknown(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
        io_key: str,
    ):
        """P10 P1 或 P4 的推送不带 type 时：抛 io_state_unknown，不下发，状态不变。

        〔基线〕p57 type 保持当前值，P4 的下发 type 没有写；PDF 没有给出数值，不能猜。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, io_key, {"val": coil_device["data"][io_key]["val"]}
        )
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "io_state_unknown"
        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id) == before


# ============================================================================
# === SL_CP_AIR climate：P4 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestCoilTarget:
    """P4：目标温度，val 除以 10 为实际值，v 为实际值；范围 10 至 35。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": TYPE_SET_CONFIG, "val": 225, "v": 22.5}, 22.5),
            ({"type": TYPE_SET_CONFIG, "val": 260}, 26.0),
            ({"type": TYPE_SET_CONFIG, "val": 260, "v": 22.5}, 22.5),
        ],
        ids=["with-v", "val-only", "v-wins-over-val"],
    )
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 P4：有 v 取 v（v 与 val 不一致时以 v 为准）；缺 v 时 val
        除以 10（260 → 26.0）。

        工厂值为 25.0，推送值均不同。〔基线〕p57 val 为原始温度值，真实温度为原始值
        除以 10，v 为实际值。
        """
        entity_id = _climate_id(hass, coil_device)
        assert _attr(hass, entity_id, "temperature") == 25.0

        await _push_entity_update(hass, coil_device, "P4", io_data)

        assert _attr(hass, entity_id, "temperature") == expected

    async def test_t2_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, coil_device: dict[str, Any]
    ):
        """T2 全局刷新：hub 整表替换，P4 带 v 取 v；去掉 v 后按 val 除以 10；去掉
        P4 → 目标温度为 None 且实体保持可用。装载时交给 hub 的设备列表不变。

        〔基线〕p57 v 与 val 的关系；缺 IO 为未知〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(COIL, {"P4": {"type": TYPE_SET_CONFIG, "val": 225, "v": 22.5}}),
        )
        assert _attr(hass, entity_id, "temperature") == 22.5
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(COIL, {"P4": {"type": TYPE_SET_CONFIG, "val": 260}}),
        )
        assert _attr(hass, entity_id, "temperature") == 26.0
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P4",))
        )

        assert _attr(hass, entity_id, "temperature") is None
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert coil_device["data"]["P4"]["v"] == 25.0

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(22.5, 225), (10.0, 100), (35.0, 350), (22.7, 225)],
        ids=["22-5", "min-10", "max-35", "round-to-0-5"],
    )
    async def test_t3_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """T3 经 climate.set_temperature：下发恰一条单命令 (P4, 当前 type, 实际值乘
        10)，按 0.5 取整，val 为 int，成功后目标温度为下发的值。

        〔基线〕p57 val 为原始温度值，精度为 0.5；没有写下发 type，用当前上报值（〔附录〕
        p86：0xCE 只表示 8 位数据，放不下 350）；范围 10 至 35〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, "P4", {"type": TYPE_TEMP, "val": 200, "v": 20.0}
        )

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, coil_device, [("P4", TYPE_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == val / 10

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(5.0, 100, 10.0), (40.0, 350, 35.0)],
        ids=["below-min", "above-max"],
    )
    async def test_t4_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """T4 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：5.0 夹到
        10.0 下发 100，40.0 夹到 35.0 下发 350，目标温度为夹取后的值。

        〔配置〕温度范围 10 至 35，越界值夹取。
        """
        entity_id = _climate_id(hass, coil_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, coil_device, [("P4", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    async def test_t5_set_temperature_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T5 set_temperature(22.5) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（目标 25.0）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, coil_device)
        before = _state(hass, entity_id)
        assert before.attributes["temperature"] == 25.0
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 22.5},
                blocking=True,
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_CP_AIR binary_sensor P2、sensor P3、sensor P5（与 climate 共用） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestCoilValveAndSensors:
    """P2 阀门状态（type 0x80 关、0x81 开）、P3 风速状态、P5 室内温度（同时是 climate
    当前温度）。"""

    @pytest.mark.parametrize(
        ("io_type", "expected"),
        [(TYPE_OFF, STATE_OFF), (TYPE_ON, STATE_ON)],
        ids=["type-0x80-off", "type-0x81-on"],
    )
    async def test_v1_valve_entity_update_follows_type(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_type: int,
        expected: str,
    ):
        """V1 逐实体信号 P2：type 0x80 → off（阀门关），type 0x81 → on（阀门开）。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p57 P2
        type 0x80 阀门关、0x81 阀门开。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, coil_device, "P2")
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, coil_device, "P2", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, coil_device, "P2", {"type": io_type, "val": 0}
        )

        assert _state(hass, entity_id).state == expected

    async def test_v2_valve_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        coil_device: dict[str, Any],
    ):
        """V2 全局刷新：P2 改为 type 0x80 → off；去掉 P2 → unknown（不是
        unavailable）；换回原表 → 回到 on。装载时交给 hub 的设备列表不变。

        〔基线〕p57 P2；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, coil_device, "P2")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(COIL, {"P2": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P2",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize("val", [0, 2, 3, 1], ids=["auto", "medium", "high", "low"])
    async def test_f1_fan_status_entity_update_shows_speed_name(
        self, hass: HomeAssistant, coil_device: dict[str, Any], val: int
    ):
        """F1 sensor.P3（风速状态）逐实体信号 {val}：0 → auto、1 → low、2 → medium、
        3 → high；没有定义的 4 → unknown。

        先推送另一个值（目标为 2 时推送 3，其余推送 2），确保每条用例都观察到一次
        变化。〔基线〕p57 P3 val 0 自动、1 低速、2 中速、3 高速。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P3")
        seed = 3 if val == 2 else 2
        await _push_entity_update(hass, coil_device, "P3", {"val": seed})
        assert _state(hass, entity_id).state == COIL_FANS[seed]
        assert _attr(hass, entity_id, "options") == list(COIL_FANS.values())

        await _push_entity_update(hass, coil_device, "P3", {"val": val})
        assert _state(hass, entity_id).state == COIL_FANS[val]

        await _push_entity_update(hass, coil_device, "P3", {"val": 4})
        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_f2_fan_status_initial_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        coil_device: dict[str, Any],
    ):
        """F2 sensor.P3：初始值为工厂 val 1 → low；全局刷新 val 3 → high；去掉 P3 →
        unknown（不是 unavailable）；换回原表 → 回到 low。

        〔基线〕p57 P3；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P3")
        assert _state(hass, entity_id).state == "low"

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(COIL, {"P3": {"val": 3}})
        )
        assert _state(hass, entity_id).state == "high"
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P3",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == "low"

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 199, "v": 19.9}, 19.9),
            ({"type": 0x08, "val": 186}, 18.6),
        ],
        ids=["with-v", "val-only"],
    )
    async def test_s1_p5_push_updates_sensor_and_climate_current(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """S1 对 P5 的一次逐实体推送同时更新 sensor.P5（val 除以 10）与 climate 的
        当前温度（有 v 取 v，缺 v 取 val 除以 10）。

        工厂值为 22.5，推送值均不同。〔配置〕两个实体订阅同一个逐实体信号；〔基线〕p57
        P5 val 除以 10，v 为实际值。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P5")
        climate_id = _climate_id(hass, coil_device)
        assert _float_state(hass, sensor_id) == 22.5
        assert _attr(hass, climate_id, "current_temperature") == 22.5

        await _push_entity_update(hass, coil_device, "P5", io_data)

        assert _float_state(hass, sensor_id) == expected
        assert _attr(hass, climate_id, "current_temperature") == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s2_p5_invalid_push_is_unknown_and_none(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """S2 对 P5 推送 {} 或 val 为非数值字符串：sensor.P5 为 unknown 且保持可用，
        climate 的当前温度为 None 且状态不变，不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P5")
        climate_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, "P5", {"type": 0x08, "val": 199, "v": 19.9}
        )
        assert _float_state(hass, sensor_id) == 19.9

        await _push_entity_update(hass, coil_device, "P5", io_data)

        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        assert _state(hass, climate_id).state == HVACMode.HEAT

    async def test_s3_p5_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        coil_device: dict[str, Any],
    ):
        """S3 全局刷新：P5 改为 val 199 → sensor 与 climate 当前温度同为 19.9；去掉
        P5 → sensor 为 unknown、当前温度为 None；换回原表 → 回到 22.5。

        〔基线〕p57 P5；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P5")
        climate_id = _climate_id(hass, coil_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(COIL, {"P5": {"type": 0x08, "val": 199}})
        )
        assert _float_state(hass, sensor_id) == 19.9
        assert _attr(hass, climate_id, "current_temperature") == 19.9
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P5",))
        )
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, sensor_id) == 22.5
        assert _attr(hass, climate_id, "current_temperature") == 22.5


# ============================================================================
# === 可用性：设备缺失、推送恢复、刷新恢复、空数据 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAvailability:
    """缺设备 → 全部实体 unavailable，只有刷新恢复，推送不恢复；设备 data 为空 → unknown。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_a1_missing_device_makes_all_entities_unavailable(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 该设备的实体全部 unavailable。

        〔配置〕设备缺失即不可用。
        """
        device = _find_device(devices, devtype)
        entity_ids = [
            _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES[devtype]
        ]
        assert all(
            _state(hass, entity_id).state != STATE_UNAVAILABLE
            for entity_id in entity_ids
        )

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))

        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        ("devtype", "domain", "io_key", "push_io", "io_data", "expected"),
        AVAIL_PUSH_CASES,
        ids=ENTITY_IDS,
    )
    async def test_a2_push_while_missing_only_the_pushed_entity(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        domain: str,
        io_key: str | None,
        push_io: str,
        io_data: dict[str, Any],
        expected: Any,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新；共用同一 IO 的
        实体（P1 的 climate 与配置、当前温度的 sensor 与 climate）一起恢复，其余实体仍
        为 unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用；climate 订阅其全部 IO 的信号。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        restored, others = set(), set()
        for other_domain, other_key in SPEC_ENTITIES[devtype]:
            shares_io = push_io in _entity_ios(devtype, other_key)
            (restored if shares_io else others).add(
                _entity_id(hass, other_domain, device, other_key)
            )
        assert entity_id in restored
        before = {
            other: hass.states.get(other).state for other in others
        }
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        _assert_state_matches(hass, entity_id, expected)
        for restored_id in restored:
            assert _state(hass, restored_id).state != STATE_UNAVAILABLE
        for other_id in others:
            assert _state(hass, other_id).state == before[other_id]

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_a3_device_back_refresh_restores_all_entities(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """A3 设备回到表中并带新值的全局刷新：先去掉设备（全部 unavailable），再换成
        带新值的表 → 全部实体可用且取刷新后的值。装载时的设备列表不变。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        device = _find_device(devices, devtype)
        entity_ids = {
            (domain, io_key): _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES[devtype]
        }
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert all(
            _state(hass, entity_id).state == STATE_UNAVAILABLE
            for entity_id in entity_ids.values()
        )

        await _refresh_with_table(
            hass, entry, _table_with(devices, _set_ios(devtype, REFRESHED_IOS[devtype]))
        )

        for (domain, io_key), entity_id in entity_ids.items():
            _assert_state_matches(
                hass, entity_id, REFRESHED_STATES[(devtype, domain, io_key)]
            )

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_a4_empty_device_data_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """A4 设备仍在表中但 data 为空字典 → 全部实体 unknown（不是
        unavailable）；换回原表后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        device = _find_device(devices, devtype)
        entity_ids = [
            _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES[devtype]
        ]
        initial = [_state(hass, entity_id).state for entity_id in entity_ids]

        await _global_refresh_with_replaced_table(hass, entry, _empty_data(devtype))
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert [_state(hass, entity_id).state for entity_id in entity_ids] == initial
