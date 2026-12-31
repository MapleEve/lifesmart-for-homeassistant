"""
规格基线 2.9.5、2.9.6 温控器逐 IO 测试（SL_UACCB、SL_CP_VL）。

依据：规格基线 PDF v2.32 p58（2.9.5 SL_UACCB 表、2.9.6 SL_CP_VL 的 P1 与 P3）、p59
（SL_CP_VL 的 P4 至 P6 与表 2-19-1）、附录 3.1（p81 名称）、附录 3.5.1（p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B10 命名工厂（经 setup_integration_thermostats_2_9 装载 8 个型号各一台，
  本文件取 2.9.5 与 2.9.6 的 2 个型号，共 8 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 下发断言 mock_client 的 async_send_single_command；
- 〔基线〕p58 SL_UACCB：P2 模式 1 自动、2 吹风、3 制冷、4 制热、5 除湿，P4 风速小于 30
  低档（含 0）、小于 65 中档、大于等于 65 高档，下发 15、45、75；P2、P3、P4 下发时
  type 保持原样，当前 type 未知时用同页写明的 0xCE、0x88、0xCE；
- 〔基线〕p58-59 SL_CP_VL（表 2-19-1）：P1 的 val bit2-1 为 0 手动、1 节能、2 自动，bit0
  为儿童锁；P1、P3 下发时 type 保持当前值，PDF 没有给出数值，未知时不下发；〔配置〕
  手动与节能为 heat 加预设 manual、eco，自动为 auto；
- 〔配置〕目标温度范围取 main 的 10 至 35 与 5 至 35（PDF 没有给出范围）；
- 〔基线〕p59 SL_CP_VL 的 P5 为告警，val 的 bit0 高温保护、bit1 低温保护、bit2 内置
  探头故障、bit3 外置探头故障、bit4 低电量、bit5 设备掉线；〔配置〕P5 同时出 sensor
  （原样显示 val，没有设备类）与 binary_sensor（device_class problem，val 大于 0 为
  on，六个位各有一个状态属性），两者订阅同一个逐实体信号，一次推送同时更新两个实体；
- 〔配置〕P5 无告警时可能以 type=0x1E 上报，两个实体仍按 val 处理；
- 〔基线〕p59 SL_CP_VL 的 P6 的 val 为原始电压值，v 为剩余电量百分比（0 至 100），本
  文件按 v 取值，初始 85.0 而不是原始电压 3000；
- 〔基线〕附录 3.5.1：带实际值 v 的 sensor 有 v 取 v（0 也算存在），缺 v 由 type、val
  换算，type 0x1E 为无效数据 → unknown（p86），val 大于 0x7FFF 按 16 位有符号数处理。
"""

from __future__ import annotations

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
# === 规格基线 2.9.5、2.9.6 参数表 ===
# ============================================================================

BOARD = "SL_UACCB"
VALVE = "SL_CP_VL"
DEVTYPES = [BOARD, VALVE]
DEVTYPE_IDS = ["sl-uaccb", "sl-cp-vl"]

# 规格基线下发命令字面值。〔基线〕p58 P1 打开 type=0x81,val=1，关闭 type=0x80,val=0。
TYPE_ON = 0x81
TYPE_OFF = 0x80
# 〔基线〕p58 SL_UACCB 的 P2、P4 写明 type==0xCE，P3 写明 type==0x88。
TYPE_SET_CONFIG = 0xCE
TYPE_SET_TEMP = 0x88
# 推送用的当前 type，故意不同于 PDF 数值，用来验证「type 保持当前值」。〔配置〕
TYPE_CURRENT = 0xD7

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_PRESET_MODE = "set_preset_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    BOARD: (
        (CLIMATE_DOMAIN, None),
        (SENSOR_DOMAIN, "P6"),
    ),
    VALVE: (
        (CLIMATE_DOMAIN, None),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P5"),
        (SENSOR_DOMAIN, "P6"),
        (BINARY_SENSOR_DOMAIN, "P5"),
        (SWITCH_DOMAIN, "P1_child_lock"),
    ),
}
# climate 用到的 IO（一次推送会同时更新 climate）。〔配置〕当前温度来自 sensor 的 IO。
CLIMATE_IOS = {BOARD: {"P1", "P2", "P3", "P4", "P6"}, VALVE: {"P1", "P3", "P4"}}
# 工厂数据下开机后的模式。〔基线〕SL_UACCB 的 P2 为 3 制冷；SL_CP_VL 的 bit2-1 为 0 手动。
ON_STATES = {BOARD: HVACMode.COOL, VALVE: HVACMode.HEAT}

# sensor (devtype, IO 键, 设备类, 单位, 状态类, 工厂状态)。〔基线〕p58 P6 与 p59 P4、P5、
# P6；设备类、单位与状态类〔配置〕：SL_CP_VL 的 P5 为告警原值，没有设备类、单位与状态类。
SENSOR_META = [
    (BOARD, "P6", "temperature", "°C", "measurement", 23.0),
    (VALVE, "P4", "temperature", "°C", "measurement", 20.5),
    (VALVE, "P5", None, None, None, "0"),
    (VALVE, "P6", "battery", "%", "measurement", 85.0),
]
SENSOR_META_IDS = [
    "board-p6-temperature",
    "valve-p4-temperature",
    "valve-p5-alarm",
    "valve-p6-battery",
]

# 带实际值 v 的温度 sensor (devtype, IO 键, 工厂值)。
TEMPERATURE_SENSORS = [(BOARD, "P6", 23.0), (VALVE, "P4", 20.5)]
TEMPERATURE_IDS = ["board-p6", "valve-p4"]
# 温度推送 (推送值, 期望)。〔附录〕3.5.1：有 v 取 v；缺 v 时 type 0x08 精度为 10，val 大于
# 0x7FFF 按 16 位有符号数处理，type 0x1E 为无效数据 → unknown（PDF p86）。
TEMPERATURE_PUSH_CASES = [
    ({"type": 0x08, "val": 275, "v": 27.5}, 27.5),
    ({"type": 0x08, "val": 245}, 24.5),
    ({"type": 0x08, "val": 0xFFF6}, -1.0),
    ({"type": 0x1E, "val": 20}, None),
]
TEMPERATURE_PUSH_IDS = ["with-v", "type-0x08-val-245", "signed-negative", "type-0x1e"]

# 〔基线〕p59 SL_CP_VL P5 的 6 个告警位及全部置位。
ALARM_CASES = [1, 2, 4, 8, 16, 32, 0x3F]
# 分项属性名沿用 main；顺序为 bit0 至 bit5。
ALARM_ATTRIBUTES = [
    "high_temp_protection",
    "low_temp_protection",
    "internal_sensor_fault",
    "external_sensor_fault",
    "low_battery",
    "device_offline",
]
ALARM_IDS = [
    "bit0-high-temp",
    "bit1-low-temp",
    "bit2-int-sensor",
    "bit3-ext-sensor",
    "bit4-low-battery",
    "bit5-offline",
    "all-bits",
]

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
    (BOARD, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (BOARD, SENSOR_DOMAIN, "P6"): (
        "P6",
        {"type": 0x08, "val": 275, "v": 27.5},
        27.5,
    ),
    (VALVE, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (VALVE, SENSOR_DOMAIN, "P4"): (
        "P4",
        {"type": 0x08, "val": 195, "v": 19.5},
        19.5,
    ),
    (VALVE, SENSOR_DOMAIN, "P5"): ("P5", {"val": 4}, "4"),
    (VALVE, SENSOR_DOMAIN, "P6"): (
        "P6",
        {"type": 0x08, "val": 2850, "v": 60},
        60.0,
    ),
    (VALVE, BINARY_SENSOR_DOMAIN, "P5"): ("P5", {"val": 4}, STATE_ON),
    (VALVE, SWITCH_DOMAIN, "P1_child_lock"): (
        "P1",
        {"type": TYPE_OFF, "val": 1},
        STATE_ON,
    ),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    BOARD: {"P6": {"type": 0x08, "val": 245}},
    VALVE: {
        "P1": {"type": TYPE_ON, "val": 0b101},
        "P4": {"type": 0x08, "val": 215},
        "P5": {"val": 2},
        "P6": {"type": 0x08, "val": 2700, "v": 40},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (BOARD, CLIMATE_DOMAIN, None): HVACMode.OFF,
    (BOARD, SENSOR_DOMAIN, "P6"): 24.5,
    (VALVE, CLIMATE_DOMAIN, None): HVACMode.AUTO,
    (VALVE, SWITCH_DOMAIN, "P1_child_lock"): STATE_ON,
    (VALVE, SENSOR_DOMAIN, "P4"): 21.5,
    (VALVE, SENSOR_DOMAIN, "P5"): "2",
    (VALVE, SENSOR_DOMAIN, "P6"): 40.0,
    (VALVE, BINARY_SENSOR_DOMAIN, "P5"): STATE_ON,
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


def _entity_ios(devtype: str, io_key: str | None) -> set[str]:
    """实体用到的 IO：climate 见 CLIMATE_IOS，其余为实体键里的 IO 键。"""
    return CLIMATE_IOS[devtype] if io_key is None else {io_key.partition("_")[0]}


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


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """浮点期望按数值比较（状态字符串可能为 24.5 或 24.50），其余按字符串比较。"""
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
def board_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_UACCB 设备。"""
    return _find_device(devices, BOARD)


@pytest.fixture
def valve_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_CP_VL 设备。"""
    return _find_device(devices, VALVE)


# ============================================================================
# === 设备层：实体集合、model、实体属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestDeviceLevel:
    """SL_UACCB、SL_CP_VL 各一台：实体注册表集合、设备注册表条目、实体属性。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：SL_UACCB 为 climate 加 sensor P6
        共 2 个；SL_CP_VL 为 climate、sensor P4、P5、P6、binary_sensor P5、儿童锁
        switch 共 6 个，不多不少（模式、目标温度、风速都在 climate 里）。

        〔基线〕p58-p59 IO idx 列、表 2-19-1；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)
        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }

        assert _registry_entities(hass, device) == expected
        assert len(expected) == len(SPEC_ENTITIES[devtype])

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

    async def test_g3_board_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, board_device: dict[str, Any]
    ):
        """G3 SL_UACCB climate：off 加 PDF 5 个模式，三档风速，范围 10 至 35，步长 0.1，
        特性为开关机加风速加目标温度；初始：工厂 P1 关、P3 v 24.0、P4 45、P6 v 23.0。

        〔基线〕p58 P2 至 P6；范围〔配置〕（main climate.py:320）。
        """
        entity_id = _climate_id(hass, board_device)
        attributes = _state(hass, entity_id).attributes

        assert _state(hass, entity_id).state == HVACMode.OFF
        assert list(attributes["hvac_modes"]) == [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.DRY,
        ]
        assert list(attributes["fan_modes"]) == ["low", "medium", "high"]
        assert (attributes["min_temp"], attributes["max_temp"]) == (10.0, 35.0)
        assert attributes["target_temp_step"] == 0.1
        assert attributes["temperature"] == 24.0
        assert attributes["current_temperature"] == 23.0
        assert attributes["fan_mode"] == "medium"
        assert attributes["supported_features"] == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )

    async def test_g6_valve_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """G6 SL_CP_VL climate：off、heat、auto，预设 manual、eco，范围 5 至 35，步长
        0.1，没有风速；初始：工厂 P1 关、bit2-1 为 0、P3 v 22.0、P4 v 20.5。儿童锁为
        配置类开关，初始关。

        〔基线〕表 2-19-1、p58-59 P3 与 P4；映射与范围〔配置〕（main climate.py）。
        """
        entity_id = _climate_id(hass, valve_device)
        attributes = _state(hass, entity_id).attributes

        assert _state(hass, entity_id).state == HVACMode.OFF
        assert list(attributes["hvac_modes"]) == [
            HVACMode.OFF,
            HVACMode.HEAT,
            HVACMode.AUTO,
        ]
        assert list(attributes["preset_modes"]) == ["manual", "eco"]
        assert attributes["preset_mode"] == "manual"
        assert "fan_modes" not in attributes
        assert (attributes["min_temp"], attributes["max_temp"]) == (5.0, 35.0)
        assert attributes["target_temp_step"] == 0.1
        assert attributes["temperature"] == 22.0
        assert attributes["current_temperature"] == 20.5
        assert attributes["supported_features"] == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        lock_id = _entity_id(hass, SWITCH_DOMAIN, valve_device, "P1_child_lock")
        assert _state(hass, lock_id).state == STATE_OFF
        assert (
            er.async_get(hass).async_get(lock_id).entity_category
            is EntityCategory.CONFIG
        )

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "state_class", "factory"),
        SENSOR_META,
        ids=SENSOR_META_IDS,
    )
    async def test_g4_sensor_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str | None,
        unit: str | None,
        state_class: str | None,
        factory: Any,
    ):
        """G4 sensor 实体描述与状态属性：key 为 IO 键、device_class、单位、
        state_class；SL_CP_VL 的 P5 三项均为空；初始为工厂值（P6 电量为 v 的 85.0，
        不是原始电压 3000）。

        〔基线〕p58 P6 与 p59 P4 单位为摄氏度，P6 v 为剩余电量百分比；设备类、单位与
        状态类〔配置〕。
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
        _assert_state_matches(hass, entity_id, factory)

    async def test_g5_valve_binary_sensor_description_and_initial_state(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """G5 SL_CP_VL binary_sensor P5：key P5、device_class problem、处理器
        security_alarm；初始：工厂 val 0 → off。

        〔基线〕p59 P5 告警，val 为 0 表示没有告警；设备类与处理器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description
        state = _state(hass, entity_id)

        assert description.key == "P5"
        assert description.device_class == "problem"
        assert description.ios["P5"].processor_type == "security_alarm"
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "problem"


# ============================================================================
# === climate：两个型号的 P1 开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestClimatePower:
    """P1：type 为奇数表示打开，为偶数表示关闭；打开后状态为当前模式。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        ("io_type", "val", "is_on"),
        [
            (TYPE_ON, 1, True),
            (0x01, 0, True),
            (TYPE_OFF, 0, False),
            (0x00, 1, False),
        ],
        ids=["type-0x81", "odd-val-0", "type-0x80", "even-val-1"],
    )
    async def test_w1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_type: int,
        val: int,
        is_on: bool,
    ):
        """W1 逐实体信号 P1 {type, val}：type 为奇数 → 当前模式（SL_UACCB 为工厂 P2 的
        cool，SL_CP_VL 为 bit2-1 的 heat），type 为偶数 → off。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p58
        type%2==1 表示打开，type%2==0 表示关闭。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        expected = ON_STATES[devtype] if is_on else HVACMode.OFF
        seed_type = TYPE_OFF if is_on else TYPE_ON
        await _push_entity_update(hass, device, "P1", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, "P1", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": "bad", "val": 1},
            {"type": True, "val": 1},
            {"type": None, "val": 1},
            {"val": 1},
        ],
        ids=["string-type", "bool-type", "none-type", "missing-type"],
    )
    async def test_w2_invalid_type_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """W2 逐实体信号 P1 的 type 不是 int（字符串、bool、None）或缺 type →
        unknown，实体保持可用，不当作关闭。

        先推送 type 0x80 使状态为 off。〔推论〕开关机只信任 int 的 type。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _push_entity_update(hass, device, "P1", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_w3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """W3 全局刷新：hub 整表替换，P1 改为 {type 0x81, val 1} → 当前模式；再
        改回 {type 0x80, val 0} → off。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p58 type%2==1 表示打开。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"P1": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == ON_STATES[devtype]
        assert device["data"]["P1"]["type"] == TYPE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"P1": {"type": TYPE_OFF, "val": 0}})
        )

        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_w4_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
    ):
        """W4 经 climate.turn_on：下发恰一条单命令 (P1, 0x81, 1)，val 为 int，成功后
        状态从 off 变为当前模式。

        〔基线〕p58 打开空调下发 type=0x81,val=1。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == ON_STATES[devtype]

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_w5_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
    ):
        """W5 经 climate.turn_off：下发恰一条单命令 (P1, 0x80, 0)，val 为 int，成功后
        状态为 off。

        先推送 type 0x81 使状态为开机。〔基线〕p58 关闭空调下发 type=0x80,val=0。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == ON_STATES[devtype]

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, device, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        ("service", "start_type"),
        [(SERVICE_TURN_ON, TYPE_OFF), (SERVICE_TURN_OFF, TYPE_ON)],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_w6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
        service: str,
        start_type: int,
    ):
        """W6 下发返回非 0：turn_on（初始 off）与 turn_off（先推送 type 0x81 为开机）
        都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert (before.state == HVACMode.OFF) is (start_type == TYPE_OFF)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_w7_unsupported_services_rejected(
        self,
        hass: HomeAssistant,
        board_device: dict[str, Any],
        valve_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """W7 SL_CP_VL 的 set_hvac_mode(cool) 抛 ServiceValidationError，set_fan_mode 抛
        ServiceNotSupported；SL_UACCB 的 set_preset_mode 抛 ServiceNotSupported；都不
        下发命令。

        〔基线〕p58-59 SL_CP_VL 没有制冷与风速，p58 SL_UACCB 的模式全部是标准模式。
        """
        valve_id = _climate_id(hass, valve_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, valve_id, hvac_mode=HVACMode.COOL.value
            )
        with pytest.raises(ServiceNotSupported):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, valve_id, fan_mode="low")
        with pytest.raises(ServiceNotSupported):
            await _climate_call(
                hass,
                SERVICE_SET_PRESET_MODE,
                _climate_id(hass, board_device),
                preset_mode="eco",
            )

        mock_client.async_send_single_command.assert_not_called()


# ============================================================================
# === SL_UACCB climate：P2 模式、P3 目标温度、P4 风速 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestBoardClimate:
    """P2 模式、P4 风速 type 0xCE，P3 目标温度 type 0x88；下发时 type 保持原样。"""

    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            (1, HVACMode.AUTO),
            (2, HVACMode.FAN_ONLY),
            (3, HVACMode.COOL),
            (4, HVACMode.HEAT),
            (5, HVACMode.DRY),
            (0, STATE_UNKNOWN),
            (6, STATE_UNKNOWN),
        ],
        ids=["auto", "fan-only", "cool", "heat", "dry", "val-0", "val-6"],
    )
    async def test_m1_mode_decodes_pdf_codes(
        self, hass: HomeAssistant, board_device: dict[str, Any], code: int, expected: str
    ):
        """M1 开机时按 P2 的 val 解析模式，没有定义的值为 unknown。〔基线〕p58 P2。"""
        entity_id = _climate_id(hass, board_device)
        await _push_entity_update(hass, board_device, "P1", {"type": TYPE_ON, "val": 1})

        await _push_entity_update(
            hass, board_device, "P2", {"type": TYPE_SET_CONFIG, "val": code}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("val", "expected"),
        [
            (0, "low"),
            (29, "low"),
            (30, "medium"),
            (64, "medium"),
            (65, "high"),
            (100, "high"),
        ],
        ids=str,
    )
    async def test_f1_fan_decodes_ranges(
        self, hass: HomeAssistant, board_device: dict[str, Any], val: int, expected: str
    ):
        """F1 P4 的区间：小于 30 低档（含 0）、小于 65 中档、大于等于 65 高档。
        〔基线〕p58 P4。"""
        await _push_entity_update(
            hass, board_device, "P4", {"type": TYPE_SET_CONFIG, "val": val}
        )

        assert _attr(hass, _climate_id(hass, board_device), "fan_mode") == expected

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": TYPE_SET_TEMP, "val": 255}, 25.5),
            ({"type": TYPE_SET_TEMP, "val": 255, "v": 25.6}, 25.6),
        ],
        ids=["val-only", "v-first"],
    )
    async def test_t1_target_temperature_reads_v_or_val(
        self,
        hass: HomeAssistant,
        board_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 P3 有 v 取 v，没有 v 时 val 除以 10。〔基线〕p58 P3。"""
        await _push_entity_update(hass, board_device, "P3", io_data)

        assert _attr(hass, _climate_id(hass, board_device), "temperature") == expected

    @pytest.mark.parametrize(
        ("service", "data", "io_key", "val", "pdf_type", "attribute", "expected"),
        [
            (
                SERVICE_SET_FAN_MODE,
                {"fan_mode": "low"},
                "P4",
                15,
                TYPE_SET_CONFIG,
                "fan_mode",
                "low",
            ),
            (
                SERVICE_SET_FAN_MODE,
                {"fan_mode": "high"},
                "P4",
                75,
                TYPE_SET_CONFIG,
                "fan_mode",
                "high",
            ),
            (
                SERVICE_SET_TEMPERATURE,
                {ATTR_TEMPERATURE: 25.0},
                "P3",
                250,
                TYPE_SET_TEMP,
                "temperature",
                25.0,
            ),
        ],
        ids=["fan-low", "fan-high", "temperature"],
    )
    @pytest.mark.parametrize(
        "reported", [TYPE_CURRENT, None], ids=["reported-type", "type-unknown"]
    )
    async def test_c1_fan_and_temperature_commands(
        self,
        hass: HomeAssistant,
        board_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
        io_key: str,
        val: int,
        pdf_type: int,
        attribute: str,
        expected: Any,
        reported: int | None,
    ):
        """C1 设风速、设温各下发恰一条命令：type 为当前上报值，未知时用 p58 写明的
        0xCE、0x88；不开机。

        〔基线〕p58 下发命令的时候 type 保持原样；风速 15、45、75；温度乘 10。
        """
        entity_id = _climate_id(hass, board_device)
        io_data = {"val": 45} if reported is None else {"type": reported, "val": 45}
        await _push_entity_update(hass, board_device, io_key, io_data)

        await _climate_call(hass, service, entity_id, **data)

        cmd_type = pdf_type if reported is None else reported
        _assert_commands(mock_client, board_device, [(io_key, cmd_type, val)])
        assert _attr(hass, entity_id, attribute) == expected
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("mode", "code"),
        [
            (HVACMode.AUTO, 1),
            (HVACMode.FAN_ONLY, 2),
            (HVACMode.COOL, 3),
            (HVACMode.HEAT, 4),
            (HVACMode.DRY, 5),
        ],
        ids=["auto", "fan-only", "cool", "heat", "dry"],
    )
    async def test_c2_set_hvac_mode_powers_on_then_sends_mode(
        self,
        hass: HomeAssistant,
        board_device: dict[str, Any],
        mock_client: AsyncMock,
        mode: HVACMode,
        code: int,
    ):
        """C2 set_hvac_mode：先下发 (P1, 0x81, 1)，再下发 (P2, 当前 type, 模式码)。

        〔基线〕p58 P1、P2 下发命令描述。
        """
        entity_id = _climate_id(hass, board_device)
        await _push_entity_update(
            hass, board_device, "P2", {"type": TYPE_CURRENT, "val": 3}
        )

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
        )

        _assert_commands(
            mock_client,
            board_device,
            [("P1", TYPE_ON, 1), ("P2", TYPE_CURRENT, code)],
        )
        assert _state(hass, entity_id).state == mode

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.HEAT.value}),
            (SERVICE_SET_FAN_MODE, {"fan_mode": "high"}),
            (SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: 25.0}),
        ],
        ids=["hvac-mode", "fan-mode", "temperature"],
    )
    async def test_c3_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        board_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """C3 下发返回非 0：抛 command_failed，状态与属性保持原值。〔配置〕"""
        entity_id = _climate_id(hass, board_device)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_CP_VL climate：P1 模式与儿童锁、P3 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestValveClimate:
    """P1 的 val：bit2-1 为模式（0 手动、1 节能、2 自动），bit0 为儿童锁。"""

    @staticmethod
    async def _push_p1(hass, device, io_type: int, val: int) -> None:
        await _push_entity_update(hass, device, "P1", {"type": io_type, "val": val})

    @pytest.mark.parametrize("lock", [0, 1], ids=["unlocked", "locked"])
    @pytest.mark.parametrize(
        ("mode_bits", "state", "preset"),
        [
            (0, HVACMode.HEAT, "manual"),
            (1, HVACMode.HEAT, "eco"),
            (2, HVACMode.AUTO, None),
            (3, STATE_UNKNOWN, None),
        ],
        ids=["manual", "eco", "auto", "undefined"],
    )
    async def test_m1_mode_and_lock_decode(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        mode_bits: int,
        state: str,
        preset: str | None,
        lock: int,
    ):
        """M1 开机时 0 → heat 加 manual，1 → heat 加 eco，2 → auto，3 没有定义 →
        unknown；儿童锁只看 bit0。〔基线〕表 2-19-1；映射〔配置〕。"""
        entity_id = _climate_id(hass, valve_device)
        lock_id = _entity_id(hass, SWITCH_DOMAIN, valve_device, "P1_child_lock")

        await self._push_p1(hass, valve_device, TYPE_ON, (mode_bits << 1) | lock)

        assert _state(hass, entity_id).state == state
        assert _attr(hass, entity_id, "preset_mode") == preset
        assert _state(hass, lock_id).state == (STATE_ON if lock else STATE_OFF)

    @pytest.mark.parametrize(
        ("start", "service", "data", "expected"),
        [
            (0b001, SERVICE_SET_HVAC_MODE, {"hvac_mode": "auto"}, 0b101),
            (0b101, SERVICE_SET_HVAC_MODE, {"hvac_mode": "heat"}, 0b001),
            (0b011, SERVICE_SET_HVAC_MODE, {"hvac_mode": "heat"}, 0b011),
            (0b001, SERVICE_SET_PRESET_MODE, {"preset_mode": "eco"}, 0b011),
            (0b101, SERVICE_SET_PRESET_MODE, {"preset_mode": "manual"}, 0b001),
        ],
        ids=[
            "manual-to-auto",
            "auto-to-heat",
            "eco-stays-eco",
            "manual-to-eco",
            "auto-to-manual",
        ],
    )
    async def test_c1_mode_write_when_on_sends_one_command(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        mock_client: AsyncMock,
        start: int,
        service: str,
        data: dict[str, Any],
        expected: int,
    ):
        """C1 已开机时改模式只下发一条 (P1, 当前 type, 只改 bit2-1 的 val)，儿童锁位
        保留；节能时选 heat 保持节能。

        〔基线〕p58 如果需要修改 val 的配置，type 保持当前值，val 等于要配置的值。
        """
        await self._push_p1(hass, valve_device, TYPE_CURRENT, start)

        await _climate_call(hass, service, _climate_id(hass, valve_device), **data)

        _assert_commands(mock_client, valve_device, [("P1", TYPE_CURRENT, expected)])

    async def test_c2_mode_write_when_off(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C2 关机时改预设只下发一条且仍为关机；选 auto 先开机，第二条命令的 type 最低
        位为 1，不会把设备重新关掉。

        〔基线〕表 2-19-1 type 最低位代表系统的开机状态。
        """
        entity_id = _climate_id(hass, valve_device)
        await self._push_p1(hass, valve_device, 0xD6, 0b001)

        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode="eco"
        )
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
        )

        _assert_commands(
            mock_client,
            valve_device,
            [("P1", 0xD6, 0b011), ("P1", TYPE_ON, 1), ("P1", 0xD7, 0b101)],
        )
        assert _state(hass, entity_id).state == HVACMode.AUTO

    async def test_c3_child_lock_keeps_mode_bits(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C3 儿童锁开关下发 (P1, 当前 type, 只改 bit0 的 val)。〔基线〕表 2-19-1。"""
        lock_id = _entity_id(hass, SWITCH_DOMAIN, valve_device, "P1_child_lock")
        await self._push_p1(hass, valve_device, TYPE_CURRENT, 0b010)

        for service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
            await hass.services.async_call(
                SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: lock_id}, blocking=True
            )

        _assert_commands(
            mock_client,
            valve_device,
            [("P1", TYPE_CURRENT, 0b011), ("P1", TYPE_CURRENT, 0b010)],
        )
        assert _state(hass, lock_id).state == STATE_OFF
        assert _attr(hass, _climate_id(hass, valve_device), "preset_mode") == "eco"

    async def test_t1_set_temperature_uses_current_type(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T1 设温下发 (P3, 当前 type, 温度乘 10)，不用 0x88。

        〔基线〕p58 P3 type 保持原样，PDF 没有给出数值。
        """
        entity_id = _climate_id(hass, valve_device)
        await _push_entity_update(
            hass, valve_device, "P3", {"type": TYPE_CURRENT, "val": 200, "v": 20.0}
        )

        await _climate_call(
            hass, SERVICE_SET_TEMPERATURE, entity_id, **{ATTR_TEMPERATURE: 21.3}
        )

        _assert_commands(mock_client, valve_device, [("P3", TYPE_CURRENT, 213)])
        assert _attr(hass, entity_id, "temperature") == 21.3

    @pytest.mark.parametrize(
        ("io_key", "service", "data"),
        [
            ("P1", SERVICE_SET_HVAC_MODE, {"hvac_mode": "auto"}),
            ("P1", SERVICE_SET_PRESET_MODE, {"preset_mode": "eco"}),
            ("P3", SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: 21.0}),
        ],
        ids=["hvac-mode", "preset-mode", "temperature"],
    )
    @pytest.mark.parametrize("known_type", [False, True], ids=["unknown-type", "failed"])
    async def test_e1_not_sent_or_failed_keeps_state(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        mock_client: AsyncMock,
        io_key: str,
        service: str,
        data: dict[str, Any],
        known_type: bool,
    ):
        """E1 当前 type 未知时抛 io_state_unknown 且一条都不发；命令返回非 0 时抛
        command_failed；状态都不变。

        〔基线〕p58 type 保持当前值，PDF 没有给出数值，不能猜。
        """
        entity_id = _climate_id(hass, valve_device)
        io_data = {"val": 0, "v": 0}
        if known_type:
            io_data["type"] = TYPE_CURRENT
            mock_client.async_send_single_command.return_value = 1
        await _push_entity_update(hass, valve_device, io_key, io_data)
        before = _state(hass, entity_id)

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == (
            "command_failed" if known_type else "io_state_unknown"
        )
        assert mock_client.async_send_single_command.await_count == int(known_type)
        assert _state(hass, entity_id) == before


# ============================================================================
# === 带实际值 v 的温度 sensor：SL_UACCB P6、SL_CP_VL P4 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestTemperatureSensors:
    """当前温度：有 v 取 v，缺 v 时 val 除以 10（p58、p59），无效数据未知（p86）。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "factory"), TEMPERATURE_SENSORS, ids=TEMPERATURE_IDS
    )
    @pytest.mark.parametrize(
        ("io_data", "expected"), TEMPERATURE_PUSH_CASES, ids=TEMPERATURE_PUSH_IDS
    )
    async def test_t1_entity_update_values(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
        expected: float | None,
    ):
        """T1 逐实体信号：有 v 取 v（27.5 → 27.5）；缺 v 时 type 0x08、val 245 → 24.5，
        val 0xFFF6 按 16 位有符号数 → -1.0，type 0x1E 为无效数据 → unknown（p86）。

        工厂值为 23.0 与 20.5，推送值均不同。〔基线〕p58 P6、p59 P4 v 为实际温度值，
        val 为原始温度值（实际值乘 10）；〔附录〕3.5.1。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        assert _float_state(hass, entity_id) == factory

        await _push_entity_update(hass, device, io_key, io_data)

        if expected is None:
            assert _state(hass, entity_id).state == STATE_UNKNOWN
        else:
            assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        ("devtype", "io_key", "factory"), TEMPERATURE_SENSORS, ids=TEMPERATURE_IDS
    )
    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_t2_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
    ):
        """T2 逐实体信号推送 {} 或 val 为非数值字符串 → unknown，实体保持可用，
        不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(
            hass, device, io_key, {"type": 0x08, "val": 275, "v": 27.5}
        )
        assert _float_state(hass, entity_id) != factory

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("devtype", "io_key", "factory"), TEMPERATURE_SENSORS, ids=TEMPERATURE_IDS
    )
    async def test_t3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        factory: float,
    ):
        """T3 全局刷新：hub 整表替换，先 {v 31.5} → 31.5；再去掉 v → 按 val 换算得
        29.5；去掉该 IO → unknown（不是 unavailable）；换回原表 → 回到工厂值。

        〔附录〕3.5.1；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {io_key: {"type": 0x08, "val": 315, "v": 31.5}}),
        )
        assert _float_state(hass, entity_id) == 31.5
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"type": 0x08, "val": 295}})
        )
        assert _float_state(hass, entity_id) == 29.5
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(devtype, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, entity_id) == factory


# ============================================================================
# === SL_CP_VL P5：告警（sensor 与 binary_sensor 共用） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestValveAlarm:
    """P5：val 按位表示告警；sensor.P5 原样显示 val，binary_sensor.P5 在 val 大于 0
    时为 on。"""

    @pytest.mark.parametrize("val", ALARM_CASES, ids=ALARM_IDS)
    async def test_p1_one_push_updates_sensor_and_binary_sensor(
        self, hass: HomeAssistant, valve_device: dict[str, Any], val: int
    ):
        """P1 对 P5 的一次逐实体推送 {val}：6 个告警位各自置位以及全部置位（0x3F），
        sensor.P5 原样显示 str(val)，binary_sensor.P5 为 on，且六个分项属性逐位对应。

        工厂值为 "0" 与 off。〔基线〕p59 P5 bit0 高温保护、bit1 低温保护、bit2 内置探头
        故障、bit3 外置探头故障、bit4 低电量、bit5 设备掉线；两个实体订阅同一个逐实体
        信号〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P5")
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")
        assert _state(hass, sensor_id).state == "0"
        assert _state(hass, binary_id).state == STATE_OFF

        await _push_entity_update(hass, valve_device, "P5", {"val": val})

        assert _state(hass, sensor_id).state == str(val)
        assert _state(hass, binary_id).state == STATE_ON
        for bit, name in enumerate(ALARM_ATTRIBUTES):
            assert _attr(hass, binary_id, name) is bool(val & (1 << bit))

    async def test_p2_zero_push_clears_both_entities(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """P2 对 P5 先推送 val 4（bit2，int_sensor）再推送 val 0：sensor.P5 为 "0"，
        binary_sensor.P5 为 off，0 不是缺值。

        〔基线〕p59 P5 val 为 0 表示没有告警位置位。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P5")
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")
        await _push_entity_update(hass, valve_device, "P5", {"val": 4})
        assert _state(hass, sensor_id).state == "4"
        assert _state(hass, binary_id).state == STATE_ON

        await _push_entity_update(hass, valve_device, "P5", {"val": 0})

        assert _state(hass, sensor_id).state == "0"
        assert _state(hass, binary_id).state == STATE_OFF

    async def test_p3_empty_push_is_unknown_for_both_and_stays_available(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """P3 对 P5 推送 {}：sensor.P5 与 binary_sensor.P5 都为 unknown，保持可用，
        不当作 0。

        先推送 val 4 使两个实体都有值。〔推论〕无 val 不伪造为 0。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P5")
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")
        await _push_entity_update(hass, valve_device, "P5", {"val": 4})
        assert _state(hass, binary_id).state == STATE_ON

        await _push_entity_update(hass, valve_device, "P5", {})

        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _state(hass, binary_id).state == STATE_UNKNOWN

    async def test_p4_non_numeric_val_sensor_shows_raw_binary_is_unknown(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """P4 对 P5 推送 {val: "bad"}：binary_sensor.P5 为 unknown（无法转成整数），
        非数值 sensor.P5 原样显示 "bad"。

        先推送 val 4 使 binary_sensor 为 on。〔推论〕sensor 无设备类与单位，不做数值
        过滤；binary_sensor 不把非数值当作告警。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P5")
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")
        await _push_entity_update(hass, valve_device, "P5", {"val": 4})
        assert _state(hass, binary_id).state == STATE_ON

        await _push_entity_update(hass, valve_device, "P5", {"val": "bad"})

        assert _state(hass, sensor_id).state == "bad"
        assert _state(hass, binary_id).state == STATE_UNKNOWN

    async def test_p5_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        valve_device: dict[str, Any],
    ):
        """P5 全局刷新：hub 整表替换，P5 改为 val 0x3F → sensor "63"、binary_sensor
        on；去掉 P5 → 两者都为 unknown（不是 unavailable）；换回原表 → 回到 "0" 与
        off。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p59 P5；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P5")
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(VALVE, {"P5": {"val": 0x3F}})
        )
        assert _state(hass, sensor_id).state == "63"
        assert _state(hass, binary_id).state == STATE_ON
        assert valve_device["data"]["P5"]["val"] == 0
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(VALVE, ("P5",))
        )
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _state(hass, binary_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, sensor_id).state == "0"
        assert _state(hass, binary_id).state == STATE_OFF

    async def test_p6_type_0x1e_idle_and_alarm(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """P6 P5 以 type=0x1E（30）上报：val 0 → sensor "0"、off、各位为假；val 4 →
        "4"、on、内置探头故障为真；没有 val → 两者 unknown、各位为 None。

        〔配置〕实机行为；〔基线〕p59 bit2 为内置探头故障。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P5")
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, valve_device, "P5")
        bit_names = (
            "high_temp_protection",
            "low_temp_protection",
            "internal_sensor_fault",
            "external_sensor_fault",
            "low_battery",
            "device_offline",
        )
        await _push_entity_update(hass, valve_device, "P5", {"val": 4})
        assert _state(hass, binary_id).state == STATE_ON

        await _push_entity_update(hass, valve_device, "P5", {"type": 30, "val": 0})

        state = _state(hass, binary_id)
        assert state.state == STATE_OFF
        assert all(state.attributes[name] is False for name in bit_names)
        assert _state(hass, sensor_id).state == "0"

        await _push_entity_update(hass, valve_device, "P5", {"type": 30, "val": 4})

        state = _state(hass, binary_id)
        assert state.state == STATE_ON
        assert state.attributes["internal_sensor_fault"] is True
        assert _state(hass, sensor_id).state == "4"

        await _push_entity_update(hass, valve_device, "P5", {"type": 30})

        state = _state(hass, binary_id)
        assert state.state == STATE_UNKNOWN
        assert all(state.attributes[name] is None for name in bit_names)
        assert _state(hass, sensor_id).state == STATE_UNKNOWN


# ============================================================================
# === SL_CP_VL P6：电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestValveBattery:
    """P6：val 为原始电压值，v 为剩余电量百分比（0 至 100）；本集成取 v。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 2850, "v": 60}, 60.0),
            ({"type": 0x08, "val": 2700, "v": 0}, 0.0),
            ({"type": 0x08, "val": 4200, "v": 100}, 100.0),
        ],
        ids=["v-60", "v-0", "v-100"],
    )
    async def test_b1_entity_update_reads_v_not_raw_voltage(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """B1 逐实体信号 P6 {type, val 为原始电压, v 为百分比}：状态取 v（60 → 60.0、
        0 → 0.0、100 → 100.0），不是原始电压 val；v 为 0 也算存在。

        工厂值为 85.0，推送值均不同。〔基线〕p59 P6 val 为原始电压值，v 为剩余电量
        百分比，范围 [0, 100]；〔附录〕3.5.1：有 v 取 v（0 也算存在）。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P6")
        assert _float_state(hass, entity_id) == 85.0

        await _push_entity_update(hass, valve_device, "P6", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_b2_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        valve_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """B2 逐实体信号推送 {} 或 val 为非数值字符串 → unknown，实体保持可用，
        不当作 0。

        先推送一个有效电量使状态为数值。〔推论〕无效值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P6")
        await _push_entity_update(
            hass, valve_device, "P6", {"type": 0x08, "val": 2850, "v": 60}
        )
        assert _float_state(hass, entity_id) == 60.0

        await _push_entity_update(hass, valve_device, "P6", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_b3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        valve_device: dict[str, Any],
    ):
        """B3 全局刷新：hub 整表替换，P6 改为 {val 2850, v 60} → 60.0；去掉 P6 →
        unknown（不是 unavailable）；换回原表 → 回到 85.0。装载时交给 hub 的设备
        列表（夹具对象）不变。

        〔基线〕p59 P6；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, valve_device, "P6")

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(VALVE, {"P6": {"type": 0x08, "val": 2850, "v": 60}}),
        )
        assert _float_state(hass, entity_id) == 60.0
        assert valve_device["data"]["P6"]["v"] == 85
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(VALVE, ("P6",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, entity_id) == 85.0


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
        """A1 缺设备：hub 整表替换去掉该设备 → 该设备的全部实体 unavailable。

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
    async def test_a2_push_while_missing_only_the_pushed_io(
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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新；SL_CP_VL
        的 P5 一次推送同时恢复 sensor 与 binary_sensor 两个实体，climate 随它用到的
        任一 IO 恢复，其余实体仍为 unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, devtype)
        entity_ids = {
            (other_domain, other_key): _entity_id(
                hass, other_domain, device, other_key
            )
            for other_domain, other_key in SPEC_ENTITIES[devtype]
        }
        entity_id = entity_ids[(domain, io_key)]
        restored = {
            other_id
            for (_, other_key), other_id in entity_ids.items()
            if push_io in _entity_ios(devtype, other_key)
        }
        others = [
            other_id for other_id in entity_ids.values() if other_id not in restored
        ]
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
        带新值的表 → 全部实体可用且取刷新后的值。装载时的设备列表（夹具对象）不变。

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
        """A4 设备仍在表中但 data 为空字典 → 全部实体 unknown（不是 unavailable）；
        换回原表后全局刷新 → 回到工厂状态。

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
