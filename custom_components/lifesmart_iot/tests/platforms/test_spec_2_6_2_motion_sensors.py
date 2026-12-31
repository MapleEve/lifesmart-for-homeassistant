"""
规格基线 2.6.2 动态感应器逐 IO 测试（SL_SC_MHW、SL_SC_BM、SL_SC_CM、SL_BP_MZ）。

依据：规格基线 PDF v2.32 p37（2.6.2 表，章节标题在 p36）、附录 3.1（p80 名称）、
附录 3.5.1（p86-87 IO 实际值 v 的取值规则）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B7 命名工厂（经 setup_integration_sensors_2_6_1_to_2_6_6 装载 12 个型号
  各一台，本文件取 2.6.2 的 4 个型号）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 本文件四个型号的实体全是只读的 binary_sensor 与 sensor，没有下发命令。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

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
# === 规格基线 2.6.2 参数表 ===
# ============================================================================

CM_DEVTYPE = "SL_SC_CM"
MZ_DEVTYPE = "SL_BP_MZ"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    "SL_SC_MHW": (
        (BINARY_SENSOR_DOMAIN, "M"),
        (SENSOR_DOMAIN, "V"),
    ),
    "SL_SC_BM": (
        (BINARY_SENSOR_DOMAIN, "M"),
        (SENSOR_DOMAIN, "V"),
    ),
    "SL_SC_CM": (
        (BINARY_SENSOR_DOMAIN, "P1"),
        (SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
    ),
    "SL_BP_MZ": (
        (BINARY_SENSOR_DOMAIN, "P1"),
        (SENSOR_DOMAIN, "P2"),
        (SENSOR_DOMAIN, "P3"),
    ),
}

# 移动检测实体 (devtype, IO 键, 工厂 val, 初始状态)。〔基线〕val 0 没有检测到移动、
# 1 有检测到移动；工厂取值〔配置〕。
MOTION_CASES = [
    ("SL_SC_MHW", "M", 0, STATE_OFF),
    ("SL_SC_BM", "M", 1, STATE_ON),
    ("SL_SC_CM", "P1", 0, STATE_OFF),
    ("SL_BP_MZ", "P1", 1, STATE_ON),
]
MOTION_IDS = ["sl-sc-mhw-m", "sl-sc-bm-m", "sl-sc-cm-p1", "sl-bp-mz-p1"]
MOTION_KEY_CASES = [(devtype, io_key) for devtype, io_key, _, _ in MOTION_CASES]

# 电量实体 (devtype, IO 键, 工厂 v)。〔基线〕V/P3 电量；工厂 v 取值〔配置〕。
BATTERY_CASES = [
    ("SL_SC_MHW", "V", 85),
    ("SL_SC_BM", "V", 80),
    ("SL_SC_CM", "P3", 75),
    ("SL_BP_MZ", "P3", 92),
]
BATTERY_IDS = ["sl-sc-mhw-v", "sl-sc-bm-v", "sl-sc-cm-p3", "sl-bp-mz-p3"]
BATTERY_KEY_CASES = [(devtype, io_key) for devtype, io_key, _ in BATTERY_CASES]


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
    """取 sensor 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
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
    """SL_SC_CM 工厂 P4=420 表示 USB 供电在工作，测 P3 电量前先推送未供电。"""
    if device["devtype"] == CM_DEVTYPE:
        await _push_entity_update(hass, device, "P4", {"val": 0})


async def _refresh_unpowered(
    hass: HomeAssistant,
    entry: ConfigEntry,
    devices: list[dict[str, Any]],
    devtype: str,
    io_key: str,
) -> list[dict[str, Any]]:
    """测 SL_SC_CM 的电量 P3 时，整表换成供电口 P4 为 0 的副本并返回它。

    工厂 P4=420 时电量恒为 unknown，无法验证数值恢复；其它用例返回原表。
    """
    if (devtype, io_key) != (CM_DEVTYPE, "P3"):
        return devices
    table = copy.deepcopy(devices)
    data = _find_device(table, devtype)["data"]
    data["P4"] = {**data["P4"], "val": 0}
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
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
    }


@pytest.fixture
def devices(mock_sensor_devices_2_6_1_to_2_6_6: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 12 台设备（夹具对象）。"""
    return mock_sensor_devices_2_6_1_to_2_6_6


@pytest.fixture
def entry(setup_integration_sensors_2_6_1_to_2_6_6: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_sensors_2_6_1_to_2_6_6


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestMotionDeviceLevel:
    """四个型号各一台：实体注册表集合、设备注册表 model。"""

    @pytest.mark.parametrize("devtype", list(SPEC_ENTITIES))
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：SL_SC_MHW 与 SL_SC_BM 为
        binary_sensor M 加 sensor V；SL_SC_CM 为 binary_sensor P1 加 sensor P3、P4；
        SL_BP_MZ 为 binary_sensor P1 加 sensor P2、P3，不多不少。

        〔基线〕p37 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)

        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }
        assert _registry_entities(hass, device) == expected

    @pytest.mark.parametrize("devtype", list(SPEC_ENTITIES))
    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(devices, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype


# ============================================================================
# === binary_sensor M / P1：移动检测 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestMotionDetection:
    """M（SL_SC_MHW、SL_SC_BM）与 P1（SL_SC_CM、SL_BP_MZ）：val 0 没有检测到移动
    （off），val 1 有检测到移动（on）。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "fixture_val", "initial_state"),
        MOTION_CASES,
        ids=MOTION_IDS,
    )
    async def test_m1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        fixture_val: int,
        initial_state: str,
    ):
        """M1 实体描述：key 为 IO 键、device_class motion、处理器 motion_sensor；初始：
        SL_SC_MHW 与 SL_SC_CM 工厂 val 0 → off，SL_SC_BM 与 SL_BP_MZ 工厂 val 1 → on。

        〔基线〕p37 val 0 没有检测到移动、1 有检测到移动；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert device["data"][io_key]["val"] == fixture_val
        assert description.key == io_key
        assert description.device_class == "motion"
        assert description.ios[io_key].processor_type == "motion_sensor"
        assert state.state == initial_state
        assert state.attributes.get("device_class") == "motion"

    @pytest.mark.parametrize(("devtype", "io_key"), MOTION_KEY_CASES, ids=MOTION_IDS)
    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [(0, STATE_OFF), (1, STATE_ON)],
        ids=["val-0-no-motion", "val-1-motion"],
    )
    async def test_m2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        val: int,
        expected_state: str,
    ):
        """M2 逐实体信号 {val}：0 → off（没有检测到移动），1 → on（有检测到移动）。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。〔基线〕p37。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"val": 1 - val})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, io_key, {"val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(("devtype", "io_key"), MOTION_KEY_CASES, ids=MOTION_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": None}, {"type": 0}],
        ids=["string", "none", "no-val"],
    )
    async def test_m3_invalid_values_are_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """M3 逐实体信号的 val 非数值（字符串、None）或缺失：状态为 unknown，不当作
        0（off）。

        〔推论〕缺值或非数值不伪造为 0；先推送 val 1 使状态为 on。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("devtype", "io_key", "fixture_val", "new_val", "expected_state"),
        [
            ("SL_SC_MHW", "M", 0, 1, STATE_ON),
            ("SL_SC_BM", "M", 1, 0, STATE_OFF),
            ("SL_SC_CM", "P1", 0, 1, STATE_ON),
            ("SL_BP_MZ", "P1", 1, 0, STATE_OFF),
        ],
        ids=MOTION_IDS,
    )
    async def test_m4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        fixture_val: int,
        new_val: int,
        expected_state: str,
    ):
        """M4 全局刷新：hub 整表替换，移动检测 IO 改成与工厂相反的 val（val 0 → 1 得
        on，val 1 → 0 得 off）。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p37 val 0 没有检测到移动、1 有检测到移动。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"val": new_val}})
        )

        assert _state(hass, entity_id).state == expected_state
        assert device["data"][io_key]["val"] == fixture_val


# ============================================================================
# === sensor V / P3：电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestMotionBattery:
    """V（SL_SC_MHW、SL_SC_BM）与 P3（SL_SC_CM、SL_BP_MZ）：val 为原始电压，v 为剩余
    电量百分比 [0,100]（由 val 换算）。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "factory_v"), BATTERY_CASES, ids=BATTERY_IDS
    )
    async def test_v1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        factory_v: int,
    ):
        """V1 实体描述：key 为 IO 键、device_class battery、单位 %、state_class
        measurement、处理器 battery_percentage；初始值取工厂 v（85、80、75、92）。

        〔基线〕p37 v 为剩余电量百分比 [0,100]；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == "battery"
        assert description.native_unit_of_measurement == "%"
        assert description.state_class == "measurement"
        assert description.ios[io_key].processor_type == "battery_percentage"
        assert _float_state(hass, entity_id) == factory_v
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(("devtype", "io_key"), BATTERY_KEY_CASES, ids=BATTERY_IDS)
    @pytest.mark.parametrize("v", [0, 37, 100], ids=["v-0", "v-37", "v-100"])
    async def test_v2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        v: int,
    ):
        """V2 逐实体信号：有 v 时取 v（0 与 100 端点也算存在），忽略 val。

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

    @pytest.mark.parametrize(("devtype", "io_key"), BATTERY_KEY_CASES, ids=BATTERY_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0, "val": 3000},
            # 实机样本：SL_BP_MZ 的 P3 在 8888 上是 type 11、val 300，没有 v
            {"type": 11, "val": 300},
            {"val": 95},
            {"type": 0, "val": 3000, "v": "bad"},
            {"type": 0x1E, "val": 3000},
        ],
        ids=["type-0", "type-11-local", "no-type", "bad-v", "invalid-type"],
    )
    async def test_v3_entity_update_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """V3 逐实体信号：没有可用的 v 时电量未知，不把 val 当百分比。

        〔基线〕p37：val 是原始电压值，v 才是剩余电量百分比，PDF 没有给出换算公式。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), BATTERY_KEY_CASES, ids=BATTERY_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0}, {"type": 0x1E}],
        ids=["no-v-no-val", "invalid-type-no-val"],
    )
    async def test_v4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, int],
    ):
        """V4 缺 v 也缺 val（含 type=0x1E 异常数据）：换算不出也无 val 可取 →
        unknown。〔附录〕3.5.1：type=0x1E 为无效数据，用来表示异常。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _unpower(hass, device)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), BATTERY_KEY_CASES, ids=BATTERY_IDS)
    async def test_v5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """V5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → unknown。
        装载时交给 hub 的设备列表（夹具对象）不变（v 仍为工厂值）。

        〔基线〕p37 val 是原始电压值，只有 v 是百分比。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        factory_v = device["data"][io_key]["v"]

        powered_off = {"P4": {"val": 0}} if devtype == CM_DEVTYPE else {}

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, powered_off | {io_key: {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, powered_off | {io_key: {"type": 0, "val": 3000}})
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert device["data"][io_key]["v"] == factory_v


# ============================================================================
# === SL_SC_CM P4：USB 供电电压 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestCmUsbVoltage:
    """SL_SC_CM 的 P4：val 表示原始电压值，val 大于 430 表明电已经充满。"""

    async def test_u1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """U1 实体描述：key P4、无设备类与单位、state_class measurement、处理器
        direct_value；初始：工厂 val 420 → 420，未充满。

        〔基线〕p37 val 表示原始电压值（倍数没有给出），大于 430 表明已充满。
        """
        device = _find_device(devices, CM_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P4"
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.state_class == "measurement"
        assert description.ios["P4"].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == 420
        assert ATTR_UNIT_OF_MEASUREMENT not in attributes
        assert "device_class" not in attributes
        assert attributes["fully_charged"] is False
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(
        "val", [420, 430, 431, 0], ids=["val-420", "val-430", "val-431", "val-0"]
    )
    async def test_u2_entity_update(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], val: int
    ):
        """U2 逐实体信号 P4 {val}：状态等于 val，val 大于 430 时属性标明已充满。

        先推送 100 使状态不同于期望。〔基线〕p37 val 为原始电压值，大于 430 表明电已
        经充满；本集成不换算，直接透传〔推论〕。
        """
        device = _find_device(devices, CM_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        await _push_entity_update(hass, device, "P4", {"val": 100})
        assert _float_state(hass, entity_id) == 100

        await _push_entity_update(hass, device, "P4", {"val": val})

        assert _float_state(hass, entity_id) == val
        assert _state(hass, entity_id).attributes["fully_charged"] is (val > 430)

    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}],
        ids=["string", "bool", "none", "no-val"],
    )
    async def test_u3_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_data: dict[str, Any],
    ):
        """U3 逐实体信号 P4 的 val 为非数值（字符串、bool）、None 或缺失：状态为
        unknown，不当作 0。

        〔推论〕非数值与缺值不伪造为 0。
        """
        device = _find_device(devices, CM_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        await _push_entity_update(hass, device, "P4", {"val": 431})
        assert _float_state(hass, entity_id) == 431

        await _push_entity_update(hass, device, "P4", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert "fully_charged" not in _state(hass, entity_id).attributes

    async def test_u4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
    ):
        """U4 全局刷新：hub 整表替换，P4 改为 {val 431} → 431。装载时交给 hub 的设备
        列表（夹具对象）不变（P4 仍为 420）。〔基线〕p37 val 为原始电压值。"""
        device = _find_device(devices, CM_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(CM_DEVTYPE, {"P4": {"val": 431}})
        )

        assert _float_state(hass, entity_id) == 431
        assert device["data"]["P4"]["val"] == 420

    async def test_u5_usb_power_makes_battery_unknown(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """U5 P4 大于 0（USB 供电在工作）时 P3 电量未知；P4 为 0 或无效数据时按 P3
        的 v 显示。

        〔基线〕p37 供电在工作时忽略 P3；P4>0 的判定条件按 p42 同名口推断〔推论〕。
        """
        device = _find_device(devices, CM_DEVTYPE)
        battery = _entity_id(hass, SENSOR_DOMAIN, device, "P3")
        assert _state(hass, battery).state == STATE_UNKNOWN

        await _push_entity_update(hass, device, "P4", {"val": 0})
        assert _float_state(hass, battery) == 75

        await _push_entity_update(hass, device, "P4", {"val": 1})
        assert _state(hass, battery).state == STATE_UNKNOWN

        await _push_entity_update(hass, device, "P4", {"type": 0x1E, "val": 431})
        assert _float_state(hass, battery) == 75


# ============================================================================
# === SL_BP_MZ P2：当前环境光照 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestMzIlluminance:
    """SL_BP_MZ 的 P2：val 表示原始光照值，v 表示实际值（单位 lux）。"""

    async def test_i1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """I1 实体描述：key P2、device_class illuminance、单位 lx、state_class
        measurement、处理器 v_field；初始：工厂 {type 0, val 320, v 320} → 320。

        〔基线〕p37 单位 lux；设备类与状态类〔配置〕。
        """
        device = _find_device(devices, MZ_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P2"
        assert description.device_class == "illuminance"
        assert description.native_unit_of_measurement == "lx"
        assert description.state_class == "measurement"
        assert description.ios["P2"].processor_type == "v_field"
        assert _float_state(hass, entity_id) == 320
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "lx"
        assert attributes.get("device_class") == "illuminance"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("v", [0, 150, 1000], ids=["v-0", "v-150", "v-1000"])
    async def test_i2_entity_update_prefers_v(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], v: int
    ):
        """I2 逐实体信号 P2：有 v 时取 v（0 也算存在），忽略 val。

        〔基线〕p37 v 表示实际值；〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0
        也算存在）。
        """
        device = _find_device(devices, MZ_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")
        await _push_entity_update(hass, device, "P2", {"type": 0, "val": 500, "v": 77})
        assert _float_state(hass, entity_id) == 77

        await _push_entity_update(hass, device, "P2", {"type": 0, "val": 900, "v": v})

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：缺 v 时 IO.v = getIoFriendVal(type, val)；type 0 精度为 1
            ({"type": 0, "val": 640}, 640.0),
            # 实机样本：P2 的 type 是 95，val 直接是勒克斯
            ({"type": 95, "val": 640}, 640.0),
        ],
        ids=["no-v-precision-1", "type-95-precision-1"],
    )
    async def test_i3_entity_update_without_v_falls_back_to_appendix(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_data: dict[str, int],
        expected: float,
    ):
        """I3 逐实体信号 P2：缺 v 时按附录 3.5.1 由 type、val 换算，换算不出取 val。

        〔附录〕3.5.1。
        """
        device = _find_device(devices, MZ_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")

        await _push_entity_update(hass, device, "P2", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0}, {"type": 0x1E}, {"type": 0x1E, "val": 640}],
        ids=["no-v-no-val", "invalid-type-no-val", "invalid-type-with-val"],
    )
    async def test_i4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_data: dict[str, int],
    ):
        """I4 逐实体信号 P2 没有 v 也没有可用的 val：状态为 unknown。

        〔附录〕p86：type 0x1E 为无效数据，VAL 长度为 0，带 val 也不取。
        """
        device = _find_device(devices, MZ_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")

        await _push_entity_update(hass, device, "P2", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_i5_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
    ):
        """I5 全局刷新：hub 整表替换，先 {v 640} → 640；再去掉 v → 按附录由 val
        换算得 500.0。装载时交给 hub 的设备列表（夹具对象）不变（v 仍为 320）。

        〔附录〕3.5.1。
        """
        device = _find_device(devices, MZ_DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(MZ_DEVTYPE, {"P2": {"type": 0, "val": 500, "v": 640}}),
        )
        assert _float_state(hass, entity_id) == 640

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(MZ_DEVTYPE, {"P2": {"type": 0, "val": 500}})
        )
        assert _float_state(hass, entity_id) == 500.0
        assert device["data"]["P2"]["v"] == 320


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：(devtype, domain, IO 键, 推送值, 期望状态)。移动检测推送与工厂相反的
# 值，P4 推送 431，P2 推送 640，电量推送 v 33。
PUSH_CASES = [
    ("SL_SC_MHW", BINARY_SENSOR_DOMAIN, "M", {"val": 1}, STATE_ON),
    ("SL_SC_MHW", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33.0"),
    ("SL_SC_BM", BINARY_SENSOR_DOMAIN, "M", {"val": 0}, STATE_OFF),
    ("SL_SC_BM", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33.0"),
    ("SL_SC_CM", BINARY_SENSOR_DOMAIN, "P1", {"val": 1}, STATE_ON),
    ("SL_SC_CM", SENSOR_DOMAIN, "P3", {"type": 0, "val": 3000, "v": 33}, "33.0"),
    ("SL_SC_CM", SENSOR_DOMAIN, "P4", {"val": 431}, "431"),
    ("SL_BP_MZ", BINARY_SENSOR_DOMAIN, "P1", {"val": 0}, STATE_OFF),
    ("SL_BP_MZ", SENSOR_DOMAIN, "P2", {"type": 0, "val": 640, "v": 640}, "640"),
    ("SL_BP_MZ", SENSOR_DOMAIN, "P3", {"type": 0, "val": 3000, "v": 33}, "33.0"),
]
AVAILABILITY_CASES = [case[:3] for case in PUSH_CASES]
AVAILABILITY_IDS = [
    "sl-sc-mhw-m",
    "sl-sc-mhw-v",
    "sl-sc-bm-m",
    "sl-sc-bm-v",
    "sl-sc-cm-p1",
    "sl-sc-cm-p3",
    "sl-sc-cm-p4",
    "sl-bp-mz-p1",
    "sl-bp-mz-p2",
    "sl-bp-mz-p3",
]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestMotionAvailability:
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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（binary_sensor
        为推送值对应的 on 或 off，sensor 为推送值）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        if io_key == "P3":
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
