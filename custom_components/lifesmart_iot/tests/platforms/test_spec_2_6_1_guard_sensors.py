"""
规格基线 2.6.1 门禁感应器逐 IO 测试（SL_SC_G、SL_SC_BG、SL_SC_GS）。

依据：规格基线 PDF v2.32 p36（2.6.1 表）、附录 3.1（p80 名称）、附录 3.5.1
（p86-87 IO 实际值 v 的取值规则）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B7 命名工厂（经 setup_integration_sensors_2_6_1_to_2_6_6 装载 12 个型号
  各一台，本文件取 2.6.1 的 3 个型号）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 本文件三个型号的实体全是只读的 binary_sensor 与 sensor，没有下发命令。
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
# === 规格基线 2.6.1 参数表 ===
# ============================================================================

DOOR_DEVTYPES = ["SL_SC_G", "SL_SC_BG"]
GS_DEVTYPE = "SL_SC_GS"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    "SL_SC_G": (
        (BINARY_SENSOR_DOMAIN, "G"),
        (SENSOR_DOMAIN, "V"),
    ),
    "SL_SC_BG": (
        (BINARY_SENSOR_DOMAIN, "G"),
        (BINARY_SENSOR_DOMAIN, "B"),
        (BINARY_SENSOR_DOMAIN, "AXS"),
        (SENSOR_DOMAIN, "V"),
    ),
    "SL_SC_GS": (
        (BINARY_SENSOR_DOMAIN, "P1"),
        (BINARY_SENSOR_DOMAIN, "P2"),
        (SENSOR_DOMAIN, "P3"),
    ),
}

# 电量实体 (devtype, IO 键, 工厂 v)。〔基线〕V/P3 电量；工厂 v 取值〔配置〕。
BATTERY_CASES = [
    ("SL_SC_G", "V", 90),
    ("SL_SC_BG", "V", 88),
    ("SL_SC_GS", "P3", 95),
]
BATTERY_IDS = ["sl-sc-g-v", "sl-sc-bg-v", "sl-sc-gs-p3"]

# 门窗感应器 SL_SC_GS 的两个 binary_sensor：(IO 键, 设备类)。〔基线〕p36 P1 门禁、
# P2 震动；设备类〔配置〕。
GS_BINARY_CASES = [("P1", "door"), ("P2", "vibration")]
GS_BINARY_IDS = ["p1-door", "p2-vibration"]
GS_IO_KEYS = ["P1", "P2"]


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
# === 设备层：实体集合、model 与 SL_SC_GS 不保留旧 IO ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGuardDeviceLevel:
    """三个型号各一台：实体注册表集合、设备注册表 model。"""

    @pytest.mark.parametrize("devtype", list(SPEC_ENTITIES))
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：SL_SC_G 为 binary_sensor G 加 sensor
        V；SL_SC_BG 为 binary_sensor G、B、AXS 加 sensor V；SL_SC_GS 为
        binary_sensor P1、P2 加 sensor P3，不多不少。

        〔基线〕p36 IO idx 列；平台归属〔配置〕。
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

    async def test_g3_door_window_sensor_has_no_legacy_axs_or_v_entities(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G3 SL_SC_GS 装载数据只有 P1、P2、P3，实体注册表里没有旧 AXS 与 V 实体：
        binary_sensor 的 AXS、sensor 的 V 都查不到。

        〔基线〕p36 SL_SC_GS 的 IO 为 P1、P2、P3，旧 AXS、V 不属于该型号。
        """
        device = _find_device(devices, GS_DEVTYPE)
        registry = er.async_get(hass)

        assert set(device["data"]) == {"P1", "P2", "P3"}
        assert (
            registry.async_get_entity_id(
                BINARY_SENSOR_DOMAIN, DOMAIN, _unique_id(device, "AXS")
            )
            is None
        )
        assert (
            registry.async_get_entity_id(
                SENSOR_DOMAIN, DOMAIN, _unique_id(device, "V")
            )
            is None
        )


# ============================================================================
# === SL_SC_G / SL_SC_BG：G 门禁状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGuardDoorState:
    """SL_SC_G 与 SL_SC_BG 的 G：val 0 为打开（on），val 1 为关闭（off）。"""

    @pytest.mark.parametrize(
        ("devtype", "initial_state"),
        [("SL_SC_G", STATE_ON), ("SL_SC_BG", STATE_OFF)],
        ids=["sl-sc-g", "sl-sc-bg"],
    )
    async def test_d1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        initial_state: str,
    ):
        """D1 实体描述：key G、device_class door、处理器 door_window_sensor；初始：
        SL_SC_G 工厂 val 0 → on，SL_SC_BG 工厂 val 1 → off。

        〔基线〕p36 val 0 打开、1 关闭；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "G")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "G"
        assert description.device_class == "door"
        assert description.ios["G"].processor_type == "door_window_sensor"
        assert state.state == initial_state
        assert state.attributes.get("device_class") == "door"

    @pytest.mark.parametrize("devtype", DOOR_DEVTYPES)
    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [(0, STATE_ON), (1, STATE_OFF)],
        ids=["val-0-open", "val-1-closed"],
    )
    async def test_d2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
        expected_state: str,
    ):
        """D2 逐实体信号 G {val}：0 → on（打开），1 → off（关闭）。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。〔基线〕p36。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "G")
        await _push_entity_update(hass, device, "G", {"val": 1 - val})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "G", {"val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("devtype", DOOR_DEVTYPES)
    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": None}, {"type": 0}],
        ids=["string", "none", "no-val"],
    )
    async def test_d3_invalid_values_are_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """D3 逐实体信号 G 的 val 非数值（字符串、None）或缺失：状态为 unknown，
        不当作 0（打开）。

        〔推论〕缺值或非数值不伪造为 0；先推送 val 0 使状态为 on。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "G")
        await _push_entity_update(hass, device, "G", {"val": 0})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "G", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("devtype", "fixture_val", "new_val", "expected_state"),
        [
            ("SL_SC_G", 0, 1, STATE_OFF),
            ("SL_SC_BG", 1, 0, STATE_ON),
        ],
        ids=["sl-sc-g", "sl-sc-bg"],
    )
    async def test_d4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        fixture_val: int,
        new_val: int,
        expected_state: str,
    ):
        """D4 全局刷新：hub 整表替换，G 改成与工厂相反的 val（SL_SC_G 0 → 1 得 off，
        SL_SC_BG 1 → 0 得 on）。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p36 val 0 打开、1 关闭。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "G")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"G": {"val": new_val}})
        )

        assert _state(hass, entity_id).state == expected_state
        assert device["data"]["G"]["val"] == fixture_val


# ============================================================================
# === SL_SC_BG：B 按键状态与 AXS 震动状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestCubeGuardButtonAndVibration:
    """SL_SC_BG 的 B（0 未按下、1 按下）与 AXS（0 无震动、非 0 震动）。"""

    @pytest.mark.parametrize(
        ("io_key", "device_class"),
        [("B", None), ("AXS", "vibration")],
        ids=["b-no-class", "axs-vibration"],
    )
    async def test_b1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        device_class: str | None,
    ):
        """B1 实体描述：key 为 IO 键、device_class（B 是按键，不设类别；AXS 为
        vibration）、
        处理器 motion_sensor；初始：工厂 val 0 → off。

        〔基线〕p36 B 0 未按下、AXS 0 无震动；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, "SL_SC_BG")
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.ios[io_key].processor_type == "motion_sensor"
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == device_class

    @pytest.mark.parametrize(
        ("io_key", "val", "expected_state"),
        [
            ("B", 0, STATE_OFF),
            ("B", 1, STATE_ON),
            ("AXS", 0, STATE_OFF),
            ("AXS", 1, STATE_ON),
            ("AXS", 5, STATE_ON),
        ],
        ids=["b-0", "b-1", "axs-0", "axs-1", "axs-5-nonzero"],
    )
    async def test_b2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        val: int,
        expected_state: str,
    ):
        """B2 逐实体信号 {val}：B 的 0 → off、1 → on；AXS 的 0 → off，非 0（1、5）
        → on。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。〔基线〕p36。
        """
        device = _find_device(devices, "SL_SC_BG")
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        seed = 0 if expected_state == STATE_ON else 1
        await _push_entity_update(hass, device, io_key, {"val": seed})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, io_key, {"val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("io_key", ["B", "AXS"])
    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": None}, {"type": 0}],
        ids=["string", "none", "no-val"],
    )
    async def test_b3_invalid_values_are_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        io_data: dict[str, Any],
    ):
        """B3 逐实体信号 B 或 AXS 的 val 非数值（字符串、None）或缺失：状态为
        unknown，不当作 0（off）。

        〔推论〕缺值或非数值不伪造为 0；先推送 val 1 使状态为 on。
        """
        device = _find_device(devices, "SL_SC_BG")
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("io_key", ["B", "AXS"])
    async def test_b4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        io_key: str,
    ):
        """B4 全局刷新：hub 整表替换，B 或 AXS 改为 {val 1} → on。装载时交给 hub 的
        设备列表（夹具对象）不变（val 仍为 0）。〔基线〕p36。"""
        device = _find_device(devices, "SL_SC_BG")
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios("SL_SC_BG", {io_key: {"val": 1}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"][io_key]["val"] == 0


# ============================================================================
# === SL_SC_GS：P1 门禁状态与 P2 震动状态（type 奇偶，忽略 val） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestDoorWindowSensorBinary:
    """SL_SC_GS 的 P1 与 P2：type%2==1 为 on，type%2==0 为 off，不看 val。"""

    @pytest.mark.parametrize(
        ("io_key", "device_class"), GS_BINARY_CASES, ids=GS_BINARY_IDS
    )
    async def test_s1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        device_class: str,
    ):
        """S1 实体描述：key 为 IO 键、device_class（P1 为 door，P2 为 vibration）、
        处理器 type_bit_0_switch；初始：工厂 type 0 → off。

        〔基线〕p36 type%2==0 为吸合或无震动；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, GS_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == device_class

    async def test_s4_vibration_strength_attribute(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """S4 P2 的 val 是震动强度，作为属性 val 给出；缺 type 时状态未知。

        〔基线〕p36 P2「val 值表示震动强度」；属性名〔配置〕。
        """
        device = _find_device(devices, GS_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P2")

        await _push_entity_update(hass, device, "P2", {"type": 1, "val": 37})
        assert _state(hass, entity_id).state == STATE_ON
        assert _state(hass, entity_id).attributes["val"] == 37

        await _push_entity_update(hass, device, "P2", {"val": "x"})
        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("io_key", GS_IO_KEYS)
    @pytest.mark.parametrize(
        ("io_type", "val", "expected_state"),
        [
            (1, 0, STATE_ON),
            (1, 80, STATE_ON),
            (3, 0, STATE_ON),
            (0, 0, STATE_OFF),
            (0, 80, STATE_OFF),
            (2, 1, STATE_OFF),
        ],
        ids=[
            "odd-val-0",
            "odd-val-80",
            "type-3",
            "even-val-0",
            "even-val-80",
            "type-2",
        ],
    )
    async def test_s2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        io_type: int,
        val: int,
        expected_state: str,
    ):
        """S2 逐实体信号 P1 或 P2 {type, val}：type 为奇数 → on，type 为偶数 → off，
        与 val 无关（val 为 0 或非 0 都一样；P2 的 val 是震动强度）。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。
        〔基线〕p36 type%2==1 / type%2==0（P1 忽略 val，P2 的 val 为震动强度）。
        """
        device = _find_device(devices, GS_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        seed_type = 0 if expected_state == STATE_ON else 1
        await _push_entity_update(hass, device, io_key, {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, io_key, {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("io_key", GS_IO_KEYS)
    async def test_s3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        io_key: str,
    ):
        """S3 全局刷新：hub 整表替换，P1 或 P2 改为 {type 1, val 0} → on。装载时交给
        hub 的设备列表（夹具对象）不变（type 仍为 0）。〔基线〕p36 type%2==1。"""
        device = _find_device(devices, GS_DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(GS_DEVTYPE, {io_key: {"type": 1, "val": 0}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"][io_key]["type"] == 0


# ============================================================================
# === sensor V / P3：电量 ===
# ============================================================================


BATTERY_KEY_CASES = [(devtype, io_key) for devtype, io_key, _ in BATTERY_CASES]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGuardBattery:
    """V 与 P3：val 为原始电压，v 为剩余电量百分比 [0,100]（由 val 换算）。"""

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
        measurement、处理器 battery_percentage；初始值取工厂 v（90、88、95）。

        〔基线〕p36 v 为剩余电量百分比 [0,100]；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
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

        〔基线〕p36：val 是原始电压值，v 才是剩余电量百分比，PDF 没有给出换算公式。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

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

        〔基线〕p36 val 是原始电压值，只有 v 是百分比。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        factory_v = device["data"][io_key]["v"]

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {io_key: {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"type": 0, "val": 3000}})
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert device["data"][io_key]["v"] == factory_v


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：(devtype, domain, IO 键, 推送值, 期望状态)。门禁 G 推送与工厂相反
# 的值，B、AXS 推送有动作，P1、P2 推送奇数 type，电量推送 v 33。
PUSH_CASES = [
    ("SL_SC_G", BINARY_SENSOR_DOMAIN, "G", {"val": 1}, STATE_OFF),
    ("SL_SC_G", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33.0"),
    ("SL_SC_BG", BINARY_SENSOR_DOMAIN, "G", {"val": 0}, STATE_ON),
    ("SL_SC_BG", BINARY_SENSOR_DOMAIN, "B", {"val": 1}, STATE_ON),
    ("SL_SC_BG", BINARY_SENSOR_DOMAIN, "AXS", {"val": 1}, STATE_ON),
    ("SL_SC_BG", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33.0"),
    ("SL_SC_GS", BINARY_SENSOR_DOMAIN, "P1", {"type": 1, "val": 0}, STATE_ON),
    ("SL_SC_GS", BINARY_SENSOR_DOMAIN, "P2", {"type": 1, "val": 0}, STATE_ON),
    ("SL_SC_GS", SENSOR_DOMAIN, "P3", {"type": 0, "val": 3000, "v": 33}, "33.0"),
]
AVAILABILITY_CASES = [case[:3] for case in PUSH_CASES]
AVAILABILITY_IDS = [
    "sl-sc-g-g",
    "sl-sc-g-v",
    "sl-sc-bg-g",
    "sl-sc-bg-b",
    "sl-sc-bg-axs",
    "sl-sc-bg-v",
    "sl-sc-gs-p1",
    "sl-sc-gs-p2",
    "sl-sc-gs-p3",
]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGuardAvailability:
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
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, devices)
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
        为推送值对应的 on 或 off，sensor 为 33）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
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
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
