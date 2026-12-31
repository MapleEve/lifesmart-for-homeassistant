"""
规格基线 2.10.3、2.10.4 电量计量与 485 控制器逐 IO 测试（V_DLT645_P、V_485_P）。

依据：规格基线 PDF v2.32 p65（2.10.3 V_DLT645_P 的 EE）、p66（EP；2.10.4 V_485_P 的
P1、Lx、O）、p67（EE/EEx、EP/EPx、EPF、EF、EI、EV、T）、p68（H、PM、PMx、COPPM、
CO2PPM、CH2OPPM、O2VOL、NH3PPM、H2SPPM、TVOC、PHM、SMOKE）、p82（附录 3.1 名称）、
p85（附录 3.4 IEEE754 例值 1024913643 → 0.03685085102915764）、p86-p88（附录 3.5）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.4 浮点类型、3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B11 命名工厂（经 setup_integration_controllers_2_10_to_2_12 装载 10 台设备，
  本文件取 V_DLT645_P 与 V_485_P 两台，共 30 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)；
- 〔基线〕V_485_P 的 Lx、EEx、EPx、EPFx、EFx、EIx、EVx 的 x 取值为数字：设备配置里的
  L*、EE*、EP*、EPF*、EF*、EI*、EV* 只按设备数据里实际存在的纯 ASCII 数字后缀 IO 展开
  （switch.py 与 sensor.py 的 async_setup_entry、platform_detection.py:360-393），不匹配无后缀
  的精确键（EP）与带字母后缀的 IO（EPF1）；精确键先于通配符建实体，每个 IO 只建一次，
  因此 switch 为 O 与 L1，sensor 为 26 个，没有字面量 L* 实体；
- 〔基线〕p66 属性以接口返回为准：全部口（含 PMx 与 O）只在设备数据里有时才建实体；
- 〔基线〕p65-p67「v值可以直接使用，若不存在v值，则需要手动转换」：IEEE754 处理器（P1、
  EE、EE1、EP、EP1）先取 v，缺 v 时 type 是浮点或缺失就按 IEEE754 解码 val，type 是其他
  类型就按附录 3.5.1 换算（p84）；v 为布尔或非有限、解码为 NaN 或无穷，都为 unknown；
- 〔附录〕p87-p88 附录 3.5.1：友好值处理器（其余 21 个）先取 v，缺 v 按 type 与 val 换算
  （(type & 0x78) == 0x08 时精度为 10、100、1000、10000，conversion.py:52-71，
  conversion.py:91-129），换不出取 val；type 是无效数据（p86）时没有 val 可取，为 unknown。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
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

from ..utils.helpers import (
    async_return_to_table,
    create_mock_hub,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)
from ..utils.typed_factories import create_controller_v_485_p

# ============================================================================
# === 规格基线 2.10.3、2.10.4 参数表 ===
# ============================================================================

METER = "meter_v_dlt645_p"
RS485 = "controller_v_485_p"
SHORT_NAMES = {METER: "dlt645", RS485: "v485"}

# 规格基线下发命令字面值。〔基线〕p66 O 打开 type=0x81,val=1，关闭 type=0x80,val=0。
TYPE_ON = 0x81
TYPE_OFF = 0x80

IEEE = "ieee754_or_friendly"
FRIENDLY = "friendly_value"
MEASUREMENT = "measurement"
TOTAL_INCREASING = "total_increasing"
# 〔基线〕p68 PM、PMx 单位 ug/m³；设备配置用希腊字母 μ（U+03BC）的 μg/m³。
MICRO_G_M3 = "μg/m³"
# 〔附录〕p85 例值：1024913643 对应 0.03685085102915764（Python 返回值）。
PDF_EE = 0.03685085102915764

# 全部 28 个 sensor (me, IO 键, 处理器, 设备类, 单位, 状态类, 工厂值)。〔基线〕p65-p68
# 单位列；〔配置〕设备类、状态类与处理器。EE1、EP1、EPF1、EF1、EI1、EV1 由通配符展开。
SENSOR_META: list[tuple[str, str, str, str | None, str | None, str | None, float]] = [
    (METER, "EE", IEEE, "energy", "kWh", TOTAL_INCREASING, PDF_EE),
    (METER, "EP", IEEE, "power", "W", MEASUREMENT, 100.0),
    (RS485, "P1", IEEE, None, None, None, 12.5),
    (RS485, "EE", IEEE, "energy", "kWh", TOTAL_INCREASING, PDF_EE),
    (RS485, "EE1", IEEE, "energy", "kWh", TOTAL_INCREASING, 25.0),
    (RS485, "EP", IEEE, "power", "W", MEASUREMENT, 100.0),
    (RS485, "EP1", IEEE, "power", "W", MEASUREMENT, 80.0),
    (RS485, "EPF", FRIENDLY, "power_factor", None, MEASUREMENT, 0.95),
    (RS485, "EPF1", FRIENDLY, "power_factor", None, MEASUREMENT, 0.92),
    (RS485, "EF", FRIENDLY, "frequency", "Hz", MEASUREMENT, 50.0),
    (RS485, "EF1", FRIENDLY, "frequency", "Hz", MEASUREMENT, 50.1),
    (RS485, "EI", FRIENDLY, "current", "A", MEASUREMENT, 2.5),
    (RS485, "EI1", FRIENDLY, "current", "A", MEASUREMENT, 1.8),
    (RS485, "EV", FRIENDLY, "voltage", "V", MEASUREMENT, 220.5),
    (RS485, "EV1", FRIENDLY, "voltage", "V", MEASUREMENT, 221.0),
    (RS485, "T", FRIENDLY, "temperature", "°C", MEASUREMENT, 24.5),
    (RS485, "H", FRIENDLY, "humidity", "%", MEASUREMENT, 55.0),
    (RS485, "PM", FRIENDLY, "pm25", MICRO_G_M3, MEASUREMENT, 35.0),
    (RS485, "PMx", FRIENDLY, "pm10", MICRO_G_M3, MEASUREMENT, 48.0),
    (RS485, "COPPM", FRIENDLY, "carbon_monoxide", "ppm", MEASUREMENT, 2.0),
    (RS485, "CO2PPM", FRIENDLY, "carbon_dioxide", "ppm", MEASUREMENT, 650.0),
    (
        RS485,
        "CH2OPPM",
        FRIENDLY,
        "volatile_organic_compounds_parts",
        "ppm",
        MEASUREMENT,
        0.04,
    ),
    (RS485, "O2VOL", FRIENDLY, None, "vol%", MEASUREMENT, 20.9),
    (RS485, "NH3PPM", FRIENDLY, None, "ppm", MEASUREMENT, 1.2),
    (RS485, "H2SPPM", FRIENDLY, None, "ppm", MEASUREMENT, 0.5),
    (RS485, "TVOC", FRIENDLY, "volatile_organic_compounds", "mg/m³", MEASUREMENT, 0.15),
    (RS485, "PHM", FRIENDLY, "sound_pressure", "dB", MEASUREMENT, 42.5),
    (RS485, "SMOKE", FRIENDLY, None, "ppm", MEASUREMENT, 0.0),
]
SENSOR_IDS = [
    f"{SHORT_NAMES[me]}-{io_key.lower()}" for me, io_key, *_ in SENSOR_META
]
# 通配符展开出来的 6 个 sensor 与设备数据里没有就不出实体的 PMx。
EXPANDED_KEYS = ["EE1", "EP1", "EPF1", "EF1", "EI1", "EV1"]

# 按处理器分组的 sensor (me, IO 键, 工厂值)。IEEE 组 7 个含不要求数值的 P1；友好值组
# 21 个。
IEEE_ROWS = [
    (me, io_key, factory)
    for me, io_key, processor, _, _, _, factory in SENSOR_META
    if processor == IEEE
]
IEEE_IDS = [f"{SHORT_NAMES[me]}-{io_key.lower()}" for me, io_key, _ in IEEE_ROWS]
FRIENDLY_ROWS = [
    (me, io_key, factory)
    for me, io_key, processor, _, _, _, factory in SENSOR_META
    if processor == FRIENDLY
]
FRIENDLY_IDS = [io_key.lower() for _, io_key, _ in FRIENDLY_ROWS]
SENSOR_ROWS = [(me, io_key, factory) for me, io_key, _, _, _, _, factory in SENSOR_META]

# IEEE754 处理器逐实体信号 (IO 数据, 期望值)。〔基线〕p65-p67 v 值可以直接使用，不存在
# v 值才需要手动转换；〔附录〕3.4 val 为 IEEE754 浮点数的 32 位整数表示，例 1024913643
# 为 0.03685085。
IEEE_PUSH_CASES: list[tuple[dict[str, Any], float]] = [
    ({"val": 1103626240, "v": 99.0}, 99.0),
    ({"val": 1095237632}, 12.5),
    ({"val": 1024913643}, PDF_EE),
    ({"v": 7.5}, 7.5),
    ({"val": 0x7F800000, "v": 1.0}, 1.0),
    # 〔附录〕p84 例子：{type:3, val:1024913643}
    ({"type": 3, "val": 1024913643}, PDF_EE),
    # 〔附录〕p84-85：第 31 位是符号位；负数可能以有符号或无符号整数到达
    ({"type": 3, "val": 0xC1200000}, -10.0),
    ({"type": 3, "val": 0xC1200000 - (1 << 32)}, -10.0),
    # 〔附录〕p84：type 不是浮点类型时 val 不是浮点数，按 p88 换算
    ({"type": 10, "val": 23}, 0.23),
]
IEEE_PUSH_IDS = [
    "v-wins-over-val",
    "val-only",
    "pdf-example",
    "v-only",
    "v-wins-inf",
    "pdf-p84-type-3",
    "negative-unsigned",
    "negative-signed",
    "non-float-type",
]
# 缺 v 时 val 解码为非有限值：0x7F800000 为正无穷、0x7FC00000 为 NaN。〔附录〕p85；
# type 0x1E 是无效数据，没有 val。〔附录〕p86；
# 〔推论〕非有限值不是有效实际值，所有 IEEE754 sensor（含 P1）都为 unknown。
NON_FINITE_CASES = [
    {"val": 0x7F800000},
    {"val": 0x7FC00000},
    {"type": 0x1E, "val": 1095237632},
]
NON_FINITE_IDS = ["positive-infinity", "nan", "invalid-type"]

# 友好值处理器缺 v 时按 type 与 val 换算 (IO 数据, 期望值)。〔附录〕p88 getIoFriendVal：
# (type & 0x78) == 0x08 时精度为 10（0x88）、100（0x0A）、1000（0x8C）、10000（0x8E），
# val 大于 0x7FFF 按 16 位有符号处理；0x02 为 IEEE754 浮点；0x1E 为无效数据，
# 有 v 取 v（5.5），没有 v 时为 unknown（见 FRIENDLY_INVALID_CASES）。
FRIENDLY_TYPE_CASES: list[tuple[dict[str, Any], float]] = [
    ({"type": 136, "val": 250}, 25.0),
    ({"type": 10, "val": 23}, 0.23),
    ({"type": 0x8C, "val": 1000}, 1.0),
    ({"type": 0x8E, "val": 10000}, 1.0),
    ({"type": 136, "val": 65526}, -1.0),
    ({"type": 0x02, "val": 1103626240}, 25.0),
    ({"type": 0x1E, "val": 77, "v": 5.5}, 5.5),
]
# PDF 附录 3.5.1 p87 的 V_485_P 原始载荷样例 (IO 键, 载荷, 期望值)：有 v 直接取 v
# （0.05 / 0.23）；去掉 v 后按 type=10 精度 100 换算，得到同样的 0.05 / 0.23。
PDF_P87_SAMPLES: list[tuple[str, dict[str, Any], float]] = [
    ("H2SPPM", {"type": 10, "val": 5, "v": 0.05}, 0.05),
    ("TVOC", {"type": 10, "val": 23, "v": 0.23}, 0.23),
    ("H2SPPM", {"type": 10, "val": 5}, 0.05),
    ("TVOC", {"type": 10, "val": 23}, 0.23),
]
PDF_P87_IDS = [
    "h2sppm-pdf-p87-sample",
    "tvoc-pdf-p87-sample",
    "h2sppm-without-v",
    "tvoc-without-v",
]
# 友好值处理器的非数值与布尔：数值型 sensor 过滤为 unknown。〔配置〕_coerce_numeric_value。
FRIENDLY_INVALID_CASES: list[dict[str, Any]] = [
    {"v": "abc"},
    {"v": True},
    {"v": float("nan")},
    {"v": float("inf")},
    # 〔附录〕p86：type 的 bit6-1 为 001111 时 VAL 长度为 0，不能退回 val
    {"type": 0x1E, "val": 77},
    {"type": 0x9F, "val": 77},
]
FRIENDLY_INVALID_IDS = [
    "non-numeric-string",
    "bool",
    "nan",
    "infinity",
    "invalid-type-0x1e",
    "invalid-type-0x9f",
]

# 全部 30 个实体 (me, domain, IO 键, 工厂初始状态)。〔基线〕IO idx 列；O 打开为 on，
# 数据里的 L1 工厂 type 为关闭 → off（L* 展开为 L1，没有字面量 L* 实体）。
ENTITIES: list[tuple[str, str, str, Any]] = [
    (RS485, SWITCH_DOMAIN, "O", STATE_ON),
    (RS485, SWITCH_DOMAIN, "L1", STATE_OFF),
    *[(me, SENSOR_DOMAIN, io_key, factory) for me, io_key, factory in SENSOR_ROWS],
]
ENTITY_IDS = [f"{SHORT_NAMES[me]}-{io_key.lower()}" for me, _, io_key, _ in ENTITIES]
ENTITY_KEYS = [(me, domain, io_key) for me, domain, io_key, _ in ENTITIES]
# V_485_P 的两个 switch (IO 键, 工厂 type, 工厂状态)。
SWITCH_ROWS = [("O", TYPE_ON, STATE_ON), ("L1", TYPE_OFF, STATE_OFF)]
SWITCH_KEYS = [io_key for io_key, _, _ in SWITCH_ROWS]
SWITCH_ROW_IDS = ["o", "l1"]

# type 奇偶决定开关状态，与 val 无关。〔基线〕p66 type%2=1 表示打开，type%2=0 表示关闭。
PARITY_CASES = [
    (TYPE_ON, 1, STATE_ON),
    (TYPE_OFF, 0, STATE_OFF),
    (1, 0, STATE_ON),
    (0, 1, STATE_OFF),
]
PARITY_IDS = ["type-0x81", "type-0x80", "odd-val-0", "even-val-1"]

# 缺设备期间发送的推送。〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
PUSH_ON = {"type": TYPE_ON, "val": 1}
PUSH_VALUE = {"v": 9.5}

# 只有 EE2、EP2、EV2 三个 IO 的稀疏 V_485_P 数据。EP2 缺 v，val 1117782016 解码为 80.0。
SPARSE_DATA = {
    "EE2": {"val": 1103626240, "v": 25.0},
    "EP2": {"val": 1117782016},
    "EV2": {"v": 222.0},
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


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """浮点期望按数值比较（状态字符串可能为 25 或 25.0），其余按字符串比较。"""
    state = _state(hass, entity_id)
    if isinstance(expected, float):
        assert float(state.state) == pytest.approx(expected)
    else:
        assert state.state == expected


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


def _switch_keys(hass: HomeAssistant, device: dict[str, Any]) -> set[str]:
    """取设备已注册 switch 实体的 IO 键集合（来自实体描述 key）。"""
    device_id = _device_entry(hass, device).id
    return {
        _entity_object(hass, SWITCH_DOMAIN, entry.entity_id).entity_description.key
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
        if entry.domain == SWITCH_DOMAIN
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


async def _switch_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 switch 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


@pytest.fixture
def devices(mock_controller_devices_2_10_to_2_12: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 10 台设备（夹具对象），本文件取其中 V_DLT645_P 与 V_485_P。"""
    return mock_controller_devices_2_10_to_2_12


@pytest.fixture
def entry(setup_integration_controllers_2_10_to_2_12: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_controllers_2_10_to_2_12


@pytest.fixture
def sparse_device() -> dict[str, Any]:
    """只有 EE2、EP2、EV2 三个 IO 的 V_485_P（取自 B11 命名工厂后整体替换 data）。"""
    device = create_controller_v_485_p()
    device["data"] = copy.deepcopy(SPARSE_DATA)
    return device


@pytest.fixture
async def sparse_entry(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    sparse_device: dict[str, Any],
):
    """只装载稀疏 V_485_P 一台设备的集成（与 conftest 的平台专用装载步骤相同）。"""
    mock_config_entry.add_to_hass(hass)
    hub_instance = create_mock_hub([sparse_device], mock_client)
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    yield mock_config_entry

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


# ============================================================================
# === 设备层：实体集合、model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestDeviceLevel:
    """V_DLT645_P、V_485_P 各一台：实体注册表集合、设备注册表条目。"""

    async def test_g1_meter_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G1 V_DLT645_P 的实体注册表集合恰为 sensor EE 与 EP 两个，不多不少。

        〔基线〕p65-p66 EE 用电量、EP 功率；平台归属〔配置〕。
        """
        device = _find_device(devices, METER)

        assert _registry_entities(hass, device) == {
            (SENSOR_DOMAIN, _unique_id(device, "EE")),
            (SENSOR_DOMAIN, _unique_id(device, "EP")),
        }

    async def test_g2_rs485_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G2 V_485_P 的实体注册表集合恰为 2 个 switch（O 与展开的 L1）加 26 个 sensor
        （20 个精确键加 EE1、EP1、EPF1、EF1、EI1、EV1 共 6 个展开键），没有字面量
        L* 实体。

        〔基线〕p66-p68 IO idx 列，Lx、EEx、EPx 等 x 取值为数字；〔配置〕通配符按数据
        展开，每个 IO 只建一次。
        """
        device = _find_device(devices, RS485)
        expected = {
            (domain, _unique_id(device, io_key))
            for me, domain, io_key, _ in ENTITIES
            if me == RS485
        }

        assert _registry_entities(hass, device) == expected
        assert len(expected) == 28
        assert sum(1 for domain, _ in expected if domain == SENSOR_DOMAIN) == 26
        assert _switch_keys(hass, device) == {"O", "L1"}

    @pytest.mark.parametrize("me", [METER, RS485], ids=["dlt645", "v485"])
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
# === sensor 描述与初始值（28 个） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestSensorDescriptions:
    """每个 sensor：key、处理器、设备类、单位、状态类与初始值。"""

    @pytest.mark.parametrize(
        ("me", "io_key", "processor", "device_class", "unit", "state_class", "factory"),
        SENSOR_META,
        ids=SENSOR_IDS,
    )
    async def test_d1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        processor: str,
        device_class: str | None,
        unit: str | None,
        state_class: str | None,
        factory: float,
    ):
        """D1 sensor 实体描述与状态属性：key 为 IO 键、处理器、device_class、单位、
        state_class；P1 三项均为空；初始值：工厂数据的 v 与 val 解码一致（EE 为
        0.03685085，EP1 为 80.0），IEEE754 组与友好值组都取 v。

        〔基线〕p65-p68 单位列（EE kWh、EP W、EF Hz、EI A、EV V、T ℃、H %、PM 与 PMx
        ug/m³、COPPM 等 ppm、O2VOL vol%、TVOC mg/m³、PHM dB）；〔附录〕3.4 例值；设备
        类、状态类与处理器〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.ios[io_key].processor_type == processor
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == state_class
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == state_class
        _assert_state_matches(hass, entity_id, factory)


# ============================================================================
# === IEEE754 处理器：P1、EE、EE1、EP、EP1（V_DLT645_P 的 EE、EP 同） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestIeee754Sensors:
    """PDF p65-p67 规定 v 可直接使用、缺 v 时手动转换：ieee754_or_friendly 先取 v，
    缺 v 才按 val 解码 IEEE754，非有限值为 unknown。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"), IEEE_PUSH_CASES, ids=IEEE_PUSH_IDS
    )
    @pytest.mark.parametrize(("me", "io_key", "factory"), IEEE_ROWS, ids=IEEE_IDS)
    async def test_i1_entity_update_prefers_v_then_decodes_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
        expected: float,
    ):
        """I1 逐实体信号：v 存在时直接取 v（v 99.0 压过 val，v 1.0 压过无穷 val），
        缺 v 时按 IEEE754 解码 val（含 PDF 例值 1024913643 → 0.03685085）。

        先推送 v 3.0 使状态与工厂值和期望都不同，确保每条用例都观察到一次变化。
        〔基线〕p65-p67 v 值可以直接使用，若不存在 v 值则需要手动转换；〔附录〕3.4。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)
        await _push_entity_update(hass, device, io_key, {"v": 3.0})
        _assert_state_matches(hass, entity_id, 3.0)

        await _push_entity_update(hass, device, io_key, io_data)

        _assert_state_matches(hass, entity_id, expected)

    @pytest.mark.parametrize("io_data", NON_FINITE_CASES, ids=NON_FINITE_IDS)
    @pytest.mark.parametrize(("me", "io_key", "factory"), IEEE_ROWS, ids=IEEE_IDS)
    async def test_i2_non_finite_val_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
    ):
        """I2 逐实体信号无 v 且 val 为 0x7F800000（正无穷）或 0x7FC00000（NaN）：全部
        IEEE754 sensor（含 P1）都为 unknown，实体保持可用。

        〔推论〕处理器把非有限的解码结果当作无效值，P1 不要求数值也不例外。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("me", "io_key", "factory"), IEEE_ROWS, ids=IEEE_IDS)
    async def test_i3_empty_push_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
    ):
        """I3 逐实体信号推送 {}（既无 val 也无 v）→ unknown，实体保持可用，不当作 0。

        〔推论〕无效值不伪造为 0。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)

        await _push_entity_update(hass, device, io_key, {})

        assert _state(hass, entity_id).state == STATE_UNKNOWN


# ============================================================================
# === 友好值处理器：EPF、EF、EI、EV 等 17 组 21 个 sensor ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestFriendlySensors:
    """PDF p87-p88 附录 3.5.1：friendly_value 先取 v，缺 v 才按 type 与 val 换算，
    换不出取 val。"""

    @pytest.mark.parametrize(
        ("me", "io_key", "factory"), FRIENDLY_ROWS, ids=FRIENDLY_IDS
    )
    async def test_f1_entity_update_uses_v_without_type(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
    ):
        """F1 逐实体信号 {v}（没有 type）：状态取 v；0 不是缺值（SMOKE 工厂值即 0）。

        〔基线〕p67-p68 v 值为实际值；〔配置〕没有 type 时不换算。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)

        await _push_entity_update(hass, device, io_key, {"v": 9.5})
        _assert_state_matches(hass, entity_id, 9.5)
        await _push_entity_update(hass, device, io_key, {"v": 0})

        _assert_state_matches(hass, entity_id, 0.0)

    @pytest.mark.parametrize(
        ("me", "io_key", "factory"), FRIENDLY_ROWS, ids=FRIENDLY_IDS
    )
    async def test_f2_entity_update_converts_type_and_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
    ):
        """F2 逐实体信号缺 v 的 {type, val}：type 136 → 除以 10（250 → 25.0），10 →
        除以 100（23 → 0.23），0x8C → 除以 1000，0x8E → 除以 10000，val 65526 按
        16 位有符号为 -1.0，0x02 → IEEE754 浮点（25.0）；type 0x1E 为无效数据，有 v
        仍取 v（5.5）。

        每条前先推送 v 3.0，确保观察到一次变化。〔附录〕p88 getIoValPrecision 与
        getIoFriendVal：(type & 0x78) == 0x08 取精度，type 0x1E 为异常数据，0x02 为浮点。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)

        for io_data, expected in FRIENDLY_TYPE_CASES:
            await _push_entity_update(hass, device, io_key, {"v": 3.0})
            _assert_state_matches(hass, entity_id, 3.0)
            await _push_entity_update(hass, device, io_key, io_data)
            _assert_state_matches(hass, entity_id, expected)

    @pytest.mark.parametrize(
        "io_data", FRIENDLY_INVALID_CASES, ids=FRIENDLY_INVALID_IDS
    )
    @pytest.mark.parametrize(
        ("me", "io_key", "factory"), FRIENDLY_ROWS, ids=FRIENDLY_IDS
    )
    async def test_f3_non_numeric_and_bool_are_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
    ):
        """F3 逐实体信号 v 为非数值字符串、布尔、NaN 或无穷，或 type 为无效数据且没有
        v：数值型 sensor 为 unknown，实体保持可用，不当作 0 或 1。

        先推送 v 3.0 使状态为数值。〔配置〕_coerce_numeric_value 过滤；〔附录〕p86。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)
        await _push_entity_update(hass, device, io_key, {"v": 3.0})
        _assert_state_matches(hass, entity_id, 3.0)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("io_key", "io_data", "expected"),
        PDF_P87_SAMPLES,
        ids=PDF_P87_IDS,
    )
    async def test_f4_pdf_p87_sample_payloads(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """F4 PDF p87 原始载荷样例：先推 v 3.0 再推 {type:10, val, v}，状态取 v（0.05
        / 0.23）；去掉 v 后按 type=10 精度 100 换算，同样得到 0.05 / 0.23。

        〔附录〕p87 只有 IO 数据中 IO.v 的值不存在时需要进行转换；p88 getIoValPrecision
        的 type 10 精度为 100。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"v": 3.0})
        _assert_state_matches(hass, entity_id, 3.0)

        await _push_entity_update(hass, device, io_key, io_data)

        _assert_state_matches(hass, entity_id, expected)


# ============================================================================
# === 全局刷新与缺 IO（28 个 sensor） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestSensorRefresh:
    """全局刷新读取 hub 整表替换后的 IO；缺 IO 为 unknown 且保持可用。"""

    @pytest.mark.parametrize(("me", "io_key", "factory"), SENSOR_ROWS, ids=SENSOR_IDS)
    async def test_r1_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
    ):
        """R1 全局刷新：hub 整表替换，IO 改为 {v 9.5} → 9.5；去掉该 IO → unknown
        （不是 unavailable）；换回原表 → 回到工厂值。装载时交给 hub 的设备列表
        （夹具对象）不变。

        〔基线〕p65-p68 v 值可直接使用；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {io_key: PUSH_VALUE})
        )
        _assert_state_matches(hass, entity_id, 9.5)
        assert device["data"][io_key] != PUSH_VALUE
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        _assert_state_matches(hass, entity_id, factory)


# ============================================================================
# === V_485_P switch：O 与展开的 L1 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestRs485Switches:
    """O 与 Lx（数据里的 L1）：type 为奇数表示打开，为偶数表示关闭，与 val 无关；
    设备配置的 L* 展开为 L1，不注册字面量 L* 实体。"""

    @pytest.mark.parametrize(
        ("io_key", "factory_type", "factory_state"), SWITCH_ROWS, ids=SWITCH_ROW_IDS
    )
    async def test_w1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        factory_type: int,
        factory_state: str,
    ):
        """W1 switch O、L1 实体描述：key 为 IO 键、device_class switch、处理器
        type_bit_0_switch；命令只有 on 为 (0x81, 1)、off 为 (0x80, 0)；初始为工厂 type
        的奇偶（O 的 0x81 → on，L1 的 0x80 → off）。

        〔基线〕p66 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0；设备类与处理器
        〔配置〕。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        description = _entity_object(hass, SWITCH_DOMAIN, entity_id).entity_description
        commands = description.ios[io_key].commands
        state = _state(hass, entity_id)

        assert device["data"][io_key]["type"] == factory_type
        assert description.key == io_key
        assert description.device_class == "switch"
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert set(commands) == {"on", "off"}
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert state.state == factory_state
        assert state.attributes.get("device_class") == "switch"

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"), PARITY_CASES, ids=PARITY_IDS
    )
    @pytest.mark.parametrize("io_key", SWITCH_KEYS, ids=SWITCH_ROW_IDS)
    async def test_w2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        io_type: int,
        val: int,
        expected: str,
    ):
        """W2 逐实体信号 {type, val}：type 为奇数 → on，为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p66
        type%2=1 表示打开，type%2=0 表示关闭，val 值忽略。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, io_key, {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, io_key, {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("io_key", "factory_type", "factory_state"), SWITCH_ROWS, ids=SWITCH_ROW_IDS
    )
    async def test_w3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        io_key: str,
        factory_type: int,
        factory_state: str,
    ):
        """W3 全局刷新：hub 整表替换，IO 翻转为与初始相反的 type → 状态翻转；去掉该
        IO → unknown（不是 unavailable）；换回原表 → 回到初始状态。装载时交给 hub 的
        设备列表（夹具对象）不变。

        〔基线〕p66 type%2=0 表示关闭；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        flipped_type = TYPE_OFF if factory_type == TYPE_ON else TYPE_ON
        flipped_state = STATE_OFF if factory_state == STATE_ON else STATE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(RS485, {io_key: {"type": flipped_type, "val": 0}})
        )
        assert _state(hass, entity_id).state == flipped_state
        assert device["data"][io_key]["type"] == factory_type
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(RS485, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == factory_state

    @pytest.mark.parametrize("io_key", SWITCH_KEYS, ids=SWITCH_ROW_IDS)
    async def test_w4_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io_key: str,
    ):
        """W4 经 HA switch.turn_on：下发恰一条单命令 (IO 键, 0x81, 1)，val 为 int，
        成功后状态为 on。

        先推送 type 0x80 使状态为 off。〔基线〕p66 打开下发 type=0x81,val=1。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == STATE_OFF

        await _switch_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, device, [(io_key, TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize("io_key", SWITCH_KEYS, ids=SWITCH_ROW_IDS)
    async def test_w5_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io_key: str,
    ):
        """W5 经 HA switch.turn_off：下发恰一条单命令 (IO 键, 0x80, 0)，val 为 int，
        成功后状态为 off。

        先推送 type 0x81 使状态为 on。〔基线〕p66 关闭下发 type=0x80,val=0。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _switch_call(hass, SERVICE_TURN_OFF, entity_id)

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
    @pytest.mark.parametrize("io_key", SWITCH_KEYS, ids=SWITCH_ROW_IDS)
    async def test_w6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io_key: str,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """W6 下发返回非 0：turn_on（先推送 type 0x80 为 off）与 turn_off（先推送 type
        0x81 为 on）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _switch_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_w7_no_literal_l_star_entity(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """W7 L* 展开为数据里的 L1，不注册字面量 L* 实体：switch 的 IO 键恰为 O 与 L1。

        〔基线〕p66 Lx（x 取值为数字）为第 x 位开关；〔配置〕switch.py 按设备数据
        展开通配符。
        """
        device = _find_device(devices, RS485)

        keys = _switch_keys(hass, device)

        assert "L1" in device["data"]
        assert keys == {"O", "L1"}
        assert not any("*" in io_key for io_key in keys)


# ============================================================================
# === 可用性：缺设备 → unavailable，只有刷新恢复，推送不恢复 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAvailability:
    """缺设备 → 该设备的实体 unavailable，只有刷新恢复，推送不恢复。"""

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
        initial: Any,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        entity_id = _entity_id(hass, domain, _find_device(devices, me), io_key)

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        await _refresh_with_table(hass, entry, devices)

        _assert_state_matches(hass, entity_id, initial)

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
        """A2 缺设备后该 IO 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新：switch 推送
        type 0x81 → on，sensor 推送 {v 9.5} → 9.5。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, domain, device, io_key)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        if domain == SWITCH_DOMAIN:
            await _push_entity_update(hass, device, io_key, PUSH_ON)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            assert _state(hass, entity_id).state == STATE_ON
        else:
            await _push_entity_update(hass, device, io_key, PUSH_VALUE)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            _assert_state_matches(hass, entity_id, 9.5)


# ============================================================================
# === 稀疏数据：只有 EE2、EP2、EV2 的 V_485_P ===
# ============================================================================


@pytest.mark.usefixtures("sparse_entry")
class TestSparseData:
    """设备数据只有 EE2、EP2 与 EV2：只为上报的 IO 建实体，没有上报的精确键与 O 都
    不建。"""

    async def test_x1_only_reported_ios_get_entities(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """X1 实体恰为展开的 EE2、EP2、EV2 三个 sensor，没有 switch。

        〔基线〕p66 属性集合与实际接入的设备有关，以接口返回为准；p66-p67 EEx、EPx、
        EVx 的 x 取值为数字。
        """
        assert _registry_entities(hass, sparse_device) == {
            (SENSOR_DOMAIN, _unique_id(sparse_device, io_key))
            for io_key in ("EE2", "EP2", "EV2")
        }
        assert _switch_keys(hass, sparse_device) == set()

    async def test_x2_expanded_sensors_read_their_data(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """X2 展开的 EE2 取 v 为 25.0，EP2 缺 v 按 val 解码为 80.0（IEEE754 组），EV2
        取 v 为 222.0（友好值组）；单位与设备类取自通配符配置（kWh 与 energy、W 与
        power、V 与 voltage）。

        〔基线〕p67 EEx、EPx、EVx（x 取值为数字）；p65-p67 缺 v 时手动转换；〔配置〕展开
        键沿用通配符配置。
        """
        ee2 = _entity_id(hass, SENSOR_DOMAIN, sparse_device, "EE2")
        ep2 = _entity_id(hass, SENSOR_DOMAIN, sparse_device, "EP2")
        ev2 = _entity_id(hass, SENSOR_DOMAIN, sparse_device, "EV2")

        _assert_state_matches(hass, ee2, 25.0)
        _assert_state_matches(hass, ep2, 80.0)
        _assert_state_matches(hass, ev2, 222.0)
        assert _state(hass, ee2).attributes.get("device_class") == "energy"
        assert _state(hass, ee2).attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "kWh"
        assert _state(hass, ep2).attributes.get("device_class") == "power"
        assert _state(hass, ep2).attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "W"
        assert _state(hass, ev2).attributes.get("device_class") == "voltage"
        assert _state(hass, ev2).attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "V"

    async def test_x3_names_use_pdf_io_names_with_index(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """X3 接口没有给 IO 名称时用 p66-p67 的 IO 名称加序号。〔配置〕英文译名。"""
        for io_key, name in (
            ("EE2", "Energy 2"),
            ("EP2", "Power 2"),
            ("EV2", "Voltage 2"),
        ):
            entity_id = _entity_id(hass, SENSOR_DOMAIN, sparse_device, io_key)
            assert _state(hass, entity_id).name.endswith(name)


@pytest.mark.usefixtures("sparse_entry")
class TestPdfSampleData:
    """p87 范例载荷：H2SPPM、PM、TVOC 三个口。"""

    @pytest.fixture
    def sparse_device(self) -> dict[str, Any]:
        device = create_controller_v_485_p()
        device["data"] = {
            "H2SPPM": {"type": 10, "val": 5, "v": 0.05},
            "PM": {"type": 94, "val": 26, "v": 26},
            "TVOC": {"type": 10, "val": 23, "v": 0.23},
        }
        return device

    async def test_y1_three_sensors_and_no_switch(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """Y1 恰好 3 个 sensor、0 个 switch，状态取 v。〔基线〕p66、p87。"""
        assert _registry_entities(hass, sparse_device) == {
            (SENSOR_DOMAIN, _unique_id(sparse_device, io_key))
            for io_key in ("H2SPPM", "PM", "TVOC")
        }
        for io_key, expected in (("H2SPPM", 0.05), ("PM", 26.0), ("TVOC", 0.23)):
            entity_id = _entity_id(hass, SENSOR_DOMAIN, sparse_device, io_key)
            _assert_state_matches(hass, entity_id, expected)
