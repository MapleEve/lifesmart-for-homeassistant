"""
规格基线 2.6.12-2.6.15 云防系列逐 IO 测试（SL_DF_GG、SL_DF_MM、SL_DF_SR、SL_DF_BB）。

依据：规格基线 PDF v2.32 pp.43-45（2.6.12-2.6.15 表；SL_DF_GG 与 SL_DF_MM 在 p43，
SL_DF_MM 的 TR 与 SL_DF_SR 在 p44，SL_DF_BB 在 p45）、附录 3.1（p81 名称）、附录
3.5.1（p86-88 IO 实际值 v 的取值规则与 Java、Python 换算样例）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B8 命名工厂（经 setup_integration_sensors_2_6_7_to_2_7 装载 11 个型号
  各一台，本文件取 2.6.12-2.6.15 的 4 个型号）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- binary_sensor 按 type 奇偶取状态（type%2==1 为 on，val 忽略）；电量 V 与温度 T 有 v
  取 v（0 也算存在）；没有 v 时 T 的 val 除以 10（设备表写明，不看 type），V 为
  unknown（val 是原始电压）；
- 〔基线〕V 电量的 type%2==1 表示低电报警，由 binary_sensor V 给出；电量 sensor 只取
  实际值；
- siren 的下发走 siren.turn_on 与 siren.turn_off，只开放开与关两种能力，
  PDF p44 的「设置值并播放 type=0xff」「设置值并停止 type=0xfe」虽写在命令表里，
  但不开放为服务；
- 下发断言 mock_client 的 async_send_single_command。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.siren import DOMAIN as SIREN_DOMAIN, SirenEntityFeature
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
from homeassistant.exceptions import HomeAssistantError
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
# === 规格基线 2.6.12-2.6.15 参数表 ===
# ============================================================================

DEVTYPES = ["SL_DF_GG", "SL_DF_MM", "SL_DF_SR", "SL_DF_BB"]
DEVTYPE_IDS = ["sl-df-gg", "sl-df-mm", "sl-df-sr", "sl-df-bb"]

DEVTYPE = "SL_DF_SR"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    "SL_DF_GG": (
        (BINARY_SENSOR_DOMAIN, "A"),
        (BINARY_SENSOR_DOMAIN, "A2"),
        (BINARY_SENSOR_DOMAIN, "TR"),
        (BINARY_SENSOR_DOMAIN, "V"),
        (SENSOR_DOMAIN, "T"),
        (SENSOR_DOMAIN, "V"),
    ),
    "SL_DF_MM": (
        (BINARY_SENSOR_DOMAIN, "M"),
        (BINARY_SENSOR_DOMAIN, "TR"),
        (BINARY_SENSOR_DOMAIN, "V"),
        (SENSOR_DOMAIN, "T"),
        (SENSOR_DOMAIN, "V"),
    ),
    "SL_DF_SR": (
        (BINARY_SENSOR_DOMAIN, "SR"),
        (BINARY_SENSOR_DOMAIN, "TR"),
        (BINARY_SENSOR_DOMAIN, "V"),
        (SENSOR_DOMAIN, "T"),
        (SENSOR_DOMAIN, "V"),
        (SIREN_DOMAIN, "P1"),
        (NUMBER_DOMAIN, "P1_duration"),
        (NUMBER_DOMAIN, "P1_volume"),
        (SELECT_DOMAIN, "P1_tone"),
    ),
    "SL_DF_BB": (
        (BINARY_SENSOR_DOMAIN, "eB1"),
        (BINARY_SENSOR_DOMAIN, "eB2"),
        (BINARY_SENSOR_DOMAIN, "eB3"),
        (BINARY_SENSOR_DOMAIN, "eB4"),
        (BINARY_SENSOR_DOMAIN, "V"),
        (SENSOR_DOMAIN, "V"),
    ),
}

# 规格基线下发命令字面值。〔基线〕p44 P1 播放 type=0x81,val=1，停止 type=0x80,val=0；
# 设置值并播放 type=0xff，设置值并停止 type=0xfe。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_RAW_ON = 0xFF
TYPE_SET_RAW_OFF = 0xFE

# 开、关，加上 p44 的时长、音量、音频三个参数。
SIREN_FEATURES = (
    SirenEntityFeature.TURN_ON
    | SirenEntityFeature.TURN_OFF
    | SirenEntityFeature.DURATION
    | SirenEntityFeature.VOLUME_SET
    | SirenEntityFeature.TONES
)

# type 奇偶的 binary_sensor (devtype, IO 键, 设备类)。〔基线〕p43-45 type%2==1 表示打开、
# 侦测到移动、触发防拆、警铃播放、按键按下；设备类〔配置〕，遥控器按键没有设备类。
BINARY_CASES = [
    ("SL_DF_GG", "A", "door"),
    ("SL_DF_GG", "A2", "door"),
    ("SL_DF_GG", "TR", "tamper"),
    ("SL_DF_MM", "M", "motion"),
    ("SL_DF_MM", "TR", "tamper"),
    ("SL_DF_SR", "SR", "sound"),
    ("SL_DF_SR", "TR", "tamper"),
    ("SL_DF_BB", "eB1", None),
    ("SL_DF_BB", "eB2", None),
    ("SL_DF_BB", "eB3", None),
    ("SL_DF_BB", "eB4", None),
]
BINARY_KEY_CASES = [case[:2] for case in BINARY_CASES]
BINARY_IDS = [
    "sl-df-gg-a",
    "sl-df-gg-a2",
    "sl-df-gg-tr",
    "sl-df-mm-m",
    "sl-df-mm-tr",
    "sl-df-sr-sr",
    "sl-df-sr-tr",
    "sl-df-bb-eb1",
    "sl-df-bb-eb2",
    "sl-df-bb-eb3",
    "sl-df-bb-eb4",
]

# 带实际值 v 的 sensor (devtype, IO 键, 设备类, 单位, 工厂 v)。〔基线〕T 的 v 为实际温
# 度（单位 ℃），V 的 v 为剩余电量百分比 [0,100]；设备类、单位与状态类〔配置〕。
V_CASES = [
    ("SL_DF_GG", "T", "temperature", "°C", 24.0),
    ("SL_DF_GG", "V", "battery", "%", 91),
    ("SL_DF_MM", "T", "temperature", "°C", 23.0),
    ("SL_DF_MM", "V", "battery", "%", 87),
    ("SL_DF_SR", "T", "temperature", "°C", 22.5),
    ("SL_DF_SR", "V", "battery", "%", 84),
    ("SL_DF_BB", "V", "battery", "%", 93),
]
V_KEY_CASES = [case[:2] for case in V_CASES]
V_IDS = [
    "sl-df-gg-t",
    "sl-df-gg-v",
    "sl-df-mm-t",
    "sl-df-mm-v",
    "sl-df-sr-t",
    "sl-df-sr-v",
    "sl-df-bb-v",
]

# 各设备类对应的处理器。〔基线〕p43-45：温度 val 是实际值乘 10，电量的 val 是原始
# 电压、只有 v 是百分比。
V_PROCESSORS = {
    "temperature": "val_div_10",
    "battery": "battery_percentage",
}
# 没有 v 时 val 要除以的倍数 (devtype, IO 键, 倍数)。
V_DIVISORS = {"temperature": 10}
SCALED_CASES = [
    (case[0], case[1], V_DIVISORS[case[2]]) for case in V_CASES if case[2] in V_DIVISORS
]
SCALED_IDS = [f"{case[0]}-{case[1]}".lower() for case in SCALED_CASES]
BATTERY_KEY_CASES = [case[:2] for case in V_CASES if case[2] == "battery"]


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
    """取 sensor 或 number 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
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


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    io_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条单命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int；
    多命令接口未被调用。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], io_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"
    mock_client.async_send_multi_command.assert_not_called()


async def _siren_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 siren 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        SIREN_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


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
    """装载的 SL_DF_SR 设备。"""
    return _find_device(devices, DEVTYPE)


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestDefedDeviceLevel:
    """2.6.12-2.6.15 的 4 个型号各一台：实体注册表集合、设备注册表 model。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES，不多不少。

        〔基线〕pp.43-45 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)

        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }
        assert _registry_entities(hass, device) == expected

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(devices, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype


# ============================================================================
# === binary_sensor：type 奇偶 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestDefedBinary:
    """A、A2、TR、M、SR、eB1-eB4：type 为奇数表示触发态，为偶数表示正常态，忽略 val。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class"), BINARY_CASES, ids=BINARY_IDS
    )
    async def test_b1_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str | None,
    ):
        """B1 实体描述：key 为 IO 键、device_class（遥控器按键没有）、处理器
        type_bit_0_switch；初始：工厂 type 为奇数 → on，偶数 → off（A2 外接感应器
        没接时 type 为 1，故初始为 on）。

        〔基线〕p43-45 type%2；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)
        factory_type = device["data"][io_key]["type"]

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert state.state == (STATE_ON if factory_type % 2 else STATE_OFF)
        assert state.attributes.get("device_class") == device_class

    @pytest.mark.parametrize(("devtype", "io_key"), BINARY_KEY_CASES, ids=BINARY_IDS)
    @pytest.mark.parametrize(
        ("io_type", "val", "expected_state"),
        [
            (1, 0, STATE_ON),
            (0, 1, STATE_OFF),
            (3, 7, STATE_ON),
            (2, 7, STATE_OFF),
        ],
        ids=["type-1-val-0", "type-0-val-1", "type-3-val-7", "type-2-val-7"],
    )
    async def test_b2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_type: int,
        val: int,
        expected_state: str,
    ):
        """B2 逐实体信号 {type, val}：type 为奇数 → on，type 为偶数 → off，与 val
        无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p43-45
        type%2==1 为触发态，type%2==0 为正常态，忽略 val。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        seed_type = 0 if expected_state == STATE_ON else 1
        await _push_entity_update(hass, device, io_key, {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, io_key, {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(("devtype", "io_key"), BINARY_KEY_CASES, ids=BINARY_IDS)
    async def test_b3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """B3 全局刷新：hub 整表替换，IO 改为与工厂奇偶相反的 type → 状态翻转。
        装载时交给 hub 的设备列表（夹具对象）不变（type 仍为工厂值）。

        〔基线〕p43-45 type%2。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        factory_type = device["data"][io_key]["type"]
        flipped_type = 0 if factory_type % 2 else 1
        expected_state = STATE_ON if flipped_type else STATE_OFF

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"type": flipped_type, "val": 0}})
        )

        assert _state(hass, entity_id).state == expected_state
        assert device["data"][io_key]["type"] == factory_type


# ============================================================================
# === sensor T、V：温度与电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestDefedVField:
    """带实际值 v 的 sensor：有 v 取 v（含 0）；没有 v 时温度的 val 除以 10，电量为
    unknown。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "factory_v"),
        V_CASES,
        ids=V_IDS,
    )
    async def test_v1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str,
        unit: str,
        factory_v: float,
    ):
        """V1 实体描述：key 为 IO 键、device_class、单位、state_class
        measurement、处理器与 PDF 的 val 含义一致；初始值取工厂 v。

        〔基线〕pp.43-45 v 为实际值；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == "measurement"
        assert description.ios[io_key].processor_type == V_PROCESSORS[device_class]
        assert _float_state(hass, entity_id) == factory_v
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    @pytest.mark.parametrize("v", [0, 37, 100], ids=["v-0", "v-37", "v-100"])
    async def test_v2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        v: int,
    ):
        """V2 逐实体信号：有 v 时取 v（0 也算存在），忽略 val。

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

    @pytest.mark.parametrize(
        ("devtype", "io_key", "divisor"), SCALED_CASES, ids=SCALED_IDS
    )
    @pytest.mark.parametrize(
        ("io_data", "scaled_val"),
        [
            ({"type": 0, "val": 3000}, 3000),
            # 实机样本：温湿度的 type 是 95，附录算法对它不缩放
            ({"type": 95, "val": 197}, 197),
            ({"type": 136, "val": 250}, 250),
            # 倍数只看设备表，不看 type 的精度位
            ({"type": 0x0A, "val": 2350}, 2350),
            # 〔附录〕p88：val 大于 0x7FFF 先减 0x10000
            ({"type": 95, "val": 65486}, -50),
            ({"val": 235}, 235),
            # 〔推论〕v 存在但不是数值时按 v 不存在处理
            ({"type": 0, "val": 3000, "v": "bad"}, 3000),
        ],
        ids=[
            "type-0",
            "type-95-live",
            "type-136",
            "type-0x0a",
            "signed-16-bit",
            "no-type",
            "bad-v",
        ],
    )
    async def test_v3_without_v_divides_by_table_scale(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        divisor: int,
        io_data: dict[str, Any],
        scaled_val: int,
    ):
        """V3 逐实体信号：没有 v 时 val 除以设备表写明的倍数，与 type 无关。

        〔基线〕p43-45：温度的 val 是实际值乘 10；〔附录〕p88 负数按 16 位补码。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _float_state(hass, entity_id) == pytest.approx(scaled_val / divisor)

    @pytest.mark.parametrize(
        ("devtype", "io_key", "divisor"), SCALED_CASES, ids=SCALED_IDS
    )
    async def test_v3_without_v_float32_type_decodes_ieee754(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        divisor: int,
    ):
        """V3b type 是 Float32 时 val 是位布局而不是放大后的整数，按 IEEE 754 解码。

        〔附录〕p84：(type & 0x7e) == 0x2 的 val 才是浮点类型数据。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(
            hass, device, io_key, {"type": 0x02, "val": 0x41C80000}
        )

        assert _float_state(hass, entity_id) == 25.0

    @pytest.mark.parametrize(("devtype", "io_key"), BATTERY_KEY_CASES)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0, "val": 3000},
            {"type": 1, "val": 3000},
            {"type": 11, "val": 300},
            {"type": 136, "val": 250},
            {"val": 95},
            {"type": 0, "val": 3000, "v": "bad"},
        ],
        ids=["type-0", "type-1", "type-11", "type-136", "no-type", "bad-v"],
    )
    async def test_v3_battery_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """V3 逐实体信号：没有可用的 v 时电量未知，不把 val 当百分比。

        〔基线〕p43-45：val 是原始电压值，v 才是剩余电量百分比，没有换算公式。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0},
            {"v": None},
            {"v": "bad"},
            {"type": 0x1E, "val": 3000},
            {"type": 0x1F, "val": 3000},
            {"type": 0x9E, "val": 3000},
            {"type": 0x9F, "val": 3000},
        ],
        ids=[
            "no-v-no-val",
            "none-v",
            "bad-v-no-val",
            "invalid-0x1e",
            "invalid-0x1f",
            "invalid-0x9e",
            "invalid-0x9f",
        ],
    )
    async def test_v4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """V4 没有可用的 v 也没有可用的 val → unknown，不当作 0。

        〔附录〕p86：type 的 bit6-1 为 001111 是无效数据，VAL 长度为 0，数据里带 val
        也不取；先推送 v 50 使状态为 50。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": 0, "v": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    async def test_v5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """V5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → 按设备表
        由 val 换算，电量为 unknown。装载时交给 hub 的设备列表（夹具对象）不变（v 仍为工厂值）。

        〔基线〕p43-45 的 val 含义。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        factory_v = device["data"][io_key]["v"]
        device_class = next(
            case[2] for case in V_CASES if case[:2] == (devtype, io_key)
        )

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {io_key: {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"type": 0, "val": 3000}})
        )
        if device_class == "battery":
            assert _state(hass, entity_id).state == STATE_UNKNOWN
        else:
            assert _float_state(hass, entity_id) == 3000 / V_DIVISORS.get(
                device_class, 1
            )
        assert device["data"][io_key]["v"] == factory_v


# ============================================================================
# === siren SL_DF_SR P1：播放控制 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestDefedSiren:
    """P1：type 为奇数表示警铃处于播放状态，为偶数表示警铃没有播放，与 val 无关。"""

    async def test_s1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S1 实体描述：key P1、无设备类、处理器 type_bit_0_switch；
        命令 on 为 (0x81, 1)、off 为 (0x80, 0)，set_value 与 set_value_off
        不带固定 val；初始：工厂 type 0x80 → off。

        〔基线〕p44 on 下发 type=0x81,val=1，off 下发 type=0x80,val=0；设备类与
        处理器〔配置〕。
        """
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        entity = _entity_object(hass, SIREN_DOMAIN, entity_id)
        description = entity.entity_description
        commands = description.ios["P1"].commands
        state = _state(hass, entity_id)

        assert description.key == "P1"
        assert description.device_class is None
        assert description.ios["P1"].processor_type == "type_bit_0_switch"
        assert set(commands) == {"on", "off", "set_value", "set_value_off"}
        assert commands["set_value"].cmd_type == TYPE_SET_RAW_ON
        assert commands["set_value"].val is None
        assert commands["set_value_off"].cmd_type == TYPE_SET_RAW_OFF
        assert commands["set_value_off"].val is None
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert state.state == STATE_OFF
        assert entity.supported_features == SIREN_FEATURES
        assert state.attributes.get("supported_features") == SIREN_FEATURES

    @pytest.mark.parametrize(
        ("io_type", "val", "expected_state"),
        [
            (TYPE_ON, 1, STATE_ON),
            (TYPE_OFF, 0, STATE_OFF),
            (1, 0, STATE_ON),
            (0, 1, STATE_OFF),
        ],
        ids=["type-0x81", "type-0x80", "odd-val-0", "even-val-1"],
    )
    async def test_s2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_type: int,
        val: int,
        expected_state: str,
    ):
        """S2 逐实体信号 P1 {type, val}：type 为奇数 → on，type 为偶数 → off，
        与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p44
        type%2==1 表示警铃处于播放状态，type%2==0 表示警铃没有播放，忽略 val。
        """
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        seed_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, "P1", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "P1", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected_state

    async def test_s3_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """S3 全局刷新：hub 整表替换，P1 改为 {type 0x81, val 1} → on。装载时交给
        hub 的设备列表（夹具对象）不变（type 仍为 0x80）。〔基线〕p44 type%2==1。"""
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"P1": {"type": TYPE_ON, "val": 1}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"]["P1"]["type"] == TYPE_OFF

    async def test_s4_turn_on_sends_on_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """S4 经 HA siren.turn_on：下发恰一条单命令 (P1, 0x81, 1)，val 为
        int，成功后状态为 on。〔基线〕p44 type=0x81,val=1。"""
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")

        await _siren_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    async def test_s5_turn_off_sends_off_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """S5 经 HA siren.turn_off：下发恰一条单命令 (P1, 0x80, 0)，val 为
        int，成功后状态为 off。

        〔基线〕p44 type=0x80,val=0；先推送 type 0x81 使状态为 on。
        """
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _siren_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_OFF, 0)
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_s6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """S6 下发返回非 0：turn_on（初始 off）与 turn_off（初始 on）都抛
        command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _siren_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性 ===
# ============================================================================


# 缺设备推送用例：(devtype, domain, IO 键, 推送值, 期望状态)。binary_sensor 推送与工厂
# 相反的 type，sensor 推送 v 33，siren 推送 type 0x81。
PUSH_CASES = [
    ("SL_DF_GG", BINARY_SENSOR_DOMAIN, "A", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_GG", BINARY_SENSOR_DOMAIN, "A2", {"type": 0, "val": 0}, STATE_OFF),
    ("SL_DF_GG", BINARY_SENSOR_DOMAIN, "TR", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_GG", SENSOR_DOMAIN, "T", {"val": 250, "v": 25.0}, "25.0"),
    ("SL_DF_GG", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33"),
    ("SL_DF_MM", BINARY_SENSOR_DOMAIN, "M", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_MM", BINARY_SENSOR_DOMAIN, "TR", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_MM", SENSOR_DOMAIN, "T", {"val": 250, "v": 25.0}, "25.0"),
    ("SL_DF_MM", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33"),
    ("SL_DF_SR", BINARY_SENSOR_DOMAIN, "SR", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_SR", BINARY_SENSOR_DOMAIN, "TR", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_SR", SENSOR_DOMAIN, "T", {"val": 250, "v": 25.0}, "25.0"),
    ("SL_DF_SR", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33"),
    ("SL_DF_SR", SIREN_DOMAIN, "P1", {"type": TYPE_ON, "val": 1}, STATE_ON),
    ("SL_DF_BB", BINARY_SENSOR_DOMAIN, "eB1", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_BB", BINARY_SENSOR_DOMAIN, "eB2", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_BB", BINARY_SENSOR_DOMAIN, "eB3", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_BB", BINARY_SENSOR_DOMAIN, "eB4", {"type": 1, "val": 0}, STATE_ON),
    ("SL_DF_BB", SENSOR_DOMAIN, "V", {"type": 0, "val": 3000, "v": 33}, "33"),
]
AVAILABILITY_CASES = [case[:3] for case in PUSH_CASES]
AVAILABILITY_IDS = [
    "sl-df-gg-a",
    "sl-df-gg-a2",
    "sl-df-gg-tr",
    "sl-df-gg-t",
    "sl-df-gg-v",
    "sl-df-mm-m",
    "sl-df-mm-tr",
    "sl-df-mm-t",
    "sl-df-mm-v",
    "sl-df-sr-sr",
    "sl-df-sr-tr",
    "sl-df-sr-t",
    "sl-df-sr-v",
    "sl-df-sr-p1",
    "sl-df-bb-eb1",
    "sl-df-bb-eb2",
    "sl-df-bb-eb3",
    "sl-df-bb-eb4",
    "sl-df-bb-v",
]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestDefedAvailability:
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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（数值实体取
        推送的数值，开关量实体取推送值对应的 on 或 off）。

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


# ============================================================================
# === binary_sensor V：低电报警 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestDefedLowBattery:
    """四款云防设备 V 的 type%2==1 表示低电报警。"""

    @pytest.mark.parametrize("devtype", ["SL_DF_GG", "SL_DF_MM", "SL_DF_SR", "SL_DF_BB"])
    async def test_l1_type_parity_drives_low_battery(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """L1 type 奇数 → 低电、偶数 → 正常，电量数值照常取 v；type 缺失 → unknown。

        〔基线〕p43-45 type%2==1 表示低电报警状态。
        """
        device = _find_device(devices, devtype)
        low = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "V")
        battery = _entity_id(hass, SENSOR_DOMAIN, device, "V")
        assert _state(hass, low).attributes["device_class"] == "battery"

        await _push_entity_update(hass, device, "V", {"type": 1, "val": 250, "v": 8})
        assert _state(hass, low).state == STATE_ON
        assert _float_state(hass, battery) == 8

        await _push_entity_update(hass, device, "V", {"type": 0, "v": 80})
        assert _state(hass, low).state == STATE_OFF

        await _push_entity_update(hass, device, "V", {"val": "x"})
        assert _state(hass, low).state == STATE_UNKNOWN
