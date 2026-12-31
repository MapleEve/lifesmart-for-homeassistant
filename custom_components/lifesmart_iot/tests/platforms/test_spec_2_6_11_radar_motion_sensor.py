"""
规格基线 2.6.11 人体存在感应器逐 IO 测试（SL_P_RM）。

依据：规格基线 PDF v2.32 p42（2.6.11 表）、附录 3.1（p81 名称）、附录 3.5.1
（p86-88）。本型号的 IO 只有 P1 移动检测与 P2 移动检测参数设置，没有带实际值 v 的
sensor，附录 3.5.1 的 v 取值规则不适用。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B8 命名工厂（经 setup_integration_sensors_2_6_7_to_2_7 装载 11 个型号
  各一台，本文件取 2.6.11 的 SL_P_RM）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- number 的下发走 HA 的 number.set_value 服务，夹取直调 async_set_native_value
  （HA 服务层会拦截越界值）；
- 下发断言 mock_client 的 async_send_single_command；
- P2 的锁定时间与灵敏度读写见 test_spec_writable_settings.py（p42）。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.number.const import DOMAIN as NUMBER_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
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
# === 规格基线 2.6.11 参数表 ===
# ============================================================================

DEVTYPE = "SL_P_RM"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: tuple[tuple[str, str], ...] = (
    (BINARY_SENSOR_DOMAIN, "P1"),
    (NUMBER_DOMAIN, "P2_lock_time"),
    (NUMBER_DOMAIN, "P2_sensitivity"),
)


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
def devices(mock_sensor_devices_2_6_7_to_2_7: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 11 台设备（夹具对象）。"""
    return mock_sensor_devices_2_6_7_to_2_7


@pytest.fixture
def entry(setup_integration_sensors_2_6_7_to_2_7: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_sensors_2_6_7_to_2_7


@pytest.fixture
def device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_P_RM 设备。"""
    return _find_device(devices, DEVTYPE)


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestRadarDeviceLevel:
    """SL_P_RM 一台：实体注册表集合、设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：binary_sensor P1 与 P2 的锁定时间、灵敏度，不多不少。

        〔基线〕p42 IO idx 列；平台归属〔配置〕。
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
# === binary_sensor P1：移动检测 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestRadarMotion:
    """P1：val 为 0 表示没有检测到移动，非 0 表示有检测到移动。"""

    async def test_m1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """M1 实体描述：key P1、device_class motion、处理器 motion_sensor；初始：工厂
        val 0 → off。

        〔基线〕p42 val 为 0 没有检测到移动；设备类与处理器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "P1"
        assert description.device_class == "motion"
        assert description.ios["P1"].processor_type == "motion_sensor"
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "motion"

    @pytest.mark.parametrize(
        ("val", "expected_state"),
        [(0, STATE_OFF), (1, STATE_ON), (3, STATE_ON)],
        ids=["val-0", "val-1", "val-3"],
    )
    async def test_m2_entity_update(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        val: int,
        expected_state: str,
    ):
        """M2 逐实体信号 P1 {val}：0 → off，非 0（1、3）→ on。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。〔基线〕p42 0 没有
        检测到移动，非 0 有检测到移动。
        """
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
    async def test_m3_invalid_or_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """M3 逐实体信号 P1 的 val 为非数值字符串、None 或缺失：状态为 unknown，
        不当作 off。

        〔推论〕缺值与非数值不伪造为没有移动；先推送 val 1 使状态为 on。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "P1", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_m4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """M4 全局刷新：hub 整表替换，P1 改为 {val 1} → on。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为 0）。〔基线〕p42 非 0 有检测到移动。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"P1": {"val": 1}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"]["P1"]["val"] == 0


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：(domain, IO 键, 推送值, 期望状态)。P1 推送 val 1；
# P2 的两个设置见 test_spec_writable_settings.py。
PUSH_CASES = [
    (BINARY_SENSOR_DOMAIN, "P1", {"val": 1}, STATE_ON),
]
AVAILABILITY_CASES = [case[:2] for case in PUSH_CASES]
AVAILABILITY_IDS = ["binary-sensor-p1"]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestRadarAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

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
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        domain: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（数值实体取
        推送的数值，开关量实体取推送值对应的 on 或 off）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(DEVTYPE))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        actual = _state(hass, entity_id).state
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
