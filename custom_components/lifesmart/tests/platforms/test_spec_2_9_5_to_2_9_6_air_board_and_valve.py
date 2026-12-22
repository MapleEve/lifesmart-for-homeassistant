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
  本文件取 2.9.5 与 2.9.6 的 2 个型号，共 7 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 下发断言 mock_client 的 async_send_single_command；
- 〔配置〕SL_UACCB 与 SL_CP_VL 的设备配置没有 climate_config，climate 实体只有开关机：
  hvac_modes 只有 off，特性只有 TURN_ON 与 TURN_OFF；P2（模式）、P3（目标温度）、P4（风速）
  与 SL_CP_VL 的 P3 不对外暴露，也没有对应实体；
- 〔推论〕没有 climate_config 时开机后没有模式 IO 可以解析，climate 状态为 unknown，
  实体保持可用；type 为偶数时状态为 off；
- 〔基线〕p59 SL_CP_VL 的 P5 为告警，val 的 bit0 高温保护、bit1 低温保护、bit2 内置
  探头故障、bit3 外置探头故障、bit4 低电量、bit5 设备掉线；〔配置〕P5 同时出 sensor
  （原样显示 val，没有设备类）与 binary_sensor（device_class problem，val 大于 0 为
  on），两者订阅同一个逐实体信号，一次推送同时更新两个实体；
- 〔基线〕p59 SL_CP_VL 的 P6 的 val 为原始电压值，v 为剩余电量百分比（0 至 100），本
  文件按 v 取值，初始 85.0 而不是原始电压 3000；
- 〔基线〕附录 3.5.1：带实际值 v 的 sensor 有 v 取 v（0 也算存在），缺 v 由 type、val
  换算，type 0x1E 为异常数据取 val，val 大于 0x7FFF 按 16 位有符号数处理。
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
from homeassistant.config_entries import ConfigEntry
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
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceNotSupported,
    ServiceValidationError,
)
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
# === 规格基线 2.9.5、2.9.6 参数表 ===
# ============================================================================

BOARD = "SL_UACCB"
VALVE = "SL_CP_VL"
DEVTYPES = [BOARD, VALVE]
DEVTYPE_IDS = ["sl-uaccb", "sl-cp-vl"]

# 规格基线下发命令字面值。〔基线〕p58 P1 打开 type=0x81,val=1，关闭 type=0x80,val=0。
TYPE_ON = 0x81
TYPE_OFF = 0x80

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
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
    ),
}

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
# 0x7FFF 按 16 位有符号数处理，type 0x1E 为异常数据取 val。
TEMPERATURE_PUSH_CASES = [
    ({"type": 0x08, "val": 275, "v": 27.5}, 27.5),
    ({"type": 0x08, "val": 245}, 24.5),
    ({"type": 0x08, "val": 0xFFF6}, -1.0),
    ({"type": 0x1E, "val": 20}, 20.0),
]
TEMPERATURE_PUSH_IDS = ["with-v", "type-0x08-val-245", "signed-negative", "type-0x1e"]

# 〔基线〕p59 SL_CP_VL P5 的 6 个告警位及全部置位。
ALARM_CASES = [1, 2, 4, 8, 16, 32, 0x3F]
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

# 缺设备后用来恢复可用的推送 (推送 IO 键, 推送值, 期望状态)。浮点期望按数值比较。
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
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    BOARD: {"P6": {"type": 0x08, "val": 245}},
    VALVE: {
        "P4": {"type": 0x08, "val": 215},
        "P5": {"val": 2},
        "P6": {"type": 0x08, "val": 2700, "v": 40},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (BOARD, CLIMATE_DOMAIN, None): HVACMode.OFF,
    (BOARD, SENSOR_DOMAIN, "P6"): 24.5,
    (VALVE, CLIMATE_DOMAIN, None): HVACMode.OFF,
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
        共 2 个；SL_CP_VL 为 climate、sensor P4、P5、P6、binary_sensor P5 共 5 个，
        不多不少（P2、P3、P4 与 SL_CP_VL 的 P3 没有实体）。

        〔基线〕p58-p59 IO idx 列；平台归属〔配置〕。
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

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g3_climate_is_power_only(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G3 climate 只有开关机：hvac_modes 恰为 [off]，特性恰为 TURN_ON 加
        TURN_OFF（没有风速、目标温度）；初始：工厂 P1 type 0x80 → off。

        〔基线〕p58 P1 只定义开关；没有 climate_config 时只保留开关机〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == [HVACMode.OFF]
        assert entity.entity_description.fan_modes == ()
        assert "fan_modes" not in state.attributes
        assert entity.supported_features == features
        assert state.state == HVACMode.OFF
        assert list(state.attributes["hvac_modes"]) == [HVACMode.OFF]
        assert state.attributes["supported_features"] == features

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
# === climate：两个型号的 P1 开关（只有开关机） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestPowerOnlyClimate:
    """P1：type 为奇数表示打开，为偶数表示关闭；没有模式 IO，打开后状态为 unknown。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        ("io_type", "val", "expected"),
        [
            (TYPE_ON, 1, STATE_UNKNOWN),
            (0x01, 0, STATE_UNKNOWN),
            (TYPE_OFF, 0, HVACMode.OFF),
            (0x00, 1, HVACMode.OFF),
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
        expected: str,
    ):
        """W1 逐实体信号 P1 {type, val}：type 为奇数 → unknown（没有 climate_config，
        开机后无模式可解析），type 为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p58
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val；unknown〔推论〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        seed_type = TYPE_ON if expected == HVACMode.OFF else TYPE_OFF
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
        """W3 全局刷新：hub 整表替换，P1 改为 {type 0x81, val 1} → unknown；再改回
        {type 0x80, val 0} → off。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p58 type%2==1 表示打开；unknown〔推论〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"P1": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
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
        状态从 off 变为 unknown（没有 climate_config，开机后无模式可解析）。

        〔基线〕p58 打开空调下发 type=0x81,val=1；unknown〔推论〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_UNKNOWN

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

        先推送 type 0x81 使状态为 unknown。〔基线〕p58 关闭空调下发 type=0x80,val=0。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, device, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, HVACMode.OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_UNKNOWN),
        ],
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
        start_state: str,
    ):
        """W6 下发返回非 0：turn_on（初始 off）与 turn_off（先推送 type 0x81 为
        unknown）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_w7_unsupported_services_rejected(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
    ):
        """W7 climate.set_hvac_mode(heat) 抛 ServiceValidationError（hvac_modes 只有
        off）；climate.set_fan_mode 与 climate.set_temperature 抛 ServiceNotSupported
        （没有风速与目标温度特性）；都不下发命令，状态保持 off。

        〔基线〕p58 的 P2、P3、P4 与 p58 的 SL_CP_VL P3 在设备配置里没有对外暴露
        〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _climate_id(hass, device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
            )
        with pytest.raises(ServiceNotSupported):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="low")
        with pytest.raises(ServiceNotSupported):
            await _climate_call(
                hass, SERVICE_SET_TEMPERATURE, entity_id, temperature=22.0
            )

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.OFF


# ============================================================================
# === 带实际值 v 的温度 sensor：SL_UACCB P6、SL_CP_VL P4 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestTemperatureSensors:
    """当前温度：有 v 取 v，缺 v 按附录 3.5.1 由 type、val 换算，换算不出取 val。"""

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
        expected: float,
    ):
        """T1 逐实体信号：有 v 取 v（27.5 → 27.5）；缺 v 时 type 0x08、val 245 → 24.5，
        val 0xFFF6 按 16 位有符号数 → -1.0，type 0x1E 为异常数据取 val 20 → 20.0。

        工厂值为 23.0 与 20.5，推送值均不同。〔基线〕p58 P6、p59 P4 v 为实际温度值，
        val 为原始温度值（实际值乘 10）；〔附录〕3.5.1。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        assert _float_state(hass, entity_id) == factory

        await _push_entity_update(hass, device, io_key, io_data)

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
        sensor.P5 原样显示 str(val)，binary_sensor.P5 为 on。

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

    async def test_p2_zero_push_clears_both_entities(
        self, hass: HomeAssistant, valve_device: dict[str, Any]
    ):
        """P2 对 P5 先推送 val 4（低温保护）再推送 val 0：sensor.P5 为 "0"，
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
    """缺设备 → 全部实体 unavailable，推送或刷新恢复；设备 data 为空 → unknown。"""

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
    async def test_a2_push_restores_only_the_pushed_io(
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
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新；SL_CP_VL
        的 P5 一次推送同时恢复 sensor 与 binary_sensor 两个实体，其余实体仍为
        unavailable。

        〔配置〕_handle_push 先置可用再更新。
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
            if other_key == io_key
        }
        others = [
            other_id for other_id in entity_ids.values() if other_id not in restored
        ]
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)

        _assert_state_matches(hass, entity_id, expected)
        for restored_id in restored:
            assert _state(hass, restored_id).state != STATE_UNAVAILABLE
        for other_id in others:
            assert _state(hass, other_id).state == STATE_UNAVAILABLE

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
