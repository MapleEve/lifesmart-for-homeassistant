"""设备规格共享纯 Python IO 构造器（零 Home Assistant 依赖）。

所有构造器每次调用均返回全新字典/列表，避免跨设备或跨平台共享可变容器。
"""

from typing import Any

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_PRESS,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_TEMP_DECIMAL,
    CMD_TYPE_SET_VAL,
)


def switch_io(
    description: str = "switch",
    *,
    data_type: str = "binary_switch",
    conversion: str | None = None,
    device_class: str | None = None,
    entity_category: str | None = None,
    only_if_reported: bool = False,
    press: bool = False,
) -> dict[str, Any]:
    """构造标准开关 IO 配置；每次调用返回全新 dict。"""
    commands: dict[str, dict[str, Any]] = {
        "on": {"type": CMD_TYPE_ON, "val": 1},
        "off": {"type": CMD_TYPE_OFF, "val": 0},
    }
    if press:
        commands["press"] = {"type": CMD_TYPE_PRESS, "val": 2}
    io_cfg: dict[str, Any] = {
        "description": description,
        "data_type": data_type,
    }
    if conversion is not None:
        io_cfg["conversion"] = conversion
    io_cfg["processor_type"] = "type_bit_0_switch"
    if device_class is not None:
        io_cfg["device_class"] = device_class
    if entity_category is not None:
        io_cfg["entity_category"] = entity_category
    if only_if_reported:
        io_cfg["only_if_reported"] = True
    io_cfg["commands"] = commands
    return io_cfg


def color_indicator_io(
    description: str,
    *,
    conversion: str | None = None,
    has_brightness: bool = False,
) -> dict[str, Any]:
    """构造 RGBW 指示灯 IO 配置；每次调用返回全新 dict。"""
    io_cfg: dict[str, Any] = {
        "description": description,
        "data_type": "indicator_light",
    }
    if conversion is not None:
        io_cfg["conversion"] = conversion
    io_cfg["processor_type"] = "direct_value"
    io_cfg["has_brightness"] = has_brightness
    io_cfg["has_color"] = True
    io_cfg["has_color_temp"] = False
    io_cfg["switch_processor"] = "type_bit_0_switch"
    if has_brightness:
        io_cfg["brightness_processor"] = "direct_value"
    io_cfg["color_processor"] = "rgbw_color"
    io_cfg["commands"] = {
        "on": {"type": CMD_TYPE_ON, "val": 1},
        "off": {"type": CMD_TYPE_OFF, "val": 0},
        "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
        "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
    }
    return io_cfg


def brightness_indicator_io(
    description: str,
    *,
    conversion: str | None = None,
) -> dict[str, Any]:
    """构造亮度型（0-1023）指示灯 IO 配置；每次调用返回全新 dict。"""
    io_cfg: dict[str, Any] = {
        "description": description,
        "data_type": "indicator_light",
    }
    if conversion is not None:
        io_cfg["conversion"] = conversion
    io_cfg.update(
        {
            "processor_type": "direct_value",
            "has_brightness": True,
            "has_color": False,
            "has_color_temp": False,
            "switch_processor": "type_bit_0_switch",
            "brightness_processor": "direct_value",
            "range": [0, 1023],
            "commands": {
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
                "set_brightness_on": {"type": CMD_TYPE_SET_RAW_ON},
                "set_brightness_off": {"type": CMD_TYPE_SET_RAW_OFF},
            },
        }
    )
    return io_cfg


def dimmer_brightness_io() -> dict[str, Any]:
    """构造 0-255 亮度通道 P1（SL_SW_WW / SL_LI_WW / SL_LI_IR 共用）。"""
    return {
        "description": "brightness",
        "data_type": "dimmer_light",
        "processor_type": "direct_value",
        "has_brightness": True,
        "has_color": False,
        "has_color_temp": False,
        "switch_processor": "type_bit_0_switch",
        "brightness_processor": "direct_value",
        "range": [0, 255],
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
            "set_brightness": {"type": CMD_TYPE_SET_VAL},
        },
    }


def color_temp_io() -> dict[str, Any]:
    """构造 0-255 色温通道 P2（SL_SW_WW / SL_LI_WW / SL_LI_IR 共用）。"""
    return {
        "description": "color_temp",
        "data_type": "color_temperature",
        "processor_type": "direct_value",
        "has_brightness": False,
        "has_color": False,
        "has_color_temp": True,
        "switch_processor": "type_bit_0_switch",
        "temp_processor": "direct_value",
        "range": [0, 255],
        "commands": {
            "set_color_temp": {"type": CMD_TYPE_SET_VAL},
        },
    }


def battery_sensor_io(
    description: str = "energy",
    **extra: Any,
) -> dict[str, Any]:
    """构造电量百分比传感器 IO 配置；每次调用返回全新 dict。"""
    return {
        "description": description,
        "data_type": "battery",
        "processor_type": "battery_percentage",
        "device_class": "battery",
        "unit_of_measurement": "%",
        "state_class": "measurement",
        **extra,
    }


def temperature_sensor_io(
    description: str = "temperature",
    **extra: Any,
) -> dict[str, Any]:
    """构造 val_div_10 温度传感器 IO 配置；每次调用返回全新 dict。"""
    return {
        "description": description,
        "data_type": "temperature",
        "processor_type": "val_div_10",
        "device_class": "temperature",
        "unit_of_measurement": "°C",
        "state_class": "measurement",
        **extra,
    }


def humidity_sensor_io() -> dict[str, Any]:
    """构造 val_div_10 湿度传感器 IO 配置；每次调用返回全新 dict。"""
    return {
        "description": "humidity",
        "data_type": "humidity",
        "processor_type": "val_div_10",
        "device_class": "humidity",
        "unit_of_measurement": "%",
        "state_class": "measurement",
    }


def illuminance_sensor_io(processor_type: str = "v_field") -> dict[str, Any]:
    """构造光照传感器 IO 配置；每次调用返回全新 dict。"""
    return {
        "description": "illuminance",
        "data_type": "illuminance",
        "processor_type": processor_type,
        "device_class": "illuminance",
        "unit_of_measurement": "lx",
        "state_class": "measurement",
    }


def motion_binary_io(
    description: str = "motion",
    processor_type: str = "motion_sensor",
) -> dict[str, Any]:
    """构造移动检测二元传感器 IO 配置；每次调用返回全新 dict。"""
    return {
        "description": description,
        "data_type": "motion_status",
        "processor_type": processor_type,
        "device_class": "motion",
    }


def valve_binary_io() -> dict[str, Any]:
    """构造阀门状态二元传感器 IO 配置；每次调用返回全新 dict。"""
    return {
        "description": "valve",
        "data_type": "valve_status",
        "processor_type": "type_bit_0_switch",
        "device_class": "opening",
    }


def build_v_air_p_climate_config() -> dict[str, Any]:
    """V_AIR_P（§2.9.1）与第三方空调（§3.6）共用的 climate_config；每次返回新 dict。"""
    return {
        "template": "standard_hvac",
        "hvac_modes": {
            "io_field": "MODE",
            "modes": {
                1: "auto",
                2: "fan_only",
                3: "cool",
                4: "heat",
                5: "dry",
            },
        },
        "temperature": {
            "target_io": "tT",
            "current_io": "T",
            "range": [10, 35],
            "precision": 0.1,
        },
        "fan_modes": {
            "io_field": "F",
            "modes": {15: "low", 45: "medium", 75: "high"},
        },
    }


def build_v_air_p_climate_ios() -> dict[str, dict[str, Any]]:
    """V_AIR_P（§2.9.1）与第三方空调（§3.6）共用的 climate 平台 IO；每次返回新 dict。"""
    return {
        "O": switch_io(),
        "MODE": {
            "description": "mode",
            "data_type": "hvac_mode",
            "processor_type": "direct_value",
            "commands": {
                "set_mode": {
                    "type_from_state": True,
                    "fallback_type": CMD_TYPE_SET_CONFIG,
                },
            },
        },
        "F": {
            "description": "fan_speed",
            "data_type": "fan_speed",
            "processor_type": "direct_value",
            "commands": {
                "set_fan_speed": {
                    "type_from_state": True,
                    "fallback_type": CMD_TYPE_SET_CONFIG,
                    "fan_modes": {"low": 15, "medium": 45, "high": 75},
                },
            },
        },
        "tT": {
            "description": "target_temperature",
            "data_type": "temperature",
            "processor_type": "v_field",
            "unit_of_measurement": "°C",
            "commands": {
                "set_temperature": {
                    "type_from_state": True,
                    "fallback_type": CMD_TYPE_SET_TEMP_DECIMAL,
                },
            },
        },
        "T": {
            "description": "temperature",
            "data_type": "temperature",
            "processor_type": "v_field",
            "unit_of_measurement": "°C",
        },
    }
