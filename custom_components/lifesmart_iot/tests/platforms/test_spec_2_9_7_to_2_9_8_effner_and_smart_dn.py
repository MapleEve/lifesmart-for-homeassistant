"""
规格基线 2.9.7、2.9.8 温控器逐 IO 测试（V_FRESH_P、SL_DN）。

依据：规格基线 PDF v2.32 p59（2.9.7 V_FRESH_P 的 O 与 MODE）、p60（V_FRESH_P 的 F1、
F2、T，2.9.8 SL_DN 的 P1 至 P3）、p61（SL_DN 的 P4、P9、P8）、附录 3.1（p81 名称）、
附录 3.5.1（p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B10 命名工厂（经 setup_integration_thermostats_2_9 装载 8 个型号各一台，
  本文件取 2.9.7 与 2.9.8 的 2 个型号，共 11 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 下发走 climate、select、number 服务，断言 mock_client 的 async_send_single_command；
- 〔配置〕V_FRESH_P 的开关 O、送风机 F1、MODE 的 0-1 位与温度 T 合为一个 climate
  （设备级 unique_id 与 main 一致），排风机 F2 与 MODE 的 2-3 位各为一个 select；
- 〔基线〕p59 V_FRESH_P 的 MODE：0-1 位 01 手动、10 定时，2-3 位 01 热交换、10 防霜冻，
  其它值为未知。PDF 写的 0x01、0x10 是两位字段的二进制写法：两位字段最大为 3，按
  十六进制读 0x10 是 16，不在这两个字段里；
- 〔基线〕p60 V_FRESH_P 的 F1 为送风机、F2 为排风机，val 0 停止、小于 30 低档、小于 65
  中档、大于等于 65 高档，下发 0、15、45、75；
- 〔基线〕p59-60 MODE、F1、F2 与 SL_DN 的 P2、P8 下发时 type 保持当前值，PDF 没有给出
  数值，未知时不下发；工厂数据的 MODE、F1、F2 没有 type，下发用例先推送带 type 的数据；
- 〔配置〕SL_DN 开机为 heat（与 main 一致），P2 的三个位段拆成两个数值与一个选项；目标
  温度范围取 HA 默认的 7 至 35（main 没有另设，PDF 没有给出）；
- 〔基线〕p60 SL_DN 的 P3 为阀门状态，type 0x80 阀门关、0x81 阀门开，val 为浮点数的
  电量统计；binary_sensor.P3 只看 type 的最低位，不看 val；
- 〔基线〕p61 SL_DN 的 P4 为室内温度、P9 为底板温度，val 除以 10 为实际温度，v 为实际值。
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
from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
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
# === 规格基线 2.9.7、2.9.8 参数表 ===
# ============================================================================

FRESH = "V_FRESH_P"
SMART = "SL_DN"
DEVTYPES = [FRESH, SMART]
DEVTYPE_IDS = ["v-fresh-p", "sl-dn"]

# 规格基线下发命令字面值。〔基线〕p59 O 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# p60 SL_DN 的 P1 同。
TYPE_ON = 0x81
TYPE_OFF = 0x80
# 推送用的当前 type，故意不用 0xCE，用来验证「type 保持当前值」。〔配置〕
TYPE_CURRENT = 0xCD

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_PRESET_MODE = "set_preset_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    FRESH: (
        (CLIMATE_DOMAIN, None),
        (SELECT_DOMAIN, "F2"),
        (SELECT_DOMAIN, "MODE_function"),
        (SENSOR_DOMAIN, "T"),
    ),
    SMART: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P3"),
        (NUMBER_DOMAIN, "P2_temp_limit"),
        (NUMBER_DOMAIN, "P2_hysteresis"),
        (SELECT_DOMAIN, "P2_control_mode"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P9"),
    ),
}
# climate 用到的 IO（一次推送会同时更新 climate）。〔配置〕
CLIMATE_IOS = {FRESH: {"O", "MODE", "F1", "T"}, SMART: {"P1", "P4", "P8"}}
# sensor (devtype, IO 键, 设备类, 单位, 状态类, 工厂状态)。〔基线〕p60 T 与 p61 P4、P9；设备类、
# 单位与状态类〔配置〕。
SENSOR_META = [
    (FRESH, "T", "temperature", "°C", "measurement", 22.0),
    (SMART, "P4", "temperature", "°C", "measurement", 21.0),
    (SMART, "P9", "temperature", "°C", "measurement", 24.0),
]
SENSOR_META_IDS = ["fresh-t", "smart-p4", "smart-p9"]

# 风机 (IO 键, 工厂档位)。〔基线〕p60 F1 送风机、F2 排风机。
FANS = [("F1", "medium"), ("F2", "low")]
FAN_IDS = ["f1-supply", "f2-exhaust"]
# 〔基线〕p60 val 0 停止、小于 30 低档、小于 65 中档、大于等于 65 高档。
FAN_CASES = [
    (0, "off"),
    (1, "low"),
    (29, "low"),
    (30, "medium"),
    (64, "medium"),
    (65, "high"),
    (100, "high"),
]
FAN_CASE_IDS = [f"val-{val}" for val, _ in FAN_CASES]
FAN_COMMANDS = [("off", 0), ("low", 15), ("medium", 45), ("high", 75)]
FAN_COMMAND_IDS = ["stop", "low-15", "medium-45", "high-75"]

# 带实际值 v 的温度 sensor：V_FRESH_P 的 T。〔附录〕3.5.1：有 v 取 v；缺 v 时 type 0x08
# 精度为 10，val 大于 0x7FFF 按 16 位有符号数处理。
FRESH_T_PUSH_CASES = [
    ({"type": 0x08, "val": 255, "v": 25.5}, 25.5),
    ({"type": 0x08, "val": 195}, 19.5),
    ({"type": 0x08, "val": 0xFFF6}, -1.0),
]
FRESH_T_PUSH_IDS = ["with-v", "type-0x08-val-195", "signed-negative"]

# SL_DN 的温度 sensor (IO 键, 工厂值)。〔基线〕p61 val 除以 10。
SMART_TEMPERATURES = [("P4", 21.0), ("P9", 24.0)]
SMART_TEMPERATURE_IDS = ["p4-room", "p9-floor"]
SMART_TEMPERATURE_PUSH_CASES = [
    ({"val": 255}, 25.5),
    ({"val": 0}, 0.0),
    ({"val": -25}, -2.5),
]
SMART_TEMPERATURE_PUSH_IDS = ["val-255", "val-0", "val-negative"]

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
    (FRESH, CLIMATE_DOMAIN, None): (
        "O",
        {"type": TYPE_ON, "val": 1},
        HVACMode.FAN_ONLY,
    ),
    (FRESH, SELECT_DOMAIN, "F2"): ("F2", {"val": 0}, "off"),
    (FRESH, SELECT_DOMAIN, "MODE_function"): ("MODE", {"val": 0b1010}, "anti_frost"),
    (FRESH, SENSOR_DOMAIN, "T"): (
        "T",
        {"type": 0x08, "val": 255, "v": 25.5},
        25.5,
    ),
    (SMART, CLIMATE_DOMAIN, None): ("P1", {"type": TYPE_OFF, "val": 0}, HVACMode.OFF),
    (SMART, BINARY_SENSOR_DOMAIN, "P3"): (
        "P3",
        {"type": TYPE_OFF, "val": 0},
        STATE_OFF,
    ),
    # P2 val 为温度限制 3、回差 4、控温模式 2
    (SMART, NUMBER_DOMAIN, "P2_temp_limit"): ("P2", {"val": 3 | 4 << 6 | 2 << 10}, 20.0),
    (SMART, NUMBER_DOMAIN, "P2_hysteresis"): ("P2", {"val": 3 | 4 << 6 | 2 << 10}, 2.5),
    (SMART, SELECT_DOMAIN, "P2_control_mode"): (
        "P2",
        {"val": 3 | 4 << 6 | 2 << 10},
        "out",
    ),
    (SMART, SENSOR_DOMAIN, "P4"): ("P4", {"val": 255}, 25.5),
    (SMART, SENSOR_DOMAIN, "P9"): ("P9", {"val": 255}, 25.5),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    FRESH: {
        "O": {"type": TYPE_ON, "val": 1},
        "MODE": {"val": 0b1010},
        "F1": {"val": 75},
        "F2": {"val": 0},
        "T": {"type": 0x08, "val": 195},
    },
    SMART: {
        "P1": {"type": TYPE_ON, "val": 1},
        "P2": {"val": 63 | 15 << 6 | 3 << 10},
        "P3": {"type": TYPE_OFF, "val": 0},
        "P4": {"val": 255},
        "P9": {"val": -25},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (FRESH, CLIMATE_DOMAIN, None): HVACMode.FAN_ONLY,
    (FRESH, SELECT_DOMAIN, "F2"): "off",
    (FRESH, SELECT_DOMAIN, "MODE_function"): "anti_frost",
    (FRESH, SENSOR_DOMAIN, "T"): 19.5,
    (SMART, CLIMATE_DOMAIN, None): HVACMode.HEAT,
    (SMART, NUMBER_DOMAIN, "P2_temp_limit"): 80.0,
    (SMART, NUMBER_DOMAIN, "P2_hysteresis"): 8.0,
    (SMART, SELECT_DOMAIN, "P2_control_mode"): "all",
    (SMART, BINARY_SENSOR_DOMAIN, "P3"): STATE_OFF,
    (SMART, SENSOR_DOMAIN, "P4"): 25.5,
    (SMART, SENSOR_DOMAIN, "P9"): -2.5,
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


async def _select_call(hass: HomeAssistant, entity_id: str, option: str) -> None:
    """调用 select.select_option（阻塞到执行完成）。"""
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, "option": option},
        blocking=True,
    )


async def _number_call(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """调用 number.set_value（阻塞到执行完成）。"""
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, "value": value},
        blocking=True,
    )


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """浮点期望按数值比较（状态字符串可能为 19.5 或 19.50），其余按字符串比较。"""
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
def fresh_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 V_FRESH_P 设备。"""
    return _find_device(devices, FRESH)


@pytest.fixture
def smart_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_DN 设备。"""
    return _find_device(devices, SMART)


# ============================================================================
# === 设备层：实体集合、model、实体属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestDeviceLevel:
    """V_FRESH_P、SL_DN 各一台：实体注册表集合、设备注册表条目、实体属性。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：V_FRESH_P 为 climate、select F2 与
        MODE_function、sensor T 共 4 个；SL_DN 为 climate、binary_sensor P3、P2 的 2 个
        数值与 1 个选项、sensor P4、P9 共 7 个，不多不少。

        〔基线〕p59-p61 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)
        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }

        assert _registry_entities(hass, device) == expected
        assert len(expected) == {FRESH: 4, SMART: 7}[devtype]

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

    async def test_g3_fresh_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, fresh_device: dict[str, Any]
    ):
        """G3 V_FRESH_P climate：hvac_modes 为 off、fan_only（与 main 一致），预设
        manual、timer，风速 off、low、medium、high，没有目标温度；初始：工厂 O 关、MODE
        为 0b0101、F1 为 45、T 的 v 为 22.0。两个 select 初始为低档与热交换。

        〔基线〕p59-60；映射〔配置〕。
        """
        entity_id = _climate_id(hass, fresh_device)
        attributes = _state(hass, entity_id).attributes

        assert _state(hass, entity_id).state == HVACMode.OFF
        assert list(attributes["hvac_modes"]) == [HVACMode.OFF, HVACMode.FAN_ONLY]
        assert list(attributes["preset_modes"]) == ["manual", "timer"]
        assert list(attributes["fan_modes"]) == ["off", "low", "medium", "high"]
        assert attributes["preset_mode"] == "manual"
        assert attributes["fan_mode"] == "medium"
        assert attributes["current_temperature"] == 22.0
        assert attributes["supported_features"] == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
        )
        exhaust = _entity_id(hass, SELECT_DOMAIN, fresh_device, "F2")
        function = _entity_id(hass, SELECT_DOMAIN, fresh_device, "MODE_function")
        assert _state(hass, exhaust).state == "low"
        assert _attr(hass, exhaust, "options") == ["off", "low", "medium", "high"]
        assert _state(hass, function).state == "heat_exchange"
        assert _attr(hass, function, "options") == ["heat_exchange", "anti_frost"]

    async def test_g4_smart_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, smart_device: dict[str, Any]
    ):
        """G4 SL_DN climate：hvac_modes 为 off、heat，范围 7 至 35，步长 0.5；初始：
        工厂 P1 关、P8 的 v 为 23.0、P4 的 v 为 21.0；P2 为 1032（限温 8+17、回差 0.5、
        控温模式 1）。P2 的三个实体都是配置类。

        〔基线〕p60-61 P1、P2、P4、P8；范围〔配置〕（HA 默认值）。
        """
        entity_id = _climate_id(hass, smart_device)
        attributes = _state(hass, entity_id).attributes

        assert _state(hass, entity_id).state == HVACMode.OFF
        assert list(attributes["hvac_modes"]) == [HVACMode.OFF, HVACMode.HEAT]
        assert "fan_modes" not in attributes
        assert "preset_modes" not in attributes
        assert (attributes["min_temp"], attributes["max_temp"]) == (7.0, 35.0)
        assert attributes["target_temp_step"] == 0.5
        assert attributes["temperature"] == 23.0
        assert attributes["current_temperature"] == 21.0
        assert attributes["supported_features"] == (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        registry = er.async_get(hass)
        for domain, key, value in (
            (NUMBER_DOMAIN, "P2_temp_limit", 25.0),
            (NUMBER_DOMAIN, "P2_hysteresis", 0.5),
            (SELECT_DOMAIN, "P2_control_mode", "in"),
        ):
            config_id = _entity_id(hass, domain, smart_device, key)
            _assert_state_matches(hass, config_id, value)
            assert registry.async_get(config_id).entity_category is (
                EntityCategory.CONFIG
            )

    async def test_g6_smart_binary_sensor_description_and_initial_state(
        self, hass: HomeAssistant, smart_device: dict[str, Any]
    ):
        """G6 binary_sensor P3：key P3、device_class opening、处理器
        type_bit_0_switch；初始：工厂 type 0x81 → on。

        〔基线〕p60 P3 type 0x80 阀门关、0x81 阀门开；设备类与处理器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, smart_device, "P3")
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description
        state = _state(hass, entity_id)

        assert description.key == "P3"
        assert description.device_class == "opening"
        assert description.ios["P3"].processor_type == "type_bit_0_switch"
        assert state.state == STATE_ON
        assert state.attributes.get("device_class") == "opening"

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "state_class", "factory"),
        SENSOR_META,
        ids=SENSOR_META_IDS,
    )
    async def test_g7_sensor_description_and_initial_value(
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
        """G7 sensor 实体描述与状态属性：key 为 IO 键、device_class、单位、
        state_class；初始为工厂值。

        〔基线〕p60 T 与 p61 P4、P9 单位为摄氏度；设备类、单位与状态类〔配置〕。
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


# ============================================================================
# === V_FRESH_P climate：O 开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshPower:
    """O：type 为奇数表示打开（fan_only），为偶数表示关闭，与 val 无关。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"),
        [
            (TYPE_ON, 1, HVACMode.FAN_ONLY),
            (TYPE_OFF, 0, HVACMode.OFF),
            (1, 0, HVACMode.FAN_ONLY),
            (0, 1, HVACMode.OFF),
        ],
        ids=["type-0x81", "type-0x80", "odd-val-0", "even-val-1"],
    )
    async def test_o1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_type: int,
        val: int,
        expected: str,
    ):
        """O1 逐实体信号 O {type, val}：type 为奇数 → fan_only，type 为偶数 → off，与 val
        无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p59
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val。
        """
        entity_id = _climate_id(hass, fresh_device)
        seed_type = TYPE_OFF if expected == HVACMode.FAN_ONLY else TYPE_ON
        await _push_entity_update(
            hass, fresh_device, "O", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, fresh_device, "O", {"type": io_type, "val": val}
        )

        assert _state(hass, entity_id).state == expected

    async def test_o2_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        fresh_device: dict[str, Any],
    ):
        """O2 全局刷新：hub 整表替换，O 改为 {type 0x81, val 1} → fan_only；去掉 O →
        unknown（不是 unavailable）；换回原表 → 回到 off。装载时交给 hub 的设备
        列表（夹具对象）不变（type 仍为 0x80）。

        〔基线〕p59 type%2==1 表示打开；缺 IO 为未知〔配置〕。
        """
        entity_id = _climate_id(hass, fresh_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FRESH, {"O": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY
        assert fresh_device["data"]["O"]["type"] == TYPE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FRESH, ("O",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_o3_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """O3 经 climate.turn_on：下发恰一条单命令 (O, 0x81, 1)，val 为 int，成功后
        状态为 fan_only。

        〔基线〕p59 打开下发 type=0x81,val=1。
        """
        entity_id = _climate_id(hass, fresh_device)
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, fresh_device, [("O", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY

    async def test_o4_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """O4 经 climate.turn_off：下发恰一条单命令 (O, 0x80, 0)，val 为 int，成功后
        状态为 off。

        先推送 type 0x81 使状态为 fan_only。〔基线〕p59 关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "O", {"type": TYPE_ON, "val": 1}
        )
        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, fresh_device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, HVACMode.OFF),
            (SERVICE_TURN_OFF, TYPE_ON, HVACMode.FAN_ONLY),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_o5_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """O5 下发返回非 0：turn_on（初始 off）与 turn_off（先推送 type 0x81 为开机）
        都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, fresh_device)
        await _push_entity_update(
            hass, fresh_device, "O", {"type": start_type, "val": 0}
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
# === V_FRESH_P：F1 送风机、F2 排风机、MODE ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshFansAndMode:
    """F1 是 climate 的风速，F2 是 select；MODE 两个字段互相独立。"""

    @staticmethod
    def _fan_state(hass: HomeAssistant, device: dict[str, Any], io_key: str) -> Any:
        """F1 取 climate 的 fan_mode，F2 取 select 的状态。"""
        if io_key == "F1":
            return _attr(hass, _climate_id(hass, device), "fan_mode")
        return _state(hass, _entity_id(hass, SELECT_DOMAIN, device, io_key)).state

    @staticmethod
    async def _set_fan(hass, device: dict[str, Any], io_key: str, speed: str) -> None:
        if io_key == "F1":
            await _climate_call(
                hass, SERVICE_SET_FAN_MODE, _climate_id(hass, device), fan_mode=speed
            )
        else:
            await _select_call(
                hass, _entity_id(hass, SELECT_DOMAIN, device, io_key), speed
            )

    @pytest.mark.parametrize(("io_key", "factory"), FANS, ids=FAN_IDS)
    @pytest.mark.parametrize(("val", "expected"), FAN_CASES, ids=FAN_CASE_IDS)
    async def test_f1_fan_entity_update_decodes_ranges(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_key: str,
        factory: str,
        val: int,
        expected: str,
    ):
        """F1 逐实体信号 {val} 与 {val, v}：0 → off、小于 30 → low、小于 65 → medium、
        大于等于 65 → high，0 不是缺值；负数没有定义 → 未知。

        〔基线〕p60 F1、F2 属性值描述。
        """
        assert self._fan_state(hass, fresh_device, io_key) == factory

        for io_data in ({"val": val}, {"val": val, "v": val}):
            await _push_entity_update(hass, fresh_device, io_key, {"val": -1})
            assert self._fan_state(hass, fresh_device, io_key) in (None, STATE_UNKNOWN)
            await _push_entity_update(hass, fresh_device, io_key, io_data)
            assert self._fan_state(hass, fresh_device, io_key) == expected

    @pytest.mark.parametrize(("io_key", "factory"), FANS, ids=FAN_IDS)
    async def test_f2_fan_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        fresh_device: dict[str, Any],
        io_key: str,
        factory: str,
    ):
        """F2 全局刷新：hub 整表替换，F1、F2 改为 val 75 → high；去掉该 IO → 未知；
        换回原表 → 回到工厂值。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p60 val 为风速；缺 IO 为未知〔配置〕。
        """
        factory_val = fresh_device["data"][io_key]["val"]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FRESH, {io_key: {"val": 75}})
        )
        assert self._fan_state(hass, fresh_device, io_key) == "high"
        assert fresh_device["data"][io_key]["val"] == factory_val
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FRESH, (io_key,))
        )
        assert self._fan_state(hass, fresh_device, io_key) in (None, STATE_UNKNOWN)
        await _refresh_with_table(hass, entry, devices)

        assert self._fan_state(hass, fresh_device, io_key) == factory

    @pytest.mark.parametrize("io_key", ["F1", "F2"], ids=FAN_IDS)
    @pytest.mark.parametrize(("speed", "val"), FAN_COMMANDS, ids=FAN_COMMAND_IDS)
    async def test_f3_set_fan_sends_pdf_values_with_current_type(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        io_key: str,
        speed: str,
        val: int,
    ):
        """F3 设风速下发恰一条 (F1 或 F2, 当前 type, 0、15、45、75)，不开机。

        〔基线〕p60 停止 0、低档 15、中档 45、高档 75，type 保持原样。
        """
        await _push_entity_update(
            hass, fresh_device, io_key, {"type": TYPE_CURRENT, "val": 50}
        )

        await self._set_fan(hass, fresh_device, io_key, speed)

        _assert_commands(mock_client, fresh_device, [(io_key, TYPE_CURRENT, val)])
        assert self._fan_state(hass, fresh_device, io_key) == speed
        assert _state(hass, _climate_id(hass, fresh_device)).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("val", "preset", "function"),
        [
            (0b0101, "manual", "heat_exchange"),
            (0b0110, "timer", "heat_exchange"),
            (0b1001, "manual", "anti_frost"),
            (0b1010, "timer", "anti_frost"),
            (0b0000, None, STATE_UNKNOWN),
            (0b1111, None, STATE_UNKNOWN),
            (0x10, None, STATE_UNKNOWN),
        ],
        ids=[
            "manual-exchange",
            "timer-exchange",
            "manual-frost",
            "timer-frost",
            "all-zero",
            "all-one",
            "hex-0x10",
        ],
    )
    async def test_m1_mode_decodes_two_fields(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        val: int,
        preset: str | None,
        function: str,
    ):
        """M1 MODE 的 0-1 位为手动、定时，2-3 位为热交换、防霜冻，00 与 11 没有定义。

        〔基线〕p59 MODE：0x01、0x10 为两位字段的二进制写法，其它值则为未知。
        """
        await _push_entity_update(hass, fresh_device, "MODE", {"val": val})

        climate_id = _climate_id(hass, fresh_device)
        function_id = _entity_id(hass, SELECT_DOMAIN, fresh_device, "MODE_function")
        assert _attr(hass, climate_id, "preset_mode") == preset
        assert _state(hass, function_id).state == function

    async def test_m2_mode_writes_keep_the_other_bits(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """M2 MODE 带其他位 0x30：设定时只改 0-1 位，设防霜冻只改 2-3 位，再设手动；设备
        没有回推时后一条也带着前一条的修改。

        〔基线〕p59 type 保持当前值，val 设置模式；保留其余位〔配置〕。
        """
        climate_id = _climate_id(hass, fresh_device)
        function_id = _entity_id(hass, SELECT_DOMAIN, fresh_device, "MODE_function")
        await _push_entity_update(
            hass, fresh_device, "MODE", {"type": TYPE_CURRENT, "val": 0x30 | 0b0101}
        )

        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, climate_id, preset_mode="timer"
        )
        await _select_call(hass, function_id, "anti_frost")
        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, climate_id, preset_mode="manual"
        )

        _assert_commands(
            mock_client,
            fresh_device,
            [
                ("MODE", TYPE_CURRENT, 0x30 | 0b0110),
                ("MODE", TYPE_CURRENT, 0x30 | 0b1010),
                ("MODE", TYPE_CURRENT, 0x30 | 0b1001),
            ],
        )
        assert _attr(hass, climate_id, "preset_mode") == "manual"
        assert _state(hass, function_id).state == "anti_frost"

    @pytest.mark.parametrize("known_type", [False, True], ids=["unknown-type", "failed"])
    async def test_e1_not_sent_or_failed_keeps_state(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
        known_type: bool,
    ):
        """E1 MODE、F1、F2 的当前 type 未知时（工厂数据没有 type）抛 io_state_unknown，
        不下发；命令返回非 0 时抛 command_failed；状态都不变。

        〔基线〕p59-60 type 保持当前值，PDF 没有给出数值，不能猜。
        """
        climate_id = _climate_id(hass, fresh_device)
        function_id = _entity_id(hass, SELECT_DOMAIN, fresh_device, "MODE_function")
        exhaust_id = _entity_id(hass, SELECT_DOMAIN, fresh_device, "F2")
        if known_type:
            mock_client.async_send_single_command.return_value = 1
            for io_key in ("MODE", "F1", "F2"):
                io_data = {"type": TYPE_CURRENT, **fresh_device["data"][io_key]}
                await _push_entity_update(hass, fresh_device, io_key, io_data)
        entity_ids = (climate_id, function_id, exhaust_id)
        before = [_state(hass, entity_id) for entity_id in entity_ids]

        for action in (
            lambda: _climate_call(
                hass, SERVICE_SET_PRESET_MODE, climate_id, preset_mode="timer"
            ),
            lambda: self._set_fan(hass, fresh_device, "F1", "high"),
            lambda: self._set_fan(hass, fresh_device, "F2", "high"),
            lambda: _select_call(hass, function_id, "anti_frost"),
        ):
            with pytest.raises(HomeAssistantError) as exc_info:
                await action()
            assert exc_info.value.translation_key == (
                "command_failed" if known_type else "io_state_unknown"
            )

        assert mock_client.async_send_single_command.await_count == (
            4 if known_type else 0
        )
        assert [_state(hass, entity_id) for entity_id in entity_ids] == before


# ============================================================================
# === V_FRESH_P sensor：T 当前温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshTemperature:
    """T：带实际值 v 的当前温度。"""

    @pytest.mark.parametrize(
        ("io_data", "expected"), FRESH_T_PUSH_CASES, ids=FRESH_T_PUSH_IDS
    )
    async def test_t1_temperature_entity_update_values(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 sensor T 逐实体信号：有 v 取 v（25.5 → 25.5）；缺 v 时 type 0x08、val
        195 → 19.5，val 0xFFF6 按 16 位有符号数 → -1.0。

        工厂值为 22.0，推送值均不同。〔基线〕p60 T 的 val 除以 10 为真实温度，v 为实际
        值；〔附录〕3.5.1。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, "T")
        assert _float_state(hass, entity_id) == 22.0

        await _push_entity_update(hass, fresh_device, "T", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_t2_temperature_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """T2 sensor T 逐实体信号推送 {} 或 val 为非数值字符串 → unknown，实体保持
        可用，不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, "T")
        await _push_entity_update(
            hass, fresh_device, "T", {"type": 0x08, "val": 255, "v": 25.5}
        )
        assert _float_state(hass, entity_id) == 25.5

        await _push_entity_update(hass, fresh_device, "T", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_t3_temperature_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        fresh_device: dict[str, Any],
    ):
        """T3 全局刷新：hub 整表替换，先 {v 31.5} → 31.5；再去掉 v → 按 val 换算得
        29.5；去掉 T → unknown（不是 unavailable）；换回原表 → 回到 22.0。

        〔附录〕3.5.1；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, "T")

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(FRESH, {"T": {"type": 0x08, "val": 315, "v": 31.5}}),
        )
        assert _float_state(hass, entity_id) == 31.5
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FRESH, {"T": {"type": 0x08, "val": 295}})
        )
        assert _float_state(hass, entity_id) == 29.5
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FRESH, ("T",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, entity_id) == 22.0


# ============================================================================
# === SL_DN climate：P1 开关、P8 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestSmartClimate:
    """P1：type 为奇数表示打开，为偶数表示关闭；没有模式 IO，打开后状态为 heat。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"),
        [
            (TYPE_ON, 1, HVACMode.HEAT),
            (0x01, 0, HVACMode.HEAT),
            (TYPE_OFF, 0, HVACMode.OFF),
            (0x00, 1, HVACMode.OFF),
        ],
        ids=["type-0x81", "odd-val-0", "type-0x80", "even-val-1"],
    )
    async def test_c1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        io_type: int,
        val: int,
        expected: str,
    ):
        """C1 逐实体信号 P1 {type, val}：type 为奇数 → heat（地暖没有模式
        IO），type 为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p60
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val；heat〔配置〕。
        """
        entity_id = _climate_id(hass, smart_device)
        seed_type = TYPE_ON if expected == HVACMode.OFF else TYPE_OFF
        await _push_entity_update(
            hass, smart_device, "P1", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, smart_device, "P1", {"type": io_type, "val": val}
        )

        assert _state(hass, entity_id).state == expected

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
    async def test_c2_invalid_type_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        io_data: dict[str, Any],
    ):
        """C2 逐实体信号 P1 的 type 不是 int（字符串、bool、None）或缺 type →
        unknown，实体保持可用，不当作关闭。

        先推送 type 0x80 使状态为 off。〔推论〕开关机只信任 int 的 type。
        """
        entity_id = _climate_id(hass, smart_device)
        await _push_entity_update(
            hass, smart_device, "P1", {"type": TYPE_OFF, "val": 0}
        )
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _push_entity_update(hass, smart_device, "P1", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_c3_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, smart_device: dict[str, Any]
    ):
        """C3 全局刷新：hub 整表替换，P1 改为 {type 0x81, val 1} → heat；再改回
        {type 0x80, val 0} → off。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p60 type%2==1 表示打开；heat〔配置〕。
        """
        entity_id = _climate_id(hass, smart_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SMART, {"P1": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert smart_device["data"]["P1"]["type"] == TYPE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SMART, {"P1": {"type": TYPE_OFF, "val": 0}})
        )

        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_c4_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C4 经 climate.turn_on：下发恰一条单命令 (P1, 0x81, 1)，val 为 int，成功后
        状态从 off 变为 heat。

        〔基线〕p60 打开地暖下发 type=0x81,val=1；heat〔配置〕。
        """
        entity_id = _climate_id(hass, smart_device)
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, smart_device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == HVACMode.HEAT

    async def test_c5_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C5 经 climate.turn_off：下发恰一条单命令 (P1, 0x80, 0)，val 为 int，成功后
        状态为 off。

        先推送 type 0x81 使状态为 heat。〔基线〕p60 关闭地暖下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, smart_device)
        await _push_entity_update(
            hass, smart_device, "P1", {"type": TYPE_ON, "val": 1}
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, smart_device, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, HVACMode.OFF),
            (SERVICE_TURN_OFF, TYPE_ON, HVACMode.HEAT),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_c6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """C6 下发返回非 0：turn_on（初始 off）与 turn_off（先推送 type 0x81 为
        heat）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, smart_device)
        await _push_entity_update(
            hass, smart_device, "P1", {"type": start_type, "val": 0}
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

    async def test_c7_unsupported_services_rejected(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C7 climate.set_hvac_mode(cool) 抛 ServiceValidationError；
        climate.set_fan_mode 抛 ServiceNotSupported；都不下发命令，状态保持 off。

        〔基线〕p60-61 地暖没有制冷与风速。
        """
        entity_id = _climate_id(hass, smart_device)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.COOL.value
            )
        with pytest.raises(ServiceNotSupported):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode="low")

        mock_client.async_send_single_command.assert_not_called()
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(22.5, 225), (7.0, 70), (35.0, 350), (22.7, 225)],
        ids=["22-5", "min-7", "max-35", "round-to-0-5"],
    )
    async def test_c8_set_hvac_mode_and_temperature(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """C8 set_hvac_mode(heat) 只下发 (P1, 0x81, 1)；set_temperature 下发 (P8, 当前
        type, 温度乘 10)，按 0.5 取整。

        〔基线〕p60 P1；p61 P8 精度 0.5，修改 val 时 type 保持当前值。
        """
        entity_id = _climate_id(hass, smart_device)
        await _push_entity_update(
            hass, smart_device, "P8", {"type": TYPE_CURRENT, "val": 200}
        )
        assert _attr(hass, entity_id, "temperature") == 20.0

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
        )
        await _climate_call(
            hass, SERVICE_SET_TEMPERATURE, entity_id, **{ATTR_TEMPERATURE: temperature}
        )

        _assert_commands(
            mock_client, smart_device, [("P1", TYPE_ON, 1), ("P8", TYPE_CURRENT, val)]
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert _attr(hass, entity_id, "temperature") == val / 10


# ============================================================================
# === SL_DN P2：温度限制、回差、控温模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestSmartConfig:
    """P2 的 val：bit0-5 温度限制 17+val，bit6-9 回差 (v+1)*0.5，bit10-11 控温模式。"""

    # 温度限制 8、回差 3、控温模式 1，另带一个表外的 bit12
    VAL = 8 | (3 << 6) | (1 << 10) | (1 << 12)

    async def _push_p2(self, hass, device, val: int = VAL) -> None:
        await _push_entity_update(
            hass, device, "P2", {"type": TYPE_CURRENT, "val": val, "v": val}
        )

    @pytest.mark.parametrize(
        ("key", "value", "new_value", "new_val", "limits"),
        [
            ("P2_temp_limit", 25.0, 80.0, VAL | 0x3F, (17, 80, 1)),
            ("P2_hysteresis", 2.0, 8.0, VAL | (15 << 6), (0.5, 8.0, 0.5)),
            ("P2_hysteresis", 2.0, 0.5, VAL & ~(15 << 6), (0.5, 8.0, 0.5)),
        ],
        ids=["temp-limit", "hysteresis-max", "hysteresis-min"],
    )
    async def test_n1_numbers_read_and_write_their_bits(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
        key: str,
        value: float,
        new_value: float,
        new_val: int,
        limits: tuple[float, float, float],
    ):
        """N1 按公式读数，设值只改对应位段。〔基线〕p60 P2，type 保持当前值。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, smart_device, key)
        await self._push_p2(hass, smart_device)
        attributes = _state(hass, entity_id).attributes
        assert _float_state(hass, entity_id) == value
        assert (attributes["min"], attributes["max"], attributes["step"]) == limits

        await _number_call(hass, entity_id, new_value)

        _assert_commands(mock_client, smart_device, [("P2", TYPE_CURRENT, new_val)])
        assert _float_state(hass, entity_id) == new_value

    @pytest.mark.parametrize(
        ("start", "option", "expected"),
        [(0, "in", 0), (1, "in", 1), (3, "in", 0), (1, "out", 2), (1, "all", 3)],
        ids=["in-0-stays", "in-1-stays", "all-to-in", "in-to-out", "in-to-all"],
    )
    async def test_n2_control_mode(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
        start: int,
        option: str,
        expected: int,
    ):
        """N2 0 与 1 都是 in，2 为 out，3 为 all；已经是 in 时保持原码。

        〔基线〕p60 控温模式 10-11 位。
        """
        entity_id = _entity_id(hass, SELECT_DOMAIN, smart_device, "P2_control_mode")
        rest = self.VAL & ~(3 << 10)
        await self._push_p2(hass, smart_device, rest | (start << 10))
        assert _state(hass, entity_id).state == ("all" if start == 3 else "in")

        await _select_call(hass, entity_id, option)

        _assert_commands(
            mock_client, smart_device, [("P2", TYPE_CURRENT, rest | (expected << 10))]
        )
        assert _state(hass, entity_id).state == option

    async def test_n3_not_sent_when_current_type_unknown(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """N3 P2、P8 的推送不带 type 时：抛 io_state_unknown，不下发。

        〔基线〕p60-61 type 保持当前值，PDF 没有给出数值，不能猜。
        """
        for io_key in ("P2", "P8"):
            await _push_entity_update(hass, smart_device, io_key, {"val": 230})

        for action in (
            lambda: _number_call(
                hass, _entity_id(hass, NUMBER_DOMAIN, smart_device, "P2_temp_limit"), 30
            ),
            lambda: _select_call(
                hass,
                _entity_id(hass, SELECT_DOMAIN, smart_device, "P2_control_mode"),
                "all",
            ),
            lambda: _climate_call(
                hass,
                SERVICE_SET_TEMPERATURE,
                _climate_id(hass, smart_device),
                **{ATTR_TEMPERATURE: 25.0},
            ),
        ):
            with pytest.raises(ServiceValidationError) as exc_info:
                await action()
            assert exc_info.value.translation_key == "io_state_unknown"

        mock_client.async_send_single_command.assert_not_called()


# ============================================================================
# === SL_DN binary_sensor P3：阀门状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestSmartValve:
    """P3：type 0x80 阀门关、0x81 阀门开；val 为浮点电量统计，状态不看 val。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"),
        [
            (TYPE_OFF, 12.5, STATE_OFF),
            (TYPE_ON, 3.75, STATE_ON),
            (TYPE_OFF, 0, STATE_OFF),
            (TYPE_ON, 1, STATE_ON),
        ],
        ids=["off-float-val", "on-float-val", "off-int-val", "on-int-val"],
    )
    async def test_v1_entity_update_follows_type(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        io_type: int,
        val: float,
        expected: str,
    ):
        """V1 逐实体信号 P3 {type, val}：type 0x80 → off，type 0x81 → on，val 为浮点或
        整数都不影响。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p60 P3 type
        0x80 阀门关、0x81 阀门开，val 为浮点数值的电量统计。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, smart_device, "P3")
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, smart_device, "P3", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, smart_device, "P3", {"type": io_type, "val": val}
        )

        assert _state(hass, entity_id).state == expected

    async def test_v2_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        smart_device: dict[str, Any],
    ):
        """V2 全局刷新：hub 整表替换，P3 改为 type 0x80 → off；去掉 P3 → unknown（不是
        unavailable）；换回原表 → 回到 on。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p60 P3；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, smart_device, "P3")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SMART, {"P3": {"type": TYPE_OFF, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert smart_device["data"]["P3"]["type"] == TYPE_ON
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(SMART, ("P3",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_ON


# ============================================================================
# === SL_DN sensor：P4 室内温度、P9 底板温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestSmartTemperatures:
    """P4、P9：val 除以 10 为实际温度；0 与负值都是有效值。"""

    @pytest.mark.parametrize(
        ("io_key", "factory"), SMART_TEMPERATURES, ids=SMART_TEMPERATURE_IDS
    )
    @pytest.mark.parametrize(
        ("io_data", "expected"),
        SMART_TEMPERATURE_PUSH_CASES,
        ids=SMART_TEMPERATURE_PUSH_IDS,
    )
    async def test_p1_entity_update_values(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        io_key: str,
        factory: float,
        io_data: dict[str, Any],
        expected: float,
    ):
        """P1 逐实体信号：val 255 → 25.5，val 0 → 0.0（0 不是缺值），val -25 →
        -2.5。

        工厂值为 P4 的 21.0 与 P9 的 24.0，推送值均不同。〔基线〕p61 P4、P9 val 除以
        10 为真实温度值。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, smart_device, io_key)
        assert _float_state(hass, entity_id) == factory

        await _push_entity_update(hass, smart_device, io_key, io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize("io_key", ["P4", "P9"], ids=SMART_TEMPERATURE_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{}, {"val": "bad"}],
        ids=["empty", "non-numeric-string"],
    )
    async def test_p2_invalid_push_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
    ):
        """P2 逐实体信号推送 {} 或 val 为非数值字符串 → unknown，实体保持可用，
        不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, smart_device, io_key)
        await _push_entity_update(hass, smart_device, io_key, {"val": 255})
        assert _float_state(hass, entity_id) == 25.5

        await _push_entity_update(hass, smart_device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("io_key", "factory"), SMART_TEMPERATURES, ids=SMART_TEMPERATURE_IDS
    )
    async def test_p3_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        smart_device: dict[str, Any],
        io_key: str,
        factory: float,
    ):
        """P3 全局刷新：hub 整表替换，val 255 → 25.5；去掉该 IO → unknown（不是
        unavailable）；换回原表 → 回到工厂值。装载时交给 hub 的设备列表（夹具对象）
        不变。

        〔基线〕p61 取值规则；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, smart_device, io_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SMART, {io_key: {"val": 255}})
        )
        assert _float_state(hass, entity_id) == 25.5
        assert smart_device["data"][io_key]["v"] == factory
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(SMART, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, entity_id) == factory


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
        """A1 缺设备：hub 整表替换去掉该设备 → 该设备的实体全部 unavailable。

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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新；共用同一
        IO 的实体一起恢复，同一设备的其余实体仍为 unavailable。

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
        before = {
            other: hass.states.get(other).state for other in entity_ids.values()
        }
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        _assert_state_matches(hass, entity_id, expected)
        for (_, other_key), other_id in entity_ids.items():
            restored = push_io in _entity_ios(devtype, other_key)
            if not restored:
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
        带新值的表 → 全部实体可用且取刷新后的值。装载时的设备列表不变。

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
        """A4 设备仍在表中但 data 为空字典 → 全部实体 unknown（不是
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
