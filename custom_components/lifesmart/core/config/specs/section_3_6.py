"""3.6 第三方设备通过控制器接入列表

仓库规格 md「### 3.6 第三方设备通过控制器接入列表」一节的设备规格；PDF v2.32 第 90 页
对 V_SZJSXR_P、V_T8600_P 标注「该规格属性参考 V_AIR_P」，二者的 climate 配置与
2.9.1 的 V_AIR_P 结构一致，每台设备各自构造全新的 dict。命令 type 与温度范围的依据
同 2.9.1。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)


def _v_air_p_climate_config() -> dict[str, Any]:
    """参考 V_AIR_P 的 climate 配置；每次调用返回全新的 dict。"""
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


def _v_air_p_climate_ios() -> dict[str, dict[str, Any]]:
    """参考 V_AIR_P 的 climate 平台 IO 配置；每次调用返回全新的 dict。"""
    return {
        "O": {
            "description": "switch",
            "data_type": "binary_switch",
            "processor_type": "type_bit_0_switch",
            "commands": {
                "on": {
                    "type": CMD_TYPE_ON,
                    "val": 1,
                },
                "off": {
                    "type": CMD_TYPE_OFF,
                    "val": 0,
                },
            },
        },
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


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "V_SZJSXR_P": {
        "name": "SZJSXR新风",
        "category": "climate",
        "climate_config": _v_air_p_climate_config(),
        "platforms": {"climate": {"io_configs": _v_air_p_climate_ios()}},
    },
    "V_T8600_P": {
        "name": "YORK温控器T8600",
        "category": "climate",
        "climate_config": _v_air_p_climate_config(),
        "platforms": {"climate": {"io_configs": _v_air_p_climate_ios()}},
    },
}
