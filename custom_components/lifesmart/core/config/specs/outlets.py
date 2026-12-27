"""插座系列设备规格（PDF v2.32 §2.1）。

包含：
- §2.1.1 传统插座系列（6 个型号）
- §2.1.2 计量插座系列（3 个型号）
"""

from typing import Any, Final

from ._builders import switch_io
from .command_types import CMD_TYPE_SET_CONFIG, CMD_TYPE_SET_VAL


def _traditional_outlet(name: str, io_key: str = "O") -> dict[str, Any]:
    """构造传统插座规格（§2.1.1）；每次调用返回全新 dict。"""
    return {
        "name": name,
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    io_key: switch_io(
                        conversion="type_bit_0",
                        device_class="outlet",
                    ),
                },
            },
        },
    }


def _metering_outlet(name: str) -> dict[str, Any]:
    """构造计量插座规格（§2.1.2）；每次调用返回全新 dict。"""
    return {
        "name": name,
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": switch_io(
                        conversion="type_bit_0",
                        device_class="outlet",
                    ),
                    "P4": switch_io(
                        "power_threshold_enable",
                        conversion="type_bit_0",
                        entity_category="config",
                    ),
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "energy",
                        "data_type": "energy",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "energy",
                        "unit_of_measurement": "kWh",
                        "state_class": "total_increasing",
                    },
                    "P3": {
                        "description": "power",
                        "data_type": "power",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "state_class": "measurement",
                    },
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "W",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "min": 0,  # 非规格来源，PM 裁定
                        "max": 3500,  # 非规格来源，PM 裁定
                        "step": 1,  # 非规格来源，PM 裁定
                        "device_value_type": "int",
                        "set_command_by_state": {
                            "state_processor_type": "type_bit_0_switch",
                            "on": "enable_and_set",
                            "off": "disable_and_set",
                        },
                        "commands": {
                            "enable_and_set": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                            "disable_and_set": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.1.1 传统插座系列 =================
    # PDF v2.32 §2.1.1 智慧插座
    "SL_OL": _traditional_outlet("智慧插座"),
    # PDF v2.32 §2.1.1 智慧插座（国标 3C）
    "SL_OL_3C": _traditional_outlet("智慧插座"),
    # PDF v2.32 §2.1.1 德标插座
    "SL_OL_DE": _traditional_outlet("德标插座"),
    # PDF v2.32 §2.1.1 英标插座
    "SL_OL_UK": _traditional_outlet("英标插座"),
    # PDF v2.32 §2.1.1 美标插座
    "SL_OL_UL": _traditional_outlet("美标插座"),
    # PDF v2.32 §2.1.1 Wi-Fi插座
    "OD_WE_OT1": _traditional_outlet("Wi-Fi插座", io_key="P1"),
    # ================= PDF v2.32 §2.1.2 计量插座系列 =================
    # PDF v2.32 §2.1.2 计量插座
    "SL_OE_3C": _metering_outlet("计量插座"),
    # PDF v2.32 §2.1.2 计量插座德标
    "SL_OE_DE": _metering_outlet("计量插座德标"),
    # PDF v2.32 §2.1.2 计量插座（入墙/无线）
    "SL_OE_W": _metering_outlet("计量插座"),
}
