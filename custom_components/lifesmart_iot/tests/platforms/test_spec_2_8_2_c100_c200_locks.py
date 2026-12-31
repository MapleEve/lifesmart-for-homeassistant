"""
规格基线 2.8.2 C100/C200 门锁逐 IO 测试（SL_LK_TY、SL_LK_DJ）。

依据：规格基线 PDF v2.32 pp.51-52（2.8.2 表：BAT、ALM 在 p51，EVTLO、EVTBELL、
HISLK、P1 在 p52；p52 提示 SL_LK_TY 为 C100 门锁、SL_LK_DJ 为 C200 门锁）、附录
3.1（p82 名称：SL_LK_TY 智能门锁C100，SL_LK_DJ_V2 智能门锁C200）。p82 另列
SL_LK_DJ_V1（C210），没有各自的规格表，两个版本共用 2.8.2 的 IO 表。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B9 命名工厂（经 setup_integration_locks_2_8 装载 7 个型号各一台，本文件
  取 2.8.2 的 SL_LK_TY 与 SL_LK_DJ，共 14 个实体）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 〔配置〕每个型号出 3 个 binary_sensor（EVTLO、ALM、EVTBELL）与 4 个 sensor（BAT、
  ALM、EVTLO、HISLK），没有 lock 实体，也没有 2.8.1 的 EVTOP；
- 〔基线〕p52 的 IO 名因换行写作「EVTBEL」「L」两行，实为 EVTBELL，本集成没有旧写法
  EVTBEL 的实体；p52 的 P1（远程开门）是 PDF 列出的 IO，要调用 OpenAPI 的 UnlockDoor
  接口下发，本集成尚未实现，归 F2；
- 〔基线〕p52 EVTBELL 的 type 为奇数表示有门铃消息、偶数表示没有，val 忽略；
- 〔基线〕p51 ALM 按位定义（bit0-8、bit11），p52 EVTLO 与 HISLK 的 val：bit0-11 为
  用户编号，bit12-15 为开锁方式，双开时 bit16-27 与 bit28-31 为第二组；除 BAT 外的
  sensor 没有设备类、单位与状态类，整数值原样显示为字符串，不经数值过滤。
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
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.8.2 参数表 ===
# ============================================================================

DEVTYPES = ["SL_LK_TY", "SL_LK_DJ"]
DEVTYPE_IDS = ["sl-lk-ty", "sl-lk-dj"]

# 解析后的设备名。〔基线〕p52 提示与 p82：SL_LK_TY 为 C100，SL_LK_DJ（V2）为 C200。
DEVICE_NAMES = {"SL_LK_TY": "智能门锁C100", "SL_LK_DJ": "智能门锁C200"}

# 每个型号的 7 个实体 (domain, IO 键)。〔基线〕pp.51-52 IO idx 列；平台归属〔配置〕。
SPEC_ENTITIES: tuple[tuple[str, str], ...] = (
    (BINARY_SENSOR_DOMAIN, "EVTBELL"),
    (BINARY_SENSOR_DOMAIN, "EVTLO"),
    (BINARY_SENSOR_DOMAIN, "ALM"),
    (SENSOR_DOMAIN, "BAT"),
    (SENSOR_DOMAIN, "ALM"),
    (SENSOR_DOMAIN, "EVTLO"),
    (SENSOR_DOMAIN, "HISLK"),
)
SENSOR_IO_KEYS = ("BAT", "ALM", "EVTLO", "HISLK")
NON_NUMERIC_IO_KEYS = SENSOR_IO_KEYS[1:]

# 工厂数据：EVTBELL 的 type 与初始状态、BAT 与非数值 sensor 的 val。〔配置〕
FACTORY_EVTBELL = {"SL_LK_TY": (0, STATE_OFF), "SL_LK_DJ": (1, STATE_ON)}
FACTORY_VALUES = {
    "SL_LK_TY": {"BAT": 92, "ALM": 0, "EVTLO": 8234, "HISLK": 4101},
    "SL_LK_DJ": {"BAT": 85, "ALM": 0, "EVTLO": 4121, "HISLK": 4101},
}

# 〔基线〕p52 EVTLO：单开时 bit0-15 为开锁信息；开锁方式 2 为指纹，用户编号 42。
SINGLE_UNLOCK = (2 << 12) | 42
# 〔基线〕p52 EVTLO：双开时 bit0-15 与 bit16-31 分别为一组开锁信息；第二组为密码（1）
# 用户 7，第一组为指纹（2）用户 42。
DUAL_UNLOCK = (((1 << 12) | 7) << 16) | ((2 << 12) | 42)
# 〔基线〕p52 HISLK：开锁方式 1 为密码，用户编号 5；双开时第二组为指纹（2）用户 9。
HISLK_SINGLE = (1 << 12) | 5
HISLK_DUAL = (((2 << 12) | 9) << 16) | ((1 << 12) | 5)

# 〔基线〕p51 ALM 的 bit 位：bit0-8 与 bit11。
ALM_BITS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 11]
ALM_BIT_VALUES = [1 << bit for bit in ALM_BITS]
ALM_BIT_IDS = [f"bit{bit}" for bit in ALM_BITS]

# 每个非数值 sensor 的一条推送（与工厂值不同）。〔配置〕
CANON_IO_DATA: dict[str, dict[str, Any]] = {
    "ALM": {"type": 0, "val": 16},
    "EVTLO": {"type": 1, "val": DUAL_UNLOCK},
    "HISLK": {"type": 1, "val": HISLK_DUAL},
}

# 实体 (domain, IO 键) → (推送值, 推送后的期望状态)。〔基线〕EVTBELL type 为奇数表示
# 有门铃消息。
AVAIL_PUSH: dict[tuple[str, str], tuple[dict[str, Any], str]] = {
    (BINARY_SENSOR_DOMAIN, "EVTBELL"): ({"type": 1, "val": 0}, STATE_ON),
    (BINARY_SENSOR_DOMAIN, "EVTLO"): ({"type": 1, "val": DUAL_UNLOCK}, STATE_ON),
    (BINARY_SENSOR_DOMAIN, "ALM"): ({"val": 4}, STATE_ON),
    (SENSOR_DOMAIN, "BAT"): ({"val": 70}, "70"),
    (SENSOR_DOMAIN, "ALM"): ({"val": 4}, "4"),
    (SENSOR_DOMAIN, "EVTLO"): ({"type": 1, "val": DUAL_UNLOCK}, str(DUAL_UNLOCK)),
    (SENSOR_DOMAIN, "HISLK"): ({"type": 1, "val": HISLK_DUAL}, str(HISLK_DUAL)),
}

# 全部 14 个实体 (devtype, domain, IO 键)。
AVAILABILITY_CASES = [
    (devtype, domain, io_key)
    for devtype in DEVTYPES
    for domain, io_key in SPEC_ENTITIES
]
AVAILABILITY_IDS = [
    f"{devtype.lower()}-{domain}-{io_key.lower()}".replace("_", "-")
    for devtype, domain, io_key in AVAILABILITY_CASES
]
PUSH_CASES = [
    (devtype, domain, io_key, *AVAIL_PUSH[(domain, io_key)])
    for devtype, domain, io_key in AVAILABILITY_CASES
]

# 非数值 sensor (devtype, IO 键)，2 个型号 × ALM、EVTLO、HISLK。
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


# ============================================================================
# === 设备层：实体集合、model 与解析结果 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestC100C200DeviceLevel:
    """SL_LK_TY 与 SL_LK_DJ 各一台：实体注册表集合、设备注册表 model、解析结果。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G1 实体注册表集合恰为 7 个：binary_sensor EVTLO、ALM、EVTBELL，sensor
        BAT、ALM、EVTLO、HISLK，不多不少。

        〔基线〕pp.51-52 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, devtype)

        expected = {
            (domain, _unique_id(device, io_key)) for domain, io_key in SPEC_ENTITIES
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

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g3_no_legacy_or_lock_entities_and_resolved_name(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """G3 没有旧写法 EVTBEL、2.8.1 的 EVTOP、远程开门 P1 的实体，也没有 lock
        实体；解析后的设备名为「智能门锁C100」（SL_LK_TY）与「智能门锁C200」
        （SL_LK_DJ）；解析后的 IO 配置只有 EVTLO、ALM、EVTBELL 与 BAT、ALM、EVTLO、
        HISLK。

        〔基线〕p52 IO 表没有 EVTOP；P1 是 PDF 列出、尚未实现的 IO，归 F2；名称 p52
        提示与 p82。
        """
        device = _find_device(devices, devtype)
        registry = _registry_entities(hass, device)
        result = get_device_resolver().resolve_device_config(device)

        assert {domain for domain, _ in registry} == {
            BINARY_SENSOR_DOMAIN,
            SENSOR_DOMAIN,
        }
        for io_key in ("EVTBEL", "EVTOP", "P1"):
            unique_id = _unique_id(device, io_key)
            assert all(entry_uid != unique_id for _, entry_uid in registry)
        assert result.success
        assert result.device_config.name == DEVICE_NAMES[devtype]
        assert result.device_config.get_platform_config("lock") is None
        assert set(result.device_config.get_platform_config("binary_sensor")) == {
            "EVTLO",
            "ALM",
            "EVTBELL",
        }
        assert set(result.device_config.get_platform_config("sensor")) == set(
            SENSOR_IO_KEYS
        )

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_g4_lock_features_in_resolved_source_mapping(
        self, devices: list[dict[str, Any]], devtype: str
    ):
        """G4 解析后的 source_mapping 带 lock_features，含 alm_bitmask 与
        evtlo_data 两组虚拟实体定义。〔配置〕lock_features 是平台级元数据，运行时
        实体不消费。"""
        result = get_device_resolver().resolve_device_config(
            _find_device(devices, devtype)
        )

        virtual = result.source_mapping["lock_features"]["virtual_entities"]
        assert set(virtual) == {"alm_bitmask", "evtlo_data"}


    @pytest.mark.parametrize(
        ("full_cls", "name"),
        [("SL_LK_DJ_V1", "智能门锁C210"), ("SL_LK_DJ_V2", "智能门锁C200")],
        ids=["v1", "v2"],
    )
    async def test_g5_dj_versions_share_table(
        self, devices: list[dict[str, Any]], full_cls: str, name: str
    ):
        """G5 SL_LK_DJ 的 V1、V2 名称不同、IO 表相同。〔基线〕p82。"""
        base = _find_device(devices, "SL_LK_DJ")
        resolver = get_device_resolver()

        result = resolver.resolve_device_config({**base, "fullCls": full_cls})

        assert result.device_config.name == name
        assert (
            result.device_config.platforms
            == resolver.resolve_device_config(base).device_config.platforms
        )


# ============================================================================
# === binary_sensor EVTBELL：门铃消息 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestC100C200Doorbell:
    """EVTBELL：type 为奇数表示有门铃消息（on），为偶数表示没有（off），与 val 无关。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_d1_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """D1 实体描述：key EVTBELL、device_class sound、处理器 type_bit_0_switch、
        没有属性生成器；初始：SL_LK_TY 工厂 type 0 → off，SL_LK_DJ 工厂 type 1 → on。

        〔基线〕p52 type%2=1 表示有门铃消息；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTBELL")
        entity = _entity_object(hass, BINARY_SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "EVTBELL"
        assert description.device_class == "sound"
        assert description.ios["EVTBELL"].processor_type == "type_bit_0_switch"
        assert description.attribute_generator is None
        assert state.state == FACTORY_EVTBELL[devtype][1]
        assert state.attributes.get("device_class") == "sound"

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        ("io_type", "val", "expected_state"),
        [
            (1, 0, STATE_ON),
            (3, 0, STATE_ON),
            (0x81, 1, STATE_ON),
            (0, 1, STATE_OFF),
            (2, 1, STATE_OFF),
            (0x80, 0, STATE_OFF),
        ],
        ids=["type-1", "type-3", "type-0x81", "type-0", "type-2", "type-0x80"],
    )
    async def test_d2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_type: int,
        val: int,
        expected_state: str,
    ):
        """D2 逐实体信号 EVTBELL {type, val}：type 为奇数 → on，为偶数 → off，
        与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p52
        type%2=1 表示有门铃消息，type%2=0 表示没有，val 忽略。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTBELL")
        seed_type = 0 if expected_state == STATE_ON else 1
        await _push_entity_update(
            hass, device, "EVTBELL", {"type": seed_type, "val": 0}
        )
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(
            hass, device, "EVTBELL", {"type": io_type, "val": val}
        )

        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [{}, {"type": 0x1E, "val": 0}, {"type": 0x1F, "val": 0}],
        ids=["empty", "invalid-0x1e", "invalid-0x1f"],
    )
    async def test_d3_without_usable_type_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_data: dict[str, Any],
    ):
        """D3 逐实体信号 EVTBELL 没有可用的 type → unknown。

        〔基线〕p52 门铃只由 type%2 决定，p86 type 的 bit6-1 为 001111 是无效数据；
        〔推论〕没有 type 时无从判断。先推送 type 1 使状态为 on。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTBELL")
        await _push_entity_update(hass, device, "EVTBELL", {"type": 1, "val": 0})
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, "EVTBELL", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_d4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
    ):
        """D4 全局刷新：hub 整表替换，EVTBELL 的 type 改成与工厂相反（TY 改为 1 →
        on，DJ 改为 0 → off）。装载时交给 hub 的设备列表（夹具对象）不变。
        〔基线〕p52 type%2=1 表示有门铃消息。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "EVTBELL")
        factory_type, factory_state = FACTORY_EVTBELL[devtype]
        new_type = 1 - factory_type
        new_state = STATE_OFF if factory_state == STATE_ON else STATE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"EVTBELL": {"type": new_type, "val": 0}})
        )

        assert _state(hass, entity_id).state == new_state
        assert device["data"]["EVTBELL"]["type"] == factory_type


# ============================================================================
# === sensor BAT ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestC100C200Battery:
    """BAT：val 表示电量值，单位 %。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_b1_description_and_initial_value(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """B1 实体描述：key BAT、device_class battery、单位 %、state_class
        measurement、处理器 direct_value；初始：工厂 val（TY 92、DJ 85）。

        〔基线〕p51 val 表示电量值，单位为 %；设备类与状态类〔配置〕。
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
        assert _float_state(hass, entity_id) == FACTORY_VALUES[devtype]["BAT"]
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

        先推送 30 使状态不同于期望。〔基线〕p51 val 表示电量值。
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
        设备列表（夹具对象）不变（val 仍为工厂值）。〔基线〕p51 val 表示电量值。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "BAT")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {"BAT": {"val": 55}})
        )

        assert _float_state(hass, entity_id) == 55
        assert device["data"]["BAT"]["val"] == FACTORY_VALUES[devtype]["BAT"]


# ============================================================================
# === sensor ALM、EVTLO、HISLK ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestC100C200NonNumericSensors:
    """ALM、EVTLO、HISLK：没有设备类、单位与状态类，val 原样显示。"""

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

        〔基线〕pp.51-52 val 为位域定义，没有数值单位；设备类、单位与状态类〔配置〕。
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
        assert state.state == str(FACTORY_VALUES[devtype][io_key])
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

        〔基线〕pp.51-52 val 为位域；先推送 val 1 使状态不同于期望。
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
        〔基线〕pp.51-52 val 为位域。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        io_data = CANON_IO_DATA[io_key]

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: io_data})
        )

        assert _state(hass, entity_id).state == str(io_data["val"])
        assert device["data"][io_key]["val"] == FACTORY_VALUES[devtype][io_key]


# ============================================================================
# === 位域样例（PDF pp.51-52）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestC100C200Bitfields:
    """sensor 收到 PDF 位域样例：整数值不截断、不改写。"""

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    @pytest.mark.parametrize("val", ALM_BIT_VALUES, ids=ALM_BIT_IDS)
    async def test_f1_alm_single_bits(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        val: int,
    ):
        """F1 sensor.ALM 收到 bit0-8、bit11 单独置位的 val：原样显示，且只有该位
        被置位。〔基线〕p51 ALM 位定义。"""
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "ALM")

        await _push_entity_update(hass, device, "ALM", {"val": val})

        shown = int(_state(hass, entity_id).state)
        assert shown == val
        assert shown.bit_count() == 1

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_f2_evtlo_single_and_dual_unlock(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """F2 sensor.EVTLO 单开：指纹（2）用户 42，bit16-31 为 0；双开：bit0-15 为
        指纹（2）用户 42，bit16-31 为密码（1）用户 7，32 位值不截断。

        〔基线〕p52 单开时 bit0-15 为开锁信息，其他位为 0；双开时 bit0-15 与
        bit16-31 分别为相应的开锁信息。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "EVTLO")

        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": SINGLE_UNLOCK}
        )
        single = int(_state(hass, entity_id).state)
        await _push_entity_update(
            hass, device, "EVTLO", {"type": 1, "val": DUAL_UNLOCK}
        )
        dual = int(_state(hass, entity_id).state)

        assert (single & 0xFFF, (single >> 12) & 0xF, single >> 16) == (42, 2, 0)
        assert dual == DUAL_UNLOCK
        assert (dual & 0xFFF, (dual >> 12) & 0xF) == (42, 2)
        assert ((dual >> 16) & 0xFFF, (dual >> 28) & 0xF) == (7, 1)

    @pytest.mark.parametrize("devtype", DEVTYPES, ids=DEVTYPE_IDS)
    async def test_f3_hislk_single_and_dual(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], devtype: str
    ):
        """F3 sensor.HISLK 单开（密码 1、用户 5）与双开（第二组指纹 2、用户 9）：
        原样显示，双开的 32 位值不截断。〔基线〕p52 HISLK 的 val 定义。"""
        device = _find_device(devices, devtype)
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


# ============================================================================
# === 可用性（14 个实体）===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_locks_2_8")
class TestC100C200Availability:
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
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（EVTBELL 取
        on，BAT 取推送的数值，其余 sensor 取推送的 val 字符串）。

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
        if io_key == "BAT":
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
