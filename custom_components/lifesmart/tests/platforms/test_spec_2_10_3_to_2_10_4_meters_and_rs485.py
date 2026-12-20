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
  本文件取 V_DLT645_P 与 V_485_P 两台，共 29 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体信号 f"{SIGNAL}_{unique_id}"、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)；
- 〔配置〕V_485_P 的 Lx 在设备配置里是字面 IO 键 "L*"：switch 不展开通配符，数据里的
  L1 不出实体，switch.L* 没有对应数据，状态为 unknown（switch.py:98）；
- 〔配置〕sensor 的 EE*、EPF*、EF*、EI*、EV* 只按设备数据里实际存在的 IO 展开
  （sensor.py:121-125、platform_detection.py:360-388）：展开先于 generate_unique_id，
  例如 "EE*" 会先展开出 ["EE", "EE1"]，其中的 "EE" 与精确键 "EE" 重复，HA 忽略重复实体，
  因此注册表里只有精确与展开的实体，共 25 个 sensor；
- 〔配置〕PDF p67 列出 EP/EPx（x 取值为数字），但 section_2_10_4.py 仅有 EP、缺 EP*
  （既有缺口，报 PM 跟踪）；
- 〔配置〕sensor 的 PMx 含小写 x，sensor.py:123-124 经 expand_wildcard_ios 退回精确匹配
  （platform_detection.py:376-377），设备数据没有 PMx 时不出实体；
- 〔配置〕IEEE754 处理器（P1、EE、EE1、EP）val 存在时只取 val（非有限 val 也不退回 v），
  缺 val 时才取 v，与 PDF p65-p67「v值可以直接使用，若不存在v值，则需要手动转换」相反
  （既有缺口）；
- 〔配置〕友好值处理器（其余 21 个）在 type 与 val 都存在时先按 type 换算，换不出才退回
  v，再退回 val，与附录 3.5.1 p87「只有IO数据中IO.v的值不存在时需要进行转换」相反；且精度
  取 (type >> 8)（conversion.py:65，超出 p86 的 8 位 TYPE 范围），与 p88 的
  (type & 0x78) == 0x08 不同（既有缺口，报 PM 裁定）。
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

from custom_components.lifesmart.core.const import (
    DOMAIN,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
)
from custom_components.lifesmart.core.helpers import generate_unique_id

from ..utils.helpers import create_mock_hub, get_attached_hub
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

# 全部 27 个 sensor (me, IO 键, 处理器, 设备类, 单位, 状态类, 工厂值)。〔基线〕p65-p68
# 单位列；〔配置〕设备类、状态类与处理器。EE1、EPF1、EF1、EI1、EV1 由通配符展开。
SENSOR_META: list[tuple[str, str, str, str | None, str | None, str | None, float]] = [
    (METER, "EE", IEEE, "energy", "kWh", TOTAL_INCREASING, PDF_EE),
    (METER, "EP", IEEE, "power", "W", MEASUREMENT, 100.0),
    (RS485, "P1", IEEE, None, None, None, 12.5),
    (RS485, "EE", IEEE, "energy", "kWh", TOTAL_INCREASING, PDF_EE),
    (RS485, "EE1", IEEE, "energy", "kWh", TOTAL_INCREASING, 25.0),
    (RS485, "EP", IEEE, "power", "W", MEASUREMENT, 100.0),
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
# 通配符展开出来的 5 个 sensor 与设备数据里没有就不出实体的 PMx。
EXPANDED_KEYS = ["EE1", "EPF1", "EF1", "EI1", "EV1"]

# 按处理器分组的 sensor (me, IO 键, 工厂值)。IEEE 组含不要求数值的 P1；友好值组 21 个。
IEEE_ROWS = [
    (me, io_key, factory)
    for me, io_key, processor, _, _, _, factory in SENSOR_META
    if processor == IEEE
]
IEEE_IDS = [f"{SHORT_NAMES[me]}-{io_key.lower()}" for me, io_key, _ in IEEE_ROWS]
NUMERIC_IEEE_ROWS = [row for row in IEEE_ROWS if row[1] != "P1"]
NUMERIC_IEEE_IDS = [
    f"{SHORT_NAMES[me]}-{io_key.lower()}" for me, io_key, _ in NUMERIC_IEEE_ROWS
]
FRIENDLY_ROWS = [
    (me, io_key, factory)
    for me, io_key, processor, _, _, _, factory in SENSOR_META
    if processor == FRIENDLY
]
FRIENDLY_IDS = [io_key.lower() for _, io_key, _ in FRIENDLY_ROWS]
SENSOR_ROWS = [(me, io_key, factory) for me, io_key, _, _, _, _, factory in SENSOR_META]

# IEEE754 处理器逐实体信号 (IO 数据, 期望值)。〔附录〕3.4 val 为 IEEE754 浮点数的 32 位
# 整数表示；〔基线〕p65 例 1024913643 为 0.03685085；〔配置〕val 存在时只取 val、缺 val
# 取 v，与 PDF p65-p67 的 v 优先相反（既有缺口）。
IEEE_PUSH_CASES: list[tuple[dict[str, Any], float]] = [
    ({"val": 1103626240, "v": 99.0}, 25.0),
    ({"val": 1095237632}, 12.5),
    ({"val": 1024913643, "v": 0.5}, PDF_EE),
    ({"v": 7.5}, 7.5),
]
IEEE_PUSH_IDS = ["val-wins-over-v", "val-only", "pdf-example", "v-only"]
# 非有限值：0x7F800000 为正无穷、0x7FC00000 为 NaN。〔附录〕p85 例码对 0xFF 指数的处理；
# 数值型 sensor 过滤为 unknown 且不退回 v〔配置〕（与 p65-p67 v 优先相反，既有缺口）。
NON_FINITE_CASES = [
    {"val": 0x7F800000, "v": 1.0},
    {"val": 0x7FC00000, "v": 1.0},
]
NON_FINITE_IDS = ["positive-infinity", "nan"]

# 友好值处理器 type 与 val 同在时的换算 (IO 数据, 期望值)。〔配置〕（既有缺口）：
# logic_processors.py:242-248 先按 type+val 换算再退回 v，与 PDF p87 相反；且精度取
# (type >> 8)（0x100/0x200/0x300 超出 p86 的 8 位 TYPE 范围）；0x02 为 IEEE754 浮点；
# 0x1E 为异常数据，退回 v，再退回 val。
FRIENDLY_TYPE_CASES: list[tuple[dict[str, Any], float]] = [
    ({"type": 0x100, "val": 255}, 25.5),
    ({"type": 0x200, "val": 255}, 2.55),
    ({"type": 0x300, "val": 255}, 0.255),
    ({"type": 0x02, "val": 1103626240}, 25.0),
    ({"type": 0x1E, "val": 77, "v": 5.5}, 5.5),
    ({"type": 0x1E, "val": 77}, 77.0),
]
# PDF 附录 3.5.1 p87 的 V_485_P 原始载荷样例 (IO 键, 载荷, 现状输出)。
# 〔配置〕既有缺口（报 PM 裁定）：p87 预期取 v（0.05 / 0.23），现状先按 type=10 换算
# 得到 5.0 / 23.0。
PDF_P87_GAP_CASES: list[tuple[str, dict[str, Any], float]] = [
    ("H2SPPM", {"type": 10, "val": 5, "v": 0.05}, 5.0),
    ("TVOC", {"type": 10, "val": 23, "v": 0.23}, 23.0),
]
PDF_P87_GAP_IDS = ["h2sppm-pdf-p87-sample", "tvoc-pdf-p87-sample"]
# 友好值处理器的非数值与布尔：数值型 sensor 过滤为 unknown。〔配置〕_coerce_numeric_value。
FRIENDLY_INVALID_CASES: list[dict[str, Any]] = [
    {"v": "abc"},
    {"v": True},
    {"v": float("nan")},
    {"v": float("inf")},
]
FRIENDLY_INVALID_IDS = ["non-numeric-string", "bool", "nan", "infinity"]

# 全部 29 个实体 (me, domain, IO 键, 工厂初始状态)。〔基线〕IO idx 列；O 打开为 on；
# 〔配置〕字面 IO 键 L* 没有数据，状态为 unknown。
ENTITIES: list[tuple[str, str, str, Any]] = [
    (RS485, SWITCH_DOMAIN, "O", STATE_ON),
    (RS485, SWITCH_DOMAIN, "L*", STATE_UNKNOWN),
    *[(me, SENSOR_DOMAIN, io_key, factory) for me, io_key, factory in SENSOR_ROWS],
]
ENTITY_IDS = [
    f"{SHORT_NAMES[me]}-{io_key.lower().replace('*', 'star')}"
    for me, _, io_key, _ in ENTITIES
]
ENTITY_KEYS = [(me, domain, io_key) for me, domain, io_key, _ in ENTITIES]

# type 奇偶决定开关状态，与 val 无关。〔基线〕p66 type%2=1 表示打开，type%2=0 表示关闭。
PARITY_CASES = [
    (TYPE_ON, 1, STATE_ON),
    (TYPE_OFF, 0, STATE_OFF),
    (1, 0, STATE_ON),
    (0, 1, STATE_OFF),
]
PARITY_IDS = ["type-0x81", "type-0x80", "odd-val-0", "even-val-1"]

# 缺设备后用来恢复可用的推送。〔配置〕entity.py 的 _handle_push 先置可用再更新。
PUSH_ON = {"type": TYPE_ON, "val": 1}
PUSH_VALUE = {"v": 9.5}

# 只有 EE2、EV2 两个 IO 的稀疏 V_485_P 数据。
SPARSE_DATA = {
    "EE2": {"val": 1103626240, "v": 25.0},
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
        f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{_unique_id(device, io_key)}",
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

    async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
    await hass.async_block_till_done()


async def _refresh_with_table(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
) -> None:
    """把 hub 当前表整表换成 devices 并发全局刷新信号。"""
    get_attached_hub(entry).get_devices.return_value = devices
    async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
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
    """只有 EE2、EV2 两个 IO 的 V_485_P（取自 B11 命名工厂后整体替换 data）。"""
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
        """G2 V_485_P 的实体注册表集合恰为 2 个 switch（O 与字面 L*）加 25 个 sensor
        （20 个精确键加 EE1、EPF1、EF1、EI1、EV1 共 5 个展开键）；数据里的 L1 不出
        switch。

        〔基线〕p66-p68 IO idx 列；〔配置〕switch 不展开通配符，L* 为字面 IO 键。
        """
        device = _find_device(devices, RS485)
        registry = er.async_get(hass)
        expected = {
            (domain, _unique_id(device, io_key))
            for me, domain, io_key, _ in ENTITIES
            if me == RS485
        }

        l1_unique_id = _unique_id(device, "L1")

        assert _registry_entities(hass, device) == expected
        assert len(expected) == 27
        assert sum(1 for domain, _ in expected if domain == SENSOR_DOMAIN) == 25
        assert registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, l1_unique_id) is None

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
# === sensor 描述与初始值（27 个） ===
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
        state_class；P1 三项均为空；初始值：IEEE754 组按 val 解码（EE 为 0.03685085
        而不是 v），友好值组取 v。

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
# === IEEE754 处理器：P1、EE、EE1、EP（V_DLT645_P 的 EE、EP 同） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestIeee754Sensors:
    """PDF p65-p67 规定 v 可直接使用、缺 v 时手动转换；现状 ieee754_or_friendly 优先取
    val，缺 val 才退回 v（〔配置〕既有缺口）。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"), IEEE_PUSH_CASES, ids=IEEE_PUSH_IDS
    )
    @pytest.mark.parametrize(("me", "io_key", "factory"), IEEE_ROWS, ids=IEEE_IDS)
    async def test_i1_entity_update_decodes_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
        expected: float,
    ):
        """I1 逐实体信号：val 存在时按 IEEE754 解码并忽略 v（含 PDF 例值
        1024913643 → 0.03685085），缺 val 时取 v。

        先推送 v 1.0 使状态与工厂值和期望都不同，确保每条用例都观察到一次变化。
        〔基线〕p65 例 1024913643 为 0.03685085；〔附录〕3.4；val 优先〔配置〕（与 p65-p67
        v 优先相反，既有缺口）。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        _assert_state_matches(hass, entity_id, factory)
        await _push_entity_update(hass, device, io_key, {"v": 1.0})
        _assert_state_matches(hass, entity_id, 1.0)

        await _push_entity_update(hass, device, io_key, io_data)

        _assert_state_matches(hass, entity_id, expected)

    @pytest.mark.parametrize("io_data", NON_FINITE_CASES, ids=NON_FINITE_IDS)
    @pytest.mark.parametrize(
        ("me", "io_key", "factory"), NUMERIC_IEEE_ROWS, ids=NUMERIC_IEEE_IDS
    )
    async def test_i2_non_finite_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
    ):
        """I2 逐实体信号 val 为 0x7F800000（正无穷）或 0x7FC00000（NaN）：数值型
        sensor 为 unknown，实体保持可用，不退回 v。

        〔配置〕_coerce_numeric_value 过滤非有限值；不退回 v 与 p65-p67 v 优先相反
        （既有缺口）；P1 不要求数值，不在此列。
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
    """PDF p87 附录 3.5.1 规定仅缺 v 时按 type 与 val 换算；现状 friendly_value 先按
    type 与 val 换算再退回 v，且精度取 (type >> 8)（〔配置〕既有缺口）。"""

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
        """F2 逐实体信号 {type, val}：type 0x100 → val 除以 10（255 → 25.5），0x200 →
        除以 100（2.55），0x300 → 除以 1000（0.255），0x02 → IEEE754 浮点（25.0）；
        type 0x1E 为异常数据，退回 v（5.5），没有 v 时退回 val（77）。

        每条前先推送 v 3.0，确保观察到一次变化。〔附录〕3.5.1 type 0x1E 为异常数据，
        0x02 为浮点；〔配置〕（既有缺口，报 PM 裁定）：type+val 优先于 v（违背 p87），且
        精度取 (type >> 8)（0x100/0x200/0x300 超出 p86 的 8 位 TYPE 范围，与 p88 不同）。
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
        """F3 逐实体信号 v 为非数值字符串、布尔、NaN 或无穷：数值型 sensor 为
        unknown，实体保持可用，不当作 0 或 1。

        先推送 v 3.0 使状态为数值。〔配置〕_coerce_numeric_value 过滤。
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
        PDF_P87_GAP_CASES,
        ids=PDF_P87_GAP_IDS,
    )
    async def test_f4_pdf_p87_sample_documents_type_priority_gap(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """F4 PDF p87 原始载荷样例：先推 v 3.0 再推 {type:10, val, v}，现状按 type=10
        与 val 换算返回 5.0 / 23.0，而非 p87 的 v 值 0.05 / 0.23。

        〔配置〕既有缺口（报 PM 裁定，本批不改生产）：logic_processors.py:242-248 先按
        type+val 换算，违背 PDF 附录 3.5.1 p87「只有IO数据中IO.v的值不存在时需要进行
        转换」，且 conversion.py:65 按 (type >> 8) 取精度，违背 p88。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"v": 3.0})
        _assert_state_matches(hass, entity_id, 3.0)

        await _push_entity_update(hass, device, io_key, io_data)

        _assert_state_matches(hass, entity_id, expected)


# ============================================================================
# === 全局刷新与缺 IO（27 个 sensor） ===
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
# === V_485_P switch：O 与字面 L* ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestRs485Switches:
    """O：type 为奇数表示打开，为偶数表示关闭，与 val 无关；L* 为字面 IO 键。"""

    async def test_w1_o_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """W1 switch O 实体描述：key O、device_class switch、处理器
        type_bit_0_switch；命令只有 on 为 (0x81, 1)、off 为 (0x80, 0)；初始：工厂
        type 0x81 → on。

        〔基线〕p66 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0；设备类与处理器
        〔配置〕。
        """
        entity_id = _entity_id(
            hass, SWITCH_DOMAIN, _find_device(devices, RS485), "O"
        )
        description = _entity_object(hass, SWITCH_DOMAIN, entity_id).entity_description
        commands = description.ios["O"].commands
        state = _state(hass, entity_id)

        assert description.key == "O"
        assert description.device_class == "switch"
        assert description.ios["O"].processor_type == "type_bit_0_switch"
        assert set(commands) == {"on", "off"}
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert state.state == STATE_ON
        assert state.attributes.get("device_class") == "switch"

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"), PARITY_CASES, ids=PARITY_IDS
    )
    async def test_w2_o_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_type: int,
        val: int,
        expected: str,
    ):
        """W2 逐实体信号 O {type, val}：type 为奇数 → on，为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p66
        type%2=1 表示打开，type%2=0 表示关闭，val 值忽略。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, "O", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, "O", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    async def test_w3_o_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
    ):
        """W3 全局刷新：hub 整表替换，O 改为 {type 0x80, val 0} → off；去掉 O →
        unknown（不是 unavailable）；换回原表 → 回到 on。装载时交给 hub 的设备列表
        （夹具对象）不变（type 仍为 0x81）。

        〔基线〕p66 type%2=0 表示关闭；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(RS485, {"O": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert device["data"]["O"]["type"] == TYPE_ON
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(RS485, ("O",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_ON

    async def test_w4_o_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """W4 经 HA switch.turn_on：下发恰一条单命令 (O, 0x81, 1)，val 为 int，成功后
        状态为 on。

        先推送 type 0x80 使状态为 off。〔基线〕p66 打开下发 type=0x81,val=1。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        await _push_entity_update(hass, device, "O", {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == STATE_OFF

        await _switch_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, device, [("O", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_ON

    async def test_w5_o_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """W5 经 HA switch.turn_off：下发恰一条单命令 (O, 0x80, 0)，val 为 int，成功后
        状态为 off。

        初始即 on。〔基线〕p66 关闭下发 type=0x80,val=0。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        assert _state(hass, entity_id).state == STATE_ON

        await _switch_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_w6_o_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """W6 下发返回非 0：turn_on（先推送 type 0x80 为 off）与 turn_off（先推送 type
        0x81 为 on）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        await _push_entity_update(hass, device, "O", {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _switch_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_w7_literal_l_star_is_registered_without_data(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """W7 switch L* 已注册为字面 IO 键 L*：key 为 L*、没有数据，状态为 unknown
        （不是 unavailable）；数据里的 L1 不出 switch，也不影响 L*。

        〔基线〕p66 Lx 为第 x 位开关；〔配置〕switch.py:98 不展开通配符。
        """
        device = _find_device(devices, RS485)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "L*")
        description = _entity_object(hass, SWITCH_DOMAIN, entity_id).entity_description
        state = _state(hass, entity_id)

        assert description.key == "L*"
        assert "L*" in description.ios
        assert "L1" in device["data"]
        assert state.state == STATE_UNKNOWN


# ============================================================================
# === 可用性：缺设备 → unavailable，刷新或推送恢复 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAvailability:
    """缺设备 → 该设备的实体 unavailable，刷新或推送恢复。"""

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
        回到工厂状态（L* 为 unknown）。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        entity_id = _entity_id(hass, domain, _find_device(devices, me), io_key)

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        await _refresh_with_table(hass, entry, devices)

        _assert_state_matches(hass, entity_id, initial)

    @pytest.mark.parametrize(("me", "domain", "io_key"), ENTITY_KEYS, ids=ENTITY_IDS)
    async def test_a2_missing_device_push_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        domain: str,
        io_key: str,
    ):
        """A2 缺设备后该 IO 的逐实体推送让实体恢复可用并按推送值更新：switch 推送
        type 0x81 → on，sensor 推送 {v 9.5} → 9.5。

        〔配置〕entity.py 的 _handle_push 先置可用再更新。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, domain, device, io_key)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        if domain == SWITCH_DOMAIN:
            await _push_entity_update(hass, device, io_key, PUSH_ON)
            assert _state(hass, entity_id).state == STATE_ON
        else:
            await _push_entity_update(hass, device, io_key, PUSH_VALUE)
            _assert_state_matches(hass, entity_id, 9.5)


# ============================================================================
# === 稀疏数据：只有 EE2、EV2 的 V_485_P ===
# ============================================================================


@pytest.mark.usefixtures("sparse_entry")
class TestSparseData:
    """设备数据只有 EE2 与 EV2：通配符只展开存在的 IO，PMx 不出实体，缺的精确键
    为 unknown 且保持可用。"""

    async def test_x1_wildcards_expand_only_present_ios(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """X1 sensor 恰为 19 个精确键（不含 PMx）加展开的 EE2、EV2 共 21 个；EE1、EPF1、
        EF1、EI1、EV1 与 PMx 都没有实体；switch 仍是 O 与字面 L* 两个。

        〔配置〕EE*、EV* 按数据展开出 EE2、EV2，EPF*、EF*、EI* 没有数据则不展开；PMx
        含小写 x，数据里没有就不出实体（sensor.py:121）。
        """
        registry = er.async_get(hass)
        exact = [
            io_key
            for me, io_key, *_ in SENSOR_META
            if me == RS485 and io_key not in EXPANDED_KEYS and io_key != "PMx"
        ]
        expected = {
            (SENSOR_DOMAIN, _unique_id(sparse_device, io_key))
            for io_key in [*exact, "EE2", "EV2"]
        } | {
            (SWITCH_DOMAIN, _unique_id(sparse_device, io_key)) for io_key in ("O", "L*")
        }

        assert len(exact) == 19
        assert _registry_entities(hass, sparse_device) == expected
        for io_key in [*EXPANDED_KEYS, "PMx"]:
            assert (
                registry.async_get_entity_id(
                    SENSOR_DOMAIN, DOMAIN, _unique_id(sparse_device, io_key)
                )
                is None
            )

    async def test_x2_expanded_sensors_read_their_data(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """X2 展开的 EE2 按 val 解码为 25.0（IEEE754 组），EV2 取 v 为 222.0（友好值
        组）；单位与设备类取自通配符配置（kWh 与 energy、V 与 voltage）。

        〔基线〕p67 EEx、EVx（x 取值为数字）；〔配置〕展开键沿用通配符配置。
        """
        ee2 = _entity_id(hass, SENSOR_DOMAIN, sparse_device, "EE2")
        ev2 = _entity_id(hass, SENSOR_DOMAIN, sparse_device, "EV2")

        _assert_state_matches(hass, ee2, 25.0)
        _assert_state_matches(hass, ev2, 222.0)
        assert _state(hass, ee2).attributes.get("device_class") == "energy"
        assert _state(hass, ee2).attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "kWh"
        assert _state(hass, ev2).attributes.get("device_class") == "voltage"
        assert _state(hass, ev2).attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "V"

    async def test_x3_missing_exact_ios_are_unknown_and_available(
        self, hass: HomeAssistant, sparse_device: dict[str, Any]
    ):
        """X3 数据里没有的精确键（19 个 sensor 与 switch O、L*）都是 unknown，不是
        unavailable。

        〔配置〕设备在表中而 IO 缺失，状态为未知，实体保持可用。
        """
        exact = [
            io_key
            for me, io_key, *_ in SENSOR_META
            if me == RS485 and io_key not in EXPANDED_KEYS and io_key != "PMx"
        ]

        for io_key in exact:
            entity_id = _entity_id(hass, SENSOR_DOMAIN, sparse_device, io_key)
            assert _state(hass, entity_id).state == STATE_UNKNOWN
        for io_key in ("O", "L*"):
            entity_id = _entity_id(hass, SWITCH_DOMAIN, sparse_device, io_key)
            assert _state(hass, entity_id).state == STATE_UNKNOWN
