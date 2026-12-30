"""赛博林系列（SUBLIME Series）CoTP 组件动态解析。

依据官方《LifeSmart 智慧设备规格属性说明.pdf》（v2.33，2025-09-15）§2.15（p.76-79）：
- §2.15.1 CoTP 子网 ``SL_COLW`` 无 IO 属性（在 ``core/config/specs/controllers.py`` 登记）。
- §2.15.2 CoTP 组件设备 ``V_COTP`` 的 IO 命名规则为 ``IOn``（``n`` 为正整数路号）：
  - ``L``（灯开关，RW）：开关型（``0x80``/``0x81``）或调光型（``0xce``/``0xcf``，``[0,255]``）；
  - ``O``（插座开关，RW）：``type%2==1`` 开，``type%2==0`` 关（``0x81``/``0x80``）；
  - ``WW``（色温，RW）：``val`` 范围 ``[0,255]``（0 最暖，255 最冷），下发 ``0xcf``。
  - 同路号同时上报 ``L<ch>`` 与 ``WW<ch>`` 时聚合为 ``cotp_dimmer_light`` +
    ``color_temperature`` 辅助口；未配对的 ``WW<ch>`` 映射为 0-255 ``number``。
- §2.15.3 完整登记全部 37 个 ``modelKey`` 型号映射；仅对 PDF 定义的 ``L``/``O``/``WW``
  IO 生成平台实体，按键/屏幕/适配器等无控制 IO 设备允许空 ``platforms: {}``。

本模块保持纯 Python，零 Home Assistant 导入。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..config.specs.command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_VAL,
)

COTP_DEVTYPE = "V_COTP"

# PDF v2.33 §2.15.3（p.78-79）全部 37 个 modelKey 定义（键统一小写 hex）
COTP_MODEL_KEY_MAP: dict[str, dict[str, str]] = {
    "0x083001": {"product_id": "URA, SRA", "name": "雨系列按键A"},
    "0x083002": {"product_id": "URB, SRB", "name": "雨系列按键B"},
    "0x083003": {"product_id": "URC, SRC", "name": "雨系列按键C"},
    "0x083004": {"product_id": "URD, SRD", "name": "雨系列按键D"},
    "0x083005": {"product_id": "URE, SRE", "name": "雨系列按键E"},
    "0x083006": {"product_id": "URF, SRF", "name": "雨系列按键F"},
    "0x083007": {"product_id": "URG, SRG", "name": "雨系列按键G"},
    "0x083021": {"product_id": "UYA, SYA", "name": "檐系列按键"},
    "0x083031": {"product_id": "UFA", "name": "功能小屏A"},
    "0x083032": {"product_id": "UFB", "name": "功能小屏B"},
    "0x083033": {"product_id": "UAU", "name": "Android超大屏/Ultra"},
    "0x083041": {"product_id": "UOA", "name": "旋钮"},
    "0x083042": {"product_id": "ULA", "name": "滑条"},
    "0x083043": {"product_id": "UM1", "name": "语音模块"},
    "0x083201": {"product_id": "US3", "name": "3按键控制器"},
    "0x083202": {"product_id": "US6", "name": "6按键控制器"},
    "0x083203": {"product_id": "UB4", "name": "功能屏4按键"},
    "0x083204": {"product_id": "US4", "name": "4按键控制器"},
    "0x083205": {"product_id": "UD3", "name": "背板3按键/滑条控制器"},
    "0x083101": {"product_id": "AA1", "name": "80型1路执行器"},
    "0x083102": {"product_id": "AA2", "name": "80型2路执行器"},
    "0x083103": {"product_id": "AM1", "name": "80型1路Mos调光"},
    "0x083121": {"product_id": "AB1", "name": "86型1路执行器"},
    "0x083122": {"product_id": "AB2", "name": "86型2路执行器"},
    "0x083123": {"product_id": "AB3", "name": "86型3路执行器"},
    "0x083124": {"product_id": "AB4", "name": "86型4路执行器"},
    "0x083125": {"product_id": "ABV", "name": "0-10V执行器"},
    "0x083131": {"product_id": "AC4", "name": "轨道4路执行器"},
    "0x083132": {"product_id": "AC8", "name": "轨道8路执行器"},
    "0x083141": {"product_id": "AL2", "name": "恒压24v调光/调色"},
    "0x083142": {"product_id": "AL3", "name": "恒流24v调光/调色"},
    "0x101001": {"product_id": "BC1", "name": "CoSS网络适配器"},
    "0x101003": {"product_id": "BY1", "name": "Air 1按键"},
    "0x101004": {"product_id": "BY2", "name": "Air 2按键"},
    "0x101005": {"product_id": "BY4", "name": "Air 4按键"},
    "0x101008": {"product_id": "BE1", "name": "NET网络适配器"},
    "0x101009": {"product_id": "BE2", "name": "NET网络适配器2"},
}

# PDF v2.33 §2.15.3 明确标注为调光/调色执行器的 modelKey
_DIMMABLE_MODEL_KEYS = frozenset({"0x083103", "0x083125", "0x083141", "0x083142"})
# PDF v2.33 §2.15.2：调光灯开关的 IO type 为 0xce / 0xcf
_DIMMER_IO_TYPES = frozenset({0xCE, 0xCF})
# 按长度降序匹配，避免 WW1 被误识别
_KNOWN_BASE_IOS: tuple[str, ...] = ("WW", "L", "O")


def is_cotp_devtype(devtype: Any) -> bool:
    """判断 devtype 是否为 CoTP 组件设备 ``V_COTP``。"""
    return isinstance(devtype, str) and devtype == COTP_DEVTYPE


def parse_cotp_io_key(io_key: str) -> tuple[str, str] | None:
    """将 CoTP IO 键解析为 ``(base_io, channel_suffix)``；未知键返回 None。"""
    if not isinstance(io_key, str) or not io_key:
        return None
    for base in _KNOWN_BASE_IOS:
        if io_key == base:
            return base, ""
        if not io_key.startswith(base):
            continue
        suffix = io_key[len(base) :]
        if suffix.isascii() and suffix.isdigit() and not suffix.startswith("0"):
            return base, suffix
    return None


def extract_cotp_model_key(device: Mapping[str, Any]) -> str | None:
    """提取并规整 ``V_COTP`` 的 ``modelKey`` 字符串（小写 ``0x...``）。"""
    raw = device.get("modelKey")
    if not isinstance(raw, str) or not raw.strip():
        data = device.get("data")
        if isinstance(data, Mapping):
            candidate = data.get("modelKey")
            raw = candidate if isinstance(candidate, str) else None
        else:
            raw = None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    return text.lower() if text.lower().startswith("0x") else text


def _is_dimmer_light_io(payload: Any, model_key: str | None) -> bool:
    """判定 ``L``/``Ln`` 是否为调光型灯开关（0xce/0xcf 或调光 modelKey）。"""
    if isinstance(payload, Mapping):
        io_type = payload.get("type")
        if (
            isinstance(io_type, int)
            and not isinstance(io_type, bool)
            and io_type in _DIMMER_IO_TYPES
        ):
            return True
    return model_key in _DIMMABLE_MODEL_KEYS


def _build_light_switch_io() -> dict[str, Any]:
    """构造开关型 ``L`` IO 配置（PDF v2.33 §2.15.2：0x80/0x81）。"""
    return {
        "description": "switch",
        "rw": "RW",
        "data_type": "binary_switch",
        "conversion": "type_bit_0",
        "processor_type": "type_bit_0_switch",
        "device_class": "switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _build_outlet_switch_io() -> dict[str, Any]:
    """构造插座开关 ``O`` IO 配置（PDF v2.33 §2.15.2：0x80/0x81）。"""
    return {
        "description": "outlet_switch",
        "rw": "RW",
        "data_type": "binary_switch",
        "conversion": "type_bit_0",
        "processor_type": "type_bit_0_switch",
        "device_class": "outlet",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _build_dimmer_light_io(paired_ww_io: str | None) -> dict[str, Any]:
    """构造调光型 ``L`` IO 配置（配对 ``WW`` 时为 ``cotp_dimmer_light``）。"""
    config: dict[str, Any] = {
        "description": "dimmer_color_temp" if paired_ww_io else "brightness",
        "rw": "RW",
        "data_type": "cotp_dimmer_light" if paired_ww_io else "brightness_light",
        "processor_type": "direct_value",
        "has_brightness": True,
        "has_color": False,
        "has_color_temp": bool(paired_ww_io),
        "switch_processor": "type_bit_0_switch",
        "brightness_processor": "direct_value",
        "range": [0, 255],
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
            "set_brightness": {"type": CMD_TYPE_SET_VAL},
        },
    }
    if paired_ww_io:
        config["secondary_io"] = paired_ww_io
    return config


def _build_paired_ww_io() -> dict[str, Any]:
    """构造与 ``L<ch>`` 配对的 8 位色温辅助口（0 最暖 ~ 255 最冷，0xcf）。"""
    return {
        "description": "color_temp",
        "rw": "RW",
        "data_type": "color_temperature",
        "processor_type": "direct_value",
        "has_brightness": False,
        "has_color": False,
        "has_color_temp": True,
        "range": [0, 255],
        "commands": {
            "set_color_temp": {"type": CMD_TYPE_SET_VAL},
        },
    }


def _build_standalone_ww_number_io() -> dict[str, Any]:
    """构造未配对 ``WW<ch>`` 的 0-255 色温 ``number`` 配置（0xcf）。"""
    return {
        "description": "color_temp",
        "rw": "RW",
        "data_type": "color_temperature",
        "processor_type": "direct_value",
        "min_value": 0,
        "max_value": 255,
        "step": 1,
        "mode": "slider",
        "commands": {
            "set_color_temp": {"type": CMD_TYPE_SET_VAL},
        },
    }


def _infer_category(platforms: Mapping[str, Any]) -> str:
    """按已生成平台推导设备主分类。"""
    if "light" in platforms:
        return "light"
    if "switch" in platforms:
        return "switch"
    return "controller"


def build_cotp_device_spec(device: Mapping[str, Any]) -> dict[str, Any] | None:
    """按 ``V_COTP`` 的 ``modelKey`` 与实际 ``data`` 动态生成设备配置。

    非 ``V_COTP`` 返回 ``None``；``V_COTP`` 无受支持 IO 时仍返回合法空
    ``platforms: {}`` 配置（按键、屏幕、网络适配器等）。
    """
    if not is_cotp_devtype(device.get("devtype")):
        return None

    model_key = extract_cotp_model_key(device)
    model_info = COTP_MODEL_KEY_MAP.get(model_key) if model_key else None
    raw_data = device.get("data")
    device_data = raw_data if isinstance(raw_data, Mapping) else {}

    parsed_ios: list[tuple[str, str, str]] = []
    for raw_io_key in device_data:
        if not isinstance(raw_io_key, str):
            continue
        parsed = parse_cotp_io_key(raw_io_key)
        if parsed is not None:
            parsed_ios.append((raw_io_key, parsed[0], parsed[1]))

    l_by_ch = {ch: io_key for io_key, base, ch in parsed_ios if base == "L"}
    ww_by_ch = {ch: io_key for io_key, base, ch in parsed_ios if base == "WW"}

    platforms: dict[str, dict[str, dict[str, Any]]] = {}
    for io_key, base, ch in parsed_ios:
        if base == "L":
            paired_ww = ww_by_ch.get(ch)
            if paired_ww is not None or _is_dimmer_light_io(
                device_data.get(io_key), model_key
            ):
                platforms.setdefault("light", {})[io_key] = _build_dimmer_light_io(
                    paired_ww
                )
            else:
                platforms.setdefault("switch", {})[io_key] = _build_light_switch_io()
        elif base == "WW":
            if ch in l_by_ch:
                platforms.setdefault("light", {})[io_key] = _build_paired_ww_io()
            else:
                platforms.setdefault("number", {})[io_key] = (
                    _build_standalone_ww_number_io()
                )
        elif base == "O":
            platforms.setdefault("switch", {})[io_key] = _build_outlet_switch_io()

    category = _infer_category(platforms)
    display_name = (
        f"CoTP {model_info['name']}" if model_info is not None else "CoTP Device"
    )
    features: dict[str, Any] = {
        "is_dynamic": False,
        "is_versioned": False,
        "is_cotp": True,
        "category": category,
        "model": COTP_DEVTYPE,
    }
    if model_key is not None:
        features["cotp_model_key"] = model_key
    if model_info is not None:
        features["cotp_product_id"] = model_info["product_id"]
        features["cotp_model_name"] = model_info["name"]

    source_mapping: dict[str, Any] = {
        "name": display_name,
        "_features": features,
        "platforms": platforms,
    }
    return {
        "device_type": COTP_DEVTYPE,
        "name": display_name,
        "model": COTP_DEVTYPE,
        "category": category,
        "platforms": platforms,
        "features": features,
        "source_mapping": source_mapping,
    }


__all__ = [
    "COTP_DEVTYPE",
    "COTP_MODEL_KEY_MAP",
    "build_cotp_device_spec",
    "extract_cotp_model_key",
    "is_cotp_devtype",
    "parse_cotp_io_key",
]
