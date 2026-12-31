"""ZigBee 动态型号解析、IO 映射与专用处理器单元测试。

依据《LifeSmart 云平台服务接口 - ZigBeeAPI.pdf》(v2.4) 与
《LifeSmart 智慧中心本地web服务接口 - ZigBeeAPI.pdf》(v1.0)：
- §1.2 (p4): devtype 格式 ZG#MODEL_NAME / ZGAAAABBBBCCCC 与 IOn 命名规则
- §1.3 (p4-8): 全部 27 个通用 ZigBee IO 定义
- §2.5 (p37-41): ALM0001 / ALM0009 / 门锁 ALM / 感应器 ALM / ALM0FA0 / ALM_T / A
- §2.7 (p51-52): 门锁 Operation Event Sources & Codes
- §3 (p53): 10 款官方 ZigBee 设备列表（含 BAT1）
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from custom_components.lifesmart_iot.core import const
from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.core.data.processors import (
    get_processor_registry,
    process_io_data,
)
from custom_components.lifesmart_iot.core.data.processors.io_processors import (
    _attribute_registry,
    process_io_attributes,
)
from custom_components.lifesmart_iot.core.platform.platform_detection import (
    get_cover_subdevices,
    get_device_platform_mapping,
    get_light_subdevices,
)
from custom_components.lifesmart_iot.core.resolver import (
    ResolutionStatus,
    build_zigbee_device_spec,
    get_device_resolver,
    is_zigbee_devtype,
    parse_zigbee_devtype,
    parse_zigbee_io_key,
)

VALID_CMD_TYPES = frozenset(
    value for name, value in vars(const).items() if name.startswith("CMD_TYPE_")
)
CONCENTRATION_UNIT = "\u03bcg/m\u00b3"


def _zg_device(
    devtype: str,
    data: dict[str, Any] | None = None,
    *,
    me: str = "6df0",
    name: str = "ZigBee Test Device",
) -> dict[str, Any]:
    return {
        HUB_ID_KEY: "AGT_ZG_01",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        DEVICE_DATA_KEY: {} if data is None else data,
        "stat": 1,
        "zg_homeid": 12596,
        "zg_nodeid": 13619,
    }


# ==================== 1. devtype 判定（§1.2 p4） ====================


@pytest.mark.parametrize(
    ("devtype", "expected_format"),
    [
        ("ZG#SAMSUNG SDS_365p#", "model_name"),  # §1.2 p4 截断示例
        ("ZG#MIR-SM100-E", "model_name"),  # §3 p53
        ("ZG#JT-GA102", "model_name"),  # §3 p53
        ("ZG#PMT300-S-ZTN", "model_name"),  # §3 p53
        ("ZG#MIR-HE200", "model_name"),  # §3 p53
        ("ZG#c700000202", "model_name"),  # §3 p53
        ("ZG#INAHO.Door_Lock", "model_name"),  # §3 p53
        ("ZG#YMC 420 D", "model_name"),  # §3 p53
        ("ZG#RH8005", "model_name"),  # §3 p53
        ("ZG#ZBT-OnOffPlug-D0#", "model_name"),  # §3 p53 截断
        ("ZG#TS0121", "model_name"),  # §3 p53
        ("ZG11520104000A", "raw_code"),  # §1.2 p4 12 位 hex 示例
        ("ZG11520104000a", "raw_code"),  # 12 位小写 hex
    ],
)
def test_parse_zigbee_devtype_accepts_official_formats(
    devtype: str, expected_format: str
) -> None:
    parsed = parse_zigbee_devtype(devtype)
    assert parsed is not None
    assert parsed["format"] == expected_format
    assert is_zigbee_devtype(devtype) is True


def test_parse_zigbee_devtype_extracts_truncation_and_hex_fields() -> None:
    truncated = parse_zigbee_devtype("ZG#SAMSUNG SDS_365p#")
    assert truncated == {
        "format": "model_name",
        "model_name": "SAMSUNG SDS_365p#",
        "truncated": True,
    }

    plain = parse_zigbee_devtype("ZG#TS0121")
    assert plain == {
        "format": "model_name",
        "model_name": "TS0121",
        "truncated": False,
    }

    raw = parse_zigbee_devtype("ZG11520104000A")
    assert raw == {
        "format": "raw_code",
        "manufacturer_code": "1152",
        "profile_id": "0104",
        "device_id": "000A",
    }


@pytest.mark.parametrize(
    "bad_devtype",
    [
        "",
        None,
        12345,
        "ZG",
        "ZG#",
        "ZG#   ",
        "ZG_INVALID",
        "UNKNOWN_DEV",
        "SL_SW_IF3",
        "ZG11520104000",  # 11 位 hex
        "ZG11520104000AA",  # 13 位 hex
        "ZG11520104000G",  # 含非 hex 字符
        "zg#TS0121",  # 小写前缀不符合 p4
        "zg11520104000A",
    ],
)
def test_parse_zigbee_devtype_rejects_invalid_and_non_zigbee(bad_devtype: Any) -> None:
    assert parse_zigbee_devtype(bad_devtype) is None
    assert is_zigbee_devtype(bad_devtype) is False


def test_unknown_and_invalid_devtypes_still_fail_strict_resolver() -> None:
    resolver = get_device_resolver()
    for bad in ("ZG_INVALID", "UNKNOWN_DEV", "ZG#", "ZG11520104000G"):
        result = resolver.resolve_device_config(
            _zg_device(bad, {"O1": {"type": 0x81, "val": 1}})
        )
        assert result.success is False
        assert result.status == ResolutionStatus.ERROR
        assert result.device_config is None


def test_static_specs_always_take_priority_over_zigbee_branch() -> None:
    """静态规格表已有型号不得被 ZigBee 分支误命中或改写。"""
    resolver = get_device_resolver()
    assert not any(is_zigbee_devtype(code) for code in DEVICE_SPECS_DATA)

    static_dev = {
        HUB_ID_KEY: "AGT_01",
        DEVICE_ID_KEY: "me_static",
        DEVICE_TYPE_KEY: "SL_SW_IF3",
        DEVICE_NAME_KEY: "3 Gang Switch",
        DEVICE_DATA_KEY: {"L1": {"type": 0x81, "val": 1}},
    }
    res = resolver.resolve_device_config(static_dev)
    assert res.success is True
    assert res.device_config is not None
    assert res.device_config.features.get("is_zigbee") is None
    assert set(res.device_config.platforms["switch"]) == {"L1", "L2", "L3"}


# ==================== 2. IO 命名拆解（§1.2 p4 & §1.3 p4-8 & §3 p53） ====================


@pytest.mark.parametrize(
    ("io_key", "expected"),
    [
        ("O1", ("O", "1")),
        ("O2", ("O", "2")),
        ("O", ("O", "")),
        ("L1", ("L", "1")),
        ("L", ("L", "")),
        ("RGB1", ("RGB", "1")),
        ("RGB", ("RGB", "")),
        ("WW1", ("WW", "1")),
        ("WW", ("WW", "")),
        ("tD1", ("tD", "1")),
        ("tD", ("tD", "")),
        ("T1", ("T", "1")),
        ("T", ("T", "")),
        ("H1", ("H", "1")),
        ("V1", ("V", "1")),
        ("Z1", ("Z", "1")),
        ("BAT1", ("BAT", "1")),
        ("BAT", ("BAT", "")),
        ("B1", ("B", "1")),
        ("PM1", ("PM", "1")),
        ("PM(1)1", ("PM(1)", "1")),
        ("PM(10)1", ("PM(10)", "1")),
        ("PM(1)", ("PM(1)", "")),
        ("PM(10)", ("PM(10)", "")),
        ("CH2O1", ("CH2O", "1")),
        ("EE1", ("EE", "1")),
        ("EP1", ("EP", "1")),
        ("A1", ("A", "1")),
        ("ALM1", ("ALM", "1")),
        ("ALM", ("ALM", "")),
        ("ALM00011", ("ALM0001", "1")),
        ("ALM00012", ("ALM0001", "2")),
        ("ALM0001", ("ALM0001", "")),
        ("ALM00091", ("ALM0009", "1")),
        ("ALM0FA01", ("ALM0FA0", "1")),
        ("ALM_T1", ("ALM_T", "1")),
        ("ALM_T", ("ALM_T", "")),
        ("AXS1", ("AXS", "1")),
        ("G1", ("G", "1")),
        ("M1", ("M", "1")),
        ("EVTLO1", ("EVTLO", "1")),
        ("HISLK1", ("HISLK", "1")),
    ],
)
def test_parse_zigbee_io_key_official_names(
    io_key: str, expected: tuple[str, str]
) -> None:
    assert parse_zigbee_io_key(io_key) == expected


@pytest.mark.parametrize(
    "undocumented_io",
    [
        "",
        "UNKNOWN",
        "P1",  # 不在 ZigBeeAPI PDF 定义中
        "W1",  # 不在 ZigBeeAPI PDF 定义中
        "RGBW1",  # 不在 ZigBeeAPI PDF 定义中
        "PM2_5",  # PDF 中 PM2.5 命名为 PM，PM1/PM10 为 PM(1)/PM(10)
        "CO2",  # 不在 ZigBeeAPI PDF 定义中
        "ALM00021",  # 未定义簇告警，不得被误解析为 ALM + 00021
        "O0",  # endpoint 不允许 0
        "O01",  # endpoint 不允许前导 0
        "O241",  # 超出 ZigBee 应用 endpoint 上限 240
        "TD1",  # PDF 明确小写 t 大写 D：tD
    ],
)
def test_parse_zigbee_io_key_rejects_undocumented_ios(undocumented_io: str) -> None:
    assert parse_zigbee_io_key(undocumented_io) is None


# ==================== 3. 边界条件与空数据 ====================


def test_zigbee_empty_or_undocumented_only_data_returns_error() -> None:
    resolver = get_device_resolver()
    for data in ({}, {"CUSTOM_FOO": {"val": 1}}, {"P1": {"val": 1}}):
        result = resolver.resolve_device_config(_zg_device("ZG#TS0121", data))
        assert result.success is False
        assert result.status == ResolutionStatus.ERROR
        assert result.device_config is None
        assert get_device_platform_mapping(_zg_device("ZG#TS0121", data)) == {}


def test_zigbee_ignores_undocumented_ios_and_keeps_known_ios() -> None:
    resolver = get_device_resolver()
    dev = _zg_device(
        "ZG#TS0121",
        {"O1": {"type": 0x81, "val": 1}, "CUSTOM_VENDOR": {"val": 99}},
    )
    original_devtype = dev[DEVICE_TYPE_KEY]
    result = resolver.resolve_device_config(dev)
    assert result.success is True
    assert result.device_config is not None
    assert dev[DEVICE_TYPE_KEY] == original_devtype  # 绝不改写原设备 devtype
    assert list(result.device_config.platforms) == ["switch"]
    assert list(result.device_config.platforms["switch"]) == ["O1"]


# ==================== 4. 全部 28 IO 门禁契约（处理器/属性生成器/命令类型） ====================


def test_all_28_zigbee_ios_satisfy_ratchet_invariants() -> None:
    """所有动态生成的 ZigBee IO 均须满足：processor_type 已注册、attribute_generator
    已注册、所有命令 type 均为 core/const.py 中的 int CMD_TYPE_*。"""
    all_ios = {
        "A1": {"val": 1},
        "ALM1": {"val": 1},
        "ALM00011": {"val": 1},
        "ALM00091": {"val": 0x010104},
        "ALM0FA01": {"val": 0x0302FFF7},
        "ALM_T1": {"val": 1},
        "AXS1": {"val": 1},
        "B1": {"val": 1},
        "BAT1": {"val": 85},
        "CH2O1": {"val": 42000},
        "EE1": {"type": 0x02, "val": 1024913643},
        "EP1": {"type": 0x02, "val": 1024913643},
        "EVTLO1": {"type": 0x81, "val": 0x00020005},
        "G1": {"val": 0},
        "H1": {"val": 525},
        "HISLK1": {"type": 0x81, "val": 0x00020005},
        "L1": {"type": 0x81, "val": 1},
        "M1": {"val": 1},
        "O1": {"type": 0x81, "val": 1},
        "PM1": {"val": 35},
        "PM(1)1": {"val": 12},
        "PM(10)1": {"val": 58},
        "RGB1": {"type": 0x81, "val": 0x00FF0000},
        "WW1": {"type": 0xCF, "val": 32768},
        "WW2": {"type": 0xCF, "val": 10000},  # 独立 WW
        "RGB3": {"type": 0x81, "val": 0x0000FF00},  # 独立 RGB
        "T1": {"val": 245},
        "V1": {"val": 31},
        "Z1": {"val": 320},
        "tD1": {"type": 0xCF, "val": 50},
    }
    spec = build_zigbee_device_spec(_zg_device("ZG#FULL_MATRIX", all_ios))
    assert spec is not None

    processor_registry = get_processor_registry()
    light_proc_keys = (
        "switch_processor",
        "brightness_processor",
        "color_processor",
        "temp_processor",
    )
    total_ios = 0
    for platform, ios in spec["platforms"].items():
        for io_key, io_cfg in ios.items():
            total_ios += 1
            proc_type = io_cfg.get("processor_type")
            assert proc_type, f"{platform}.{io_key} missing processor_type"
            assert processor_registry.get_processor(proc_type) is not None, (
                f"{platform}.{io_key} unregistered processor_type: {proc_type}"
            )
            if platform == "light":
                for key in light_proc_keys:
                    val = io_cfg.get(key)
                    if val is not None:
                        assert processor_registry.get_processor(val) is not None
            attr_gen = io_cfg.get("attribute_generator")
            if attr_gen is not None:
                assert _attribute_registry.get_generator(attr_gen) is not None, (
                    f"{platform}.{io_key} unregistered attribute_generator: {attr_gen}"
                )
            for cmd_name, cmd_cfg in io_cfg.get("commands", {}).items():
                cmd_type = cmd_cfg["type"]
                assert type(cmd_type) is int and cmd_type in VALID_CMD_TYPES, (
                    f"{platform}.{io_key}.{cmd_name} invalid cmd type: {cmd_type!r}"
                )

    assert total_ios == len(all_ios)


# ==================== 5. 多路聚合与 §3 p53 官方设备映射 ====================


def test_multi_endpoint_lights_aggregate_rgb_and_ww_per_endpoint() -> None:
    """同一 endpoint 的 RGB+WW 聚合，独立 WW/RGB 各自独立建实体，不冲突。"""
    dev = _zg_device(
        "ZG#MULTI_BULB",
        {
            "RGB1": {"type": 0x81, "val": 0x00FF0000},
            "WW1": {"type": 0xCF, "val": 32768},
            "RGB2": {"type": 0x80, "val": 0x0000FF00},
            "WW2": {"type": 0xCF, "val": 0},
            "WW3": {"type": 0xCF, "val": 65535},
            "RGB4": {"type": 0x81, "val": 0x000000FF},
        },
    )
    res = get_device_resolver().resolve_device_config(dev)
    assert res.success is True
    assert res.device_config is not None
    lights = res.device_config.platforms["light"]

    assert lights["RGB1"]["data_type"] == "zigbee_rgb_ww_light"
    assert lights["RGB1"]["secondary_io"] == "WW1"
    assert lights["WW1"]["data_type"] == "color_temperature"

    assert lights["RGB2"]["data_type"] == "zigbee_rgb_ww_light"
    assert lights["RGB2"]["secondary_io"] == "WW2"
    assert lights["WW2"]["data_type"] == "color_temperature"

    assert lights["WW3"]["data_type"] == "zigbee_color_temp_light"
    assert lights["RGB4"]["data_type"] == "spot_rgb_light"

    # platform_detection 只返回主实体 IO，过滤掉配对的辅助 WW1/WW2
    assert get_light_subdevices(dev) == ["RGB1", "RGB2", "WW3", "RGB4"]


def test_multi_endpoint_curtains_expose_independent_cover_subdevices() -> None:
    """多路 tD1/tD2 各自暴露独立 cover 子设备，并带 per_io_entities 标志（§1.3 p8）。"""
    dev = _zg_device(
        "ZG#CURTAIN_2CH",
        {"tD1": {"type": 0xCF, "val": 40}, "tD2": {"type": 0xCF, "val": 80}},
    )
    res = get_device_resolver().resolve_device_config(dev)
    assert res.success is True
    assert res.device_config is not None
    assert get_cover_subdevices(dev) == ["tD1", "tD2"]
    cover_features = res.device_config.source_mapping["cover_features"]
    assert cover_features["per_io_entities"] is True
    assert cover_features["position_feedback"] is True
    assert res.device_config.platforms["cover"]["tD1"]["commands"] == {
        "open": {"type": CMD_TYPE_SET_VAL, "val": 100},
        "close": {"type": CMD_TYPE_SET_VAL, "val": 0},
        "stop": {"type": CMD_TYPE_SET_CONFIG, "val": 0x80},
        "set_position": {"type": CMD_TYPE_SET_VAL},
    }


def test_section_3_p53_official_devices_resolve_to_expected_platforms() -> None:
    """覆盖 §3 (p53) 官方清单中的代表性 ZigBee 设备。"""
    resolver = get_device_resolver()

    # 1. 光电感烟探测器 ZG#MIR-SM100-E
    smoke = _zg_device(
        "ZG#MIR-SM100-E",
        {
            "A1": {"val": 0},
            "ALM1": {"val": 0},
            "BAT1": {"val": 90},
            "V1": {"val": 30},
        },
    )
    smoke_cfg = resolver.resolve_device_config(smoke).device_config
    assert smoke_cfg is not None
    assert set(smoke_cfg.platforms["binary_sensor"]) == {"A1", "ALM1"}
    assert smoke_cfg.platforms["binary_sensor"]["ALM1"]["attribute_config"] == {
        "alm_profile": "ias_zone"
    }
    assert set(smoke_cfg.platforms["sensor"]) == {"BAT1", "V1"}

    # 2. 嵌入式空气环境检测仪 ZG#PMT300-S-ZTN
    air = _zg_device(
        "ZG#PMT300-S-ZTN",
        {
            "T1": {"val": 235},
            "H1": {"val": 485},
            "PM1": {"val": 18},
            "PM(1)1": {"val": 11},
            "PM(10)1": {"val": 26},
        },
    )
    air_cfg = resolver.resolve_device_config(air).device_config
    assert air_cfg is not None
    assert set(air_cfg.platforms["sensor"]) == {"T1", "H1", "PM1", "PM(1)1", "PM(10)1"}
    assert air_cfg.platforms["sensor"]["PM1"]["device_class"] == "pm25"
    assert air_cfg.platforms["sensor"]["PM(1)1"]["device_class"] == "pm1"
    assert air_cfg.platforms["sensor"]["PM(10)1"]["device_class"] == "pm10"
    assert air_cfg.platforms["sensor"]["PM(1)1"]["unit_of_measurement"] == (
        CONCENTRATION_UNIT
    )

    # 3. 门锁 ZG#INAHO.Door_Lock 与原始码门锁 ZG11520104000A
    lock = _zg_device(
        "ZG#INAHO.Door_Lock",
        {
            "ALM1": {"val": 0x02},
            "BAT1": {"val": 80},
            "V1": {"val": 60},
            "EVTLO1": {"type": 0x81, "val": 0x00020007},
            "HISLK1": {"type": 0x81, "val": 0x03020007},
        },
    )
    lock_cfg = resolver.resolve_device_config(lock).device_config
    assert lock_cfg is not None
    assert lock_cfg.category == "lock"
    assert set(lock_cfg.platforms["binary_sensor"]) == {"ALM1", "EVTLO1"}
    assert lock_cfg.platforms["binary_sensor"]["ALM1"]["attribute_config"] == {
        "alm_profile": "door_lock"
    }
    assert set(lock_cfg.platforms["sensor"]) == {"BAT1", "V1", "HISLK1"}

    # 原始码 ZG11520104000A（DeviceId=000A 门锁，p4）即使仅上报 ALM1 也识别为门锁 ALM
    raw_lock = _zg_device("ZG11520104000A", {"ALM1": {"val": 0x08}})
    raw_lock_cfg = resolver.resolve_device_config(raw_lock).device_config
    assert raw_lock_cfg is not None
    assert raw_lock_cfg.category == "lock"
    assert raw_lock_cfg.features["zigbee_device_id"] == "000A"
    assert raw_lock_cfg.platforms["binary_sensor"]["ALM1"]["attribute_config"] == {
        "alm_profile": "door_lock"
    }

    # 4. 美标/欧标计量插座 ZG#ZBT-OnOffPlug-D0# & ZG#TS0121
    us_plug = _zg_device(
        "ZG#ZBT-OnOffPlug-D0#",
        {"L1": {"type": 0x81, "val": 1}, "EE1": {"type": 0x02, "val": 1024913643}},
    )
    us_cfg = resolver.resolve_device_config(us_plug).device_config
    assert us_cfg is not None
    assert us_cfg.platforms["switch"]["L1"]["device_class"] == "switch"
    assert us_cfg.platforms["sensor"]["EE1"]["processor_type"] == "ieee754_or_friendly"

    uk_plug = _zg_device(
        "ZG#TS0121",
        {"O1": {"type": 0x80, "val": 0}, "EE1": {"type": 0x02, "val": 1024913643}},
    )
    uk_cfg = resolver.resolve_device_config(uk_plug).device_config
    assert uk_cfg is not None
    assert uk_cfg.platforms["switch"]["O1"]["device_class"] == "outlet"
    assert uk_cfg.platforms["switch"]["O1"]["commands"] == {
        "on": {"type": CMD_TYPE_ON, "val": 1},
        "off": {"type": CMD_TYPE_OFF, "val": 0},
    }


def test_dynamic_configs_do_not_share_mutable_command_dicts() -> None:
    """每次解析返回深拷贝配置，修改单个设备配置不得污染后续解析。"""
    dev = _zg_device("ZG#TS0121", {"O1": {"type": 0x81, "val": 1}})
    cfg1 = get_device_resolver().resolve_device_config(dev).device_config
    assert cfg1 is not None
    mutated = copy.deepcopy(cfg1.platforms)
    cfg1.platforms["switch"]["O1"]["commands"]["on"]["val"] = 999
    cfg2 = get_device_resolver().resolve_device_config(dev).device_config
    assert cfg2 is not None
    assert cfg2.platforms == mutated


# ==================== 6. ZigBee 专用处理器与属性生成器 ====================


@pytest.mark.parametrize(
    ("raw_val", "expected_kelvin"),
    [
        (0, 2700),  # §1.3 p7: 值越小越暖
        (65535, 6500),  # §1.3 p7: 16 位最大 65535 最冷
        (32768, 4600),
        (-1, None),
        (65536, None),
        (True, None),
        (None, None),
    ],
)
def test_color_temp_16bit_processor(raw_val: Any, expected_kelvin: int | None) -> None:
    result = process_io_data(
        {"processor_type": "color_temp_16bit"}, {"type": 0xCF, "val": raw_val}
    )
    assert result == expected_kelvin


def test_color_temp_16bit_processor_rejects_invalid_io_type() -> None:
    assert (
        process_io_data(
            {"processor_type": "color_temp_16bit"}, {"type": 0x1E, "val": 32768}
        )
        is None
    )


def test_zigbee_alm0fa0_processor_and_attributes() -> None:
    """§2.5.5 (p39-40): 0xXXYYAABB — 区分正常操作与 0xF7~0xFC 告警/失败。"""
    # 正常用户开锁：XX=0x01 OPEN, YY=0x01 OPEN, AA=0x00 Master 0, BB=0x0B User 11
    normal_unlock = {"type": 0, "val": 0x0101000B}
    assert process_io_data({"processor_type": "zigbee_alm0fa0"}, normal_unlock) is False
    attrs = process_io_attributes(
        {"attribute_generator": "zigbee_alm0fa0_attributes"}, normal_unlock, False
    )
    assert attrs == {
        "lock_state": "open",
        "door_state": "open",
        "master_id": 0,
        "user_id": 11,
        "raw_val": 0x0101000B,
    }

    # 正常自动锁定：XX=0x03 CLOSE, YY=0x02 CLOSE, AA=0xFF, BB=0xF5 自动锁定
    auto_lock = {"type": 0, "val": 0x0302FFF5}
    assert process_io_data({"processor_type": "zigbee_alm0fa0"}, auto_lock) is False
    attrs_auto = process_io_attributes(
        {"attribute_generator": "zigbee_alm0fa0_attributes"}, auto_lock, False
    )
    assert attrs_auto["lock_state"] == "close"
    assert attrs_auto["door_state"] == "close"
    assert attrs_auto["aux_code"] == 0xF5
    assert attrs_auto["aux_event"] == "auto_lock"

    # 告警：认证失败 0xF7 / 低压 0xF9 / 锁定失败 0xFC
    for code, event_name in (
        (0xF7, "auth_failure_alarm"),
        (0xF8, "clear_or_pry_alarm"),
        (0xF9, "low_voltage_alarm"),
        (0xFA, "unlock_failed"),
        (0xFB, "keep_failed"),
        (0xFC, "lock_failed"),
    ):
        raw = {"type": 0, "val": 0x0202FF00 | code}
        assert process_io_data({"processor_type": "zigbee_alm0fa0"}, raw) is True
        alarm_attrs = process_io_attributes(
            {"attribute_generator": "zigbee_alm0fa0_attributes"}, raw, True
        )
        assert alarm_attrs["lock_state"] == "keep"
        assert alarm_attrs["aux_event"] == event_name


def test_zigbee_alm0001_alm0009_alm_and_lock_event_attributes() -> None:
    """覆盖 §2.5.1 (p37)、§2.5.2 (p37-38)、§2.5.3-4 (p38-39)、§2.7.1 (p51-52)。"""
    # ALM0001: bit0 + bit30
    alm1_attrs = process_io_attributes(
        {"attribute_generator": "zigbee_alm0001_attributes"},
        {"val": (1 << 0) | (1 << 30)},
        True,
    )
    assert alm1_attrs["battery_source_1_min_threshold"] is True
    assert alm1_attrs["mains_power_supply_lost"] is True
    assert alm1_attrs["battery_source_2_min_threshold"] is False

    # ALM0009: DoorLock cluster 0x0101 + alarm_code 0x04
    alm9_attrs = process_io_attributes(
        {"attribute_generator": "zigbee_alm0009_attributes"},
        {"val": 0x010104},
        True,
    )
    assert alm9_attrs["device_cluster"] == "0x0101"
    assert alm9_attrs["alarm_code"] == 0x04
    assert alm9_attrs["alarm_condition"] == "Tamper Alarm - wrong code entry limit"

    # DoorLock ALM (§2.5.3): bit1 + bit3
    lock_alm = process_io_attributes(
        {
            "attribute_generator": "zigbee_alm_attributes",
            "attribute_config": {"alm_profile": "door_lock"},
        },
        {"val": (1 << 1) | (1 << 3)},
        True,
    )
    assert lock_alm["alm_profile"] == "door_lock"
    assert lock_alm["lock_failure_invalid_pin_or_id"] is True
    assert lock_alm["unlock_failure_invalid_pin_or_id"] is True
    assert lock_alm["unknown_or_mfg_specific"] is False

    # IAS Zone ALM (§2.5.4): bit0 + bit2 + bit3
    ias_alm = process_io_attributes(
        {
            "attribute_generator": "zigbee_alm_attributes",
            "attribute_config": {"alm_profile": "ias_zone"},
        },
        {"val": (1 << 0) | (1 << 2) | (1 << 3)},
        True,
    )
    assert ias_alm["alm_profile"] == "ias_zone"
    assert ias_alm["alarm1"] is True
    assert ias_alm["tamper"] is True
    assert ias_alm["low_battery"] is True
    assert ias_alm["battery_defect"] is False

    # EVTLO / HISLK (§1.3 p5-6 & §2.7.1 p51-52): AA=0x03 RFID, BB=0x02 Unlock, CCCC=0x0015
    ev_attrs = process_io_attributes(
        {"attribute_generator": "zigbee_door_lock_event_attributes"},
        {"type": 0x81, "val": 0x03020015, "valts": 1700000000000},
        True,
    )
    assert ev_attrs["event_source"] == "RFID"
    assert ev_attrs["event_code"] == 0x02
    assert ev_attrs["event_name"] == "Unlock"
    assert ev_attrs["user_id"] == 0x0015
    assert ev_attrs["door_open"] is True
    assert "last_updated" in ev_attrs


def test_zigbee_numeric_processors_match_pdf_formulas() -> None:
    """核对 T/H/V (/10)、CH2O (/1000)、EE/EP (IEEE754)、RGB 颜色掩码与 PDF 一致。"""
    # T/H/V (§1.3 p5, p7): 实际值 = val / 10
    assert process_io_data({"processor_type": "val_div_10"}, {"val": 245}) == 24.5
    assert process_io_data({"processor_type": "val_div_10"}, {"val": 65506}) == -3.0
    assert process_io_data({"processor_type": "val_div_10"}, {"val": 31}) == 3.1

    # CH2O (§1.3 p5 + 主规格 §2.6.5 p38): 实际值 = val / 1000，单位为 mg/m³
    ch2o_spec = build_zigbee_device_spec(
        _zg_device("ZG#CH2O_SENSOR", {"CH2O1": {"val": 86}})
    )
    assert ch2o_spec is not None
    ch2o_cfg = ch2o_spec["platforms"]["sensor"]["CH2O1"]
    assert ch2o_cfg["processor_type"] == "val_div_1000"
    assert ch2o_cfg["unit_of_measurement"] == "mg/m³"
    assert process_io_data(ch2o_cfg, {"val": 86}) == pytest.approx(0.086)

    # EE / EP (§1.3 p5): 1024913643 -> 0.03685085
    assert process_io_data(
        {"processor_type": "ieee754_or_friendly"}, {"type": 0x02, "val": 1024913643}
    ) == pytest.approx(0.03685085, rel=1e-6)

    # G (§1.3 p5): 0 打开 (True), 1 关闭 (False)
    assert process_io_data({"processor_type": "door_window_sensor"}, {"val": 0}) is True
    assert (
        process_io_data({"processor_type": "door_window_sensor"}, {"val": 1}) is False
    )

    # RGB 命令常量 (§1.3 p7)
    rgb_spec = build_zigbee_device_spec(
        _zg_device("ZG#BULB_RGB", {"RGB1": {"type": 0x81, "val": 0x00112233}})
    )
    assert rgb_spec is not None
    assert rgb_spec["platforms"]["light"]["RGB1"]["commands"] == {
        "on": {"type": CMD_TYPE_ON, "val": 1},
        "off": {"type": CMD_TYPE_OFF, "val": 0},
        "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
        "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
    }
