"""
规格基线 2.9.3、2.9.4 温控器逐 IO 测试（SL_CP_DN、SL_CP_AIR）。

依据：规格基线 PDF v2.32 p55（2.9.3 SL_CP_DN 表）、p56（表 2-17-1 的 P5 与位定义）、
p57（2.9.4 SL_CP_AIR 表与表 2-18-1）、附录 3.1（p81 名称）、附录 3.5.1（p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B10 命名工厂（经 setup_integration_thermostats_2_9 装载 8 个型号各一台，
  本文件取 2.9.3 与 2.9.4 的 2 个型号，共 8 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 目标温度越界由 HA 服务层拦截，夹取直调实体的 async_set_temperature；下发断言
  mock_client 的 async_send_single_command；
- 〔基线〕SL_CP_DN 的 P1 的 type 最低位为开关，val 的 bit31 为模式（0 手动、1 自动）；
  〔配置〕手动映射为 heat；写模式时保留 val 的其余位；
- 〔基线〕SL_CP_AIR 的 P1 的 type 最低位为开关，val 的 bit13-14 为模式（0 制冷、1 制热、
  2 通风），bit15-16 为风速（0 自动、1 至 3 为 1 至 3 档）；〔配置〕通风映射为
  fan_only，模式 3 没有映射，状态为 unknown；
- 〔配置〕SL_CP_DN 的室内温度 P4 与 SL_CP_AIR 的室内温度 P5 同时是 sensor 和 climate
  当前温度的来源，两者订阅同一个逐实体信号，一次推送同时更新两个实体；
- 〔基线〕p55 与 p57 目标温度的 PDF 精度写作 0.5，本集成按 0.1 的步长与 val 除以
  10 处理，目标温度范围 SL_CP_DN 为 5 至 40，SL_CP_AIR 为 10 至 35〔配置〕。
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
    ATTR_TEMPERATURE,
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
# === 规格基线 2.9.3、2.9.4 参数表 ===
# ============================================================================

FLOOR = "SL_CP_DN"
COIL = "SL_CP_AIR"
DEVTYPES = [FLOOR, COIL]
DEVTYPE_IDS = ["sl-cp-dn", "sl-cp-air"]

# 规格基线下发命令字面值。〔基线〕p55、p57 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# 修改 val 配置时 type 保持当前值，下发 0xCE〔配置〕。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_CONFIG = 0xCE

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    FLOOR: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P2"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P5"),
    ),
    COIL: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P2"),
        (SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P5"),
    ),
}

# sensor (devtype, IO 键, 设备类, 单位, 状态类)。〔基线〕p55 P4、P5 与 p57 P3、P5；设备
# 类、单位与状态类〔配置〕：SL_CP_AIR 的 P3 是风速状态，没有设备类、单位与状态类。
SENSOR_META = [
    (FLOOR, "P4", "temperature", "°C", "measurement"),
    (FLOOR, "P5", "temperature", "°C", "measurement"),
    (COIL, "P3", None, None, None),
    (COIL, "P5", "temperature", "°C", "measurement"),
]
SENSOR_META_IDS = ["floor-p4", "floor-p5", "coil-p3", "coil-p5"]

# SL_CP_DN P1：bit31 为模式。〔基线〕表 2-17-1 bit31 0 为手动、1 为自动；工厂低位为 0x05。
FLOOR_AUTO_VAL = (1 << 31) | 0x05
FLOOR_HEAT_VAL = 0x05
# (val, 期望状态)；自动期望先推送制热，制热期望从工厂的自动直接变化。
FLOOR_MODE_CASES = [
    (FLOOR_HEAT_VAL, HVACMode.HEAT),
    (0x00, HVACMode.HEAT),
    (FLOOR_AUTO_VAL, HVACMode.AUTO),
    (1 << 31, HVACMode.AUTO),
]
FLOOR_MODE_IDS = ["bit31-0-low-5", "bit31-0-low-0", "bit31-1-low-5", "bit31-1-low-0"]

# SL_CP_AIR P1：bit13-14 为模式，bit15-16 为风速，低位 0x03 原样保留。〔基线〕表 2-18-1；
# 〔配置〕通风为 fan_only，模式 3 没有映射。
COIL_MODES = {
    0: HVACMode.COOL,
    1: HVACMode.HEAT,
    2: HVACMode.FAN_ONLY,
    3: STATE_UNKNOWN,
}
COIL_FANS = {0: "auto", 1: "low", 2: "medium", 3: "high"}
# 4 种模式乘 4 档风速，去掉工厂值（制热、低速）共 15 种。
COIL_COMBO_CASES = [
    (mode, fan) for mode in range(4) for fan in range(4) if (mode, fan) != (1, 1)
]
COIL_COMBO_IDS = [f"mode{mode}-fan{fan}" for mode, fan in COIL_COMBO_CASES]
COIL_REFRESH_COMBOS = [(0, 0), (2, 3), (3, 2)]
COIL_REFRESH_IDS = ["mode0-fan0", "mode2-fan3", "mode3-fan2"]

# 同时是 climate 当前温度来源的 sensor IO。〔配置〕SL_CP_DN 为 P4，SL_CP_AIR 为 P5。
SHARED_CURRENT_IO = {FLOOR: "P4", COIL: "P5"}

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
    (FLOOR, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (FLOOR, BINARY_SENSOR_DOMAIN, "P2"): (
        "P2",
        {"type": TYPE_OFF, "val": 0},
        STATE_OFF,
    ),
    (FLOOR, SENSOR_DOMAIN, "P4"): (
        "P4",
        {"type": 0x08, "val": 199, "v": 19.9},
        19.9,
    ),
    (FLOOR, SENSOR_DOMAIN, "P5"): ("P5", {"type": 0x08, "val": 270}, 27.0),
    (COIL, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (COIL, BINARY_SENSOR_DOMAIN, "P2"): ("P2", {"type": TYPE_OFF, "val": 0}, STATE_OFF),
    (COIL, SENSOR_DOMAIN, "P3"): ("P3", {"val": 2}, "2"),
    (COIL, SENSOR_DOMAIN, "P5"): ("P5", {"type": 0x08, "val": 186}, 18.6),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    FLOOR: {
        "P1": {"type": TYPE_ON, "val": FLOOR_HEAT_VAL},
        "P2": {"type": TYPE_OFF, "val": 0},
        "P4": {"type": 0x08, "val": 199},
        "P5": {"type": 0x08, "val": 270},
    },
    COIL: {
        "P1": {"type": TYPE_ON, "val": (2 << 15) | 0x03},
        "P2": {"type": TYPE_OFF, "val": 0},
        "P3": {"val": 2},
        "P5": {"type": 0x08, "val": 186},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (FLOOR, CLIMATE_DOMAIN, None): HVACMode.HEAT,
    (FLOOR, BINARY_SENSOR_DOMAIN, "P2"): STATE_OFF,
    (FLOOR, SENSOR_DOMAIN, "P4"): 19.9,
    (FLOOR, SENSOR_DOMAIN, "P5"): 27.0,
    (COIL, CLIMATE_DOMAIN, None): HVACMode.COOL,
    (COIL, BINARY_SENSOR_DOMAIN, "P2"): STATE_OFF,
    (COIL, SENSOR_DOMAIN, "P3"): "2",
    (COIL, SENSOR_DOMAIN, "P5"): 18.6,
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


def _coil_val(mode_bits: int, fan_bits: int) -> int:
    """SL_CP_AIR P1 的 val：bit15-16 为风速，bit13-14 为模式，低位 0x03 原样保留。"""
    return (fan_bits << 15) | (mode_bits << 13) | 0x03


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """浮点期望按数值比较（状态字符串可能为 19.9 或 19.90），其余按字符串比较。"""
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
def floor_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_CP_DN 设备。"""
    return _find_device(devices, FLOOR)


@pytest.fixture
def coil_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_CP_AIR 设备。"""
    return _find_device(devices, COIL)


# ============================================================================
# === 设备层：实体集合、model、climate 与 sensor 属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestDeviceLevel:
    """SL_CP_DN、SL_CP_AIR 各一台：实体注册表集合、设备注册表条目、实体属性。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：每台 4 个实体。SL_CP_DN 为 climate、
        binary_sensor P2、sensor P4、P5；SL_CP_AIR 为 climate、binary_sensor P2、
        sensor P3、P5，不多不少。

        〔基线〕p55、p57 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)
        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }

        assert _registry_entities(hass, device) == expected
        assert len(expected) == 4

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

    async def test_g3_floor_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, floor_device: dict[str, Any]
    ):
        """G3 SL_CP_DN climate：hvac_modes 为 off、heat、auto，没有风速，温度范围 5
        至 40，特性为开关机加目标温度；初始：工厂 P1 的 bit31 为 1、P3 的 v 为 23.5、
        P4 的 v 为 21.5 → auto、目标 23.5、当前 21.5。

        〔基线〕表 2-17-1 bit31 模式、p55 P3、P4 的 v；hvac_modes 顺序、温度范围与
        特性〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == expected_modes
        assert entity.entity_description.fan_modes == ()
        assert "fan_modes" not in state.attributes
        assert (entity.min_temp, entity.max_temp) == (5.0, 40.0)
        assert entity.supported_features == features
        assert state.state == HVACMode.AUTO
        assert state.attributes["temperature"] == 23.5
        assert state.attributes["current_temperature"] == 21.5
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert state.attributes["min_temp"] == 5.0
        assert state.attributes["max_temp"] == 40.0
        assert state.attributes["supported_features"] == features

    async def test_g4_coil_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, coil_device: dict[str, Any]
    ):
        """G4 SL_CP_AIR climate：hvac_modes 为 off、cool、heat、fan_only，fan_modes
        为 auto、low、medium、high，温度范围 10 至 35，特性为开关机加风速加目标温度；
        初始：工厂 P1 为开、模式 1、风速 1，P4 的 v 为 25.0，P5 的 v 为 22.5 → heat、
        low、目标 25.0、当前 22.5。

        〔基线〕表 2-18-1 bit13-14 与 bit15-16、p57 P4、P5 的 v；hvac_modes 顺序、
        温度范围与特性〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = [
            HVACMode.OFF,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.FAN_ONLY,
        ]
        expected_fans = ["auto", "low", "medium", "high"]
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == expected_modes
        assert list(entity.fan_modes) == expected_fans
        assert (entity.min_temp, entity.max_temp) == (10.0, 35.0)
        assert entity.supported_features == features
        assert state.state == HVACMode.HEAT
        assert state.attributes["fan_mode"] == "low"
        assert state.attributes["temperature"] == 25.0
        assert state.attributes["current_temperature"] == 22.5
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert list(state.attributes["fan_modes"]) == expected_fans
        assert state.attributes["min_temp"] == 10.0
        assert state.attributes["max_temp"] == 35.0
        assert state.attributes["supported_features"] == features

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g5_binary_sensor_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G5 binary_sensor P2：key P2、device_class opening、处理器
        type_bit_0_switch；初始：工厂 type 0x81 → on。

        〔基线〕p55 P2 继电器开关与 p57 P2 阀门状态均按 type 最低位表示开关；设备类与
        处理器〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P2")
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description
        state = _state(hass, entity_id)

        assert description.key == "P2"
        assert description.device_class == "opening"
        assert description.ios["P2"].processor_type == "type_bit_0_switch"
        assert state.state == STATE_ON
        assert state.attributes.get("device_class") == "opening"

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "state_class"),
        SENSOR_META,
        ids=SENSOR_META_IDS,
    )
    async def test_g6_sensor_description_and_metadata(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str | None,
        unit: str | None,
        state_class: str | None,
    ):
        """G6 sensor 实体描述与状态属性：key 为 IO 键、device_class、单位、
        state_class；SL_CP_AIR 的 P3 为风速状态，三项均为空。

        〔基线〕p55 P4、P5 与 p57 P5 的单位为摄氏度；设备类、单位与状态类〔配置〕。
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


# ============================================================================
# === SL_CP_DN climate：P1 开关与模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFloorPower:
    """P1：type 最低位为开关，val 的 bit31 为模式（0 手动、1 自动）。"""

    @pytest.mark.parametrize(("val", "expected"), FLOOR_MODE_CASES, ids=FLOOR_MODE_IDS)
    async def test_p1_entity_update_decodes_bit31(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        val: int,
        expected: str,
    ):
        """P1 逐实体信号 P1 {type 0x81, val}：bit31 为 0 → heat，bit31 为 1 → auto，
        低位不影响解析。

        自动期望先推送制热；制热期望从工厂的自动直接变化。〔基线〕表 2-17-1 bit31
        0 为手动、1 为自动；手动映射为 heat〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)
        if expected == HVACMode.AUTO:
            await _push_entity_update(
                hass, floor_device, "P1", {"type": TYPE_ON, "val": FLOOR_HEAT_VAL}
            )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_ON, "val": val}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("val", "expected"), FLOOR_MODE_CASES, ids=FLOOR_MODE_IDS)
    async def test_p2_global_refresh_decodes_bit31(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        floor_device: dict[str, Any],
        val: int,
        expected: str,
    ):
        """P2 全局刷新：hub 整表替换，自动期望先刷成制热，再刷成目标 val → 按 bit31
        解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕表 2-17-1 bit31。
        """
        entity_id = _climate_id(hass, floor_device)
        if expected == HVACMode.AUTO:
            await _global_refresh_with_replaced_table(
                hass,
                entry,
                _set_ios(FLOOR, {"P1": {"type": TYPE_ON, "val": FLOOR_HEAT_VAL}}),
            )
        assert _state(hass, entity_id).state != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P1": {"type": TYPE_ON, "val": val}})
        )

        assert _state(hass, entity_id).state == expected
        assert floor_device["data"]["P1"]["val"] == FLOOR_AUTO_VAL

    async def test_p3_power_type_decides_off_and_unknown(
        self, hass: HomeAssistant, floor_device: dict[str, Any]
    ):
        """P3 逐实体信号 P1：type 为偶数 → off（与 val 无关）；缺 type 或 type 非
        int（字符串、bool）→ unknown，实体保持可用。

        〔基线〕p55 type 最低位表示开机状态；非 int 的 type〔推论〕。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _state(hass, entity_id).state == HVACMode.AUTO

        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_OFF, "val": FLOOR_AUTO_VAL}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF

        for bad_io in (
            {"val": FLOOR_AUTO_VAL},
            {"type": "bad", "val": FLOOR_AUTO_VAL},
            {"type": True, "val": FLOOR_AUTO_VAL},
        ):
            await _push_entity_update(
                hass, floor_device, "P1", {"type": TYPE_OFF, "val": 0}
            )
            assert _state(hass, entity_id).state == HVACMode.OFF
            await _push_entity_update(hass, floor_device, "P1", bad_io)
            assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_p4_set_hvac_mode_heat_preserves_low_bits(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P4 经 climate.set_hvac_mode(heat)：先下发开机 (P1, 0x81, 1)，再下发
        (P1, 0xCE, 0x05)（bit31 清零，低位 0x05 原样保留），成功后状态为 heat。

        〔基线〕p55 修改 val 配置时 type 保持当前值，val 等于要配置的值；保留其余位
        〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _state(hass, entity_id).state == HVACMode.AUTO

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
        )

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_ON, 1), ("P1", TYPE_SET_CONFIG, 0x05)],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_p5_set_hvac_mode_auto_sets_bit31(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P5 经 climate.set_hvac_mode(auto)：从 heat 切回时先下发 (P1, 0x81, 1)，
        再下发 (P1, 0xCE, bit31 置位且低位 0x05 原样保留)，成功后状态为 auto。

        先推送 heat 使状态变化可见。〔基线〕表 2-17-1 bit31 为 1 表示自动。
        """
        entity_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P1", {"type": TYPE_ON, "val": FLOOR_HEAT_VAL}
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
        )

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_ON, 1), ("P1", TYPE_SET_CONFIG, FLOOR_AUTO_VAL)],
        )
        assert _state(hass, entity_id).state == HVACMode.AUTO

    async def test_p6_turn_off_then_turn_on(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P6 经 climate.turn_off 下发 (P1, 0x80, 0) → off；再 turn_on 下发
        (P1, 0x81, 1) → 按保留的 val 回到 auto。

        〔基线〕p55 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, floor_device)

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client,
            floor_device,
            [("P1", TYPE_OFF, 0), ("P1", TYPE_ON, 1)],
        )
        assert _state(hass, entity_id).state == HVACMode.AUTO

    async def test_p7_unsupported_cool_and_fan_mode_rejected(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P7 climate.set_hvac_mode(cool) 抛 ServiceValidationError（hvac_modes 只有
        off、heat、auto）；climate.set_fan_mode 抛 ServiceNotSupported（没有风速
        特性）；都不下发命令，状态保持 auto。

        〔基线〕表 2-17-1 的模式只有手动与自动，p55 没有风速。
        """
        entity_id = _climate_id(hass, floor_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.COOL.value
            )
        with pytest.raises(ServiceNotSupported):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="low")

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.AUTO

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.HEAT.value}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["set-hvac-mode", "turn-off"],
    )
    async def test_p8_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """P8 下发返回非 0：set_hvac_mode(heat) 与 turn_off 都抛 command_failed，
        状态与属性保持原值（auto）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, floor_device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.AUTO
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_CP_DN climate：P3 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFloorTarget:
    """P3：目标温度，val 除以 10 为实际值，v 为实际值；范围 5 至 40。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": TYPE_SET_CONFIG, "val": 255, "v": 25.5}, 25.5),
            ({"type": TYPE_SET_CONFIG, "val": 260}, 26.0),
            ({"type": TYPE_SET_CONFIG, "val": 260, "v": 25.5}, 25.5),
        ],
        ids=["with-v", "val-only", "v-wins-over-val"],
    )
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 P3：有 v 取 v（v 与 val 不一致时以 v 为准）；缺 v 时 val
        除以 10（260 → 26.0）。

        工厂值为 23.5，推送值均不同。〔基线〕p55 val 为原始温度值，真实温度为原始值
        除以 10，v 为实际值。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _attr(hass, entity_id, "temperature") == 23.5

        await _push_entity_update(hass, floor_device, "P3", io_data)

        assert _attr(hass, entity_id, "temperature") == expected

    async def test_t2_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, floor_device: dict[str, Any]
    ):
        """T2 全局刷新：hub 整表替换，P3 带 v 取 v；去掉 v 后按 val 除以 10。装载时
        交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p55 v 与 val 的关系。
        """
        entity_id = _climate_id(hass, floor_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                FLOOR, {"P3": {"type": TYPE_SET_CONFIG, "val": 255, "v": 25.5}}
            ),
        )
        assert _attr(hass, entity_id, "temperature") == 25.5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FLOOR, {"P3": {"type": TYPE_SET_CONFIG, "val": 260}}),
        )
        assert _attr(hass, entity_id, "temperature") == 26.0
        assert floor_device["data"]["P3"]["v"] == 23.5

    async def test_t3_missing_io_is_none_and_stays_available(
        self, hass: HomeAssistant, entry: ConfigEntry, floor_device: dict[str, Any]
    ):
        """T3 缺 IO：设备仍在表中但数据里没有 P3 → 目标温度为 None，实体保持可用
        （状态仍为 auto）。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_id = _climate_id(hass, floor_device)
        assert _attr(hass, entity_id, "temperature") == 23.5

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P3",))
        )

        assert _attr(hass, entity_id, "temperature") is None
        assert _state(hass, entity_id).state == HVACMode.AUTO

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(25.5, 255), (5.0, 50), (40.0, 400)],
        ids=["25-5", "min-5", "max-40"],
    )
    async def test_t4_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """T4 经 climate.set_temperature：下发恰一条单命令 (P3, 0xCE, 实际值乘 10)，
        val 为 int，成功后目标温度为设定值。

        〔基线〕p55 修改 val 时 type 保持当前值，val 为原始温度值；范围 5 至 40
        〔配置〕。
        """
        entity_id = _climate_id(hass, floor_device)

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, floor_device, [("P3", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "temperature") == temperature

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(2.0, 50, 5.0), (45.0, 400, 40.0)],
        ids=["below-min", "above-max"],
    )
    async def test_t5_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """T5 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：2.0 夹到
        5.0 下发 50，45.0 夹到 40.0 下发 400，目标温度为夹取后的值。

        〔配置〕温度范围 5 至 40，越界值夹取。
        """
        entity_id = _climate_id(hass, floor_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, floor_device, [("P3", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    async def test_t6_set_temperature_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T6 set_temperature(25.5) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（目标 23.5）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, floor_device)
        before = _state(hass, entity_id)
        assert before.attributes["temperature"] == 23.5
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 25.5},
                blocking=True,
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_CP_DN binary_sensor P2、sensor P4（与 climate 共用）、sensor P5 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFloorRelayAndSensors:
    """P2 继电器开关（type 最低位）、P4 室内温度（同时是 climate 当前温度）、P5 底板
    温度。"""

    @pytest.mark.parametrize(
        ("io_type", "expected"),
        [(TYPE_OFF, STATE_OFF), (TYPE_ON, STATE_ON)],
        ids=["type-0x80-off", "type-0x81-on"],
    )
    async def test_r1_relay_entity_update_follows_type(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_type: int,
        expected: str,
    ):
        """R1 逐实体信号 P2：type 0x80 → off，type 0x81 → on，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p55 P2
        type%2==1 表示打开，type%2==0 表示关闭。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, floor_device, "P2")
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, floor_device, "P2", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, floor_device, "P2", {"type": io_type, "val": 1}
        )

        assert _state(hass, entity_id).state == expected

    async def test_r2_relay_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        floor_device: dict[str, Any],
    ):
        """R2 全局刷新：P2 改为 type 0x80 → off；去掉 P2 → unknown（不是
        unavailable）；换回原表 → 回到 on。装载时交给 hub 的设备列表不变。

        〔基线〕p55 type%2==0 表示关闭；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, floor_device, "P2")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P2": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P2",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 199, "v": 19.9}, 19.9),
            ({"type": 0x08, "val": 186}, 18.6),
        ],
        ids=["with-v", "val-only"],
    )
    async def test_s1_p4_push_updates_sensor_and_climate_current(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """S1 对 P4 的一次逐实体推送同时更新 sensor.P4（val 除以 10）与 climate 的
        当前温度（有 v 取 v，缺 v 取 val 除以 10）。

        工厂值为 21.5，推送值均不同。〔配置〕两个实体订阅同一个逐实体信号；〔基线〕p55
        P4 val 为原始温度值，v 为实际值。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P4")
        climate_id = _climate_id(hass, floor_device)
        assert _float_state(hass, sensor_id) == 21.5
        assert _attr(hass, climate_id, "current_temperature") == 21.5

        await _push_entity_update(hass, floor_device, "P4", io_data)

        assert _float_state(hass, sensor_id) == expected
        assert _attr(hass, climate_id, "current_temperature") == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s2_p4_invalid_push_is_unknown_and_none(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """S2 对 P4 推送 {} 或 val 为非数值字符串：sensor.P4 为 unknown 且保持可用，
        climate 的当前温度为 None 且状态不变，不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P4")
        climate_id = _climate_id(hass, floor_device)
        await _push_entity_update(
            hass, floor_device, "P4", {"type": 0x08, "val": 199, "v": 19.9}
        )
        assert _float_state(hass, sensor_id) == 19.9

        await _push_entity_update(hass, floor_device, "P4", io_data)

        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        assert _state(hass, climate_id).state == HVACMode.AUTO

    async def test_s3_p4_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        floor_device: dict[str, Any],
    ):
        """S3 全局刷新：P4 改为 val 199 → sensor 与 climate 当前温度同为 19.9；去掉
        P4 → sensor 为 unknown、当前温度为 None；换回原表 → 回到 21.5。

        〔基线〕p55 P4；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P4")
        climate_id = _climate_id(hass, floor_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P4": {"type": 0x08, "val": 199}})
        )
        assert _float_state(hass, sensor_id) == 19.9
        assert _attr(hass, climate_id, "current_temperature") == 19.9
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P4",))
        )
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, sensor_id) == 21.5
        assert _attr(hass, climate_id, "current_temperature") == 21.5

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 270, "v": 27.0}, 27.0),
            ({"type": 0x08, "val": 0}, 0.0),
            ({"type": 0x08, "val": -25}, -2.5),
        ],
        ids=["val-270", "val-0", "val-negative"],
    )
    async def test_s4_p5_entity_update_values(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """S4 sensor.P5（底板温度）逐实体信号：val 除以 10（270 → 27.0，0 → 0.0，
        -25 → -2.5）。0 不是缺值。

        工厂值为 24.5，推送值均不同。〔基线〕p56 表 2-17-1 的 P5 val 除以 10。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P5")
        assert _float_state(hass, entity_id) == 24.5

        await _push_entity_update(hass, floor_device, "P5", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s5_p5_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        floor_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """S5 sensor.P5 推送 {} 或 val 为非数值字符串 → unknown，实体保持可用。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P5")
        await _push_entity_update(
            hass, floor_device, "P5", {"type": 0x08, "val": 270}
        )
        assert _float_state(hass, entity_id) == 27.0

        await _push_entity_update(hass, floor_device, "P5", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_s6_p5_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        floor_device: dict[str, Any],
    ):
        """S6 全局刷新：P5 改为 val 270 → 27.0；去掉 P5 → unknown（不是
        unavailable）；换回原表 → 回到 24.5。

        〔基线〕p56 P5；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, floor_device, "P5")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FLOOR, {"P5": {"type": 0x08, "val": 270}})
        )
        assert _float_state(hass, entity_id) == 27.0
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FLOOR, ("P5",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, entity_id) == 24.5


# ============================================================================
# === SL_CP_AIR climate：P1 开关、模式与风速 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestCoilPower:
    """P1：type 最低位为开关，val 的 bit13-14 为模式，bit15-16 为风速。"""

    @pytest.mark.parametrize(
        ("mode_bits", "fan_bits"), COIL_COMBO_CASES, ids=COIL_COMBO_IDS
    )
    async def test_p1_entity_update_decodes_mode_and_fan(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mode_bits: int,
        fan_bits: int,
    ):
        """P1 逐实体信号 P1 {type 0x81, val}：模式 0 → cool、1 → heat、2 →
        fan_only、3 → unknown；风速 0 → auto、1 → low、2 → medium、3 → high；
        低位 0x03 不影响解析。共 15 种组合（不含工厂的制热加低速）。

        〔基线〕表 2-18-1 bit13-14 模式、bit15-16 风速；通风映射为 fan_only〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)

        await _push_entity_update(
            hass,
            coil_device,
            "P1",
            {"type": TYPE_ON, "val": _coil_val(mode_bits, fan_bits)},
        )

        assert _state(hass, entity_id).state == COIL_MODES[mode_bits]
        assert _attr(hass, entity_id, "fan_mode") == COIL_FANS[fan_bits]

    @pytest.mark.parametrize(
        ("mode_bits", "fan_bits"), COIL_REFRESH_COMBOS, ids=COIL_REFRESH_IDS
    )
    async def test_p2_global_refresh_decodes_mode_and_fan(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coil_device: dict[str, Any],
        mode_bits: int,
        fan_bits: int,
    ):
        """P2 全局刷新：hub 整表替换，P1 的模式与风速组合 → 按位段解析。装载时交给
        hub 的设备列表（夹具对象）不变（仍为制热加低速）。

        〔基线〕表 2-18-1。
        """
        entity_id = _climate_id(hass, coil_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                COIL,
                {"P1": {"type": TYPE_ON, "val": _coil_val(mode_bits, fan_bits)}},
            ),
        )

        assert _state(hass, entity_id).state == COIL_MODES[mode_bits]
        assert _attr(hass, entity_id, "fan_mode") == COIL_FANS[fan_bits]
        assert coil_device["data"]["P1"]["val"] == _coil_val(1, 1)

    async def test_p3_power_type_decides_off_and_unknown(
        self, hass: HomeAssistant, coil_device: dict[str, Any]
    ):
        """P3 逐实体信号 P1：type 为偶数 → off（风速仍按 val 解析为 low）；缺 type
        或 type 非 int（字符串、bool）→ unknown，实体保持可用。

        〔基线〕p57 type 最低位表示开机状态；非 int 的 type〔推论〕。
        """
        entity_id = _climate_id(hass, coil_device)
        factory_val = _coil_val(1, 1)
        assert _state(hass, entity_id).state == HVACMode.HEAT

        await _push_entity_update(
            hass, coil_device, "P1", {"type": TYPE_OFF, "val": factory_val}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF
        assert _attr(hass, entity_id, "fan_mode") == "low"

        for bad_io in (
            {"val": factory_val},
            {"type": "bad", "val": factory_val},
            {"type": True, "val": factory_val},
        ):
            await _push_entity_update(
                hass, coil_device, "P1", {"type": TYPE_OFF, "val": 0}
            )
            assert _state(hass, entity_id).state == HVACMode.OFF
            await _push_entity_update(hass, coil_device, "P1", bad_io)
            assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("hvac_mode", "mode_bits", "seed_bits"),
        [
            (HVACMode.COOL, 0, 2),
            (HVACMode.HEAT, 1, 0),
            (HVACMode.FAN_ONLY, 2, 0),
        ],
        ids=["cool", "heat", "fan-only"],
    )
    async def test_p4_set_hvac_mode_preserves_fan_and_low_bits(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        hvac_mode: HVACMode,
        mode_bits: int,
        seed_bits: int,
    ):
        """P4 经 climate.set_hvac_mode：先下发开机 (P1, 0x81, 1)，再下发 (P1, 0xCE,
        新模式位段，风速位段与低位 0x03 原样保留)，成功后状态为目标模式、风速仍为
        low。

        先推送另一个模式使状态变化可见。〔基线〕p57 修改 val 配置时 type 保持当前值，
        val 等于要配置的值；保留其余位〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, "P1", {"type": TYPE_ON, "val": _coil_val(seed_bits, 1)}
        )
        assert _state(hass, entity_id).state == COIL_MODES[seed_bits]

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=hvac_mode.value
        )

        _assert_commands(
            mock_client,
            coil_device,
            [("P1", TYPE_ON, 1), ("P1", TYPE_SET_CONFIG, _coil_val(mode_bits, 1))],
        )
        assert _state(hass, entity_id).state == hvac_mode
        assert _attr(hass, entity_id, "fan_mode") == "low"

    @pytest.mark.parametrize(
        ("fan_mode", "fan_bits", "seed_bits"),
        [("auto", 0, 2), ("low", 1, 2), ("medium", 2, 0), ("high", 3, 0)],
        ids=["auto", "low", "medium", "high"],
    )
    async def test_p5_set_fan_mode_preserves_mode_and_low_bits(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        fan_mode: str,
        fan_bits: int,
        seed_bits: int,
    ):
        """P5 经 climate.set_fan_mode：下发恰一条单命令 (P1, 0xCE, 新风速位段，模式
        位段与低位 0x03 原样保留)，成功后 fan_mode 为目标档位、状态仍为 heat，不下发
        开机命令。

        先推送另一档风速使状态变化可见。〔基线〕p57 bit15-16 风速 0 自动、1 至 3 为
        1 至 3 档；保留其余位〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, "P1", {"type": TYPE_ON, "val": _coil_val(1, seed_bits)}
        )
        assert _attr(hass, entity_id, "fan_mode") == COIL_FANS[seed_bits]

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(
            mock_client,
            coil_device,
            [("P1", TYPE_SET_CONFIG, _coil_val(1, fan_bits))],
        )
        assert _attr(hass, entity_id, "fan_mode") == fan_mode
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_p6_turn_off_then_turn_on(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P6 经 climate.turn_off 下发 (P1, 0x80, 0) → off；再 turn_on 下发
        (P1, 0x81, 1) → 按保留的 val 回到 heat。

        〔基线〕p57 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, coil_device)

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client,
            coil_device,
            [("P1", TYPE_OFF, 0), ("P1", TYPE_ON, 1)],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_p7_unsupported_auto_mode_rejected(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P7 climate.set_hvac_mode(auto)：SL_CP_AIR 的 hvac_modes 只有 off、cool、
        heat、fan_only → 抛 ServiceValidationError，不下发命令，状态保持 heat。

        〔基线〕表 2-18-1 的模式只有制冷、制热、通风。
        """
        entity_id = _climate_id(hass, coil_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.AUTO.value
            )

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.HEAT

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.COOL.value}),
            (SERVICE_SET_FAN_MODE, {"fan_mode": "high"}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["set-hvac-mode", "set-fan-mode", "turn-off"],
    )
    async def test_p8_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """P8 下发返回非 0：set_hvac_mode(cool)、set_fan_mode(high) 与 turn_off 都抛
        command_failed，状态与属性保持原值（heat、low）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, coil_device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.HEAT
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_CP_AIR climate：P4 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestCoilTarget:
    """P4：目标温度，val 除以 10 为实际值，v 为实际值；范围 10 至 35。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": TYPE_SET_CONFIG, "val": 225, "v": 22.5}, 22.5),
            ({"type": TYPE_SET_CONFIG, "val": 260}, 26.0),
            ({"type": TYPE_SET_CONFIG, "val": 260, "v": 22.5}, 22.5),
        ],
        ids=["with-v", "val-only", "v-wins-over-val"],
    )
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 P4：有 v 取 v（v 与 val 不一致时以 v 为准）；缺 v 时 val
        除以 10（260 → 26.0）。

        工厂值为 25.0，推送值均不同。〔基线〕p57 val 为原始温度值，真实温度为原始值
        除以 10，v 为实际值。
        """
        entity_id = _climate_id(hass, coil_device)
        assert _attr(hass, entity_id, "temperature") == 25.0

        await _push_entity_update(hass, coil_device, "P4", io_data)

        assert _attr(hass, entity_id, "temperature") == expected

    async def test_t2_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, coil_device: dict[str, Any]
    ):
        """T2 全局刷新：hub 整表替换，P4 带 v 取 v；去掉 v 后按 val 除以 10；去掉
        P4 → 目标温度为 None 且实体保持可用。装载时交给 hub 的设备列表不变。

        〔基线〕p57 v 与 val 的关系；缺 IO 为未知〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(COIL, {"P4": {"type": TYPE_SET_CONFIG, "val": 225, "v": 22.5}}),
        )
        assert _attr(hass, entity_id, "temperature") == 22.5
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(COIL, {"P4": {"type": TYPE_SET_CONFIG, "val": 260}}),
        )
        assert _attr(hass, entity_id, "temperature") == 26.0
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P4",))
        )

        assert _attr(hass, entity_id, "temperature") is None
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert coil_device["data"]["P4"]["v"] == 25.0

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(22.5, 225), (10.0, 100), (35.0, 350)],
        ids=["22-5", "min-10", "max-35"],
    )
    async def test_t3_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """T3 经 climate.set_temperature：下发恰一条单命令 (P4, 0xCE, 实际值乘 10)，
        val 为 int，成功后目标温度为设定值。

        〔基线〕p57 修改 val 时 type 保持当前值，val 为原始温度值；范围 10 至 35
        〔配置〕。
        """
        entity_id = _climate_id(hass, coil_device)

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, coil_device, [("P4", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "temperature") == temperature

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(5.0, 100, 10.0), (40.0, 350, 35.0)],
        ids=["below-min", "above-max"],
    )
    async def test_t4_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """T4 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：5.0 夹到
        10.0 下发 100，40.0 夹到 35.0 下发 350，目标温度为夹取后的值。

        〔配置〕温度范围 10 至 35，越界值夹取。
        """
        entity_id = _climate_id(hass, coil_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, coil_device, [("P4", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    async def test_t5_set_temperature_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T5 set_temperature(22.5) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（目标 25.0）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, coil_device)
        before = _state(hass, entity_id)
        assert before.attributes["temperature"] == 25.0
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 22.5},
                blocking=True,
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === SL_CP_AIR binary_sensor P2、sensor P3、sensor P5（与 climate 共用） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestCoilValveAndSensors:
    """P2 阀门状态（type 0x80 关、0x81 开）、P3 风速状态、P5 室内温度（同时是 climate
    当前温度）。"""

    @pytest.mark.parametrize(
        ("io_type", "expected"),
        [(TYPE_OFF, STATE_OFF), (TYPE_ON, STATE_ON)],
        ids=["type-0x80-off", "type-0x81-on"],
    )
    async def test_v1_valve_entity_update_follows_type(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_type: int,
        expected: str,
    ):
        """V1 逐实体信号 P2：type 0x80 → off（阀门关），type 0x81 → on（阀门开）。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p57 P2
        type 0x80 阀门关、0x81 阀门开。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, coil_device, "P2")
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, coil_device, "P2", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, coil_device, "P2", {"type": io_type, "val": 0}
        )

        assert _state(hass, entity_id).state == expected

    async def test_v2_valve_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        coil_device: dict[str, Any],
    ):
        """V2 全局刷新：P2 改为 type 0x80 → off；去掉 P2 → unknown（不是
        unavailable）；换回原表 → 回到 on。装载时交给 hub 的设备列表不变。

        〔基线〕p57 P2；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, coil_device, "P2")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(COIL, {"P2": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P2",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize("val", [0, 2, 3, 1], ids=["auto", "medium", "high", "low"])
    async def test_f1_fan_status_entity_update_shows_raw_value(
        self, hass: HomeAssistant, coil_device: dict[str, Any], val: int
    ):
        """F1 sensor.P3（风速状态）逐实体信号 {val}：0、1、2、3 原样显示为字符串
        （0 自动、1 低速、2 中速、3 高速），不经数值过滤。

        先推送另一个值（目标为 2 时推送 3，其余推送 2），确保每条用例都观察到一次
        变化。〔基线〕p57 P3 val 0 自动、1 低速、2 中速、3 高速；无设备类〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P3")
        seed = 3 if val == 2 else 2
        await _push_entity_update(hass, coil_device, "P3", {"val": seed})
        assert _state(hass, entity_id).state == str(seed)

        await _push_entity_update(hass, coil_device, "P3", {"val": val})

        assert _state(hass, entity_id).state == str(val)

    async def test_f2_fan_status_initial_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        coil_device: dict[str, Any],
    ):
        """F2 sensor.P3：初始值为工厂 val 1 → "1"；全局刷新 val 3 → "3"；去掉 P3 →
        unknown（不是 unavailable）；换回原表 → 回到 "1"。

        〔基线〕p57 P3；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P3")
        assert _state(hass, entity_id).state == "1"

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(COIL, {"P3": {"val": 3}})
        )
        assert _state(hass, entity_id).state == "3"
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P3",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == "1"

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x08, "val": 199, "v": 19.9}, 19.9),
            ({"type": 0x08, "val": 186}, 18.6),
        ],
        ids=["with-v", "val-only"],
    )
    async def test_s1_p5_push_updates_sensor_and_climate_current(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """S1 对 P5 的一次逐实体推送同时更新 sensor.P5（val 除以 10）与 climate 的
        当前温度（有 v 取 v，缺 v 取 val 除以 10）。

        工厂值为 22.5，推送值均不同。〔配置〕两个实体订阅同一个逐实体信号；〔基线〕p57
        P5 val 除以 10，v 为实际值。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P5")
        climate_id = _climate_id(hass, coil_device)
        assert _float_state(hass, sensor_id) == 22.5
        assert _attr(hass, climate_id, "current_temperature") == 22.5

        await _push_entity_update(hass, coil_device, "P5", io_data)

        assert _float_state(hass, sensor_id) == expected
        assert _attr(hass, climate_id, "current_temperature") == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s2_p5_invalid_push_is_unknown_and_none(
        self,
        hass: HomeAssistant,
        coil_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """S2 对 P5 推送 {} 或 val 为非数值字符串：sensor.P5 为 unknown 且保持可用，
        climate 的当前温度为 None 且状态不变，不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P5")
        climate_id = _climate_id(hass, coil_device)
        await _push_entity_update(
            hass, coil_device, "P5", {"type": 0x08, "val": 199, "v": 19.9}
        )
        assert _float_state(hass, sensor_id) == 19.9

        await _push_entity_update(hass, coil_device, "P5", io_data)

        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        assert _state(hass, climate_id).state == HVACMode.HEAT

    async def test_s3_p5_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        coil_device: dict[str, Any],
    ):
        """S3 全局刷新：P5 改为 val 199 → sensor 与 climate 当前温度同为 19.9；去掉
        P5 → sensor 为 unknown、当前温度为 None；换回原表 → 回到 22.5。

        〔基线〕p57 P5；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, coil_device, "P5")
        climate_id = _climate_id(hass, coil_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(COIL, {"P5": {"type": 0x08, "val": 199}})
        )
        assert _float_state(hass, sensor_id) == 19.9
        assert _attr(hass, climate_id, "current_temperature") == 19.9
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(COIL, ("P5",))
        )
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, sensor_id) == 22.5
        assert _attr(hass, climate_id, "current_temperature") == 22.5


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
        """A1 缺设备：hub 整表替换去掉该设备 → 该设备的 4 个实体全部 unavailable。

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
    async def test_a2_push_restores_only_the_pushed_entity(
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
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新；对共用 IO
        的实体（P5）一次推送恢复 sensor 与 climate 两个实体，其余实体仍为
        unavailable。

        〔配置〕_handle_push 先置可用再更新；climate 订阅其全部 IO 的信号。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        restored = {entity_id}
        if domain == SENSOR_DOMAIN and io_key == SHARED_CURRENT_IO[devtype]:
            restored.add(_climate_id(hass, device))
        others = [
            _entity_id(hass, other_domain, device, other_key)
            for other_domain, other_key in SPEC_ENTITIES[devtype]
        ]
        others = [other for other in others if other not in restored]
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
        带新值的表 → 4 个实体全部可用且取刷新后的值。装载时的设备列表不变。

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
        """A4 设备仍在表中但 data 为空字典 → 4 个实体全部 unknown（不是
        unavailable）；换回原表后全局刷新 → 回到工厂状态。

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
