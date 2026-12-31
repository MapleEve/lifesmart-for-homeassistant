"""
规格基线 2.6.7-2.6.10 环境、电量计量与烟雾感应器逐 IO 测试（SL_SC_CQ、ELIQ_EM、
SL_P_A、SL_SC_CA）。

依据：规格基线 PDF v2.32 pp.40-42（2.6.7-2.6.10 表；SL_SC_CQ 与 ELIQ_EM 在 p40，
SL_P_A 与 SL_SC_CA 在 p41，SL_SC_CA 的 P5 在 p42）、附录 3.1（p81 名称）、附录
3.5.1（p86-88 IO 实际值 v 的取值规则与 Java、Python 换算样例）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B8 命名工厂（经 setup_integration_sensors_2_6_7_to_2_7 装载 11 个型号
  各一台，本文件取 2.6.7-2.6.10 的 4 个型号）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 带实际值 v 的 sensor 有 v 取 v（0 也算存在）。没有 v 时：温湿度的 val 除以 10、TVOC
  的 val 除以 1000（设备表写明，不看 type）；电量为 unknown（val 是原始电压）；CO2 按
  附录 3.5.1 由 type、val 换算，换算不出取 val；
- 数值型直取 val 的 sensor（direct_value）只接受有限数值，字符串、bool、None 与缺失
  一律 unknown；
- 本文件四个型号的实体全是只读的 binary_sensor 与 sensor，没有下发命令；
- SL_SC_CA 的 P3（p41）与 SL_SC_CQ 的 P3（p40）写法相同，val 就是 ppm，没有倍率。
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import PropertyMock, patch

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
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
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.6.7-2.6.10 参数表 ===
# ============================================================================

DEVTYPES = ["SL_SC_CQ", "ELIQ_EM", "SL_P_A", "SL_SC_CA"]
DEVTYPE_IDS = ["sl-sc-cq", "eliq-em", "sl-p-a", "sl-sc-ca"]

SMOKE_DEVTYPE = "SL_P_A"
CO2_DEVTYPE = "SL_SC_CA"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    "SL_SC_CQ": (
        (SENSOR_DOMAIN, "P1"),
        (SENSOR_DOMAIN, "P2"),
        (SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P5"),
        (SENSOR_DOMAIN, "P6"),
    ),
    "ELIQ_EM": ((SENSOR_DOMAIN, "EPA"),),
    "SL_P_A": (
        (BINARY_SENSOR_DOMAIN, "P1"),
        (SENSOR_DOMAIN, "P2"),
        # 电池电压，默认停用但已注册
        (SENSOR_DOMAIN, "P2_battery_voltage"),
    ),
    "SL_SC_CA": (
        (SENSOR_DOMAIN, "P1"),
        (SENSOR_DOMAIN, "P2"),
        (SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P5"),
    ),
}

# 带实际值 v 的 sensor (devtype, IO 键, 设备类, 单位, 工厂 v)。〔基线〕p40-41 v 为实际
# 值，单位 ℃、%、ppm、mg/m³；P5 与 P2 的 v 为剩余电量百分比；设备类与状态类〔配置〕。
V_CASES = [
    ("SL_SC_CQ", "P1", "temperature", "°C", 23.5),
    ("SL_SC_CQ", "P2", "humidity", "%", 60.5),
    ("SL_SC_CQ", "P3", "carbon_dioxide", "ppm", 620),
    ("SL_SC_CQ", "P4", "volatile_organic_compounds", "mg/m³", 0.28),
    ("SL_SC_CQ", "P5", "battery", "%", 85),
    ("SL_P_A", "P2", "battery", "%", 90),
    ("SL_SC_CA", "P1", "temperature", "°C", 22.0),
    ("SL_SC_CA", "P2", "humidity", "%", 50.0),
    ("SL_SC_CA", "P4", "battery", "%", 88),
]
V_KEY_CASES = [case[:2] for case in V_CASES]
V_IDS = [
    "sl-sc-cq-p1",
    "sl-sc-cq-p2",
    "sl-sc-cq-p3",
    "sl-sc-cq-p4",
    "sl-sc-cq-p5",
    "sl-p-a-p2",
    "sl-sc-ca-p1",
    "sl-sc-ca-p2",
    "sl-sc-ca-p4",
]

# 各设备类对应的处理器。〔基线〕p40-41：温湿度 val 是实际值乘 10，TVOC 是乘 1000，
# 电量的 val 是原始电压、只有 v 是百分比。
V_PROCESSORS = {
    "temperature": "val_div_10",
    "humidity": "val_div_10",
    "volatile_organic_compounds": "val_div_1000",
    "battery": "battery_percentage",
    "carbon_dioxide": "v_field",
}
PLAIN_KEY_CASES = [case[:2] for case in V_CASES if case[2] == "carbon_dioxide"]
# 没有 v 时 val 要除以的倍数 (devtype, IO 键, 倍数)。
V_DIVISORS = {"temperature": 10, "humidity": 10, "volatile_organic_compounds": 1000}
SCALED_CASES = [
    (case[0], case[1], V_DIVISORS[case[2]]) for case in V_CASES if case[2] in V_DIVISORS
]
SCALED_IDS = [f"{case[0]}-{case[1]}".lower() for case in SCALED_CASES]
BATTERY_KEY_CASES = [case[:2] for case in V_CASES if case[2] == "battery"]

# 数值型直取 val 的 sensor (devtype, IO 键, 设备类, 单位, 工厂 val)。〔基线〕p40 P6 与
# p42 P5 为 USB 供电电压原始值，p40 EPA 为平均功率；设备类、单位与状态类〔配置〕。
N_CASES = [
    ("SL_SC_CQ", "P6", None, None, 420),
    ("ELIQ_EM", "EPA", "power", "W", 350),
    ("SL_SC_CA", "P5", None, None, 500),
]
N_KEY_CASES = [case[:2] for case in N_CASES]
N_IDS = ["sl-sc-cq-p6", "eliq-em-epa", "sl-sc-ca-p5"]


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    """按 devtype 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["devtype"] == devtype]
    assert len(matched) == 1, f"设备列表中应恰有一台 {devtype}"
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
    assert entity_id is not None, f"{device['devtype']} 的 {domain}.{io_key} 应已注册"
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
    """取 sensor 或 number 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
    return float(_state(hass, entity_id).state)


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


async def _unpower(hass: HomeAssistant, device: dict[str, Any]) -> None:
    """SL_SC_CQ 工厂 P6=420 表示 USB 供电在工作，测 P5 电量前先推送未供电。"""
    if device["devtype"] == "SL_SC_CQ":
        await _push_entity_update(hass, device, "P6", {"val": 0})


async def _refresh_unpowered(
    hass: HomeAssistant,
    entry: ConfigEntry,
    devices: list[dict[str, Any]],
    devtype: str,
    io_key: str,
) -> list[dict[str, Any]]:
    """测 SL_SC_CQ 的电量 P5 时，整表换成供电口 P6 为 0 的副本并返回它。

    工厂 P6=420 时电量恒为 unknown，无法验证数值恢复；其它用例返回原表。
    """
    if (devtype, io_key) != ("SL_SC_CQ", "P5"):
        return devices
    table = copy.deepcopy(devices)
    data = _find_device(table, devtype)["data"]
    data["P6"] = {**data["P6"], "val": 0}
    await _refresh_with_table(hass, entry, table)
    entity_id = _entity_id(hass, SENSOR_DOMAIN, _find_device(table, devtype), io_key)
    assert _state(hass, entity_id).state != STATE_UNKNOWN
    return table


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
        for entry in er.async_entries_for_device(
            er.async_get(hass), device_id, include_disabled_entities=True
        )
    }


@pytest.fixture
def devices(mock_sensor_devices_2_6_7_to_2_7: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 11 台设备（夹具对象）。"""
    return mock_sensor_devices_2_6_7_to_2_7


@pytest.fixture
def entity_registry_enabled_by_default() -> Iterator[None]:
    """让默认停用的实体在装载时启用；须排在装载集成的夹具之前。"""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.fixture
def entry(setup_integration_sensors_2_6_7_to_2_7: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_sensors_2_6_7_to_2_7


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestEnvSmokePowerDeviceLevel:
    """2.6.7-2.6.10 的 4 个型号各一台：实体注册表集合、设备注册表 model。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES，不多不少。

        〔基线〕pp.40-42 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)

        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }
        assert _registry_entities(hass, device) == expected

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(devices, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype


# ============================================================================
# === 带实际值 v 的 sensor ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestEnvSmokePowerVField:
    """带实际值 v 的 sensor：有 v 取 v（含 0）；没有 v 时温湿度与 TVOC 按设备表的倍数
    换算，CO2 按附录 3.5.1 换算，电量为 unknown。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "factory_v"),
        V_CASES,
        ids=V_IDS,
    )
    async def test_v1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str,
        unit: str,
        factory_v: float,
    ):
        """V1 实体描述：key 为 IO 键、device_class、单位、state_class
        measurement、处理器与 PDF 的 val 含义一致；初始值取工厂 v。

        〔基线〕pp.40-41 v 为实际值；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == "measurement"
        assert description.ios[io_key].processor_type == V_PROCESSORS[device_class]
        assert _float_state(hass, entity_id) == factory_v
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    @pytest.mark.parametrize("v", [0, 37, 100], ids=["v-0", "v-37", "v-100"])
    async def test_v2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        v: int,
    ):
        """V2 逐实体信号：有 v 时取 v（0 也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0 也算存在）。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)
        await _push_entity_update(
            hass, device, io_key, {"type": 0, "val": 3900, "v": 50}
        )
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(
            hass, device, io_key, {"type": 0, "val": 4100, "v": v}
        )

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        ("devtype", "io_key", "divisor"), SCALED_CASES, ids=SCALED_IDS
    )
    @pytest.mark.parametrize(
        ("io_data", "scaled_val"),
        [
            ({"type": 0, "val": 3000}, 3000),
            # 实机样本：温湿度的 type 是 95，附录算法对它不缩放
            ({"type": 95, "val": 197}, 197),
            ({"type": 136, "val": 250}, 250),
            # 倍数只看设备表，不看 type 的精度位
            ({"type": 0x0A, "val": 2350}, 2350),
            # 〔附录〕p88：val 大于 0x7FFF 先减 0x10000
            ({"type": 95, "val": 65486}, -50),
            ({"val": 235}, 235),
            # 〔推论〕v 存在但不是数值时按 v 不存在处理
            ({"type": 0, "val": 3000, "v": "bad"}, 3000),
        ],
        ids=[
            "type-0",
            "type-95-live",
            "type-136",
            "type-0x0a",
            "signed-16-bit",
            "no-type",
            "bad-v",
        ],
    )
    async def test_v3_without_v_divides_by_table_scale(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        divisor: int,
        io_data: dict[str, Any],
        scaled_val: int,
    ):
        """V3 逐实体信号：没有 v 时 val 除以设备表写明的倍数，与 type 无关。

        〔基线〕p40-41：温湿度的 val 是实际值乘 10，TVOC 是乘 1000；〔附录〕p88 负数按 16 位补码。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _float_state(hass, entity_id) == pytest.approx(scaled_val / divisor)

    @pytest.mark.parametrize(
        ("devtype", "io_key", "divisor"), SCALED_CASES, ids=SCALED_IDS
    )
    async def test_v3_without_v_float32_type_decodes_ieee754(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        divisor: int,
    ):
        """V3b type 是 Float32 时 val 是位布局而不是放大后的整数，按 IEEE 754 解码。

        〔附录〕p84：(type & 0x7e) == 0x2 的 val 才是浮点类型数据。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(
            hass, device, io_key, {"type": 0x02, "val": 0x41C80000}
        )

        assert _float_state(hass, entity_id) == 25.0

    @pytest.mark.parametrize(("devtype", "io_key"), BATTERY_KEY_CASES)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0, "val": 3000},
            {"type": 1, "val": 3000},
            {"type": 11, "val": 300},
            {"type": 136, "val": 250},
            {"val": 95},
            {"type": 0, "val": 3000, "v": "bad"},
        ],
        ids=["type-0", "type-1", "type-11", "type-136", "no-type", "bad-v"],
    )
    async def test_v3_battery_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """V3 逐实体信号：没有可用的 v 时电量未知，不把 val 当百分比。

        〔基线〕p40-41：val 是原始电压值，v 才是剩余电量百分比，没有换算公式。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), PLAIN_KEY_CASES)
    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：type 0 精度为 1，val 原样换算。
            ({"type": 0, "val": 3000}, 3000.0),
            # 〔附录〕p88 样例：type 136 即 0x88，(type & 0x78) == 0x08 精度 10，
            # IO.v = getIoFriendVal(136, 250) 返回 25.0
            ({"type": 136, "val": 250}, 25.0),
            # 〔附录〕p88：(type & 0x06) / 2 取 0 至 3，精度 10、100、1000、10000
            ({"type": 0x0A, "val": 2350}, 23.5),
            ({"type": 0x0C, "val": 23500}, 23.5),
            ({"type": 0x0E, "val": 23500}, 2.35),
            # 〔附录〕p88：type 0x04 不满足 (type & 0x78) == 0x08，精度为 1
            ({"type": 0x04, "val": 235}, 235.0),
            # 〔附录〕p88：val 大于 0x7FFF 按 16 位有符号数减 0x10000
            ({"type": 0x08, "val": 0xFFF6}, -1.0),
            # 〔附录〕p86 与 p88：(type & 0x7e) == 0x2 为 Float32，val 按 IEEE754 解码
            ({"type": 0x02, "val": 0x41C80000}, 25.0),
            # 〔附录〕p87：缺 type 无法换算，取 val
            ({"val": 235}, 235.0),
            # 〔推论〕v 存在但不是数值时按 v 不存在处理
            ({"type": 0, "val": 3000, "v": "bad"}, 3000.0),
        ],
        ids=[
            "type-0",
            "pdf-sample-136-250",
            "precision-100",
            "precision-1000",
            "precision-10000",
            "type-0x04-precision-1",
            "signed-16-bit",
            "ieee754-float32",
            "no-type-uses-val",
            "bad-v-uses-val",
        ],
    )
    async def test_v3_entity_update_without_v_falls_back_to_appendix(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """V3 逐实体信号：缺 v 时按附录 3.5.1 由 type、val 换算，换算不出取 val。

        〔附录〕3.5.1：伪代码 IO.v = getIoFriendVal(type, val)，换算结果非法时
        IO.v = IO_VAL；精度位看 (type & 0x78) == 0x08，不是 type 右移。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0},
            {"v": None},
            {"v": "bad"},
            {"type": 0x1E, "val": 3000},
            {"type": 0x1F, "val": 3000},
            {"type": 0x9E, "val": 3000},
            {"type": 0x9F, "val": 3000},
        ],
        ids=[
            "no-v-no-val",
            "none-v",
            "bad-v-no-val",
            "invalid-0x1e",
            "invalid-0x1f",
            "invalid-0x9e",
            "invalid-0x9f",
        ],
    )
    async def test_v4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """V4 没有可用的 v 也没有可用的 val → unknown，不当作 0。

        〔附录〕p86：type 的 bit6-1 为 001111 是无效数据，VAL 长度为 0，数据里带 val
        也不取；先推送 v 50 使状态为 50。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)
        await _push_entity_update(hass, device, io_key, {"type": 0, "v": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    async def test_v5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """V5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → 按设备表
        由 val 换算，电量为 unknown。装载时交给 hub 的设备列表（夹具对象）不变（v 仍为工厂值）。

        〔基线〕p40-41 的 val 含义。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        factory_v = device["data"][io_key]["v"]
        device_class = next(
            case[2] for case in V_CASES if case[:2] == (devtype, io_key)
        )

        powered_off = {"P6": {"val": 0}} if devtype == "SL_SC_CQ" else {}

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, powered_off | {io_key: {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, powered_off | {io_key: {"type": 0, "val": 3000}})
        )
        if device_class == "battery":
            assert _state(hass, entity_id).state == STATE_UNKNOWN
        else:
            assert _float_state(hass, entity_id) == 3000 / V_DIVISORS.get(
                device_class, 1
            )
        assert device["data"][io_key]["v"] == factory_v


# ============================================================================
# === sensor SL_SC_CA P3：CO2 浓度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestCo2SensorCa:
    """SL_SC_CA 的 P3：有 v 取 v；没有 v 时 val 就是 ppm。"""

    async def test_c1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """C1 实体描述：key P3、device_class carbon_dioxide、单位 ppm、state_class
        measurement、处理器 v_field；初始：工厂 v 800 → 800。

        〔基线〕p41 val 为 CO2 浓度值，v 为实际值（单位 ppm）；处理器、设备类、单位与
        状态类〔配置〕。
        """
        device = _find_device(devices, CO2_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P3")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P3"
        assert description.device_class == "carbon_dioxide"
        assert description.native_unit_of_measurement == "ppm"
        assert description.state_class == "measurement"
        assert description.ios["P3"].processor_type == "v_field"
        assert _float_state(hass, entity_id) == 800
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "ppm"
        assert attributes.get("device_class") == "carbon_dioxide"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("v", [0, 450, 1200], ids=["v-0", "v-450", "v-1200"])
    async def test_c2_entity_update_prefers_v(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], v: int
    ):
        """C2 逐实体信号 P3：有 v 时取 v（0 也算存在），忽略 val。

        先推送 v 500 使状态不同于期望。〔基线〕p41 v 为实际值。
        """
        device = _find_device(devices, CO2_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P3")
        await _push_entity_update(hass, device, "P3", {"val": 90, "v": 500})
        assert _float_state(hass, entity_id) == 500

        await _push_entity_update(hass, device, "P3", {"val": 90, "v": v})

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        "val",
        [0, 9, 80, 800, 1200],
        ids=["val-0", "val-9", "val-80", "val-800", "val-1200"],
    )
    async def test_c3_entity_update_without_v_uses_val_as_ppm(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        val: int,
    ):
        """C3 逐实体信号 P3 没有 v：状态等于 val，不乘任何倍数。

        先推送 v 500 使状态不同于期望。〔基线〕p41 val 表示 CO2 浓度值，单位 ppm，分档
        也直接用 val 判断。
        """
        device = _find_device(devices, CO2_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P3")
        await _push_entity_update(hass, device, "P3", {"v": 500})
        assert _float_state(hass, entity_id) == 500

        await _push_entity_update(hass, device, "P3", {"type": 0, "val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}, {"val": None}, {"type": 0x1E, "val": 80}],
        ids=["empty", "bad-val", "none-val", "invalid-type"],
    )
    async def test_c4_invalid_or_missing_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_data: dict[str, Any],
    ):
        """C4 逐实体信号 P3 为空数据、val 为非数值或 None、type 为无效数据：状态为
        unknown，不当作 0。

        〔推论〕缺值与非数值不伪造为 0；〔附录〕p86 无效数据没有 val；先推送 v 500 使状态为 500。
        """
        device = _find_device(devices, CO2_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P3")
        await _push_entity_update(hass, device, "P3", {"v": 500})
        assert _float_state(hass, entity_id) == 500

        await _push_entity_update(hass, device, "P3", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_c5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
    ):
        """C5 全局刷新：hub 整表替换，先 {v 450} → 450；再去掉 v 只留 val 650 → 650。
        装载时交给 hub 的设备列表（夹具对象）不变（v 仍为 800）。〔基线〕p41。"""
        device = _find_device(devices, CO2_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P3")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(CO2_DEVTYPE, {"P3": {"val": 80, "v": 450}})
        )
        assert _float_state(hass, entity_id) == 450

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(CO2_DEVTYPE, {"P3": {"type": 0, "val": 650}})
        )
        assert _float_state(hass, entity_id) == 650
        assert device["data"]["P3"]["v"] == 800


# ============================================================================
# === 数值型 sensor：USB 供电电压与平均功率 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestNumericDirectValue:
    """SL_SC_CQ 的 P6、SL_SC_CA 的 P5 为 USB 供电电压，ELIQ_EM 的 EPA 为平均功率：
    状态直取 val。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "factory_val"),
        N_CASES,
        ids=N_IDS,
    )
    async def test_n1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str,
        unit: str,
        factory_val: int,
    ):
        """N1 实体描述：key 为 IO 键、device_class、单位、state_class
        measurement、处理器 direct_value；初始：工厂 val。

        〔基线〕p40 P6 val 为原始电压值、EPA val 为平均功率，p42 P5 val 为原始电压值；
        设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == "measurement"
        assert description.ios[io_key].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == factory_val
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(("devtype", "io_key"), N_KEY_CASES, ids=N_IDS)
    @pytest.mark.parametrize("val", [0, 5, 430], ids=["val-0", "val-5", "val-430"])
    async def test_n2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        val: int,
    ):
        """N2 逐实体信号 {val}：状态等于 val（0 也是有效读数）。

        先推送 100 使状态不同于期望。〔基线〕p40 与 p42 val 为原始值。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"val": 100})
        assert _float_state(hass, entity_id) == 100

        await _push_entity_update(hass, device, io_key, {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize(("devtype", "io_key"), N_KEY_CASES, ids=N_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}, {"v": 12.3}],
        ids=["string", "bool", "none", "no-val", "only-v"],
    )
    async def test_n3_non_numeric_or_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """N3 逐实体信号的 val 为非数值（字符串、bool）、None、缺失或只有 v 没有
        val：状态为 unknown，不当作 0。

        〔推论〕本集成按 val 取值，v 不参与；非数值与缺值不伪造为 0；先推送 val 100
        使状态为 100。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"val": 100})
        assert _float_state(hass, entity_id) == 100

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), N_KEY_CASES, ids=N_IDS)
    async def test_n4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N4 全局刷新：hub 整表替换，IO 改为 {val 430} → 430。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为工厂值）。〔基线〕p40 与 p42 val 为原始值。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        factory_val = device["data"][io_key]["val"]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"val": 430}})
        )

        assert _float_state(hass, entity_id) == 430
        assert device["data"][io_key]["val"] == factory_val


# ============================================================================
# === binary_sensor SL_P_A P1：烟雾告警 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestSmokeAlarm:
    """SL_P_A 的 P1：val 等于 0 表示没有烟雾告警，等于 1 表示有烟雾告警。"""

    async def test_b1_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """B1 实体描述：key P1、device_class smoke、处理器 motion_sensor；初始：工厂
        val 0 → off。

        〔基线〕p41 val 等于 0 无烟雾告警；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, SMOKE_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "P1"
        assert description.device_class == "smoke"
        assert description.ios["P1"].processor_type == "motion_sensor"
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "smoke"

    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [(0, STATE_OFF), (1, STATE_ON), (5, STATE_ON)],
        ids=["val-0", "val-1", "val-5"],
    )
    async def test_b2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        val: int,
        expected_state: str,
    ):
        """B2 逐实体信号 P1 {val}：0 → off，1 → on；非 0 的其它值也算有告警（处理
        器对非 0 一律为 on）。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。〔基线〕p41 等于 0
        没有告警，等于 1 有告警；其它非 0 值〔推论〕。
        """
        device = _find_device(devices, SMOKE_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")
        seed_val = 1 if expected_state == STATE_OFF else 0
        await _push_entity_update(hass, device, "P1", {"val": seed_val})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "P1", {"val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": None}, {"type": 0}],
        ids=["string", "none", "no-val"],
    )
    async def test_b3_invalid_or_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_data: dict[str, Any],
    ):
        """B3 逐实体信号 P1 的 val 为非数值字符串、None 或缺失：状态为 unknown，
        不当作 off。

        〔推论〕缺值与非数值不伪造为无告警；先推送 val 1 使状态为 on。
        """
        device = _find_device(devices, SMOKE_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "P1", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_b4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
    ):
        """B4 全局刷新：hub 整表替换，P1 改为 {val 1} → on。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为 0）。〔基线〕p41 等于 1 有烟雾告警。"""
        device = _find_device(devices, SMOKE_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SMOKE_DEVTYPE, {"P1": {"val": 1}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"]["P1"]["val"] == 0


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：(devtype, domain, IO 键, 推送值, 期望状态)。带 v 的 sensor 推送新的
# v，数值型 sensor 推送新的 val，烟雾告警推送 val 1。
PUSH_CASES = [
    ("SL_SC_CQ", SENSOR_DOMAIN, "P1", {"val": 200, "v": 20.0}, "20.0"),
    ("SL_SC_CQ", SENSOR_DOMAIN, "P2", {"val": 400, "v": 40.0}, "40.0"),
    ("SL_SC_CQ", SENSOR_DOMAIN, "P3", {"type": 0, "val": 700, "v": 700}, "700"),
    ("SL_SC_CQ", SENSOR_DOMAIN, "P4", {"type": 0, "val": 340, "v": 0.34}, "0.34"),
    ("SL_SC_CQ", SENSOR_DOMAIN, "P5", {"type": 0, "val": 3000, "v": 33}, "33"),
    ("SL_SC_CQ", SENSOR_DOMAIN, "P6", {"val": 430}, "430"),
    ("ELIQ_EM", SENSOR_DOMAIN, "EPA", {"val": 900}, "900"),
    ("SL_P_A", BINARY_SENSOR_DOMAIN, "P1", {"val": 1}, STATE_ON),
    ("SL_P_A", SENSOR_DOMAIN, "P2", {"type": 0, "val": 3000, "v": 33}, "33"),
    ("SL_SC_CA", SENSOR_DOMAIN, "P1", {"val": 210, "v": 21.0}, "21.0"),
    ("SL_SC_CA", SENSOR_DOMAIN, "P2", {"val": 450, "v": 45.0}, "45.0"),
    ("SL_SC_CA", SENSOR_DOMAIN, "P3", {"v": 450}, "450"),
    ("SL_SC_CA", SENSOR_DOMAIN, "P4", {"type": 0, "val": 3000, "v": 33}, "33"),
    ("SL_SC_CA", SENSOR_DOMAIN, "P5", {"val": 430}, "430"),
]
AVAILABILITY_CASES = [case[:3] for case in PUSH_CASES]
AVAILABILITY_IDS = [
    "sl-sc-cq-p1",
    "sl-sc-cq-p2",
    "sl-sc-cq-p3",
    "sl-sc-cq-p4",
    "sl-sc-cq-p5",
    "sl-sc-cq-p6",
    "eliq-em-epa",
    "sl-p-a-p1",
    "sl-p-a-p2",
    "sl-sc-ca-p1",
    "sl-sc-ca-p2",
    "sl-sc-ca-p3",
    "sl-sc-ca-p4",
    "sl-sc-ca-p5",
]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestEnvSmokePowerAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize(
        ("devtype", "domain", "io_key"), AVAILABILITY_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        domain: str,
        io_key: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        table = await _refresh_unpowered(hass, entry, devices, devtype, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, table)
        assert _state(hass, entity_id).state == initial
        assert io_key in device["data"]

    @pytest.mark.parametrize(
        ("devtype", "domain", "io_key", "io_data", "expected_state"),
        PUSH_CASES,
        ids=AVAILABILITY_IDS,
    )
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        domain: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（数值实体取
        推送的数值，开关量实体取推送值对应的 on 或 off）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        if io_key == "P5":
            await _unpower(hass, device)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        actual = _state(hass, entity_id).state
        if domain == SENSOR_DOMAIN:
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("devtype", "domain", "io_key"), AVAILABILITY_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        domain: str,
        io_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的 IO → unknown（不是
        unavailable）；IO 重新出现后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        table = await _refresh_unpowered(hass, entry, devices, devtype, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, table)
        assert _state(hass, entity_id).state == initial


# ============================================================================
# === USB 供电与 SL_P_A 电池电压 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestCqUsbPower:
    """SL_SC_CQ 的 P6：val 大于 430 已充满；USB 供电在工作时忽略电量 P5。"""

    async def test_q1_usb_power_and_fully_charged(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """Q1 P6 大于 0 时 P5 未知，为 0 时按 v 显示；大于 430 属性标明已充满。

        〔基线〕p40；P6>0 的供电判定按 p42 同名口推断〔推论〕。
        """
        device = _find_device(devices, "SL_SC_CQ")
        battery = _entity_id(hass, SENSOR_DOMAIN, device, "P5")
        usb = _entity_id(hass, SENSOR_DOMAIN, device, "P6")
        assert _state(hass, battery).state == STATE_UNKNOWN
        assert _state(hass, usb).attributes["fully_charged"] is False

        await _push_entity_update(hass, device, "P6", {"val": 431})
        assert _float_state(hass, usb) == 431
        assert ATTR_UNIT_OF_MEASUREMENT not in _state(hass, usb).attributes
        assert _state(hass, usb).attributes["fully_charged"] is True
        assert _state(hass, battery).state == STATE_UNKNOWN

        await _push_entity_update(hass, device, "P6", {"val": 0})
        assert _float_state(hass, battery) == 85


@pytest.mark.usefixtures(
    "entity_registry_enabled_by_default", "setup_integration_sensors_2_6_7_to_2_7"
)
class TestSmokeBatteryVoltage:
    """SL_P_A 的 P2：9V 电池的实际电压是 (val/100)*3。"""

    async def test_w1_voltage_from_val(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """W1 按 val 换算伏特；val 不是整数或数据无效时未知。〔基线〕p41。"""
        device = _find_device(devices, SMOKE_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2_battery_voltage")

        await _push_entity_update(hass, device, "P2", {"val": 319, "v": 100})
        assert _float_state(hass, entity_id) == 9.57
        attributes = _state(hass, entity_id).attributes
        assert attributes["device_class"] == "voltage"
        assert attributes[ATTR_UNIT_OF_MEASUREMENT] == "V"

        for io_data in ({"val": "bad"}, {"type": 0x1E, "val": 319}, {}):
            await _push_entity_update(hass, device, "P2", io_data)
            assert _state(hass, entity_id).state == STATE_UNKNOWN
