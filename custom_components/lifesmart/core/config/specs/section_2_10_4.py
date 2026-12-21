"""2.10.4 485控制器

仓库规格 md「#### 2.10.4 485控制器」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON


def _switch_io() -> dict[str, Any]:
    """O 与 Lx 开关 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _ieee754_io(description: str, data_type: str, **attrs: Any) -> dict[str, Any]:
    """val 为 IEEE 754 浮点数 32 位整数表示的传感器 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": data_type,
        "processor_type": "ieee754_or_friendly",
        **attrs,
    }


def _friendly_io(description: str, data_type: str, **attrs: Any) -> dict[str, Any]:
    """v 为实际值的传感器 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": data_type,
        "processor_type": "friendly_value",
        **attrs,
    }


def _energy_attrs() -> dict[str, Any]:
    return {
        "unit_of_measurement": "kWh",
        "device_class": "energy",
        "state_class": "total_increasing",
    }


def _measurement_attrs(unit: str | None, device_class: str | None) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    if unit is not None:
        attrs["unit_of_measurement"] = unit
    if device_class is not None:
        attrs["device_class"] = device_class
    attrs["state_class"] = "measurement"
    return attrs


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "V_485_P": {
        "name": "485控制器",
        "category": "sensor",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": _switch_io(),
                    "L*": _switch_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": _ieee754_io("v_ind_s", "generic_value"),
                    "EE": _ieee754_io(
                        "energy", "energy_consumption", **_energy_attrs()
                    ),
                    "EE*": _ieee754_io(
                        "electric", "energy_consumption", **_energy_attrs()
                    ),
                    "EP": _ieee754_io(
                        "power", "power", **_measurement_attrs("W", "power")
                    ),
                    "EP*": _ieee754_io(
                        "power", "power", **_measurement_attrs("W", "power")
                    ),
                    "EPF": _friendly_io(
                        "power_factor",
                        "power_factor",
                        **_measurement_attrs(None, "power_factor"),
                    ),
                    "EPF*": _friendly_io(
                        "power",
                        "power_factor",
                        **_measurement_attrs(None, "power_factor"),
                    ),
                    "EF": _friendly_io(
                        "electric",
                        "frequency",
                        **_measurement_attrs("Hz", "frequency"),
                    ),
                    "EF*": _friendly_io(
                        "electric",
                        "frequency",
                        **_measurement_attrs("Hz", "frequency"),
                    ),
                    "EI": _friendly_io(
                        "current", "current", **_measurement_attrs("A", "current")
                    ),
                    "EI*": _friendly_io(
                        "electric", "current", **_measurement_attrs("A", "current")
                    ),
                    "EV": _friendly_io(
                        "voltage", "voltage", **_measurement_attrs("V", "voltage")
                    ),
                    "EV*": _friendly_io(
                        "electric", "voltage", **_measurement_attrs("V", "voltage")
                    ),
                    "T": _friendly_io(
                        "temperature",
                        "temperature",
                        **_measurement_attrs("°C", "temperature"),
                    ),
                    "H": _friendly_io(
                        "humidity", "humidity", **_measurement_attrs("%", "humidity")
                    ),
                    "PM": _friendly_io(
                        "PM2.5", "pm25", **_measurement_attrs("μg/m³", "pm25")
                    ),
                    "PMx": _friendly_io(
                        "PM10", "pm10", **_measurement_attrs("μg/m³", "pm10")
                    ),
                    "COPPM": _friendly_io(
                        "coppm",
                        "co_concentration",
                        **_measurement_attrs("ppm", "carbon_monoxide"),
                    ),
                    "CO2PPM": _friendly_io(
                        "coppm",
                        "co2_concentration",
                        **_measurement_attrs("ppm", "carbon_dioxide"),
                    ),
                    "CH2OPPM": _friendly_io(
                        "coppm",
                        "formaldehyde_concentration",
                        **_measurement_attrs("ppm", "volatile_organic_compounds_parts"),
                    ),
                    "O2VOL": _friendly_io(
                        "coppm",
                        "oxygen_concentration",
                        **_measurement_attrs("vol%", None),
                    ),
                    "NH3PPM": _friendly_io(
                        "coppm",
                        "ammonia_concentration",
                        **_measurement_attrs("ppm", None),
                    ),
                    "H2SPPM": _friendly_io(
                        "coppm",
                        "h2s_concentration",
                        **_measurement_attrs("ppm", None),
                    ),
                    "TVOC": _friendly_io(
                        "TVOC",
                        "tvoc_concentration",
                        **_measurement_attrs("mg/m³", "volatile_organic_compounds"),
                    ),
                    "PHM": _friendly_io(
                        "co2ppm",
                        "noise_level",
                        **_measurement_attrs("dB", "sound_pressure"),
                    ),
                    "SMOKE": _friendly_io(
                        "ch20ppm",
                        "smoke_concentration",
                        **_measurement_attrs("ppm", None),
                    ),
                },
            },
        },
    },
}
