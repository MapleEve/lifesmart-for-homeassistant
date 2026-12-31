"""
规格基线 2.9.1、2.9.2 温控器逐 IO 测试（V_AIR_P、SL_TR_ACIPM）。

依据：规格基线 PDF v2.32 p54（2.9.1 V_AIR_P 表、2.9.2 SL_TR_ACIPM 的 P1）、p55
（SL_TR_ACIPM 的 P2 至 P6）、附录 3.1（p81 名称）、附录 3.5.1（p86-88 IO 实际值）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B10 命名工厂（经 setup_integration_thermostats_2_9 装载 8 个型号各一台，
  本文件取 2.9.1 与 2.9.2 的 2 个型号，共 6 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 每条推送或刷新用例先把状态推到与期望不同的值，再推期望值，保证观察到一次变化；
- climate 的下发走 HA 的 climate 服务；目标温度越界由 HA 服务层拦截，夹取直调实体
  的 async_set_temperature；下发断言 mock_client 的 async_send_single_command；
- 〔基线〕V_AIR_P 的 O 为开关（type 奇数打开、偶数关闭），MODE 的 type 为 0xCE，val
  为 1 自动、2 吹风、3 制冷、4 制热、5 除湿；F 的 val 小于 30 低档、小于 65 中档、
  大于等于 65 高档，下发 15、45、75；tT 下发 type 0x88、val 为目标温度乘 10；
- 〔基线〕p54 V_AIR_P 的 F：val 小于 30 为低档（含 0，规格没有停止档），大于等于 65
  一律按高档解析（风速档位里没有自动）；MODE、F、tT 下发时 type 保持原样；
- 〔配置〕V_AIR_P 的目标温度范围取 main 的 10 至 35（PDF 没有给出范围）；
- 〔基线〕SL_TR_ACIPM 的 P1 的 type 最低位为开关，val 的 bit13-14 为模式（1 自动、
  2 手动、3 定时），修改配置时 type 保持当前值；〔配置〕开机状态为 fan_only（与 main
  一致），工作模式放进 preset_mode；写模式时保留 val 的其余位；
- 〔基线〕SL_TR_ACIPM 的 P2 的 val 为 0 关闭、1 至 3 为 1 至 3 档，只有手动模式下设置
  有效；P3 为设置 VOC（RW），是数值实体，下发值为真实值乘 10；P4 为 VOC、P5 为 PM2.5、
  P6 为当前温度，均为只读；
- 〔推论〕PDF p55 的 PM2.5 单位写作 vg/m³，本集成用 HA 的标准写法，单位前缀为希腊
  字母 mu（U+03BC）。
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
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
# === 规格基线 2.9.1、2.9.2 参数表 ===
# ============================================================================

AIR = "V_AIR_P"
FRESH = "SL_TR_ACIPM"
DEVTYPES = [AIR, FRESH]
DEVTYPE_IDS = ["v-air-p", "sl-tr-acipm"]

# 规格基线下发命令字面值。〔基线〕p54 O 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# MODE 与 F 的 type 为 0xCE；tT 的 type 为 0x88；P1 配置值 type 保持当前值。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_CONFIG = 0xCE
TYPE_SET_TEMP = 0x88
# 推送用的当前 type，故意不同于 0xCE，用来验证「type 保持当前值」。〔配置〕
TYPE_P1_ON = 0xE1
TYPE_P1_OFF = 0xE0
TYPE_P2 = 0xA3

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_PRESET_MODE = "set_preset_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# PM2.5 单位用 HA 标准写法：希腊字母 mu（U+03BC）加 g/m³。
PM_UNIT = "μg/m³"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    AIR: ((CLIMATE_DOMAIN, None),),
    FRESH: (
        (CLIMATE_DOMAIN, None),
        (NUMBER_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P5"),
        (SENSOR_DOMAIN, "P6"),
    ),
}

# 〔基线〕p54 MODE：1 自动、2 吹风、3 制冷、4 制热、5 除湿。
MODE_CASES = [
    (1, HVACMode.AUTO),
    (2, HVACMode.FAN_ONLY),
    (3, HVACMode.COOL),
    (4, HVACMode.HEAT),
    (5, HVACMode.DRY),
]
MODE_IDS = ["auto", "fan-only", "cool", "heat", "dry"]
MODE_BY_CODE = dict(MODE_CASES)

# 〔基线〕p54 F：val 小于 30 低档（含 0，没有停止档）、小于 65 中档、大于等于 65 高档。
FAN_RANGE_CASES = [
    (0, "low"),
    (1, "low"),
    (15, "low"),
    (29, "low"),
    (30, "medium"),
    (45, "medium"),
    (64, "medium"),
    (65, "high"),
    (75, "high"),
    (99, "high"),
    (100, "high"),
    (101, "high"),
]
FAN_RANGE_IDS = [f"val-{val}" for val, _ in FAN_RANGE_CASES]
# 〔基线〕p54 F 下发：低档 val=15、中档 val=45、高档 val=75。
FAN_SET_CASES = [("low", 15), ("medium", 45), ("high", 75)]
FAN_SET_IDS = ["low", "medium", "high"]

# SL_TR_ACIPM P1 val 的低 4 位，用来验证写模式时保留其余位。〔配置〕
LOW_BITS = 0x0F
# 〔基线〕p54 P1 bit13-14：1 自动、2 手动、3 定时，0 没有定义；预设名〔配置〕。
ACIPM_PRESET_CASES = [(1, "auto"), (2, "manual"), (3, "timer"), (0, None)]
ACIPM_PRESET_IDS = ["auto", "manual", "timer", "zero-undefined"]
# 〔基线〕p55 P2：0 关闭、1 至 3 为 1 至 3 档。
ACIPM_FAN_CASES = [(1, "low"), (2, "medium"), (3, "high"), (0, "off")]
ACIPM_FAN_IDS = ["code-1", "code-2", "code-3", "code-0"]
ACIPM_FAN_SET_CASES = [("low", 1), ("medium", 2), ("high", 3), ("off", 0)]
ACIPM_FAN_SET_IDS = ["low", "medium", "high", "off"]

# SL_TR_ACIPM sensor (IO 键, 设备类, 单位)。〔基线〕p55 P4 至 P6；设备类与单位〔配置〕。
SENSOR_META = [
    ("P4", "volatile_organic_compounds_parts", "ppm"),
    ("P5", "pm25", PM_UNIT),
    ("P6", "temperature", "°C"),
]
SENSOR_IO_KEYS = [meta[0] for meta in SENSOR_META]
SENSOR_IDS = ["p4-voc", "p5-pm25", "p6-temperature"]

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

# 缺设备期间发送的推送 (推送 IO 键, 推送值, 期望状态)。sensor、number 期望为
# 数值。
AVAIL_PUSH: dict[tuple[str, str, str | None], tuple[str, dict[str, Any], Any]] = {
    (AIR, CLIMATE_DOMAIN, None): ("O", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (FRESH, CLIMATE_DOMAIN, None): (
        "P1",
        {"type": TYPE_OFF, "val": 0},
        HVACMode.OFF,
    ),
    (FRESH, NUMBER_DOMAIN, "P3"): ("P3", {"type": 0x88, "val": 55}, 5.5),
    (FRESH, SENSOR_DOMAIN, "P4"): ("P4", {"type": 0x08, "val": 125}, 12.5),
    (FRESH, SENSOR_DOMAIN, "P5"): ("P5", {"type": 0, "val": 10, "v": 88}, 88.0),
    (FRESH, SENSOR_DOMAIN, "P6"): ("P6", {"type": 0x08, "val": 198}, 19.8),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    AIR: {"MODE": {"type": TYPE_SET_CONFIG, "val": 4}},
    FRESH: {
        "P1": {"type": TYPE_ON, "val": 2 << 13},
        "P3": {"type": 0x88, "val": 80, "v": 8.0},
        "P4": {"type": 0x08, "val": 99},
        "P5": {"type": 0, "val": 10, "v": 11},
        "P6": {"type": 0x08, "val": 150},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (AIR, CLIMATE_DOMAIN, None): HVACMode.HEAT,
    (FRESH, CLIMATE_DOMAIN, None): HVACMode.FAN_ONLY,
    (FRESH, NUMBER_DOMAIN, "P3"): 8.0,
    (FRESH, SENSOR_DOMAIN, "P4"): 9.9,
    (FRESH, SENSOR_DOMAIN, "P5"): 11.0,
    (FRESH, SENSOR_DOMAIN, "P6"): 15.0,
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


def _p1(mode_bits: int, low_bits: int = LOW_BITS) -> int:
    """SL_TR_ACIPM P1 的 val：bit13-14 为模式，其余低位原样保留。"""
    return (mode_bits << 13) | low_bits


@pytest.fixture
def devices(mock_thermostat_devices_2_9: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 8 台设备（夹具对象）。"""
    return mock_thermostat_devices_2_9


@pytest.fixture
def entry(setup_integration_thermostats_2_9: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_thermostats_2_9


@pytest.fixture
def air_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 V_AIR_P 设备。"""
    return _find_device(devices, AIR)


@pytest.fixture
def fresh_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_TR_ACIPM 设备。"""
    return _find_device(devices, FRESH)


# ============================================================================
# === 设备层：实体集合、model、climate 属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestDeviceLevel:
    """V_AIR_P、SL_TR_ACIPM 各一台：实体注册表集合、设备注册表条目、climate 属性。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：V_AIR_P 为 1 个 climate；
        SL_TR_ACIPM 为 1 个 climate、number P3 加 sensor P4、P5、P6 共 5 个，不多不少。

        〔基线〕p54-p55 IO idx 列，P3（设置 VOC）为 RW；平台归属〔配置〕。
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

    async def test_g3_air_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, air_device: dict[str, Any]
    ):
        """G3 V_AIR_P climate：hvac_modes 为 off 加 PDF 5 个模式，fan_modes 为 low、
        medium、high，温度范围 10 至 35，特性为开关机加风速加目标温度；初始：工厂
        O 为开、MODE 为 3、F 为 45、tT 为 24.0、T 为 26.5 → cool、medium、24.0、26.5。

        〔基线〕p54 MODE 取值、F 档位、tT 与 T 的 v；hvac_modes 顺序、温度范围、
        特性〔配置〕。
        """
        entity_id = _climate_id(hass, air_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.DRY,
        ]
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == expected_modes
        assert list(entity.fan_modes) == ["low", "medium", "high"]
        assert (entity.min_temp, entity.max_temp) == (10.0, 35.0)
        assert entity.supported_features == features
        assert state.state == HVACMode.COOL
        assert state.attributes["fan_mode"] == "medium"
        assert state.attributes["temperature"] == 24.0
        assert state.attributes["current_temperature"] == 26.5
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert list(state.attributes["fan_modes"]) == ["low", "medium", "high"]
        assert state.attributes["min_temp"] == 10.0
        assert state.attributes["max_temp"] == 35.0
        assert state.attributes["supported_features"] == features

    async def test_g4_fresh_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, fresh_device: dict[str, Any]
    ):
        """G4 SL_TR_ACIPM climate：hvac_modes 为 off、fan_only（与 main 一致），
        preset_modes 为 auto、manual、timer，fan_modes 为 off、low、medium、high，特性为
        开关机加风速加预设（没有目标温度）；初始：工厂 P1 为开、bit13-14 为 1、P2 为 2
        → fan_only、预设 auto、medium。

        〔基线〕p54 P1 bit13-14 模式、p55 P2 档位（0 关闭）；映射方式与特性〔配置〕。
        """
        entity_id = _climate_id(hass, fresh_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
        )
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == [HVACMode.OFF, HVACMode.FAN_ONLY]
        assert list(entity.preset_modes) == ["auto", "manual", "timer"]
        assert list(entity.fan_modes) == ["off", "low", "medium", "high"]
        assert entity.supported_features == features
        assert state.state == HVACMode.FAN_ONLY
        assert state.attributes["preset_mode"] == "auto"
        assert state.attributes["fan_mode"] == "medium"
        assert state.attributes["supported_features"] == features


# ============================================================================
# === V_AIR_P O：开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAirPower:
    """O：type 为奇数表示打开，为偶数表示关闭，与 val 无关；打开后状态取 MODE。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"),
        [
            (TYPE_ON, 1, HVACMode.COOL),
            (0x01, 0, HVACMode.COOL),
            (TYPE_OFF, 0, HVACMode.OFF),
            (0x00, 1, HVACMode.OFF),
        ],
        ids=["type-0x81", "odd-val-0", "type-0x80", "even-val-1"],
    )
    async def test_o1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        io_type: int,
        val: int,
        expected: str,
    ):
        """O1 逐实体信号 O {type, val}：type 为奇数 → 按 MODE 解析（工厂 3 为 cool），
        type 为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p54
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val。
        """
        entity_id = _climate_id(hass, air_device)
        seed_type = TYPE_ON if expected == HVACMode.OFF else TYPE_OFF
        await _push_entity_update(hass, air_device, "O", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, air_device, "O", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": "bad", "val": 1},
            {"type": True, "val": 1},
            {"type": 1.0, "val": 1},
            {"type": None, "val": 1},
            {"val": 1},
        ],
        ids=["string-type", "bool-type", "float-type", "none-type", "missing-type"],
    )
    async def test_o2_invalid_type_is_unknown(
        self, hass: HomeAssistant, air_device: dict[str, Any], io_data: dict[str, Any]
    ):
        """O2 逐实体信号 O 的 type 不是 int（字符串、bool、浮点、None）或缺 type →
        unknown，实体保持可用，不当作关闭。

        〔推论〕开关机只信任 int 的 type；初始为 cool，推送后必须变化。
        """
        entity_id = _climate_id(hass, air_device)
        assert _state(hass, entity_id).state == HVACMode.COOL

        await _push_entity_update(hass, air_device, "O", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_o3_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, air_device: dict[str, Any]
    ):
        """O3 全局刷新：hub 整表替换，O 改为 {type 0x80, val 0} → off；再改回
        {type 0x81, val 1} → cool。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p54 type%2==0 表示关闭。
        """
        entity_id = _climate_id(hass, air_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(AIR, {"O": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == HVACMode.OFF
        assert air_device["data"]["O"]["type"] == TYPE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(AIR, {"O": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == HVACMode.COOL

    async def test_o4_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """O4 经 climate.turn_off：下发恰一条单命令 (O, 0x80, 0)，成功后状态为 off。

        〔基线〕p54 关闭空调下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, air_device)
        assert _state(hass, entity_id).state == HVACMode.COOL

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, air_device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_o5_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """O5 经 climate.turn_on：下发恰一条单命令 (O, 0x81, 1)，成功后状态按 MODE
        回到 cool。

        〔基线〕p54 打开空调下发 type=0x81,val=1；先推送 type 0x80 使状态为 off。
        """
        entity_id = _climate_id(hass, air_device)
        await _push_entity_update(hass, air_device, "O", {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, air_device, [("O", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == HVACMode.COOL

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, HVACMode.OFF),
            (SERVICE_TURN_OFF, TYPE_ON, HVACMode.COOL),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_o6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """O6 下发返回非 0：turn_on（初始 off）与 turn_off（初始 cool）都抛
        command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, air_device)
        await _push_entity_update(
            hass, air_device, "O", {"type": start_type, "val": 0}
        )
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === V_AIR_P MODE：模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAirMode:
    """MODE：val 为 1 自动、2 吹风、3 制冷、4 制热、5 除湿；没有映射的 val 为未知。"""

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m1_entity_update_decodes_pdf_modes(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        code: int,
        expected: str,
    ):
        """M1 逐实体信号 MODE {type 0xCE, val}：5 个 PDF 取值依次解析为 auto、
        fan_only、cool、heat、dry。

        先推送另一个模式（制热，目标为制热时推送自动），确保每条用例都观察到一次
        状态变化。〔基线〕p54 MODE 取值定义。
        """
        entity_id = _climate_id(hass, air_device)
        seed = 4 if code != 4 else 1
        await _push_entity_update(
            hass, air_device, "MODE", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _state(hass, entity_id).state == MODE_BY_CODE[seed]
        assert MODE_BY_CODE[seed] != expected

        await _push_entity_update(
            hass, air_device, "MODE", {"type": TYPE_SET_CONFIG, "val": code}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m2_global_refresh_decodes_pdf_modes(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        air_device: dict[str, Any],
        code: int,
        expected: str,
    ):
        """M2 全局刷新：hub 整表替换，先 MODE 取另一个模式，再取目标模式 → 按 PDF
        取值解析。装载时交给 hub 的设备列表（夹具对象）不变（val 仍为 3）。

        〔基线〕p54 MODE 取值定义。
        """
        entity_id = _climate_id(hass, air_device)
        seed = 4 if code != 4 else 1

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(AIR, {"MODE": {"type": TYPE_SET_CONFIG, "val": seed}}),
        )
        assert _state(hass, entity_id).state == MODE_BY_CODE[seed]
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(AIR, {"MODE": {"type": TYPE_SET_CONFIG, "val": code}}),
        )

        assert _state(hass, entity_id).state == expected
        assert air_device["data"]["MODE"]["val"] == 3

    @pytest.mark.parametrize("val", [0, 6, 99], ids=["val-0", "val-6", "val-99"])
    async def test_m3_unmapped_val_is_unknown(
        self, hass: HomeAssistant, air_device: dict[str, Any], val: int
    ):
        """M3 MODE 的 val 不在 1 至 5 内（0、6、99）→ unknown，实体保持可用。

        〔基线〕p54 MODE 只定义 1 至 5；〔推论〕其余取值不伪造为任何模式。
        """
        entity_id = _climate_id(hass, air_device)
        assert _state(hass, entity_id).state == HVACMode.COOL

        await _push_entity_update(
            hass, air_device, "MODE", {"type": TYPE_SET_CONFIG, "val": val}
        )

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m4_set_hvac_mode_sends_power_on_then_mode(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        code: int,
        expected: str,
    ):
        """M4 经 climate.set_hvac_mode：先下发开机 (O, 0x81, 1)，再下发
        (MODE, 0xCE, 模式码)，成功后状态为目标模式。

        先推送另一个模式使状态变化可见。〔基线〕p54 打开下发 type=0x81,val=1，MODE
        下发 type 为 0xCE、val 为模式码。
        """
        entity_id = _climate_id(hass, air_device)
        seed = 4 if code != 4 else 1
        await _push_entity_update(
            hass, air_device, "MODE", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _state(hass, entity_id).state == MODE_BY_CODE[seed]

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=expected.value
        )

        _assert_commands(
            mock_client,
            air_device,
            [("O", TYPE_ON, 1), ("MODE", TYPE_SET_CONFIG, code)],
        )
        assert _state(hass, entity_id).state == expected

    async def test_m5_set_hvac_mode_off_sends_off_command(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """M5 经 climate.set_hvac_mode(off)：只下发 (O, 0x80, 0)，不下发 MODE，状态
        为 off。

        〔基线〕p54 关闭空调下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, air_device)
        assert _state(hass, entity_id).state == HVACMode.COOL

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.OFF.value
        )

        _assert_commands(mock_client, air_device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_m6_set_hvac_mode_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """M6 set_hvac_mode(heat) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（cool）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, air_device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.COOL
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === V_AIR_P F：风速 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAirFan:
    """F：val 小于 30 低档（含 0）、小于 65 中档、大于等于 65 高档；下发 15、45、75。"""

    @pytest.mark.parametrize(("val", "expected"), FAN_RANGE_CASES, ids=FAN_RANGE_IDS)
    async def test_f1_entity_update_decodes_ranges(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        val: int,
        expected: str | None,
    ):
        """F1 逐实体信号 F {type 0xCE, val}：0、1、15、29 → low，30、45、64 →
        medium，65、75、99、100、101 → high（风速档位里没有自动，大于等于 100 也取
        高档）。

        先推送另一档（目标为高档时推送低档，其余推送高档），确保每条用例都观察到
        一次变化。〔基线〕p54 F 的区间：val<30 低档、val>=65 高档。
        """
        entity_id = _climate_id(hass, air_device)
        seed = 15 if expected == "high" else 75
        await _push_entity_update(
            hass, air_device, "F", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _push_entity_update(
            hass, air_device, "F", {"type": TYPE_SET_CONFIG, "val": val}
        )

        assert _attr(hass, entity_id, "fan_mode") == expected

    @pytest.mark.parametrize(("val", "expected"), FAN_RANGE_CASES, ids=FAN_RANGE_IDS)
    async def test_f2_global_refresh_decodes_ranges(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        air_device: dict[str, Any],
        val: int,
        expected: str | None,
    ):
        """F2 全局刷新：hub 整表替换，先 F 取另一档，再取目标值 → 按 p54 区间解析。
        装载时交给 hub 的设备列表（夹具对象）不变（val 仍为 45）。

        〔基线〕p54 F 的区间。
        """
        entity_id = _climate_id(hass, air_device)
        seed = 15 if expected == "high" else 75

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(AIR, {"F": {"type": TYPE_SET_CONFIG, "val": seed}})
        )
        assert _attr(hass, entity_id, "fan_mode") != expected
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(AIR, {"F": {"type": TYPE_SET_CONFIG, "val": val}})
        )

        assert _attr(hass, entity_id, "fan_mode") == expected
        assert air_device["data"]["F"]["val"] == 45

    @pytest.mark.parametrize(("fan_mode", "val"), FAN_SET_CASES, ids=FAN_SET_IDS)
    async def test_f3_set_fan_mode_sends_pdf_values(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        fan_mode: str,
        val: int,
    ):
        """F3 经 climate.set_fan_mode：下发恰一条单命令 (F, 0xCE, 15 或 45 或 75)，
        成功后 fan_mode 为目标档位，不下发开机命令。

        先推送另一档使状态变化可见。〔基线〕p54 低档 val=15、中档 val=45、高档
        val=75，type 保持原样。
        """
        entity_id = _climate_id(hass, air_device)
        seed = 75 if fan_mode != "high" else 15
        await _push_entity_update(
            hass, air_device, "F", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _attr(hass, entity_id, "fan_mode") != fan_mode

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(mock_client, air_device, [("F", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode

    async def test_f4_unsupported_auto_fan_mode_rejected(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """F4 climate.set_fan_mode(auto)：V_AIR_P 的 fan_modes 没有 auto → 抛
        ServiceValidationError，不下发命令，fan_mode 保持 medium。

        〔配置〕规格书没有自动档的下发值。
        """
        entity_id = _climate_id(hass, air_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="auto")

        mock_client.async_send_single_command.assert_not_called()
        assert _attr(hass, entity_id, "fan_mode") == "medium"

    async def test_f5_set_fan_mode_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """F5 set_fan_mode(high) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（medium）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, air_device)
        before = _state(hass, entity_id)
        assert before.attributes["fan_mode"] == "medium"
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="high")

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === V_AIR_P tT 与 T：目标温度与当前温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAirTemperature:
    """tT：目标温度，type 0x88，v 为实际值，val 为实际值乘 10；T：当前温度，只读。"""

    @pytest.mark.parametrize(
        ("io_key", "attribute", "io_data", "expected"),
        [
            ("tT", "temperature", {"type": TYPE_SET_TEMP, "val": 260, "v": 26.0}, 26.0),
            ("T", "current_temperature", {"type": 0x08, "val": 185, "v": 18.5}, 18.5),
            ("tT", "temperature", {"type": TYPE_SET_TEMP, "val": 250}, 25.0),
            ("T", "current_temperature", {"type": 0x08, "val": 185}, 18.5),
        ],
        ids=["target-with-v", "current-with-v", "target-val-only", "current-val-only"],
    )
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        io_key: str,
        attribute: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 tT 与 T：有 v 取 v；缺 v 时 val 为实际值乘 10，除以 10 得
        实际值（val=250 → 25.0，val=185 → 18.5）。

        工厂值为 tT 24.0、T 26.5，推送值均不同。〔基线〕p54 v 为实际温度值，val 为
        原始温度值（实际值乘 10）。
        """
        entity_id = _climate_id(hass, air_device)
        assert _attr(hass, entity_id, attribute) != expected

        await _push_entity_update(hass, air_device, io_key, io_data)

        assert _attr(hass, entity_id, attribute) == expected

    async def test_t2_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, air_device: dict[str, Any]
    ):
        """T2 全局刷新：hub 整表替换，tT、T 带 v 时取 v；去掉 v 后按 val 除以 10。
        装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p54 v 与 val 的关系。
        """
        entity_id = _climate_id(hass, air_device)

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                AIR,
                {
                    "tT": {"type": TYPE_SET_TEMP, "val": 260, "v": 26.0},
                    "T": {"type": 0x08, "val": 185, "v": 18.5},
                },
            ),
        )
        assert _attr(hass, entity_id, "temperature") == 26.0
        assert _attr(hass, entity_id, "current_temperature") == 18.5

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                AIR,
                {
                    "tT": {"type": TYPE_SET_TEMP, "val": 250},
                    "T": {"type": 0x08, "val": 205},
                },
            ),
        )
        assert _attr(hass, entity_id, "temperature") == 25.0
        assert _attr(hass, entity_id, "current_temperature") == 20.5
        assert air_device["data"]["tT"]["v"] == 24.0

    @pytest.mark.parametrize(
        ("io_key", "attribute"),
        [("tT", "temperature"), ("T", "current_temperature")],
        ids=["target", "current"],
    )
    async def test_t3_missing_io_is_none_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        air_device: dict[str, Any],
        io_key: str,
        attribute: str,
    ):
        """T3 缺 IO：设备仍在表中但数据里没有 tT 或 T → 该温度属性为 None，实体保持
        可用（状态仍为 cool）。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_id = _climate_id(hass, air_device)
        assert _attr(hass, entity_id, attribute) is not None

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(AIR, (io_key,))
        )

        assert _attr(hass, entity_id, attribute) is None
        assert _state(hass, entity_id).state == HVACMode.COOL

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(25.0, 250), (10.0, 100), (35.0, 350)],
        ids=["25", "min-10", "max-35"],
    )
    async def test_t4_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """T4 经 climate.set_temperature：下发恰一条单命令 (tT, 0x88, 实际值乘 10)，
        val 为 int，成功后目标温度为设定值。

        〔基线〕p54 下发设定温度 25 摄氏度时 val=250，type 为 0x88；范围 10 至 35
        〔配置〕（main climate.py:320，PDF 没有给出范围）。
        """
        entity_id = _climate_id(hass, air_device)

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, air_device, [("tT", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == temperature

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(5.0, 100, 10.0), (40.0, 350, 35.0)],
        ids=["below-min", "above-max"],
    )
    async def test_t5_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """T5 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：5.0 夹到
        10.0 下发 100，40.0 夹到 35.0 下发 350，目标温度为夹取后的值。

        〔配置〕温度范围 10 至 35，越界值夹取。
        """
        entity_id = _climate_id(hass, air_device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, air_device, [("tT", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    async def test_t6_set_temperature_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """T6 set_temperature(25.0) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（目标 24.0）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, air_device)
        before = _state(hass, entity_id)
        assert before.attributes["temperature"] == 24.0
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 25.0},
                blocking=True,
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAirCommandType:
    """MODE、F、tT 下发时 type 保持原样；当前 type 未知时用 p54 写明的数值。"""

    CALLS = [
        (SERVICE_SET_HVAC_MODE, {"hvac_mode": "heat"}, "MODE", 4, TYPE_SET_CONFIG),
        (SERVICE_SET_FAN_MODE, {"fan_mode": "high"}, "F", 75, TYPE_SET_CONFIG),
        (SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: 25.5}, "tT", 255, TYPE_SET_TEMP),
    ]
    CALL_IDS = ["mode", "fan", "temperature"]

    @pytest.mark.parametrize(
        ("service", "data", "io_key", "val", "pdf_type"), CALLS, ids=CALL_IDS
    )
    @pytest.mark.parametrize(
        "reported", [0xD7, None], ids=["reported-type", "type-unknown"]
    )
    async def test_k1_type_is_reported_value_or_pdf_value(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
        io_key: str,
        val: int,
        pdf_type: int,
        reported: int | None,
    ):
        """K1 推送带 type 0xD7 的数据后下发，type 为 0xD7；推送不带 type 的数据后下发，
        type 为 p54 写明的 0xCE、0xCE、0x88。

        〔基线〕p54 下发命令的时候 type 保持原样。开机命令始终是 (O, 0x81, 1)。
        """
        io_data = {"val": 45} if reported is None else {"type": reported, "val": 45}
        await _push_entity_update(hass, air_device, io_key, io_data)

        await _climate_call(hass, service, _climate_id(hass, air_device), **data)

        expected = [(io_key, pdf_type if reported is None else reported, val)]
        if io_key == "MODE":
            expected.insert(0, ("O", TYPE_ON, 1))
        _assert_commands(mock_client, air_device, expected)


# ============================================================================
# === SL_TR_ACIPM climate：P1 开关与模式、P2 风速 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshClimateMode:
    """P1：type 最低位为开关，val 的 bit13-14 为模式（1 自动、2 手动、3 定时）。"""

    @pytest.mark.parametrize(
        ("mode_bits", "expected"), ACIPM_PRESET_CASES, ids=ACIPM_PRESET_IDS
    )
    async def test_c1_entity_update_decodes_bits_13_14(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mode_bits: int,
        expected: str | None,
    ):
        """C1 逐实体信号 P1 {type 0x81, val}：bit13-14 为 1 → 预设 auto，2 → manual，
        3 → timer，0（没有定义）→ 预设未知；开机状态始终为 fan_only，val 的低 4 位
        （0x0F）不影响解析。

        先推送另一个模式（目标为 manual 时推送 auto，其余推送 manual），确保每条用例都
        观察到一次变化。〔基线〕p54 bit13-14；映射〔配置〕。
        """
        entity_id = _climate_id(hass, fresh_device)
        seed_bits = 1 if expected == "manual" else 2
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": _p1(seed_bits)}
        )
        assert _attr(hass, entity_id, "preset_mode") != expected

        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": _p1(mode_bits)}
        )

        assert _attr(hass, entity_id, "preset_mode") == expected
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY

    @pytest.mark.parametrize(
        ("mode_bits", "expected"), ACIPM_PRESET_CASES, ids=ACIPM_PRESET_IDS
    )
    async def test_c2_global_refresh_decodes_bits_13_14(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        fresh_device: dict[str, Any],
        mode_bits: int,
        expected: str | None,
    ):
        """C2 全局刷新：hub 整表替换，先 P1 取另一个模式，再取目标模式 → 按 bit13-14
        解析。装载时交给 hub 的设备列表（夹具对象）不变（val 仍为 1 左移 13 位）。

        〔基线〕p54 bit13-14。
        """
        entity_id = _climate_id(hass, fresh_device)
        seed_bits = 1 if expected == "manual" else 2

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FRESH, {"P1": {"type": TYPE_ON, "val": _p1(seed_bits)}}),
        )
        assert _attr(hass, entity_id, "preset_mode") != expected
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FRESH, {"P1": {"type": TYPE_ON, "val": _p1(mode_bits)}}),
        )

        assert _attr(hass, entity_id, "preset_mode") == expected
        assert fresh_device["data"]["P1"]["val"] == 1 << 13

    async def test_c3_power_type_decides_off(
        self, hass: HomeAssistant, fresh_device: dict[str, Any]
    ):
        """C3 逐实体信号 P1：type 为偶数 → off（与 val 无关）；type 非 int 或缺 type
        → unknown，实体保持可用。

        〔基线〕p54 type%2==0 表示关闭；非 int 的 type〔推论〕。
        """
        entity_id = _climate_id(hass, fresh_device)
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY

        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_OFF, "val": 1 << 13}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": 1 << 13}
        )
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY

        await _push_entity_update(
            hass, fresh_device, "P1", {"type": "bad", "val": 1 << 13}
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _push_entity_update(hass, fresh_device, "P1", {"val": 1 << 13})
        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("preset", "mode_bits", "seed_bits"),
        [("auto", 1, 2), ("manual", 2, 1), ("timer", 3, 1)],
        ids=["auto", "manual", "timer"],
    )
    @pytest.mark.parametrize(
        ("io_type", "state"),
        [(TYPE_P1_ON, HVACMode.FAN_ONLY), (TYPE_P1_OFF, HVACMode.OFF)],
        ids=["powered-on", "powered-off"],
    )
    async def test_c4_set_preset_keeps_type_and_other_bits(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        preset: str,
        mode_bits: int,
        seed_bits: int,
        io_type: int,
        state: str,
    ):
        """C4 经 climate.set_preset_mode：下发恰一条 (P1, 当前 type, bit13-14 为目标模式
        且低 4 位 0x0F 原样保留)，不下发开关机命令，开关机状态不变。

        〔基线〕p54 修改 val 配置时 type 保持当前值，val 等于要配置的值。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": io_type, "val": _p1(seed_bits)}
        )
        assert _attr(hass, entity_id, "preset_mode") != preset

        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode=preset
        )

        _assert_commands(mock_client, fresh_device, [("P1", io_type, _p1(mode_bits))])
        assert _attr(hass, entity_id, "preset_mode") == preset
        assert _state(hass, entity_id).state == state

    async def test_c5_set_hvac_mode_fan_only_only_powers_on(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C5 经 climate.set_hvac_mode(fan_only)：只下发开机 (P1, 0x81, 1)，工作模式
        保持不变；随后改预设用最低位已变为 1 的 type。

        〔基线〕p54 打开则下发 type=0x81,val=1。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_P1_OFF, "val": _p1(3)}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(
            hass,
            SERVICE_SET_HVAC_MODE,
            entity_id,
            hvac_mode=HVACMode.FAN_ONLY.value,
        )
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY
        assert _attr(hass, entity_id, "preset_mode") == "timer"
        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode="manual"
        )

        _assert_commands(
            mock_client,
            fresh_device,
            [("P1", TYPE_ON, 1), ("P1", TYPE_P1_ON, _p1(2))],
        )

    @pytest.mark.parametrize(
        "hvac_mode", [HVACMode.COOL, HVACMode.AUTO], ids=["cool", "auto"]
    )
    async def test_c6_unsupported_mode_rejected(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        hvac_mode: HVACMode,
    ):
        """C6 climate.set_hvac_mode(cool 或 auto)：SL_TR_ACIPM 的 hvac_modes 只有 off、
        fan_only → 抛 ServiceValidationError，不下发命令，状态保持 fan_only。

        〔基线〕p54 P1 只定义自动、手动、定时三种工作模式，它们在预设里。
        """
        entity_id = _climate_id(hass, fresh_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=hvac_mode.value
            )

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY

    async def test_c7_turn_off_then_turn_on(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C7 经 climate.turn_off 下发 (P1, 0x80, 0) → off；再 turn_on 下发
        (P1, 0x81, 1) → fan_only，预设保持 auto。

        〔基线〕p54 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, fresh_device)

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client,
            fresh_device,
            [("P1", TYPE_OFF, 0), ("P1", TYPE_ON, 1)],
        )
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY
        assert _attr(hass, entity_id, "preset_mode") == "auto"

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.OFF.value}),
            (SERVICE_SET_PRESET_MODE, {"preset_mode": "manual"}),
            (SERVICE_TURN_OFF, {}),
        ],
        ids=["set-hvac-mode", "set-preset-mode", "turn-off"],
    )
    async def test_c8_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """C8 下发返回非 0：set_hvac_mode(off)、set_preset_mode 与 turn_off 都抛
        command_failed，状态与属性保持原值。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, fresh_device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.FAN_ONLY
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_c9_set_temperature_not_supported(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C9 climate.set_temperature：SL_TR_ACIPM 没有目标温度特性 → 抛
        ServiceNotSupported，不下发命令。

        〔基线〕p54-p55 的 P1 至 P6 里没有目标温度。
        """
        entity_id = _climate_id(hass, fresh_device)

        with pytest.raises(ServiceNotSupported):
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 22.0},
                blocking=True,
            )

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        "io_data",
        [{"val": _p1(1)}, {"type": TYPE_P1_ON}],
        ids=["type-unknown", "val-unknown"],
    )
    async def test_c10_preset_not_sent_when_current_type_or_val_unknown(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
    ):
        """C10 P1 的当前 type 或 val 未知时改预设：抛 io_state_unknown，不下发。

        〔基线〕p54 type 保持当前值；PDF 没有给出数值，不能猜。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(hass, fresh_device, "P1", io_data)
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode="manual"
            )

        assert exc_info.value.translation_key == "io_state_unknown"
        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id) == before


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshClimateFan:
    """P2：val 为 0 关闭、1 至 3 为 1 至 3 档，只有手动模式下设置才有效。"""

    @pytest.mark.parametrize(("code", "expected"), ACIPM_FAN_CASES, ids=ACIPM_FAN_IDS)
    async def test_p1_entity_update_decodes_discrete_codes(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        code: int,
        expected: str | None,
    ):
        """P1 逐实体信号 P2 {val}：1 → low，2 → medium，3 → high，0 → off。

        先推送另一档（目标不是高档时推送 3，否则推送 1），确保每条用例都观察到一次
        变化。〔基线〕p55 P2 取值。
        """
        entity_id = _climate_id(hass, fresh_device)
        seed = 3 if code != 3 else 1
        await _push_entity_update(
            hass, fresh_device, "P2", {"type": TYPE_SET_CONFIG, "val": seed}
        )
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _push_entity_update(
            hass, fresh_device, "P2", {"type": TYPE_SET_CONFIG, "val": code}
        )

        assert _attr(hass, entity_id, "fan_mode") == expected

    @pytest.mark.parametrize(("code", "expected"), ACIPM_FAN_CASES, ids=ACIPM_FAN_IDS)
    async def test_p2_global_refresh_decodes_discrete_codes(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        fresh_device: dict[str, Any],
        code: int,
        expected: str | None,
    ):
        """P2 全局刷新：hub 整表替换，先 P2 取另一档，再取目标值 → 按离散档位解析。
        装载时交给 hub 的设备列表（夹具对象）不变（val 仍为 2）。

        〔基线〕p55 P2 取值。
        """
        entity_id = _climate_id(hass, fresh_device)
        seed = 3 if code != 3 else 1

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FRESH, {"P2": {"type": TYPE_SET_CONFIG, "val": seed}}),
        )
        assert _attr(hass, entity_id, "fan_mode") != expected
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FRESH, {"P2": {"type": TYPE_SET_CONFIG, "val": code}}),
        )

        assert _attr(hass, entity_id, "fan_mode") == expected
        assert fresh_device["data"]["P2"]["val"] == 2

    @pytest.mark.parametrize(
        ("fan_mode", "code"), ACIPM_FAN_SET_CASES, ids=ACIPM_FAN_SET_IDS
    )
    async def test_p3_set_fan_mode_sends_gear_code(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        fan_mode: str,
        code: int,
    ):
        """P3 手动模式下经 climate.set_fan_mode：下发恰一条单命令 (P2, 当前 type, 0 至
        3)，成功后 fan_mode 为目标档位，不下发开机命令。

        先推送手动模式与另一档使状态变化可见。〔基线〕p55 val 设置风速，type 保持当前
        值；只有在手动模式下设置有效。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": _p1(2)}
        )
        seed = 3 if code != 3 else 1
        await _push_entity_update(
            hass, fresh_device, "P2", {"type": TYPE_P2, "val": seed}
        )
        assert _attr(hass, entity_id, "fan_mode") != fan_mode

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(mock_client, fresh_device, [("P2", TYPE_P2, code)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode

    async def test_p4_set_fan_mode_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """P4 set_fan_mode(high) 下发返回非 0：抛 command_failed，状态与属性保持
        原值（medium）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": _p1(2)}
        )
        before = _state(hass, entity_id)
        assert before.attributes["fan_mode"] == "medium"
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="high"
            )

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


    @pytest.mark.parametrize("mode_bits", [0, 1, 3], ids=["undefined", "auto", "timer"])
    async def test_p5_set_fan_mode_outside_manual_mode_sends_without_update(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        caplog: pytest.LogCaptureFixture,
        mode_bits: int,
    ):
        """P5 自动、定时或模式未知时设风速：不抛错，照常下发 (P2, 当前 type, 3)，状态
        不变，重复调用只记一次警告。

        〔基线〕p55 只有在模式处于手动模式下该参数设置才有效。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": _p1(mode_bits)}
        )
        await _push_entity_update(
            hass, fresh_device, "P2", {"type": TYPE_P2, "val": 2}
        )
        before = _state(hass, entity_id)
        caplog.clear()

        for _ in range(2):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="high")

        _assert_commands(
            mock_client, fresh_device, [("P2", TYPE_P2, 3), ("P2", TYPE_P2, 3)]
        )
        assert _state(hass, entity_id) == before
        warnings = [
            record
            for record in caplog.records
            if record.name == "custom_components.lifesmart_iot.climate"
            and record.levelname == "WARNING"
        ]
        assert len(warnings) == 1

    async def test_p6_parallel_preset_and_fan_mode_are_serialized(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """并行切手动与设风速、风速命令先返回时，风速仍记为生效（p55）。"""
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "P1", {"type": TYPE_ON, "val": _p1(1)}
        )
        await _push_entity_update(
            hass, fresh_device, "P2", {"type": TYPE_P2, "val": 1}
        )

        async def _slow_preset(*args: Any, **kwargs: Any) -> int:
            if args[2] == "P1":
                await asyncio.sleep(0.05)
            return 0

        mock_client.async_send_single_command.side_effect = _slow_preset

        await asyncio.gather(
            _climate_call(
                hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode="manual"
            ),
            _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="high"),
        )

        _assert_commands(
            mock_client,
            fresh_device,
            [("P1", TYPE_ON, _p1(2)), ("P2", TYPE_P2, 3)],
        )
        assert _attr(hass, entity_id, "preset_mode") == "manual"
        assert _attr(hass, entity_id, "fan_mode") == "high"


# ============================================================================
# === SL_TR_ACIPM number：P3 设置 VOC ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshVocSetpoint:
    """P3 设置 VOC（RW）：val 减小 10 倍为真实值，v 为实际值；下发真实值乘 10。"""

    async def test_v1_metadata_and_initial_value(
        self, hass: HomeAssistant, fresh_device: dict[str, Any]
    ):
        """V1 配置类数值实体，单位 ppm，步长 0.1，范围 0 至 3276.7；工厂 v 10.0。

        〔基线〕p55 单位 ppm；〔附录〕3.5 的 16 位有符号数上限 32767 除以 10；其余〔配置〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, fresh_device, "P3")
        attributes = _state(hass, entity_id).attributes

        assert _float_state(hass, entity_id) == 10.0
        assert attributes[ATTR_UNIT_OF_MEASUREMENT] == "ppm"
        assert attributes["device_class"] == "volatile_organic_compounds_parts"
        assert (attributes["min"], attributes["max"], attributes["step"]) == (
            0,
            3276.7,
            0.1,
        )
        assert (
            er.async_get(hass).async_get(entity_id).entity_category
            is EntityCategory.CONFIG
        )

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            ({"type": 0x88, "val": 25}, 2.5),
            ({"type": 0x88, "val": 25, "v": 2.6}, 2.6),
            ({"type": 0x88, "val": 0, "v": 0}, 0.0),
        ],
        ids=["val-only", "v-first", "zero"],
    )
    async def test_v2_push_reads_v_or_val(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """V2 有 v 取 v，没有 v 时 val 除以 10。〔基线〕p55 P3 属性值描述。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, fresh_device, "P3")

        await _push_entity_update(hass, fresh_device, "P3", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        ("value", "val"), [(0.3, 3), (12.5, 125), (3276.7, 32767)], ids=str
    )
    async def test_v3_set_value_sends_times_ten_with_current_type(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        value: float,
        val: int,
    ):
        """V3 number.set_value：下发 (P3, 当前 type 0x88, 真实值乘 10)，状态随之更新。

        〔基线〕p55 设置 VOC 值时需要将真实值扩大 10 倍；没有写 type，用当前上报值。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, fresh_device, "P3")
        await _push_entity_update(
            hass, fresh_device, "P3", {"type": 0x88, "val": 77, "v": 7.7}
        )

        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, "value": value},
            blocking=True,
        )

        _assert_commands(mock_client, fresh_device, [("P3", 0x88, val)])
        assert _float_state(hass, entity_id) == value

    @pytest.mark.parametrize(
        ("io_data", "return_value", "key"),
        [
            ({"val": 77}, 0, "io_state_unknown"),
            ({"type": 0x88, "val": 77}, 1, "command_failed"),
        ],
        ids=["type-unknown", "command-failed"],
    )
    async def test_v4_not_sent_or_failed_keeps_state(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
        return_value: int,
        key: str,
    ):
        """V4 当前 type 未知时不下发；命令返回非 0 时抛错；两种情况状态都不变。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, fresh_device, "P3")
        await _push_entity_update(hass, fresh_device, "P3", io_data)
        mock_client.async_send_single_command.return_value = return_value

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {ATTR_ENTITY_ID: entity_id, "value": 1.0},
                blocking=True,
            )

        assert exc_info.value.translation_key == key
        assert mock_client.async_send_single_command.await_count == (
            0 if key == "io_state_unknown" else 1
        )
        assert _float_state(hass, entity_id) == 7.7


# ============================================================================
# === SL_TR_ACIPM sensor：P4 VOC、P5 PM2.5、P6 当前温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshSensors:
    """P4 VOC（val 除以 10）、P5 PM2.5（取 v）、P6 当前温度（val 除以 10）。"""

    @pytest.mark.parametrize(
        ("io_key", "device_class", "unit"), SENSOR_META, ids=SENSOR_IDS
    )
    async def test_s1_description_and_metadata(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_key: str,
        device_class: str,
        unit: str,
    ):
        """S1 实体描述与状态属性：key 为 IO 键、device_class、单位、state_class
        measurement。

        〔基线〕p55 P4 单位 ppm、P5 单位 μg/m³（PDF 印作 vg/m³）、P6 单位摄氏度；设备类
        与状态类〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == "measurement"
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(
        ("io_key", "factory"),
        [("P4", 3.5), ("P5", 42.0), ("P6", 23.5)],
        ids=["p4", "p5", "p6"],
    )
    async def test_s2_initial_values(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_key: str,
        factory: float,
    ):
        """S2 初始值：P4 val 35 除以 10 → 3.5，P5 v 42 → 42.0，P6 val 235 除以 10 →
        23.5。

        〔基线〕p55 P4、P6 val 除以 10 为真实值，P5 v 为实际值。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)

        assert _float_state(hass, entity_id) == factory

    @pytest.mark.parametrize(
        ("io_key", "io_data", "expected"),
        [
            ("P4", {"type": 0x08, "val": 125}, 12.5),
            ("P4", {"type": 0x08, "val": 0}, 0.0),
            ("P5", {"type": 0, "val": 10, "v": 88}, 88.0),
            ("P5", {"type": 0x08, "val": 350}, 35.0),
            ("P5", {"type": 0x1E, "val": 65}, None),
            ("P6", {"type": 0x08, "val": 198}, 19.8),
            ("P6", {"type": 0x08, "val": -50}, -5.0),
        ],
        ids=[
            "p4-125",
            "p4-zero",
            "p5-v-88",
            "p5-type-0x08-350",
            "p5-type-0x1e-unknown",
            "p6-198",
            "p6-negative",
        ],
    )
    async def test_s3_entity_update_values(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """S3 逐实体信号：P4 val 125 → 12.5、val 0 → 0.0（0 不是缺值）；P5 有 v 取 v
        （88 → 88.0），缺 v 时按附录由 type、val 换算（type 0x08、val 350 → 35.0；
        type 0x1E 为无效数据 → unknown，PDF p86）；P6 val 198 → 19.8、val -50 → -5.0。

        工厂值为 3.5、42.0、23.5，推送值均不同。〔基线〕p55 val 除以 10、v 为实际值；
        〔附录〕3.5.1。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)
        assert _float_state(hass, entity_id) != expected

        await _push_entity_update(hass, fresh_device, io_key, io_data)

        if expected is None:
            assert _state(hass, entity_id).state == STATE_UNKNOWN
        else:
            assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("io_key", SENSOR_IO_KEYS, ids=SENSOR_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_s4_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
    ):
        """S4 逐实体信号推送 {} 或 val 为非数值字符串 → unknown，实体保持可用，
        不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)
        await _push_entity_update(
            hass, fresh_device, io_key, {"type": 0x08, "val": 120, "v": 12.0}
        )
        assert _state(hass, entity_id).state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)

        await _push_entity_update(hass, fresh_device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("io_key", "io_data", "expected"),
        [
            ("P4", {"type": 0x08, "val": 99}, 9.9),
            ("P5", {"type": 0, "val": 10, "v": 11}, 11.0),
            ("P6", {"type": 0x08, "val": 150}, 15.0),
        ],
        ids=["p4", "p5", "p6"],
    )
    async def test_s5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        fresh_device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """S5 全局刷新：hub 整表替换，P4 val 99 → 9.9，P5 v 11 → 11.0，P6 val 150 →
        15.0。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p55 取值规则。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)
        factory = fresh_device["data"][io_key]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FRESH, {io_key: io_data})
        )

        assert _float_state(hass, entity_id) == expected
        assert fresh_device["data"][io_key] == factory

    @pytest.mark.parametrize("io_key", SENSOR_IO_KEYS, ids=SENSOR_IDS)
    async def test_s6_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        fresh_device: dict[str, Any],
        io_key: str,
    ):
        """S6 缺 IO：设备仍在表中但数据里没有该 IO → unknown（不是 unavailable）；
        IO 重新出现后全局刷新 → 回到工厂值。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FRESH, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial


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
    async def test_a2_push_while_missing_only_the_pushed_entity(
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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（climate
        取模式状态，sensor 取数值）；同一设备的其余实体仍为 unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, domain, device, io_key)
        others = [
            _entity_id(hass, other_domain, device, other_key)
            for other_domain, other_key in SPEC_ENTITIES[devtype]
            if (other_domain, other_key) != (domain, io_key)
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

        if domain != CLIMATE_DOMAIN:
            assert _float_state(hass, entity_id) == expected
        else:
            assert _state(hass, entity_id).state == expected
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
            expected = REFRESHED_STATES[(devtype, domain, io_key)]
            if domain != CLIMATE_DOMAIN:
                assert _float_state(hass, entity_id) == expected
            else:
                assert _state(hass, entity_id).state == expected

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


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestAirIOType:
    """V_AIR_P 的字符串 type 与无效数据（规格书 p86）。"""

    async def test_string_type_is_normalized(
        self, hass: HomeAssistant, air_device: dict[str, Any]
    ):
        entity_id = _climate_id(hass, air_device)

        await _push_entity_update(
            hass, air_device, "O", {"type": "0x81", "val": 1}
        )
        await _push_entity_update(
            hass, air_device, "MODE", {"type": "0xCE", "val": 3}
        )

        assert _state(hass, entity_id).state == "cool"

    @pytest.mark.parametrize("io_type", [0x1F, 0x9E, 0x9F, "0x1F"])
    async def test_invalid_power_type_is_unknown(
        self, hass: HomeAssistant, air_device: dict[str, Any], io_type: Any
    ):
        entity_id = _climate_id(hass, air_device)

        await _push_entity_update(hass, air_device, "O", {"type": io_type, "val": 1})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("io_type", [0x1F, 0x9E, 0x9F])
    async def test_fallback_type_is_sent_and_recorded(
        self,
        hass: HomeAssistant,
        air_device: dict[str, Any],
        mock_client: AsyncMock,
        io_type: int,
    ):
        """无效 type 时用备用类型下发（p54），成功后显示下发的值。"""
        entity_id = _climate_id(hass, air_device)
        await _push_entity_update(hass, air_device, "O", {"type": 0x81, "val": 1})
        await _push_entity_update(
            hass, air_device, "MODE", {"type": io_type, "val": 0}
        )
        await _push_entity_update(hass, air_device, "tT", {"type": io_type, "val": 0})

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode="cool"
        )
        await _climate_call(
            hass, SERVICE_SET_TEMPERATURE, entity_id, temperature=22
        )

        _assert_commands(
            mock_client,
            air_device,
            [("O", 0x81, 1), ("MODE", 0xCE, 3), ("tT", 0x88, 220)],
        )
        assert _state(hass, entity_id).state == "cool"
        assert _attr(hass, entity_id, "temperature") == 22.0
