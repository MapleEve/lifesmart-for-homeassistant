"""赛博林系列（SUBLIME Series）SL_COLW / V_COTP 解析器单元测试。

对照官方《LifeSmart 智慧设备规格属性说明.pdf》（v2.33，2025-09-15）§2.15（p.76-79）：
- SL_COLW 为无 IO 子网控制器（category=controller, platforms={}）；
- V_COTP 覆盖全部 37 个 modelKey、L 开关/调光、O 插座、L+WW 配对调光调色及独立 WW 色温。
"""

from __future__ import annotations

import pytest

from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.config.specs import CATEGORY_DEVICES
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_VAL,
)
from custom_components.lifesmart_iot.core.resolver.cotp_resolver import (
    COTP_DEVTYPE,
    COTP_MODEL_KEY_MAP,
    build_cotp_device_spec,
    extract_cotp_model_key,
    is_cotp_devtype,
    parse_cotp_io_key,
)
from custom_components.lifesmart_iot.core.resolver.static_device_resolver import (
    StaticDeviceResolver,
)


def test_sl_colw_registered_in_specs_with_empty_platforms() -> None:
    """§2.15.1 SL_COLW 登记于 controllers 品类且无 IO。"""
    assert "SL_COLW" in CATEGORY_DEVICES
    assert "SL_COLW" in DEVICE_SPECS_DATA
    assert DEVICE_SPECS_DATA["SL_COLW"] == {
        "name": "CoTP子网",
        "category": "controller",
        "platforms": {},
    }


def test_cotp_model_key_map_has_all_37_official_entries() -> None:
    """§2.15.3（p.78-79）完整登记全部 37 个 modelKey。"""
    expected = {
        "0x083001": ("URA, SRA", "雨系列按键A"),
        "0x083002": ("URB, SRB", "雨系列按键B"),
        "0x083003": ("URC, SRC", "雨系列按键C"),
        "0x083004": ("URD, SRD", "雨系列按键D"),
        "0x083005": ("URE, SRE", "雨系列按键E"),
        "0x083006": ("URF, SRF", "雨系列按键F"),
        "0x083007": ("URG, SRG", "雨系列按键G"),
        "0x083021": ("UYA, SYA", "檐系列按键"),
        "0x083031": ("UFA", "功能小屏A"),
        "0x083032": ("UFB", "功能小屏B"),
        "0x083033": ("UAU", "Android超大屏/Ultra"),
        "0x083041": ("UOA", "旋钮"),
        "0x083042": ("ULA", "滑条"),
        "0x083043": ("UM1", "语音模块"),
        "0x083201": ("US3", "3按键控制器"),
        "0x083202": ("US6", "6按键控制器"),
        "0x083203": ("UB4", "功能屏4按键"),
        "0x083204": ("US4", "4按键控制器"),
        "0x083205": ("UD3", "背板3按键/滑条控制器"),
        "0x083101": ("AA1", "80型1路执行器"),
        "0x083102": ("AA2", "80型2路执行器"),
        "0x083103": ("AM1", "80型1路Mos调光"),
        "0x083121": ("AB1", "86型1路执行器"),
        "0x083122": ("AB2", "86型2路执行器"),
        "0x083123": ("AB3", "86型3路执行器"),
        "0x083124": ("AB4", "86型4路执行器"),
        "0x083125": ("ABV", "0-10V执行器"),
        "0x083131": ("AC4", "轨道4路执行器"),
        "0x083132": ("AC8", "轨道8路执行器"),
        "0x083141": ("AL2", "恒压24v调光/调色"),
        "0x083142": ("AL3", "恒流24v调光/调色"),
        "0x101001": ("BC1", "CoSS网络适配器"),
        "0x101003": ("BY1", "Air 1按键"),
        "0x101004": ("BY2", "Air 2按键"),
        "0x101005": ("BY4", "Air 4按键"),
        "0x101008": ("BE1", "NET网络适配器"),
        "0x101009": ("BE2", "NET网络适配器2"),
    }
    assert len(COTP_MODEL_KEY_MAP) == 37
    assert {
        key: (meta["product_id"], meta["name"])
        for key, meta in COTP_MODEL_KEY_MAP.items()
    } == expected


@pytest.mark.parametrize(
    ("raw_key", "expected"),
    [
        ("L", ("L", "")),
        ("L1", ("L", "1")),
        ("L12", ("L", "12")),
        ("O", ("O", "")),
        ("O2", ("O", "2")),
        ("WW", ("WW", "")),
        ("WW1", ("WW", "1")),
        ("L0", None),
        ("L01", None),
        ("O-1", None),
        ("WW0", None),
        ("RGB1", None),
        ("", None),
    ],
)
def test_parse_cotp_io_key(raw_key: str, expected: tuple[str, str] | None) -> None:
    """IOn 命名规则只接受 L/O/WW 加可选正整数路号（拒绝前导零）。"""
    assert parse_cotp_io_key(raw_key) == expected


def test_is_cotp_devtype_and_extract_model_key() -> None:
    """devtype 精确匹配 V_COTP；modelKey 大小写规整且支持 data 内嵌字段。"""
    assert is_cotp_devtype(COTP_DEVTYPE)
    assert not is_cotp_devtype("SL_COLW")
    assert not is_cotp_devtype("v_cotp")
    assert extract_cotp_model_key({"modelKey": " 0X083141 "}) == "0x083141"
    assert extract_cotp_model_key({"data": {"modelKey": "0x083103"}}) == "0x083103"
    assert extract_cotp_model_key({"data": {"modelKey": 123}}) is None
    assert extract_cotp_model_key({}) is None


def test_build_cotp_spec_paired_dimmer_unpaired_dimmer_switch_outlet_ww() -> None:
    """配对 L+WW 聚合为 cotp_dimmer_light；独立 L/O/WW 按 PDF 映射。"""
    paired = build_cotp_device_spec(
        {
            "devtype": COTP_DEVTYPE,
            "modelKey": "0x083141",
            "data": {
                "L1": {"type": 0x81, "val": 120},
                "WW1": {"type": 0xCF, "val": 200},
                "L2": {"type": 0xCE, "val": 80},
                "WW3": {"type": 0xCF, "val": 128},
                "O1": {"type": 0x80, "val": 0},
            },
        }
    )
    assert paired is not None
    assert paired["name"] == "CoTP 恒压24v调光/调色"
    assert paired["category"] == "light"
    light_ios = paired["platforms"]["light"]
    assert light_ios["L1"]["data_type"] == "cotp_dimmer_light"
    assert light_ios["L1"]["secondary_io"] == "WW1"
    assert light_ios["L1"]["commands"] == {
        "on": {"type": CMD_TYPE_ON, "val": 1},
        "off": {"type": CMD_TYPE_OFF, "val": 0},
        "set_brightness": {"type": CMD_TYPE_SET_VAL},
    }
    assert light_ios["WW1"]["data_type"] == "color_temperature"
    assert light_ios["WW1"]["range"] == [0, 255]
    assert light_ios["L2"]["data_type"] == "brightness_light"
    assert "set_brightness_off" not in light_ios["L2"]["commands"]
    assert paired["platforms"]["number"]["WW3"]["min_value"] == 0
    assert paired["platforms"]["number"]["WW3"]["max_value"] == 255
    assert paired["platforms"]["number"]["WW3"]["commands"] == {
        "set_color_temp": {"type": CMD_TYPE_SET_VAL}
    }
    assert paired["platforms"]["switch"]["O1"]["device_class"] == "outlet"


def test_build_cotp_spec_switch_vs_dimmable_model_key_and_empty_component() -> None:
    """AA1 的 0x81 L1 为开关；AM1 即使上报 0x81 仍为调光灯；按键允许空平台。"""
    switch_spec = build_cotp_device_spec(
        {
            "devtype": COTP_DEVTYPE,
            "modelKey": "0x083101",
            "data": {"L1": {"type": 0x81, "val": 1}},
        }
    )
    assert switch_spec is not None
    assert switch_spec["category"] == "switch"
    assert switch_spec["platforms"]["switch"]["L1"]["device_class"] == "switch"

    dimmer_spec = build_cotp_device_spec(
        {
            "devtype": COTP_DEVTYPE,
            "modelKey": "0x083103",
            "data": {"L1": {"type": 0x81, "val": 1}},
        }
    )
    assert dimmer_spec is not None
    assert dimmer_spec["category"] == "light"
    assert dimmer_spec["platforms"]["light"]["L1"]["data_type"] == "brightness_light"

    button_spec = build_cotp_device_spec(
        {"devtype": COTP_DEVTYPE, "modelKey": "0x083001", "data": {}}
    )
    assert button_spec is not None
    assert button_spec["name"] == "CoTP 雨系列按键A"
    assert button_spec["category"] == "controller"
    assert button_spec["platforms"] == {}

    assert build_cotp_device_spec({"devtype": "SL_OL", "data": {"O": {}}}) is None


def test_static_device_resolver_routes_v_cotp() -> None:
    """StaticDeviceResolver 在静态未命中时将 V_COTP 路由至 cotp_resolver。"""
    resolver = StaticDeviceResolver({})
    result = resolver.resolve_device_config(
        {
            "devtype": COTP_DEVTYPE,
            "modelKey": "0x083142",
            "data": {
                "L1": {"type": 0xCF, "val": 150},
                "WW1": {"type": 0xCF, "val": 100},
            },
        }
    )
    assert result.success
    assert result.device_config is not None
    assert result.device_config.model == COTP_DEVTYPE
    assert result.device_config.features["cotp_product_id"] == "AL3"
    assert "light" in result.device_config.platforms
