"""2.10.4 485控制器

仓库规格 md「#### 2.10.4 485控制器」一节的设备规格。

PDF p.66：属性集合与实际接入的设备有关，以接口返回为准，所以全部口都只在设备数据
里有时才建实体。default_name_key 对应 PDF p.66-68 的 IO 名称，接口没给名称时使用。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON


def _switch_io() -> dict[str, Any]:
    """O 与 Lx 开关 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "only_if_reported": True,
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
        "only_if_reported": True,
        **attrs,
    }


def _friendly_io(description: str, data_type: str, **attrs: Any) -> dict[str, Any]:
    """v 为实际值的传感器 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": data_type,
        "processor_type": "friendly_value",
        "only_if_reported": True,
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
                    "P1": _ieee754_io(
                        "v_ind_s",
                        "generic_value",
                        default_name_key="rs485_value",
                    ),
                    "EE": _ieee754_io(
                        "energy",
                        "energy_consumption",
                        **_energy_attrs(),
                        default_name_key="rs485_energy",
                    ),
                    "EE*": _ieee754_io(
                        "electric",
                        "energy_consumption",
                        **_energy_attrs(),
                        default_name_key="rs485_energy_indexed",
                    ),
                    "EP": _ieee754_io(
                        "power",
                        "power",
                        **_measurement_attrs("W", "power"),
                        default_name_key="rs485_power",
                    ),
                    "EP*": _ieee754_io(
                        "power",
                        "power",
                        **_measurement_attrs("W", "power"),
                        default_name_key="rs485_power_indexed",
                    ),
                    "EPF": _friendly_io(
                        "power_factor",
                        "power_factor",
                        **_measurement_attrs(None, "power_factor"),
                        default_name_key="rs485_power_factor",
                    ),
                    "EPF*": _friendly_io(
                        "power",
                        "power_factor",
                        **_measurement_attrs(None, "power_factor"),
                        default_name_key="rs485_power_factor_indexed",
                    ),
                    "EF": _friendly_io(
                        "electric",
                        "frequency",
                        **_measurement_attrs("Hz", "frequency"),
                        default_name_key="rs485_frequency",
                    ),
                    "EF*": _friendly_io(
                        "electric",
                        "frequency",
                        **_measurement_attrs("Hz", "frequency"),
                        default_name_key="rs485_frequency_indexed",
                    ),
                    "EI": _friendly_io(
                        "current",
                        "current",
                        **_measurement_attrs("A", "current"),
                        default_name_key="rs485_current",
                    ),
                    "EI*": _friendly_io(
                        "electric",
                        "current",
                        **_measurement_attrs("A", "current"),
                        default_name_key="rs485_current_indexed",
                    ),
                    "EV": _friendly_io(
                        "voltage",
                        "voltage",
                        **_measurement_attrs("V", "voltage"),
                        default_name_key="rs485_voltage",
                    ),
                    "EV*": _friendly_io(
                        "electric",
                        "voltage",
                        **_measurement_attrs("V", "voltage"),
                        default_name_key="rs485_voltage_indexed",
                    ),
                    "T": _friendly_io(
                        "temperature",
                        "temperature",
                        **_measurement_attrs("°C", "temperature"),
                        default_name_key="rs485_temperature",
                    ),
                    "H": _friendly_io(
                        "humidity",
                        "humidity",
                        **_measurement_attrs("%", "humidity"),
                        default_name_key="rs485_humidity",
                    ),
                    "PM": _friendly_io(
                        "PM2.5",
                        "pm25",
                        **_measurement_attrs("μg/m³", "pm25"),
                        default_name_key="rs485_pm25",
                    ),
                    "PMx": _friendly_io(
                        "PM10",
                        "pm10",
                        **_measurement_attrs("μg/m³", "pm10"),
                        default_name_key="rs485_pm10",
                    ),
                    "COPPM": _friendly_io(
                        "coppm",
                        "co_concentration",
                        **_measurement_attrs("ppm", "carbon_monoxide"),
                        default_name_key="rs485_co",
                    ),
                    "CO2PPM": _friendly_io(
                        "coppm",
                        "co2_concentration",
                        **_measurement_attrs("ppm", "carbon_dioxide"),
                        default_name_key="rs485_co2",
                    ),
                    "CH2OPPM": _friendly_io(
                        "coppm",
                        "formaldehyde_concentration",
                        **_measurement_attrs("ppm", "volatile_organic_compounds_parts"),
                        default_name_key="rs485_ch2o",
                    ),
                    "O2VOL": _friendly_io(
                        "coppm",
                        "oxygen_concentration",
                        **_measurement_attrs("vol%", None),
                        default_name_key="rs485_o2",
                    ),
                    "NH3PPM": _friendly_io(
                        "coppm",
                        "ammonia_concentration",
                        **_measurement_attrs("ppm", None),
                        default_name_key="rs485_nh3",
                    ),
                    "H2SPPM": _friendly_io(
                        "coppm",
                        "h2s_concentration",
                        **_measurement_attrs("ppm", None),
                        default_name_key="rs485_h2s",
                    ),
                    "TVOC": _friendly_io(
                        "TVOC",
                        "tvoc_concentration",
                        **_measurement_attrs("mg/m³", "volatile_organic_compounds"),
                        default_name_key="rs485_tvoc",
                    ),
                    "PHM": _friendly_io(
                        "co2ppm",
                        "noise_level",
                        **_measurement_attrs("dB", "sound_pressure"),
                        default_name_key="rs485_noise",
                    ),
                    "SMOKE": _friendly_io(
                        "ch20ppm",
                        "smoke_concentration",
                        **_measurement_attrs("ppm", None),
                        default_name_key="rs485_smoke",
                    ),
                },
            },
        },
    },
}
