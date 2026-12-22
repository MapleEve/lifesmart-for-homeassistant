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
  本文件取 2.9.7 与 2.9.8 的 2 个型号，共 8 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- switch 的下发走 switch.turn_on 与 switch.turn_off，climate 的下发走 climate 服务；
  下发断言 mock_client 的 async_send_single_command；
- 〔配置〕V_FRESH_P 的设备配置没有 climate 平台：O 出 switch，F1、F2、T 出 sensor 共
  4 个实体；MODE 的位定义（p59）在设备配置里没有映射，不出任何实体；
- 〔基线〕p60 V_FRESH_P 的 F1 为送风机、F2 为排风机，val 0 停止、小于 30 低档、小于 65
  中档、大于等于 65 高档，下发 0、15、45、75；〔配置〕F1、F2 没有设备类与单位，val
  原样显示为字符串，不经数值过滤；
- 〔配置〕SL_DN 的设备配置没有 climate_config，climate 实体只有开关机：hvac_modes 只有
  off，特性只有 TURN_ON 与 TURN_OFF；P2（模式位）与 P8（目标温度）不对外暴露，也没有
  对应实体；
- 〔推论〕没有 climate_config 时开机后没有模式 IO 可以解析，climate 状态为 unknown，
  实体保持可用；type 为偶数时状态为 off；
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
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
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

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    FRESH: (
        (SWITCH_DOMAIN, "O"),
        (SENSOR_DOMAIN, "F1"),
        (SENSOR_DOMAIN, "F2"),
        (SENSOR_DOMAIN, "T"),
    ),
    SMART: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P9"),
    ),
}
# V_FRESH_P 的 MODE 没有实体，用来核对任何平台都没有为它注册实体。
NO_ENTITY_DOMAINS = [
    CLIMATE_DOMAIN,
    SWITCH_DOMAIN,
    SENSOR_DOMAIN,
    BINARY_SENSOR_DOMAIN,
    "number",
    "select",
]

# sensor (devtype, IO 键, 设备类, 单位, 状态类, 工厂状态)。〔基线〕p60 F1、F2、T 与 p61 P4、
# P9；设备类、单位与状态类〔配置〕：F1、F2 为风速原值，没有设备类、单位与状态类。
SENSOR_META = [
    (FRESH, "F1", None, None, None, "45"),
    (FRESH, "F2", None, None, None, "15"),
    (FRESH, "T", "temperature", "°C", "measurement", 22.0),
    (SMART, "P4", "temperature", "°C", "measurement", 21.0),
    (SMART, "P9", "temperature", "°C", "measurement", 24.0),
]
SENSOR_META_IDS = ["fresh-f1", "fresh-f2", "fresh-t", "smart-p4", "smart-p9"]

# 风速 sensor (IO 键, 工厂 val)。〔基线〕p60 风速 val 0 停止、15 低档、45 中档、75 高档。
FAN_SENSORS = [("F1", 45), ("F2", 15)]
FAN_SENSOR_IDS = ["f1-supply", "f2-exhaust"]
FAN_VALUES = [0, 15, 45, 75]
FAN_VALUE_IDS = ["stop", "low-15", "medium-45", "high-75"]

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

# 缺设备后用来恢复可用的推送 (推送 IO 键, 推送值, 期望状态)。浮点期望按数值比较。
AVAIL_PUSH: dict[tuple[str, str, str | None], tuple[str, dict[str, Any], Any]] = {
    (FRESH, SWITCH_DOMAIN, "O"): ("O", {"type": TYPE_ON, "val": 1}, STATE_ON),
    (FRESH, SENSOR_DOMAIN, "F1"): ("F1", {"val": 75}, "75"),
    (FRESH, SENSOR_DOMAIN, "F2"): ("F2", {"val": 0}, "0"),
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
    (SMART, SENSOR_DOMAIN, "P4"): ("P4", {"val": 255}, 25.5),
    (SMART, SENSOR_DOMAIN, "P9"): ("P9", {"val": 255}, 25.5),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    FRESH: {
        "O": {"type": TYPE_ON, "val": 1},
        "F1": {"val": 75},
        "F2": {"val": 0},
        "T": {"type": 0x08, "val": 195},
    },
    SMART: {
        "P1": {"type": TYPE_OFF, "val": 0},
        "P3": {"type": TYPE_OFF, "val": 0},
        "P4": {"val": 255},
        "P9": {"val": -25},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (FRESH, SWITCH_DOMAIN, "O"): STATE_ON,
    (FRESH, SENSOR_DOMAIN, "F1"): "75",
    (FRESH, SENSOR_DOMAIN, "F2"): "0",
    (FRESH, SENSOR_DOMAIN, "T"): 19.5,
    (SMART, CLIMATE_DOMAIN, None): HVACMode.OFF,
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


async def _switch_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 switch 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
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
        """G1 实体注册表集合恰为 SPEC_ENTITIES：每台 4 个实体。V_FRESH_P 为 switch
        O、sensor F1、F2、T；SL_DN 为 climate、binary_sensor P3、sensor P4、P9，不多
        不少。

        〔基线〕p59-p61 IO idx 列；平台归属〔配置〕。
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

    async def test_g3_fresh_mode_creates_no_entity(
        self, hass: HomeAssistant, fresh_device: dict[str, Any]
    ):
        """G3 V_FRESH_P 的 MODE 不出任何实体：没有 climate 实体，设备条目下只有
        switch 与 sensor 两种平台，任何平台都没有为 MODE 的 unique_id 注册实体。

        〔配置〕p59 MODE 的位定义在设备配置里没有映射。
        """
        registry = er.async_get(hass)
        mode_unique_id = _unique_id(fresh_device, "MODE")
        domains = {domain for domain, _ in _registry_entities(hass, fresh_device)}

        assert domains == {SWITCH_DOMAIN, SENSOR_DOMAIN}
        for domain in NO_ENTITY_DOMAINS:
            assert registry.async_get_entity_id(domain, DOMAIN, mode_unique_id) is None
        assert (
            registry.async_get_entity_id(
                CLIMATE_DOMAIN, DOMAIN, _unique_id(fresh_device, None)
            )
            is None
        )

    async def test_g4_smart_climate_is_power_only(
        self, hass: HomeAssistant, smart_device: dict[str, Any]
    ):
        """G4 SL_DN climate 只有开关机：hvac_modes 恰为 [off]，特性恰为 TURN_ON 加
        TURN_OFF（P8 目标温度没有暴露）；初始：工厂 P1 type 0x80 → off。

        〔基线〕p60 P1 只定义开关；没有 climate_config 时只保留开关机〔配置〕。
        """
        entity_id = _climate_id(hass, smart_device)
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

    async def test_g5_fresh_switch_description_and_initial_state(
        self, hass: HomeAssistant, fresh_device: dict[str, Any]
    ):
        """G5 switch O 实体描述：key O、device_class switch、处理器
        type_bit_0_switch；命令只有 on 为 (0x81, 1)、off 为 (0x80, 0)；初始：工厂
        type 0x80 → off。

        〔基线〕p59 on 下发 type=0x81,val=1，off 下发 type=0x80,val=0；设备类与处理器
        〔配置〕。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, fresh_device, "O")
        description = _entity_object(hass, SWITCH_DOMAIN, entity_id).entity_description
        commands = description.ios["O"].commands
        state = _state(hass, entity_id)

        assert description.key == "O"
        assert description.device_class == "switch"
        assert description.ios["O"].processor_type == "type_bit_0_switch"
        assert set(commands) == {"on", "off"}
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "switch"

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
        state_class；F1、F2 三项均为空；初始为工厂值。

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
# === V_FRESH_P switch O：开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshSwitch:
    """O：type 为奇数表示打开，为偶数表示关闭，与 val 无关。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"),
        [
            (TYPE_ON, 1, STATE_ON),
            (TYPE_OFF, 0, STATE_OFF),
            (1, 0, STATE_ON),
            (0, 1, STATE_OFF),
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
        """O1 逐实体信号 O {type, val}：type 为奇数 → on，type 为偶数 → off，与 val
        无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p59
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, fresh_device, "O")
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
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
        """O2 全局刷新：hub 整表替换，O 改为 {type 0x81, val 1} → on；去掉 O →
        unknown（不是 unavailable）；换回原表 → 回到 off。装载时交给 hub 的设备
        列表（夹具对象）不变（type 仍为 0x80）。

        〔基线〕p59 type%2==1 表示打开；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, fresh_device, "O")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FRESH, {"O": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == STATE_ON
        assert fresh_device["data"]["O"]["type"] == TYPE_OFF
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FRESH, ("O",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_OFF

    async def test_o3_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """O3 经 HA switch.turn_on：下发恰一条单命令 (O, 0x81, 1)，val 为 int，成功后
        状态为 on。

        〔基线〕p59 打开下发 type=0x81,val=1。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, fresh_device, "O")
        assert _state(hass, entity_id).state == STATE_OFF

        await _switch_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, fresh_device, [("O", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_ON

    async def test_o4_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """O4 经 HA switch.turn_off：下发恰一条单命令 (O, 0x80, 0)，val 为 int，成功后
        状态为 off。

        先推送 type 0x81 使状态为 on。〔基线〕p59 关闭下发 type=0x80,val=0。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, fresh_device, "O")
        await _push_entity_update(
            hass, fresh_device, "O", {"type": TYPE_ON, "val": 1}
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _switch_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, fresh_device, [("O", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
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
        """O5 下发返回非 0：turn_on（初始 off）与 turn_off（先推送 type 0x81 为 on）
        都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, fresh_device, "O")
        await _push_entity_update(
            hass, fresh_device, "O", {"type": start_type, "val": 0}
        )
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _switch_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === V_FRESH_P sensor：F1 送风机、F2 排风机、T 当前温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestFreshSensors:
    """F1、F2：风速 val 原样显示为字符串；T：带实际值 v 的当前温度。"""

    @pytest.mark.parametrize(("io_key", "factory"), FAN_SENSORS, ids=FAN_SENSOR_IDS)
    @pytest.mark.parametrize("val", FAN_VALUES, ids=FAN_VALUE_IDS)
    async def test_f1_fan_entity_update_shows_raw_value(
        self,
        hass: HomeAssistant,
        fresh_device: dict[str, Any],
        io_key: str,
        factory: int,
        val: int,
    ):
        """F1 sensor F1、F2 逐实体信号 {val}：PDF 的停止 0、低档 15、中档 45、高档 75
        原样显示为字符串，不经数值过滤，0 不是缺值。

        先推送另一个值（目标不是 75 时推送 75，否则推送 0），确保每条用例都观察到一次
        变化；工厂值为 F1 的 45 与 F2 的 15。〔基线〕p60 F1、F2 val 0 停止、15 低档、
        45 中档、75 高档；无设备类〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)
        assert _state(hass, entity_id).state == str(factory)
        seed = 75 if val != 75 else 0
        await _push_entity_update(hass, fresh_device, io_key, {"val": seed})
        assert _state(hass, entity_id).state == str(seed)

        await _push_entity_update(hass, fresh_device, io_key, {"val": val})

        assert _state(hass, entity_id).state == str(val)

    @pytest.mark.parametrize(("io_key", "factory"), FAN_SENSORS, ids=FAN_SENSOR_IDS)
    async def test_f2_fan_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        fresh_device: dict[str, Any],
        io_key: str,
        factory: int,
    ):
        """F2 全局刷新：hub 整表替换，F1、F2 改为 val 75 → "75"；去掉该 IO →
        unknown（不是 unavailable）；换回原表 → 回到工厂值。装载时交给 hub 的设备
        列表（夹具对象）不变。

        〔基线〕p60 val 为风速；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, fresh_device, io_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(FRESH, {io_key: {"val": 75}})
        )
        assert _state(hass, entity_id).state == "75"
        assert fresh_device["data"][io_key]["val"] == factory
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(FRESH, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == str(factory)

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
# === SL_DN climate：P1 开关（只有开关机） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_thermostats_2_9")
class TestSmartClimate:
    """P1：type 为奇数表示打开，为偶数表示关闭；没有模式 IO，打开后状态为 unknown。"""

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
    async def test_c1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        io_type: int,
        val: int,
        expected: str,
    ):
        """C1 逐实体信号 P1 {type, val}：type 为奇数 → unknown（没有 climate_config，
        开机后无模式可解析），type 为偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p60
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val；unknown〔推论〕。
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
        """C3 全局刷新：hub 整表替换，P1 改为 {type 0x81, val 1} → unknown；再改回
        {type 0x80, val 0} → off。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p60 type%2==1 表示打开；unknown〔推论〕。
        """
        entity_id = _climate_id(hass, smart_device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SMART, {"P1": {"type": TYPE_ON, "val": 1}})
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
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
        状态从 off 变为 unknown（没有 climate_config，开机后无模式可解析）。

        〔基线〕p60 打开地暖下发 type=0x81,val=1；unknown〔推论〕。
        """
        entity_id = _climate_id(hass, smart_device)
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, smart_device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_c5_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        smart_device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C5 经 climate.turn_off：下发恰一条单命令 (P1, 0x80, 0)，val 为 int，成功后
        状态为 off。

        先推送 type 0x81 使状态为 unknown。〔基线〕p60 关闭地暖下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, smart_device)
        await _push_entity_update(
            hass, smart_device, "P1", {"type": TYPE_ON, "val": 1}
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, smart_device, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, HVACMode.OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_UNKNOWN),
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
        unknown）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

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
        """C7 climate.set_hvac_mode(heat) 抛 ServiceValidationError（hvac_modes 只有
        off）；climate.set_fan_mode 与 climate.set_temperature 抛 ServiceNotSupported
        （没有风速与目标温度特性）；都不下发命令，状态保持 off。

        〔基线〕p60 的 P2（模式位）与 p61 的 P8（目标温度）在设备配置里没有对外暴露
        〔配置〕。
        """
        entity_id = _climate_id(hass, smart_device)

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
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新；同一设备的
        其余 3 个实体仍为 unavailable。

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
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(devtype))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)

        _assert_state_matches(hass, entity_id, expected)
        for other_id in entity_ids.values():
            if other_id != entity_id:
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
