"""
规格基线 2.6.4 水浸传感器逐 IO 测试（SL_SC_WA）。

依据：规格基线 PDF v2.32 p38（2.6.4 表）、附录 3.1（p80 名称）、附录 3.5.1
（p86-87 IO 实际值 v 的取值规则）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B7 命名工厂（经 setup_integration_sensors_2_6_1_to_2_6_6 装载 12 个型号
  各一台，本文件取 2.6.4 的 SL_SC_WA）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- WA 同时映射为 binary_sensor（有水无水）与 sensor（导电率），两个实体的 unique_id
  相同、域不同，逐实体信号会同时刷新两者；
- 导电率单位用希腊字母 μ（U+03BC）写作转义，避免与微符号 U+00B5 混淆。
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

from custom_components.lifesmart.core.const import (
    DOMAIN,
)
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)

from ..utils.helpers import get_attached_hub, get_loaded_entry_id

# ============================================================================
# === 规格基线 2.6.4 参数表 ===
# ============================================================================

DEVTYPE = "SL_SC_WA"

# 实体 (domain, IO 键)；WA 在 binary_sensor 与 sensor 各一个。〔基线〕IO idx 列；
# 平台归属与设备类〔配置〕。
SPEC_ENTITIES: tuple[tuple[str, str], ...] = (
    (BINARY_SENSOR_DOMAIN, "WA"),
    (SENSOR_DOMAIN, "WA"),
    (SENSOR_DOMAIN, "V"),
)

# 导电率单位 μS/cm，μ 为希腊字母 U+03BC。〔配置〕B7-1 R2 修正的 HA 标准字符。
CONDUCTIVITY_UNIT = "\u03bcS/cm"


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


@pytest.fixture
def device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_SC_WA 设备。"""
    return _find_device(devices, DEVTYPE)


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestWaterDeviceLevel:
    """SL_SC_WA 一台：实体注册表集合、设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：binary_sensor WA、sensor WA、sensor
        V，不多不少（两个 WA 实体 unique_id 相同、域不同，各占集合一项）。

        〔基线〕p38 IO idx 列；平台归属〔配置〕。
        """
        expected = {
            (domain, _unique_id(device, io_key)) for domain, io_key in SPEC_ENTITIES
        }

        assert _registry_entities(hass, device) == expected

    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


# ============================================================================
# === binary_sensor WA：有水无水与原始值属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestWaterMoisture:
    """WA 的 binary_sensor：val 为 0 表示未检测到水（off），非 0 表示有水（on）；
    状态属性附带原始 val。"""

    async def test_w1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """W1 实体描述：key WA、device_class moisture、处理器 water_leak_sensor、
        属性生成器 raw_value_attributes（原始字段 val）；初始：工厂 val 0 → off，
        状态属性 val 为 0。

        〔基线〕p38 val 0 未检测到水；设备类、处理器与属性生成器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "WA"
        assert description.device_class == "moisture"
        assert description.ios["WA"].processor_type == "water_leak_sensor"
        assert description.attribute_generator == "raw_value_attributes"
        assert description.attribute_config == {"raw_fields": ["val"]}
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "moisture"
        assert state.attributes.get("val") == 0

    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [(0, STATE_OFF), (1, STATE_ON), (5, STATE_ON), (100, STATE_ON)],
        ids=["val-0", "val-1", "val-5", "val-100"],
    )
    async def test_w2_entity_update_and_raw_val_attribute(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: int,
        expected_state: str,
    ):
        """W2 逐实体信号 WA {val}：0 → off，非 0（1、5、100）→ on；状态属性 val 与
        实体的 extra_state_attributes 都等于推送的 val。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。〔基线〕p38 val 0
        未检测到水，值越大水越多；原始值属性〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        seed = 3 if expected_state == STATE_OFF else 0
        await _push_entity_update(hass, device, "WA", {"val": seed})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "WA", {"val": val})

        state = _state(hass, entity_id)
        assert state.state == expected_state
        assert state.attributes.get("val") == val
        assert entity.extra_state_attributes == {"val": val}

    @pytest.mark.parametrize(
        "io_data", [{"val": "bad"}, {"val": None}], ids=["string", "none"]
    )
    async def test_w3_non_numeric_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """W3 逐实体信号 WA 的 val 非数值（字符串、None）：状态为 unknown，不当作 0
        （off）。

        〔推论〕非数值不伪造为 0；先推送 val 1 使状态为 on。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")
        await _push_entity_update(hass, device, "WA", {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "WA", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_w4_missing_val_is_unknown_without_val_attribute(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """W4 逐实体信号 WA 没有 val 字段（只有 type）：状态为 unknown，状态属性里
        没有 val 键，extra_state_attributes 为空字典。

        〔推论〕缺 val 不伪造为 0，原始值属性只保留存在的字段；先推送 val 1 使状态为
        on 且 val 属性为 1。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        await _push_entity_update(hass, device, "WA", {"val": 1})
        assert _state(hass, entity_id).attributes.get("val") == 1

        await _push_entity_update(hass, device, "WA", {"type": 0})

        state = _state(hass, entity_id)
        assert state.state == STATE_UNKNOWN
        assert "val" not in state.attributes
        assert entity.extra_state_attributes == {}

    async def test_w5_missing_io_is_unknown_without_val_attribute(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """W5 缺 IO：hub 整表替换去掉 WA → 状态为 unknown（不是 unavailable），状态
        属性里没有 val 键，extra_state_attributes 为 None。

        〔推论〕数据里没有该 IO 时没有原始值可保留；〔配置〕实体保持可用。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        assert _state(hass, entity_id).attributes.get("val") == 0

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(DEVTYPE, ("WA",))
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_UNKNOWN
        assert "val" not in state.attributes
        assert entity.extra_state_attributes is None

    async def test_w6_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """W6 全局刷新：hub 整表替换，WA 改为 {val 7} → on，状态属性 val 为 7。
        装载时交给 hub 的设备列表（夹具对象）不变（val 仍为 0）。〔基线〕p38 值越大
        水越多。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"WA": {"val": 7}})
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get("val") == 7
        assert device["data"]["WA"]["val"] == 0


# ============================================================================
# === sensor WA：导电率 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestWaterConductivity:
    """WA 的 sensor：val 为导电率，0 表示未检测到水，值越大水越多、导电率越高。"""

    async def test_c1_description_and_initial_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """C1 实体描述：key WA、无设备类、单位 μS/cm（μ 为希腊字母 U+03BC）、
        state_class measurement、处理器 direct_value；初始：工厂 val 0 → 0。

        〔基线〕p38 WA 为导电率；单位、状态类与处理器〔配置〕，字符取 B7-1 R2 修正的
        HA 标准 U+03BC〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "WA")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "WA"
        assert description.device_class is None
        assert description.native_unit_of_measurement == CONDUCTIVITY_UNIT
        assert ord(CONDUCTIVITY_UNIT[0]) == 0x3BC
        assert description.state_class == "measurement"
        assert description.ios["WA"].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == 0
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == CONDUCTIVITY_UNIT
        assert "device_class" not in attributes
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(
        "val", [0, 150, 1000], ids=["val-0", "val-150", "val-1000"]
    )
    async def test_c2_entity_update(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """C2 逐实体信号 WA {val}：状态等于 val（0 表示未检测到水，也是有效读数）。

        先推送 50 使状态不同于期望。〔基线〕p38 val 为导电率，0 未检测到水。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "WA")
        await _push_entity_update(hass, device, "WA", {"val": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, "WA", {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}],
        ids=["string", "bool", "none", "no-val"],
    )
    async def test_c3_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """C3 逐实体信号 WA 的 val 为非数值（字符串、bool）、None 或缺失：状态为
        unknown，不当作 0。

        〔推论〕非数值与缺值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "WA")
        await _push_entity_update(hass, device, "WA", {"val": 150})
        assert _float_state(hass, entity_id) == 150

        await _push_entity_update(hass, device, "WA", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_c4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """C4 全局刷新：hub 整表替换，WA 改为 {val 800} → 800。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为 0）。〔基线〕p38 值越大导电率越高。"""
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "WA")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"WA": {"val": 800}})
        )

        assert _float_state(hass, entity_id) == 800
        assert device["data"]["WA"]["val"] == 0


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestWaterSharedSignal:
    """两个 WA 实体 unique_id 相同，同一条逐实体信号同时刷新 binary_sensor 与
    sensor。"""

    async def test_s1_one_signal_updates_both_wa_entities(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S1 逐实体信号 WA {val 4} → binary_sensor on、sensor 4；再推送 {val 0} →
        binary_sensor off、sensor 0。

        〔配置〕两个实体的信号名同源（按 unique_id 拼接），都订阅同一信号。
        """
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "WA")
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "WA")

        await _push_entity_update(hass, device, "WA", {"val": 4})
        assert _state(hass, binary_id).state == STATE_ON
        assert _float_state(hass, sensor_id) == 4

        await _push_entity_update(hass, device, "WA", {"val": 0})
        assert _state(hass, binary_id).state == STATE_OFF
        assert _float_state(hass, sensor_id) == 0


# ============================================================================
# === sensor V：电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestWaterBattery:
    """V：val 为原始电压，v 为剩余电量百分比 [0,100]（由 val 换算）。"""

    async def test_v1_description_and_initial_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """V1 实体描述：key V、device_class battery、单位 %、state_class
        measurement、处理器 v_field；初始：工厂 {type 0, val 3000, v 78} → 78。

        〔基线〕p38 v 为剩余电量百分比 [0,100]；设备类、单位与状态类〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "V"
        assert description.device_class == "battery"
        assert description.native_unit_of_measurement == "%"
        assert description.state_class == "measurement"
        assert description.ios["V"].processor_type == "v_field"
        assert _float_state(hass, entity_id) == 78
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("v", [0, 37, 100], ids=["v-0", "v-37", "v-100"])
    async def test_v2_entity_update_prefers_v(
        self, hass: HomeAssistant, device: dict[str, Any], v: int
    ):
        """V2 逐实体信号 V：有 v 时取 v（0 与 100 端点也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0 也算存在）。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")
        await _push_entity_update(hass, device, "V", {"type": 0, "val": 3900, "v": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, "V", {"type": 0, "val": 4100, "v": v})

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：缺 v 时 IO.v = getIoFriendVal(type, val)；type 0 精度为
            # 1，原始电压 3000 换算后仍为 3000.0。PDF 的百分比只在后台给出 v 时才
            # 有，缺 v 时附录换算不会把电压折算成 [0,100] 百分比，此为已知缺口，
            # 仅按附录语义断言，不扩范围。
            ({"type": 0, "val": 3000}, 3000.0),
            # 〔附录〕3.5.1：getIoFriendVal 对 type=0x1E 返回 null，伪代码此时
            # IO.v = IO_VAL，取 val
            ({"type": 0x1E, "val": 3000}, 3000.0),
        ],
        ids=["no-v-precision-1", "invalid-type-uses-val"],
    )
    async def test_v3_entity_update_without_v_falls_back_to_appendix(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, int],
        expected: float,
    ):
        """V3 逐实体信号 V：缺 v 时按附录 3.5.1 由 type、val 换算，换算不出取 val。

        〔附录〕3.5.1。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")

        await _push_entity_update(hass, device, "V", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0}, {"type": 0x1E}],
        ids=["no-v-no-val", "invalid-type-no-val"],
    )
    async def test_v4_without_v_and_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, int]
    ):
        """V4 逐实体信号 V 缺 v 也缺 val（含 type=0x1E 异常数据）：状态为 unknown。

        〔附录〕3.5.1：type=0x1E 为无效数据，用来表示异常。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")

        await _push_entity_update(hass, device, "V", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_v5_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """V5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → 按附录由 val 换算
        得 3000.0。装载时交给 hub 的设备列表（夹具对象）不变（v 仍为 78）。

        〔附录〕3.5.1。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(DEVTYPE, {"V": {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"V": {"type": 0, "val": 3000}})
        )
        assert _float_state(hass, entity_id) == 3000.0
        assert device["data"]["V"]["v"] == 78


# ============================================================================
# === 可用性 ===
# ============================================================================


# 推送恢复用例：(domain, IO 键, 推送值, 期望状态)。WA 推送 val 3（binary_sensor 为
# on，sensor 为 3），V 推送 v 33。
PUSH_CASES = [
    (BINARY_SENSOR_DOMAIN, "WA", {"val": 3}, STATE_ON),
    (SENSOR_DOMAIN, "WA", {"val": 3}, "3"),
    (SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33.0"),
]
AVAILABILITY_CASES = [case[:2] for case in PUSH_CASES]
AVAILABILITY_IDS = ["binary-sensor-wa", "sensor-wa", "sensor-v"]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestWaterAvailability:
    """缺设备 → unavailable，刷新或推送恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize(
        ("domain", "io_key"), AVAILABILITY_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
        domain: str,
        io_key: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        entity_id = _entity_id(hass, domain, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(DEVTYPE))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
        assert io_key in device["data"]

    @pytest.mark.parametrize(
        ("domain", "io_key", "io_data", "expected_state"),
        PUSH_CASES,
        ids=AVAILABILITY_IDS,
    )
    async def test_a2_missing_device_push_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        domain: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新（binary_sensor
        WA 为 on，sensor WA 为 3，sensor V 为 33）。

        〔配置〕_handle_push 先置可用再更新。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(DEVTYPE))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)

        actual = _state(hass, entity_id).state
        if domain == SENSOR_DOMAIN:
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("domain", "io_key"), AVAILABILITY_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
        domain: str,
        io_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的 IO → unknown（不是
        unavailable）；IO 重新出现后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(DEVTYPE, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
