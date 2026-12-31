"""
规格基线 2.8.1 智能门锁逐 IO 测试（SL_LK_LS、SL_LK_GTM、SL_LK_AG、SL_LK_SG、SL_LK_YL）。

依据：规格基线 PDF v2.32 pp.49-51（2.8.1 表：BAT 在 p49，ALM、EVTLO、EVTOP 在
p50，HISLK 在 p51）、附录 3.1（p81 名称，SL_LK_LS、SL_LK_GTM、SL_LK_AG 在 p81，
SL_LK_SG、SL_LK_YL 续在 p82）。五个型号共用同一张 IO 表，IO 全为只读。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B9 命名工厂（经 setup_integration_locks_2_8 装载 7 个型号各一台，本文件
  取 2.8.1 的 5 个型号，共 35 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 〔配置〕5 个型号都出 binary_sensor 的 EVTLO、ALM 与 5 个 sensor，共 7 个实体；
  EVTLO 与 ALM 各出现在两个平台，unique_id 相同，一次逐实体推送同时更新两个实体；
- 〔基线〕p50 EVTLO 的 type 为奇数表示打开、偶数表示关闭，val 为开锁信息；IO 全为
  只读，属性名沿用 main；
- 〔配置〕binary_sensor.EVTLO 用 lock_event：type 为奇数且用户编号非 0、开锁方式
  不是 15 为 on；实机 SL_LK_YL 开锁后以 {type 1, val 0} 复位为 off；缺 type 或 val
  为 unknown；
- 〔基线〕p50 ALM 的 val 按位定义：bit0 错误报警、bit1 劫持报警、bit2 防撬报警、
  bit3 机械钥匙报警、bit4 低电压报警、bit5 异动告警、bit6 门铃、bit7 火警、
  bit8 入侵告警、bit11 恢复出厂告警；binary_sensor.ALM 只看 val 是否大于 0，各位以
  状态属性给出；
- 〔配置〕实机 ALM 无告警时上报 type=0x1E，两个平台仍按 val 处理；
- 〔配置〕HISLK 是历史记录，属性不含 door_open；
- 〔基线〕p50 EVTLO 与 p51 HISLK 的 val：bit0-11 为用户编号，bit12-15 为开锁方式，
  双开时 bit16-27 与 bit28-31 为第二组；除 BAT 外的 sensor 没有设备类、单位与状态类，
  整数值原样显示为字符串，不经数值过滤；
- 〔推论〕p50 EVTOP 写作「8/24/32bit 三种类型」，括号里的公式却是 8、16、32 位
  （type 为 0x40+(位数-1)*2），本文件按公式取 0x4E、0x5E、0x7E。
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

from custom_components.lifesmart_iot.core.config.alm_config import ALM_BIT_CONFIG
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.8.1 参数表 ===
# ============================================================================

DEVTYPE = "SL_LK_LS"
DEVTYPES = ["SL_LK_LS", "SL_LK_GTM", "SL_LK_AG", "SL_LK_SG", "SL_LK_YL"]
DEVTYPE_IDS = ["sl-lk-ls", "sl-lk-gtm", "sl-lk-ag", "sl-lk-sg", "sl-lk-yl"]
OTHER_DEVTYPES = DEVTYPES[1:]
OTHER_DEVTYPE_IDS = DEVTYPE_IDS[1:]

# 5 个 sensor IO。〔基线〕pp.49-51 IO idx 列；平台归属与设备类〔配置〕。
SENSOR_IO_KEYS = ("BAT", "ALM", "EVTLO", "HISLK", "EVTOP")
NON_NUMERIC_IO_KEYS = SENSOR_IO_KEYS[1:]

# 工厂 BAT 的 val。〔配置〕
FACTORY_BAT = {
    "SL_LK_LS": 88,
    "SL_LK_GTM": 82,
    "SL_LK_AG": 76,
    "SL_LK_SG": 90,
    "SL_LK_YL": 64,
}

# 〔基线〕p50 EVTLO：单开时 bit0-15 为开锁信息；开锁方式 2 为指纹，用户编号 42。
SINGLE_UNLOCK = (2 << 12) | 42
# 〔基线〕p50 EVTLO：双开时 bit0-15 与 bit16-31 分别为一组开锁信息；第二组为密码（1）
# 用户 7，第一组为指纹（2）用户 42。
DUAL_UNLOCK = (((1 << 12) | 7) << 16) | ((2 << 12) | 42)
# 〔基线〕p51 HISLK：开锁方式 1 为密码，用户编号 5；双开时第二组为指纹（2）用户 9。
HISLK_SINGLE = (1 << 12) | 5
HISLK_DUAL = (((2 << 12) | 9) << 16) | ((1 << 12) | 5)

# 〔基线〕p50 ALM 的 bit 位：bit0-8 与 bit11。
ALM_BITS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 11]
ALM_BIT_VALUES = [1 << bit for bit in ALM_BITS]
ALM_BIT_IDS = [f"bit{bit}" for bit in ALM_BITS]
# 全部已定义的告警位同时置位。
ALM_ALL_DEFINED = sum(ALM_BIT_VALUES)

# 〔基线〕p50 EVTOP：type=0x40+(位数-1)*2；val 编码为 [1 字节记录类型][2 字节用户 id]
# [1 字节用户 flag]，flag 的 bit0-1 为 11 表示管理员。
EVTOP_CASES = [
    (8, 0x40 + (8 - 1) * 2, 0x01),
    (16, 0x40 + (16 - 1) * 2, 0x0102),
    (32, 0x40 + (32 - 1) * 2, 0x01000203),
]
EVTOP_IDS = ["8-bit", "16-bit", "32-bit"]

# 每个 sensor IO 的一条推送（与工厂值不同）。〔配置〕
CANON_IO_DATA: dict[str, dict[str, Any]] = {
    "ALM": {"type": 0, "val": 16},
    "EVTLO": {"type": 1, "val": SINGLE_UNLOCK},
    "HISLK": {"type": 1, "val": HISLK_DUAL},
    "EVTOP": {"type": 0x7E, "val": 0x02000103},
}

# 实体 (domain, IO 键) → (推送值, 推送后的期望状态)。〔基线〕IO idx 列；平台归属〔配置〕。
# 顺序即 SL_LK_LS 的 7 个实体。
AVAIL_PUSH: dict[tuple[str, str], tuple[dict[str, Any], str]] = {
    (BINARY_SENSOR_DOMAIN, "EVTLO"): ({"type": 1, "val": SINGLE_UNLOCK}, STATE_ON),
    (BINARY_SENSOR_DOMAIN, "ALM"): ({"val": 4}, STATE_ON),
    (SENSOR_DOMAIN, "BAT"): ({"val": 70}, "70"),
    (SENSOR_DOMAIN, "ALM"): ({"val": 4}, "4"),
    (SENSOR_DOMAIN, "EVTLO"): (
        {"type": 1, "val": SINGLE_UNLOCK},
        str(SINGLE_UNLOCK),
    ),
    (SENSOR_DOMAIN, "HISLK"): ({"type": 1, "val": HISLK_DUAL}, str(HISLK_DUAL)),
    (SENSOR_DOMAIN, "EVTOP"): ({"type": 0x7E, "val": 0x02000103}, str(0x02000103)),
}

SPEC_ENTITIES: dict[str, tuple[tuple[str, str], ...]] = {
    devtype: tuple(AVAIL_PUSH) for devtype in DEVTYPES
}

# 全部 35 个实体 (devtype, domain, IO 键)。
AVAILABILITY_CASES = [
    (devtype, domain, io_key)
    for devtype in DEVTYPES
    for domain, io_key in SPEC_ENTITIES[devtype]
]
AVAILABILITY_IDS = [
    f"{devtype.lower()}-{domain}-{io_key.lower()}".replace("_", "-")
    for devtype, domain, io_key in AVAILABILITY_CASES
]
PUSH_CASES = [
    (devtype, domain, io_key, *AVAIL_PUSH[(domain, io_key)])
    for devtype, domain, io_key in AVAILABILITY_CASES
]

# 非数值 sensor (devtype, IO 键)，5 个型号 × ALM、EVTLO、HISLK、EVTOP。
NON_NUMERIC_CASES = [
    (devtype, io_key) for devtype in DEVTYPES for io_key in NON_NUMERIC_IO_KEYS
]
NON_NUMERIC_IDS = [
    f"{devtype.lower()}-{io_key.lower()}".replace("_", "-")
    for devtype, io_key in NON_NUMERIC_CASES
]

# 无效的 BAT 推送。〔推论〕非数值与缺值不伪造为 0。
BAT_INVALID_IO_DATA = [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}]
BAT_INVALID_IDS = ["string", "bool", "none", "no-val"]


def _factory_value(devtype: str, io_key: str) -> int:
    """工厂数据里非数值 sensor 的 val。〔配置〕只有 SL_LK_GTM 的 ALM 为 2。"""
    alm = 2 if devtype == "SL_LK_GTM" else 0
    return {"ALM": alm, "EVTLO": 4121, "HISLK": 4101, "EVTOP": 0x01000203}[io_key]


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
def devices(mock_lock_devices_2_8: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 7 台设备（夹具对象）。"""
    return mock_lock_devices_2_8


@pytest.fixture
def entry(setup_integration_locks_2_8: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_locks_2_8


@pytest.fixture
def device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_LK_LS 设备。"""
    return _find_device(devices, DEVTYPE)


# ============================================================================
# === 设备层：实体集合、model 与 lock_features ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockDeviceLevel:
    """5 个型号各一台：实体注册表集合、设备注册表 model、lock_features。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 7 个：binary_sensor EVTLO、ALM，sensor BAT、ALM、
        EVTLO、HISLK、EVTOP，不多不少；没有 lock（p50 EVTLO 只读）。

        EVTLO 与 ALM 各在两个平台出现，(domain, unique_id) 不同而 unique_id 相同。
        〔基线〕pp.49-51 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)
        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[devtype]
        }

        registry = _registry_entities(hass, device)

        assert len(expected) == 7
        assert registry == expected
        assert {domain for domain, _ in registry} == {
            BINARY_SENSOR_DOMAIN,
            SENSOR_DOMAIN,
        }

    @pytest.mark.parametrize(
        ("devtype", "name"),
        [
            ("SL_LK_LS", "智能门锁"),
            ("SL_LK_GTM", "智能门锁 耶鲁门锁"),
            ("SL_LK_AG", "智能门锁 西勒奇锁模块"),
            ("SL_LK_SG", "思哥智能门锁"),
            ("SL_LK_YL", "Yale/Gateman门锁模块"),
        ],
        ids=DEVTYPE_IDS,
    )
    async def test_g4_spec_names(
        self, devices: list[dict[str, Any]], devtype: str, name: str
    ):
        """G4 规格名称与附录一致。〔基线〕p81、p82。"""
        result = get_device_resolver().resolve_device_config(
            _find_device(devices, devtype)
        )

        assert result.device_config.name == name

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(devices, devtype)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == devtype

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g3_lock_features_in_resolved_source_mapping(
        self, devices: list[dict[str, Any]], devtype: str
    ):
        """G3 解析后的 source_mapping 带 lock_features，含 alm_bitmask 与
        evtlo_data 两组虚拟实体定义；alm_bitmask 的位号恰为 p50 定义的 0-8 与 11。

        〔配置〕lock_features 是平台级元数据，运行时实体不消费；〔基线〕p50 ALM 位。
        """
        result = get_device_resolver().resolve_device_config(
            _find_device(devices, devtype)
        )

        assert result.success
        virtual = result.source_mapping["lock_features"]["virtual_entities"]
        assert set(virtual) == {"alm_bitmask", "evtlo_data"}
        assert set(virtual["alm_bitmask"]["bit_definitions"]) == set(ALM_BITS)


# ============================================================================
# === binary_sensor EVTLO（SL_LK_LS）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockEvtlo:
    """binary_sensor.EVTLO：type 为奇数且开锁信息有效（用户非 0、方式非 15）为
    on，否则 off；开锁方式与用户编号在状态属性里。"""

    async def test_l1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """L1 实体描述：key EVTLO、device_class lock、处理器 lock_event、
        属性生成器 door_lock_attributes；初始：工厂 type 0 → off。

        〔基线〕p50 type%2==0 表示关闭；设备类与处理器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description

        assert description.key == "EVTLO"
        assert description.device_class == "lock"
        assert description.ios["EVTLO"].processor_type == "lock_event"
        assert description.attribute_generator == "door_lock_attributes"
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("io_type", "val", "expected_state"),
        [
            (1, SINGLE_UNLOCK, STATE_ON),
            (3, DUAL_UNLOCK, STATE_ON),
            (0x81, SINGLE_UNLOCK, STATE_ON),
            (95, 8194, STATE_ON),
            (1, 0, STATE_OFF),
            (0x81, 0, STATE_OFF),
            (1, 2 << 12, STATE_OFF),
            (1, (15 << 12) | 42, STATE_OFF),
            (1, (((1 << 12) | 7) << 16) | ((15 << 12) | 42), STATE_OFF),
            (0, SINGLE_UNLOCK, STATE_OFF),
            (2, 0, STATE_OFF),
            (0x80, SINGLE_UNLOCK, STATE_OFF),
        ],
        ids=[
            "type-1",
            "type-3-dual",
            "type-0x81",
            "real-unlock",
            "real-reset",
            "type-0x81-val-0",
            "user-0",
            "method-15",
            "dual-first-method-15",
            "type-0",
            "type-2",
            "type-0x80",
        ],
    )
    async def test_l2_entity_update_follows_lock_event(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_type: int,
        val: int,
        expected_state: str,
    ):
        """L2 逐实体信号 EVTLO {type, val}：type 为奇数且开锁信息有效 → on；
        type 为偶数、val 0、用户 0 或第一组方式 15 → off。

        先推送与期望相反的数据，确保每条用例都观察到一次状态变化。〔基线〕p50
        type%2==0 表示关闭；〔配置〕开锁信息判定与实机复位包。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")
        if expected_state == STATE_ON:
            seed = {"type": 0, "val": SINGLE_UNLOCK}
        else:
            seed = {"type": 1, "val": SINGLE_UNLOCK}
        await _push_entity_update(hass, device, "EVTLO", seed)
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "EVTLO", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(
        "io_data",
        [
            {},
            {"val": SINGLE_UNLOCK},
            {"type": "bad", "val": 0},
            {"type": 0x1E, "val": 0},
            {"type": 0x1F, "val": 0},
        ],
        ids=["empty", "no-type", "bad-type", "invalid-0x1e", "invalid-0x1f"],
    )
    async def test_l3_without_usable_type_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """L3 逐实体信号 EVTLO 没有可用的 type → unknown，不能显示成关闭。

        〔基线〕p50 开关取决于 type%2，p86 type 的 bit6-1 为 001111 是无效数据；
        〔推论〕没有 type 时无从判断。先推送有效开锁使状态为 on。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")
        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": SINGLE_UNLOCK}
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "EVTLO", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_l4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """L4 全局刷新：hub 整表替换，EVTLO 改为 {type 1, val 8234} → on。
        装载时交给 hub 的设备列表（夹具对象）不变（type 仍为 0）。
        〔基线〕p50 type%2==1 表示打开。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"EVTLO": {"type": 1, "val": 8234}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"]["EVTLO"]["type"] == 0

    async def test_l5_missing_io_is_unknown(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """L5 设备数据里没有 EVTLO：状态为 unknown，不是 off。〔配置〕缺 IO
        不伪造为 0。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(DEVTYPE, ("EVTLO",))
        )

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_l6_attributes_keep_main_names(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """L6 type 奇数、val 8234：on，五个属性名沿用 main，方式为指纹、用户 42；
        单开时没有第二组属性。〔基线〕p50 val 位定义。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": SINGLE_UNLOCK}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes["unlocking_method"] == "Fingerprint"
        assert state.attributes["unlocking_user"] == 42
        assert state.attributes["device_type"] == DEVTYPE
        assert state.attributes["unlocking_success"] is True
        assert "last_updated" in state.attributes
        assert "second_unlocking_user" not in state.attributes

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_success"),
        [
            ({"type": 1, "val": SINGLE_UNLOCK}, STATE_ON, True),
            ({"type": 1, "val": (15 << 12) | 42}, STATE_OFF, False),
            ({"type": 1, "val": 2 << 12}, STATE_OFF, False),
            ({"type": 0, "val": SINGLE_UNLOCK}, STATE_OFF, False),
            ({"type": 1}, STATE_UNKNOWN, False),
            ({"type": 1, "val": 0}, STATE_OFF, False),
        ],
        ids=[
            "fingerprint",
            "method-15",
            "user-0",
            "even-type",
            "missing-val",
            "reset",
        ],
    )
    async def test_l6b_unlocking_success_follows_main(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        expected_state: str,
        expected_success: bool,
    ):
        """L6b 实体状态与 unlocking_success 同一口径：type 为奇数、用户编号
        非 0 且方式不是 15；缺 val 时状态未知。〔基线〕p50 type%2==1 表示打开；
        unlocking_success PDF 没有定义，沿用 main。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(hass, device, "EVTLO", io_data)

        state = _state(hass, entity_id)
        assert state.state == expected_state
        assert state.attributes["unlocking_success"] is expected_success

    async def test_l7_dual_unlock_gives_both_groups(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """L7 双开：第一组指纹用户 42，第二组密码用户 7。〔基线〕p50 bit16-31。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": DUAL_UNLOCK}
        )

        attributes = _state(hass, entity_id).attributes
        assert attributes["unlocking_method"] == "Fingerprint"
        assert attributes["unlocking_user"] == 42
        assert attributes["second_unlocking_method"] == "Password"
        assert attributes["second_unlocking_user"] == 7

    async def test_l8_unusable_val_uses_main_defaults(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """L8 val、valts 不是数字：不抛异常，方式 None、用户 0（main 缺值时按 0）。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": "bad", "valts": "bad"}
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_UNKNOWN
        assert state.attributes["unlocking_method"] == "None"
        assert state.attributes["unlocking_user"] == 0
        assert state.attributes["unlocking_success"] is False


# ============================================================================
# === binary_sensor ALM（SL_LK_LS）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockAlarm:
    """binary_sensor.ALM：val 大于 0 表示有告警；alarm_type 与各告警位为状态属性。"""

    async def test_a1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """A1 实体描述：key ALM、device_class problem、处理器 security_alarm、
        属性生成器 door_lock_alarm_attributes；初始：工厂 val 0 → off，alarm_type
        为 0。

        〔基线〕p50 ALM 的 val 按位定义；设备类、处理器与属性〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "ALM"
        assert description.device_class == "problem"
        assert description.ios["ALM"].processor_type == "security_alarm"
        assert description.attribute_generator == "door_lock_alarm_attributes"
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "problem"
        assert state.attributes["alarm_type"] == 0

    @pytest.mark.parametrize("val", [0, -1], ids=["val-0", "val-minus-1"])
    async def test_a2_non_positive_val_is_off(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """A2 逐实体信号 ALM {val}：0 与 -1 → off，属性 alarm_type 为推送值。

        先推送 val 1 使状态为 on。〔推论〕只有 val 大于 0 才算告警。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        await _push_entity_update(hass, device, "ALM", {"val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "ALM", {"val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_OFF
        assert state.attributes["alarm_type"] == val

    @pytest.mark.parametrize(
        "val",
        [*ALM_BIT_VALUES, ALM_ALL_DEFINED],
        ids=[*ALM_BIT_IDS, "all-defined-bits"],
    )
    async def test_a3_alarm_bit_values_are_on(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """A3 逐实体信号 ALM {val}：bit0-8 与 bit11 单独置位，以及全部已定义位同时
        置位 → on，属性 alarm_type 为推送值（位掩码原样保留）。

        〔基线〕p50 ALM 的 bit0-8、bit11 各表示一种告警；先推送 val 0 使状态为 off。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        await _push_entity_update(hass, device, "ALM", {"val": 0})
        assert _state(hass, entity_id).state == STATE_OFF

        await _push_entity_update(hass, device, "ALM", {"val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes["alarm_type"] == val

    @pytest.mark.parametrize("val", ["bad", None], ids=["string", "none"])
    async def test_a4_non_numeric_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], val: Any
    ):
        """A4 逐实体信号 ALM 的 val 为非数值字符串或 None：状态为 unknown，不当作
        0。〔推论〕非数值不伪造为 0；先推送 val 4 使状态为 on。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        await _push_entity_update(hass, device, "ALM", {"val": 4})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "ALM", {"val": val})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_a5_missing_val_is_unknown_with_unknown_bits(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """A5 逐实体信号 ALM {type 0}（没有 val）：状态为 unknown，alarm_type 按
        main 给 0，各告警位为 None。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        await _push_entity_update(hass, device, "ALM", {"val": 4})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "ALM", {"type": 0})

        state = _state(hass, entity_id)
        assert state.state == STATE_UNKNOWN
        assert state.attributes["alarm_type"] == 0
        assert state.attributes["tamper_alarm"] is None

    async def test_a6_missing_io_is_unknown_without_attributes(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """A6 设备数据里没有 ALM：状态为 unknown，extra_state_attributes 为 None。
        〔配置〕缺 IO 时不生成属性。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(DEVTYPE, ("ALM",))
        )

        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert entity.extra_state_attributes is None

    async def test_a7_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """A7 全局刷新：hub 整表替换，ALM 改为 {val 4}（bit2 防撬报警）→ on，属性
        alarm_type 为 4。装载时交给 hub 的设备列表（夹具对象）不变（val 仍为 0）。
        〔基线〕p50 bit2 为防撬报警。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"ALM": {"val": 4}})
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes["alarm_type"] == 4
        assert state.attributes["tamper_alarm"] is True
        assert device["data"]["ALM"]["val"] == 0

    async def test_a8_doorbell_has_its_own_attribute(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """A8 ALM 64（bit6 门铃）：门铃属性为真、撬锁为假。〔基线〕p50。"""
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")

        await _push_entity_update(hass, device, "ALM", {"val": 64})

        attributes = _state(hass, entity_id).attributes
        assert attributes["doorbell"] is True
        assert attributes["tamper_alarm"] is False

    async def test_a9_type_0x1e_real_hardware_idle_and_alarm(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """A9 实机 ALM 以 type=0x1E（30）上报：val 0 → off 且各告警位为假；
        val 4 → on 且防撬为真；没有 val → unknown。sensor.ALM 同步按 val 显示。
        〔配置〕实机行为；〔基线〕p50 bit2 为防撬报警。"""
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "ALM")
        bit_names = [config["name"] for config in ALM_BIT_CONFIG.values()]
        assert len(bit_names) == 10
        await _push_entity_update(hass, device, "ALM", {"val": 4})
        assert _state(hass, binary_id).state == STATE_ON

        await _push_entity_update(hass, device, "ALM", {"type": 30, "val": 0})

        state = _state(hass, binary_id)
        assert state.state == STATE_OFF
        assert state.attributes["alarm_type"] == 0
        assert all(state.attributes[name] is False for name in bit_names)
        assert _state(hass, sensor_id).state == "0"

        await _push_entity_update(hass, device, "ALM", {"type": 30, "val": 4})

        state = _state(hass, binary_id)
        assert state.state == STATE_ON
        assert state.attributes["tamper_alarm"] is True
        assert _state(hass, sensor_id).state == "4"

        await _push_entity_update(hass, device, "ALM", {"type": 30})

        state = _state(hass, binary_id)
        assert state.state == STATE_UNKNOWN
        assert all(state.attributes[name] is None for name in bit_names)
        assert _state(hass, sensor_id).state == STATE_UNKNOWN


# ============================================================================
# === EVTLO、ALM 的两平台共享信号（SL_LK_LS）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockSharedSignals:
    """EVTLO 与 ALM 各有两个实体共用同一个 unique_id，一次推送同时更新两个。"""

    async def test_s1_one_evtlo_push_updates_binary_sensor_and_sensor(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S1 一次 EVTLO 推送 {type 1, val 单开}：binary_sensor.EVTLO → on，
        sensor.EVTLO → 推送的 val。〔配置〕两个实体订阅同一个信号名。"""
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTLO")
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTLO")
        assert _state(hass, binary_id).state == STATE_OFF
        assert _state(hass, sensor_id).state == "4121"

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": SINGLE_UNLOCK}
        )

        assert _state(hass, binary_id).state == STATE_ON
        assert _state(hass, sensor_id).state == str(SINGLE_UNLOCK)

    async def test_s2_one_alm_push_updates_binary_sensor_and_sensor(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S2 一次 ALM 推送 {val 4}：binary_sensor.ALM → on，sensor.ALM → 4。
        〔配置〕两个实体订阅同一个信号名。"""
        binary_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "ALM")
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "ALM")
        assert _state(hass, binary_id).state == STATE_OFF
        assert _state(hass, sensor_id).state == "0"

        await _push_entity_update(hass, device, "ALM", {"val": 4})

        assert _state(hass, binary_id).state == STATE_ON
        assert _state(hass, sensor_id).state == "4"


# ============================================================================
# === sensor BAT（5 个型号）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockBattery:
    """BAT：val 表示电量值，单位 %。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_b1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """B1 实体描述：key BAT、device_class battery、单位 %、state_class
        measurement、处理器 direct_value；初始：工厂 val（88、82、76、90、64）。

        〔基线〕p49 val 表示电量值，单位为 %；设备类与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "BAT"
        assert description.device_class == "battery"
        assert description.native_unit_of_measurement == "%"
        assert description.state_class == "measurement"
        assert description.ios["BAT"].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == FACTORY_BAT[devtype]
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize("val", [0, 50, 100], ids=["val-0", "val-50", "val-100"])
    async def test_b2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
    ):
        """B2 逐实体信号 BAT {val}：0、50、100 原样读出（0 也是有效读数）。

        先推送 30 使状态不同于期望。〔基线〕p49 val 表示电量值。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")
        await _push_entity_update(hass, device, "BAT", {"val": 30})
        assert _float_state(hass, entity_id) == 30

        await _push_entity_update(hass, device, "BAT", {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize("io_data", BAT_INVALID_IO_DATA, ids=BAT_INVALID_IDS)
    async def test_b3_non_numeric_or_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """B3 逐实体信号 BAT 的 val 为非数值（字符串、bool）、None 或缺失：状态为
        unknown，不当作 0。

        〔推论〕非数值与缺值不伪造为 0；先推送 val 30 使状态为 30。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")
        await _push_entity_update(hass, device, "BAT", {"val": 30})
        assert _float_state(hass, entity_id) == 30

        await _push_entity_update(hass, device, "BAT", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_b4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """B4 全局刷新：hub 整表替换，BAT 改为 {val 55} → 55。装载时交给 hub 的
        设备列表（夹具对象）不变（val 仍为工厂值）。〔基线〕p49 val 表示电量值。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"BAT": {"val": 55}})
        )

        assert _float_state(hass, entity_id) == 55
        assert device["data"]["BAT"]["val"] == FACTORY_BAT[devtype]


# ============================================================================
# === sensor ALM、EVTLO、HISLK、EVTOP（5 个型号）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockNonNumericSensors:
    """ALM、EVTLO、HISLK、EVTOP：没有设备类、单位与状态类，val 原样显示。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N1 实体描述：key 为 IO 键、没有设备类、单位与状态类、处理器 ALM 为
        bitmask_alarm_value、其余为 direct_value；初始：工厂 val 原样显示。

        〔基线〕pp.50-51 val 为位域定义，没有数值单位；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.state_class is None
        assert description.ios[io_key].processor_type == (
            "bitmask_alarm_value" if io_key == "ALM" else "direct_value"
        )
        assert state.state == str(_factory_value(devtype, io_key))
        assert ATTR_UNIT_OF_MEASUREMENT not in state.attributes
        assert "device_class" not in state.attributes
        assert "state_class" not in state.attributes

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n2_entity_update(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N2 逐实体信号 {type, val}：状态为 val 的整数字符串，type 不参与。

        〔基线〕pp.50-51 val 为位域；先推送 val 1 使状态不同于期望。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        io_data = CANON_IO_DATA[io_key]
        await _push_entity_update(hass, device, io_key, {"val": 1})
        assert _state(hass, entity_id).state == "1"

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == str(io_data["val"])

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n3_string_value_passes_through(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N3 逐实体信号 val 为字符串：原样显示，不经数值过滤。

        〔配置〕没有设备类、单位与状态类的 sensor 不要求数值状态。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, {"val": "raw-text"})

        assert _state(hass, entity_id).state == "raw-text"

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    @pytest.mark.parametrize(
        "io_data", [{"val": None}, {"type": 0}], ids=["none", "no-val"]
    )
    async def test_n4_none_or_missing_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """N4 逐实体信号 val 为 None 或缺失：状态为 unknown，不当作 0。

        〔推论〕缺值不伪造为 0；先推送一条有效值使状态不是 unknown。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, CANON_IO_DATA[io_key])
        assert _state(hass, entity_id).state == str(CANON_IO_DATA[io_key]["val"])

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("devtype", "io_key"), NON_NUMERIC_CASES, ids=NON_NUMERIC_IDS
    )
    async def test_n5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """N5 全局刷新：hub 整表替换，目标 IO 改为推送值 → 状态为推送的 val。
        装载时交给 hub 的设备列表（夹具对象）不变（仍为工厂 val）。
        〔基线〕pp.50-51 val 为位域。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        io_data = CANON_IO_DATA[io_key]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: io_data})
        )

        assert _state(hass, entity_id).state == str(io_data["val"])
        assert device["data"][io_key]["val"] == _factory_value(devtype, io_key)


# ============================================================================
# === SL_LK_LS 的位域样例（PDF pp.50-51）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockBitfields:
    """SL_LK_LS 的 sensor 收到 PDF 位域样例：整数值不截断、不改写。"""

    @pytest.mark.parametrize("val", ALM_BIT_VALUES, ids=ALM_BIT_IDS)
    async def test_f1_alm_single_bits(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """F1 sensor.ALM 收到 bit0-8、bit11 单独置位的 val：原样显示，且只有该位
        被置位。〔基线〕p50 ALM 位定义。"""
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "ALM")

        await _push_entity_update(hass, device, "ALM", {"val": val})

        shown = int(_state(hass, entity_id).state)
        assert shown == val
        assert shown.bit_count() == 1

    async def test_f2_evtlo_single_unlock(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """F2 sensor.EVTLO 单开：开锁方式 2（指纹）、用户编号 42，bit16-31 为 0。

        〔基线〕p50 单开时 bit0-15 为开锁信息，其他位为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": SINGLE_UNLOCK}
        )

        shown = int(_state(hass, entity_id).state)
        assert shown == SINGLE_UNLOCK
        assert (shown & 0xFFF, (shown >> 12) & 0xF, shown >> 16) == (42, 2, 0)

    async def test_f3_evtlo_dual_unlock(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """F3 sensor.EVTLO 双开：bit0-15 为指纹（2）用户 42，bit16-31 为密码（1）
        用户 7，32 位值不截断。

        〔基线〕p50 双开时 bit0-15 与 bit16-31 分别为相应的开锁信息。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": DUAL_UNLOCK}
        )

        shown = int(_state(hass, entity_id).state)
        assert shown == DUAL_UNLOCK
        assert (shown & 0xFFF, (shown >> 12) & 0xF) == (42, 2)
        assert ((shown >> 16) & 0xFFF, (shown >> 28) & 0xF) == (7, 1)

    @pytest.mark.parametrize(("bits", "io_type", "val"), EVTOP_CASES, ids=EVTOP_IDS)
    async def test_f4_evtop_record_lengths(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        bits: int,
        io_type: int,
        val: int,
    ):
        """F4 sensor.EVTOP 收到 8、16、32 位记录：type 为 0x40+(位数-1)*2，状态为
        val 原样，type 不参与。

        〔基线〕p50 EVTOP 的 val 长度由 type 决定；先推送 val 0 使状态不同于期望。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTOP")
        await _push_entity_update(hass, device, "EVTOP", {"type": io_type, "val": 0})
        assert _state(hass, entity_id).state == "0"

        await _push_entity_update(hass, device, "EVTOP", {"type": io_type, "val": val})

        assert io_type == 0x40 + (bits - 1) * 2
        assert int(_state(hass, entity_id).state) == val
        # 只解码 32 位记录
        assert ("user_id" in _state(hass, entity_id).attributes) is (bits == 32)

    async def test_f5_evtop_admin_record(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """F5 sensor.EVTOP 32 位记录 0x01000203：记录类型 1、用户 id 2、用户 flag
        的 bit0-1 为 11（管理员）。

        〔基线〕p50 val 编码为 [1 字节记录类型][2 字节用户 id][1 字节用户 flag]。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTOP")

        await _push_entity_update(
            hass, device, "EVTOP", {"type": 0x7E, "val": 0x01000203}
        )

        shown = int(_state(hass, entity_id).state)
        assert (shown >> 24, (shown >> 8) & 0xFFFF, shown & 0x3) == (1, 2, 0b11)
        attributes = _state(hass, entity_id).attributes
        assert attributes["record_type"] == 1
        assert attributes["user_id"] == 2
        assert attributes["user_role"] == "Admin"

    async def test_f6_hislk_single_and_dual(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """F6 sensor.HISLK 单开（密码 1、用户 5）与双开（第二组指纹 2、用户 9）：
        原样显示，双开的 32 位值不截断。〔基线〕p51 HISLK 的 val 定义。"""
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "HISLK")

        await _push_entity_update(
            hass, device, "HISLK", {"type": 1, "val": HISLK_SINGLE}
        )
        single = int(_state(hass, entity_id).state)
        await _push_entity_update(hass, device, "HISLK", {"type": 1, "val": HISLK_DUAL})
        dual = int(_state(hass, entity_id).state)

        assert (single & 0xFFF, (single >> 12) & 0xF, single >> 16) == (5, 1, 0)
        assert dual == HISLK_DUAL
        assert ((dual >> 16) & 0xFFF, (dual >> 28) & 0xF) == (9, 2)
        attributes = _state(hass, entity_id).attributes
        assert "door_open" not in attributes
        assert attributes["unlocking_method"] == "Password"
        assert attributes["unlocking_user"] == 5
        assert attributes["second_unlocking_method"] == "Fingerprint"
        assert attributes["second_unlocking_user"] == 9

        # 实机 SL_LK_YL 的历史记录
        await _push_entity_update(hass, device, "HISLK", {"type": 95, "val": 8194})

        attributes = _state(hass, entity_id).attributes
        assert attributes["unlocking_method"] == "Fingerprint"
        assert attributes["unlocking_user"] == 2
        assert "door_open" not in attributes


# ============================================================================
# === 可用性（35 个实体）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestSmartLockAvailability:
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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（binary_sensor 取 on 或
        off，BAT 取推送的数值，其余
        sensor 取推送的 val 字符串）。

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
        if domain == SENSOR_DOMAIN and io_key == "BAT":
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
