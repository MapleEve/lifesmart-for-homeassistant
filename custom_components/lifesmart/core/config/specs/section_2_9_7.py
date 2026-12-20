"""2.9.7 艾弗纳 KV11（Controlador EFFNER KV11）

仓库规格 md「#### 2.9.7 艾弗纳 KV11（Controlador EFFNER KV11）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "V_FRESH_P": {
        "name": "艾弗纳KV11新风控制器",
        "category": "climate",
        "platforms": {
            "switch": {
                "io_configs": {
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
                },
            },
            "sensor": {
                "io_configs": {
                    "F1": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                    },
                    "F2": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                    },
                    "T": {
                        "description": "ambient_temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
