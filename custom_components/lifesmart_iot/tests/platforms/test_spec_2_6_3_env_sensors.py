"""
规格基线 2.6.3 环境感应器逐 IO 测试（SL_SC_THL、SL_SC_BE）。

依据：规格基线 PDF v2.32 p37-38（2.6.3 表，T 在 p37，H、Z、V 在 p38）、附录 3.1
（p80 名称）、附录 3.5.1（p86-87 IO 实际值 v 的取值规则）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B7 命名工厂（经 setup_integration_sensors_2_6_1_to_2_6_6 装载 12 个型号
  各一台，本文件取 2.6.3 的 2 个型号，两台的 IO 与取值结构相同，用例对两台参数化）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 本文件两个型号的实体全是只读的 sensor，没有下发命令。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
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
# === 规格基线 2.6.3 参数表 ===
# ============================================================================

ENV_DEVTYPES = ["SL_SC_THL", "SL_SC_BE"]
ENV_IDS = ["sl-sc-thl", "sl-sc-be"]

# 实体 (domain, IO 键)，两个型号相同。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    devtype: (
        (SENSOR_DOMAIN, "T"),
        (SENSOR_DOMAIN, "H"),
        (SENSOR_DOMAIN, "Z"),
        (SENSOR_DOMAIN, "V"),
    )
    for devtype in ENV_DEVTYPES
}

# 温度单位为摄氏度（HA 的 UnitOfTemperature.CELSIUS，U+00B0 度符号加 C）。
TEMPERATURE_UNIT = "°C"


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


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestEnvDeviceLevel:
    """两个型号各一台：实体注册表集合、设备注册表 model。"""

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：四个 sensor T、H、Z、V，不多不少。

        〔基线〕p37-38 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)

        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }
        assert _registry_entities(hass, device) == expected

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(devices, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype


# ============================================================================
# === sensor T：当前环境温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestEnvTemperature:
    """T：val 为温度值乘 10 的原始值，状态为 val 除以 10（单位摄氏度）。"""

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_t1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """T1 实体描述：key T、device_class temperature、单位摄氏度、state_class
        measurement、处理器 val_div_10；初始：工厂 val 235 → 23.5。

        〔基线〕p37 val 为温度值乘 10；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "T")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "T"
        assert description.device_class == "temperature"
        assert description.native_unit_of_measurement == TEMPERATURE_UNIT
        assert description.state_class == "measurement"
        assert description.ios["T"].processor_type == "val_div_10"
        assert _float_state(hass, entity_id) == 23.5
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == TEMPERATURE_UNIT
        assert attributes.get("device_class") == "temperature"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        ("val", "expected"),
        [(235, 23.5), (-55, -5.5), (0, 0.0)],
        ids=["val-235", "val-minus-55", "val-0"],
    )
    async def test_t2_entity_update_divides_val_by_10(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
        expected: float,
    ):
        """T2 逐实体信号 T {val}：状态为 val 除以 10（235 → 23.5，-55 → -5.5，
        0 → 0.0；零度与负温都是有效读数）。

        先推送 val 100（10.0）使状态不同于期望。〔基线〕p37 val 为温度值乘 10；
        负温按有符号数读取〔推论〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "T")
        await _push_entity_update(hass, device, "T", {"val": 100})
        assert _float_state(hass, entity_id) == 10.0

        await _push_entity_update(hass, device, "T", {"val": val})

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"val": "bad"},
            {"val": None},
            {"val": True},
            {"type": 0},
            {"type": 0x1E, "val": 100},
        ],
        ids=["string", "none", "bool", "no-val", "invalid-type"],
    )
    async def test_t3_without_v_and_usable_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """T3 逐实体信号 T 没有 v，且 val 非数值、缺失或 type 是无效数据：状态为
        unknown，不当作 0。

        〔推论〕缺值不伪造为 0；〔附录〕p86 type 0x1E 是无效数据。先推送 val 235 使
        状态为 23.5。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "T")
        await _push_entity_update(hass, device, "T", {"val": 235})
        assert _float_state(hass, entity_id) == 23.5

        await _push_entity_update(hass, device, "T", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 实机样本（SL_SC_THL，type 95）；附录算法对 95 不缩放，按设备表除以 10
            ({"type": 95, "val": 197, "v": 19.7}, 19.7),
            ({"type": 95, "val": 197}, 19.7),
            # 〔附录〕p88：val 大于 0x7FFF 先减 0x10000，零下 5 度不能显示成 6548.6
            ({"type": 95, "val": 65486}, -5.0),
            ({"type": 95, "val": 999, "v": 12.3}, 12.3),
            ({"v": 12.3}, 12.3),
        ],
        ids=["live-with-v", "live-without-v", "signed-16-bit", "prefers-v", "only-v"],
    )
    async def test_t5_prefers_v_then_table_scale(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """T5 逐实体信号 T：有 v 取 v；没有 v 时 val 除以 10，与 type 无关。

        〔基线〕p37 val 为实际值乘 10，v 为实际值；〔附录〕p87 有 v 不需要转换。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "T")

        await _push_entity_update(hass, device, "T", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_t4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """T4 全局刷新：hub 整表替换，T 改为 {val -55} → -5.5。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为 235）。〔基线〕p37 val 为温度值乘 10。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "T")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"T": {"val": -55}})
        )

        assert _float_state(hass, entity_id) == -5.5
        assert device["data"]["T"]["val"] == 235


# ============================================================================
# === sensor H：当前环境湿度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestEnvHumidity:
    """H：val 为湿度值乘 10 的原始值，状态为 val 除以 10（单位 %）。"""

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_h1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """H1 实体描述：key H、device_class humidity、单位 %、state_class
        measurement、处理器 val_div_10；初始：工厂 val 652 → 65.2。

        〔基线〕p38 val 为湿度值乘 10；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "H")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "H"
        assert description.device_class == "humidity"
        assert description.native_unit_of_measurement == "%"
        assert description.state_class == "measurement"
        assert description.ios["H"].processor_type == "val_div_10"
        assert _float_state(hass, entity_id) == 65.2
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "humidity"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        ("val", "expected"),
        [(0, 0.0), (652, 65.2), (1000, 100.0)],
        ids=["val-0", "val-652", "val-1000"],
    )
    async def test_h2_entity_update_divides_val_by_10(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
        expected: float,
    ):
        """H2 逐实体信号 H {val}：状态为 val 除以 10（0 → 0.0，652 → 65.2，1000 →
        100.0；0 也是有效读数）。

        先推送 val 300（30.0）使状态不同于期望。〔基线〕p38 val 为湿度值乘 10。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "H")
        await _push_entity_update(hass, device, "H", {"val": 300})
        assert _float_state(hass, entity_id) == 30.0

        await _push_entity_update(hass, device, "H", {"val": val})

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"val": "bad"},
            {"val": None},
            {"val": True},
            {"type": 0},
            {"type": 0x1E, "val": 100},
        ],
        ids=["string", "none", "bool", "no-val", "invalid-type"],
    )
    async def test_h3_without_v_and_usable_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """H3 逐实体信号 H 没有 v，且 val 非数值、缺失或 type 是无效数据：状态为
        unknown，不当作 0。

        〔推论〕缺值不伪造为 0；〔附录〕p86 type 0x1E 是无效数据。先推送 val 652 使
        状态为 65.2。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "H")
        await _push_entity_update(hass, device, "H", {"val": 652})
        assert _float_state(hass, entity_id) == 65.2

        await _push_entity_update(hass, device, "H", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 实机样本（SL_SC_THL，type 95）；附录算法对 95 不缩放，按设备表除以 10
            ({"type": 95, "val": 364, "v": 36.4}, 36.4),
            ({"type": 95, "val": 364}, 36.4),
            ({"type": 95, "val": 999, "v": 12.3}, 12.3),
            ({"v": 12.3}, 12.3),
        ],
        ids=["live-with-v", "live-without-v", "prefers-v", "only-v"],
    )
    async def test_h5_prefers_v_then_table_scale(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """H5 逐实体信号 H：有 v 取 v；没有 v 时 val 除以 10，与 type 无关。

        〔基线〕p38 val 为实际值乘 10，v 为实际值；〔附录〕p87 有 v 不需要转换。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "H")

        await _push_entity_update(hass, device, "H", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_h4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """H4 全局刷新：hub 整表替换，H 改为 {val 1000} → 100.0。装载时交给 hub 的
        设备列表（夹具对象）不变（val 仍为 652）。〔基线〕p38 val 为湿度值乘 10。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "H")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"H": {"val": 1000}})
        )

        assert _float_state(hass, entity_id) == 100.0
        assert device["data"]["H"]["val"] == 652


# ============================================================================
# === sensor Z：当前环境光照 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestEnvIlluminance:
    """Z：val 表示原始光照值，v 表示实际值（单位 lux）。"""

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_z1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """Z1 实体描述：key Z、device_class illuminance、单位 lx、state_class
        measurement、处理器 v_field；初始：工厂 {type 0, val 500, v 500} → 500。

        〔基线〕p38 单位 lux；设备类与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "Z")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "Z"
        assert description.device_class == "illuminance"
        assert description.native_unit_of_measurement == "lx"
        assert description.state_class == "measurement"
        assert description.ios["Z"].processor_type == "v_field"
        assert _float_state(hass, entity_id) == 500
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "lx"
        assert attributes.get("device_class") == "illuminance"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize("v", [0, 250, 1000], ids=["v-0", "v-250", "v-1000"])
    async def test_z2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        v: int,
    ):
        """Z2 逐实体信号 Z：有 v 时取 v（0 也算存在），忽略 val。

        〔基线〕p38 v 表示实际值；〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0
        也算存在）。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "Z")
        await _push_entity_update(hass, device, "Z", {"type": 0, "val": 600, "v": 77})
        assert _float_state(hass, entity_id) == 77

        await _push_entity_update(hass, device, "Z", {"type": 0, "val": 900, "v": v})

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：缺 v 时 IO.v = getIoFriendVal(type, val)；type 0 精度为 1
            ({"type": 0, "val": 640}, 640.0),
            # 〔附录〕p87：缺 type 无法换算，取 val
            ({"val": 640}, 640.0),
        ],
        ids=["no-v-precision-1", "no-type-uses-val"],
    )
    async def test_z3_entity_update_without_v_falls_back_to_appendix(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, int],
        expected: float,
    ):
        """Z3 逐实体信号 Z：缺 v 时按附录 3.5.1 由 type、val 换算，换算不出取 val。

        〔附录〕3.5.1。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "Z")

        await _push_entity_update(hass, device, "Z", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0}, {"type": 0x1E}, {"type": 0x1E, "val": 640}],
        ids=["no-v-no-val", "invalid-type-no-val", "invalid-type-with-val"],
    )
    async def test_z4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, int],
    ):
        """Z4 逐实体信号 Z 没有 v 也没有可用的 val：状态为 unknown。

        〔附录〕p86：type 0x1E 为无效数据，VAL 长度为 0，带 val 也不取。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "Z")

        await _push_entity_update(hass, device, "Z", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_z5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """Z5 全局刷新：hub 整表替换，先 {v 640} → 640；再去掉 v → 按附录由 val
        换算得 600.0。装载时交给 hub 的设备列表（夹具对象）不变（v 仍为 500）。

        〔附录〕3.5.1。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "Z")

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {"Z": {"type": 0, "val": 600, "v": 640}}),
        )
        assert _float_state(hass, entity_id) == 640

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"Z": {"type": 0, "val": 600}})
        )
        assert _float_state(hass, entity_id) == 600.0
        assert device["data"]["Z"]["v"] == 500


# ============================================================================
# === sensor V：电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestEnvBattery:
    """V：val 为原始电压，v 为剩余电量百分比 [0,100]（由 val 换算）。"""

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_v1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """V1 实体描述：key V、device_class battery、单位 %、state_class
        measurement、处理器 battery_percentage；初始：工厂 {type 0, val 3000, v 86} → 86。

        〔基线〕p38 v 为剩余电量百分比 [0,100]；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "V"
        assert description.device_class == "battery"
        assert description.native_unit_of_measurement == "%"
        assert description.state_class == "measurement"
        assert description.ios["V"].processor_type == "battery_percentage"
        assert _float_state(hass, entity_id) == 86
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize("v", [0, 37, 100], ids=["v-0", "v-37", "v-100"])
    async def test_v2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        v: int,
    ):
        """V2 逐实体信号 V：有 v 时取 v（0 与 100 端点也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0 也算存在）。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")
        await _push_entity_update(hass, device, "V", {"type": 0, "val": 3900, "v": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, "V", {"type": 0, "val": 4100, "v": v})

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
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
        io_data: dict[str, Any],
    ):
        """V3 逐实体信号：没有可用的 v 时电量未知，不把 val 当百分比。

        〔基线〕p38：val 是原始电压值，v 才是剩余电量百分比，PDF 没有给出换算公式。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")

        await _push_entity_update(hass, device, "V", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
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
        io_data: dict[str, int],
    ):
        """V4 逐实体信号 V 缺 v 也缺 val（含 type=0x1E 异常数据）：状态为 unknown。

        〔附录〕3.5.1：type=0x1E 为无效数据，用来表示异常。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")

        await _push_entity_update(hass, device, "V", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    async def test_v5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """V5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → unknown。
        装载时交给 hub 的设备列表（夹具对象）不变（v 仍为 86）。

        〔基线〕p38 val 是原始电压值，只有 v 是百分比。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "V")

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {"V": {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"V": {"type": 0, "val": 3000}})
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert device["data"]["V"]["v"] == 86


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：(IO 键, 推送值, 期望状态)；对两个型号参数化。T 推送 val 100，H 推送
# val 500，Z 推送 v 640，V 推送 v 33。
PUSH_CASES = [
    ("T", {"val": 100}, "10.0"),
    ("H", {"val": 500}, "50.0"),
    ("Z", {"type": 0, "val": 640, "v": 640}, "640"),
    ("V", {"type": 0, "val": 3000, "v": 33}, "33.0"),
]
AVAILABILITY_IO_KEYS = [case[0] for case in PUSH_CASES]
AVAILABILITY_IDS = ["t", "h", "z", "v"]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestEnvAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize("io_key", AVAILABILITY_IO_KEYS, ids=AVAILABILITY_IDS)
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
        assert io_key in device["data"]

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize(
        ("io_key", "io_data", "expected_state"), PUSH_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（T 为 10.0，
        H 为 50.0，Z 为 640，V 为 33）。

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

        assert _float_state(hass, entity_id) == float(expected_state)

    @pytest.mark.parametrize("devtype", ENV_DEVTYPES, ids=ENV_IDS)
    @pytest.mark.parametrize("io_key", AVAILABILITY_IO_KEYS, ids=AVAILABILITY_IDS)
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的 IO → unknown（不是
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
