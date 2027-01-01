"""通用控制器、电表、485、CoTP 子网及第三方接入控制器规格（PDF v2.33 §2.10、§2.15、§3.6）。

包含 6 个规格小节共 7 个型号：
- §2.10.1 通用控制器（SL_P）
- §2.10.2 通用控制器(HA)（SL_JEMA）
- §2.10.3 DLT 电量计量（V_DLT645_P）
- §2.10.4 485 控制器（V_485_P）
- §2.15.1 CoTP 子网（SL_COLW，无 IO）
- §3.6 第三方设备通过控制器接入列表（V_SZJSXR_P、V_T8600_P）
"""

from typing import Any, Final

from ._builders import (
    build_v_air_p_climate_config,
    build_v_air_p_climate_ios,
    switch_io,
)
from .command_types import CMD_TYPE_ON


def _status_io() -> dict[str, Any]:
    """§2.10.1 / §2.10.2 P5/P6/P7 状态触发 IO；每次调用返回全新的 dict。"""
    return {
        "description": "status",
        "data_type": "status_input",
        "processor_type": "type_bit_0_switch",
    }


def _curtain_io(description: str, action: str) -> dict[str, Any]:
    """§2.10.1 / §2.10.2 窗帘模式下的 P2/P3/P4 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {action: {"type": CMD_TYPE_ON, "val": 1}},
    }


def _p1_sensor_io(translation_key: str, **extra: Any) -> dict[str, Any]:
    """§2.10.1 / §2.10.2 P1 位段只读传感器的公共部分；每次调用返回全新的 dict。"""
    return {
        "description": translation_key,
        "data_type": "control_config",
        "processor_type": "direct_value",
        "entity_category": "diagnostic",
        "translation_key": translation_key,
        **extra,
    }


def _p1_enum_io(
    translation_key: str, shift: int, mask: int, value_map: dict[int, str]
) -> dict[str, Any]:
    """P1 的枚举位段。"""
    return _p1_sensor_io(
        translation_key,
        bit_shift=shift,
        bit_mask=mask,
        device_class="enum",
        value_map=value_map,
    )


def _work_mode_sensor() -> dict[str, Any]:
    """工作模式 bit25-27；P1 的其余位段作为同一 IO 的附加传感器。"""
    return {
        **_p1_enum_io(
            "controller_work_mode",
            25,
            0x7,
            {
                0: "free",
                1: "two_wire_curtain",
                2: "three_wire_curtain",
                3: "dc_motor",
                4: "three_switch",
                5: "three_switch_momentary",
            },
        ),
        "extra_sensors": {
            "switch_action": _p1_enum_io(
                "controller_switch_action", 24, 0x1, {0: "latching", 1: "momentary"}
            ),
            # 三路开关打开后延迟关闭使能，bit16-18
            **{
                f"auto_off_{channel}": _p1_enum_io(
                    f"controller_auto_off_{channel}",
                    15 + channel,
                    0x1,
                    {0: "disabled", 1: "enabled"},
                )
                for channel in (1, 2, 3)
            },
            "auto_off_delay": _p1_sensor_io(
                "controller_auto_off_delay",
                bit_shift=0,
                bit_mask=0xFFFF,
                device_class="duration",
                unit_of_measurement="s",
            ),
        },
    }


def _config_platforms() -> dict[str, dict[str, dict[str, Any]]]:
    """P1 拆出的只读配置传感器，按平台分组；每个工作模式下都存在。"""
    return {"sensor": {"P1": _work_mode_sensor()}}


def _mode_platforms(**platforms: dict[str, Any]) -> dict[str, Any]:
    """一个工作模式的平台集合：模式自身的 IO 加 P1 配置传感器。"""
    merged = _config_platforms()
    for platform, ios in platforms.items():
        merged[platform] = {**ios, **merged.get(platform, {})}
    return merged


def _root_platforms(**platforms: dict[str, Any]) -> dict[str, Any]:
    """根级 platforms：全部 IO 的元数据。"""
    return {
        platform: {"io_configs": ios}
        for platform, ios in _mode_platforms(**platforms).items()
    }


def _ha_switches() -> dict[str, dict[str, Any]]:
    """§2.10.2 SL_JEMA 的 P8~P10 HA 开关。"""
    return {"P8": switch_io(), "P9": switch_io(), "P10": switch_io()}


def _ieee754_io(description: str, data_type: str, **attrs: Any) -> dict[str, Any]:
    """§2.10.4 val 为 IEEE 754 浮点数 32 位整数表示的传感器 IO；每次返回新 dict。"""
    return {
        "description": description,
        "data_type": data_type,
        "processor_type": "ieee754_or_friendly",
        "only_if_reported": True,
        **attrs,
    }


def _friendly_io(description: str, data_type: str, **attrs: Any) -> dict[str, Any]:
    """§2.10.4 v 为实际值的传感器 IO；每次返回新 dict。"""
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
    # ================= PDF v2.32 §2.10.1 通用控制器 =================
    # PDF v2.32 §2.10.1 通用控制器（General Controller，p.62-63）：
    # P1（32 位）：bit31 为 1 时可由软件设置工作模式（只读位）；bit25-27 工作模式
    # （(val>>24)&0xE 取 0、2、4、6、8、10，12、14 没有定义）；bit24 点动或保持；
    # bit16-18 三路开关打开后延迟关闭使能；bit0-15 延迟秒数。
    # PDF p.62-65 定义了 P1 的位段布局，但没有写下发命令的 type，所以 P1 只读，
    # 各位段出为诊断传感器。
    "SL_P": {
        "name": "通用控制器",
        "category": "cover",
        "dynamic": True,
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P2", "close": "P3", "stop": "P4"},
            "control_modes": {
                "free_mode": {
                    "condition": "(P1>>24)&0xe == 0",
                    # PDF 未定义 P1 缺失；按自由模式解析，保住老用户已有的 P5~P7
                    "default_when_missing": True,
                    **_mode_platforms(
                        binary_sensor={
                            "P5": _status_io(),
                            "P6": _status_io(),
                            "P7": _status_io(),
                        },
                        # PDF v2.33 p.62-63 Note：P1 决定 P2~P4 工作模式；窗帘/开关模式引用 §2.3/§2.2，
                        # 自由模式保留开关控制以兼容既有继电器用户（命令栏为空）
                        switch={
                            "P2": switch_io(),
                            "P3": switch_io(),
                            "P4": switch_io(),
                        },
                    ),
                },
                "cover_mode": {
                    "condition": "(P1>>24)&0xe in [2,4,6]",
                    **_mode_platforms(
                        cover={
                            "P2": _curtain_io("open_curtain", "open"),
                            "P3": _curtain_io("close_curtain", "close"),
                            "P4": _curtain_io("curtain", "stop"),
                        },
                    ),
                },
                "switch_mode": {
                    "condition": "(P1>>24)&0xe in [8,10]",
                    **_mode_platforms(
                        switch={
                            "P2": switch_io(),
                            "P3": switch_io(),
                            "P4": switch_io(),
                        },
                    ),
                },
                # PDF 没有定义 12、14：只保留配置传感器，工作模式显示未知
                "reserved_mode": {
                    "condition": "(P1>>24)&0xe in [12,14]",
                    **_mode_platforms(),
                },
            },
        },
        "platforms": _root_platforms(
            cover={
                "P2": _curtain_io("open_curtain", "open"),
                "P3": _curtain_io("close_curtain", "close"),
                "P4": _curtain_io("curtain", "stop"),
            },
            switch={
                "P2": switch_io(),
                "P3": switch_io(),
                "P4": switch_io(),
            },
            binary_sensor={
                "P5": _status_io(),
                "P6": _status_io(),
                "P7": _status_io(),
            },
        ),
    },
    # ================= PDF v2.32 §2.10.2 通用控制器(HA) =================
    # PDF v2.32 §2.10.2 通用控制器(HA)（HA Interface Adapter，p.63-65）：
    # P1 位定义与 §2.10.1 相同（bit31 对本型号一直为 1），同样只读。
    # P8~P10 是独立的 HA 开关，不受工作模式影响。
    "SL_JEMA": {
        "name": "通用控制器(HA)",
        "category": "cover",
        "dynamic": True,
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P2", "close": "P3", "stop": "P4"},
            "control_modes": {
                "free_mode": {
                    "condition": "(P1>>24)&0xe == 0",
                    # PDF 未定义 P1 缺失；按自由模式解析，保住老用户已有的 P5~P7
                    "default_when_missing": True,
                    **_mode_platforms(
                        binary_sensor={
                            "P5": _status_io(),
                            "P6": _status_io(),
                            "P7": _status_io(),
                        },
                        # PDF v2.33 p.63-64 Note：P1 决定 P2~P4 工作模式；
                        # P2~P4 与 P8~P10 命令显式给出 0x81/0x80
                        switch={
                            "P2": switch_io(),
                            "P3": switch_io(),
                            "P4": switch_io(),
                            **_ha_switches(),
                        },
                    ),
                },
                "cover_mode": {
                    "condition": "(P1>>24)&0xe in [2,4,6]",
                    **_mode_platforms(
                        cover={
                            "P2": _curtain_io("curtain", "open"),
                            "P3": _curtain_io("curtain", "close"),
                            "P4": _curtain_io("curtain", "stop"),
                        },
                        switch=_ha_switches(),
                    ),
                },
                "switch_mode": {
                    "condition": "(P1>>24)&0xe in [8,10]",
                    **_mode_platforms(
                        switch={
                            "P2": switch_io(),
                            "P3": switch_io(),
                            "P4": switch_io(),
                            **_ha_switches(),
                        },
                    ),
                },
                # PDF 没有定义 12、14：只保留配置传感器与 HA 开关
                "reserved_mode": {
                    "condition": "(P1>>24)&0xe in [12,14]",
                    **_mode_platforms(switch=_ha_switches()),
                },
            },
        },
        "platforms": _root_platforms(
            cover={
                "P2": _curtain_io("curtain", "open"),
                "P3": _curtain_io("curtain", "close"),
                "P4": _curtain_io("curtain", "stop"),
            },
            switch={
                "P2": switch_io(),
                "P3": switch_io(),
                "P4": switch_io(),
                **_ha_switches(),
            },
            binary_sensor={
                "P5": _status_io(),
                "P6": _status_io(),
                "P7": _status_io(),
            },
        ),
    },
    # ================= PDF v2.32 §2.10.3 DLT电量计量 =================
    # PDF v2.32 §2.10.3 DLT电量计量
    "V_DLT645_P": {
        "name": "DLT电量计量器",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "EE": {
                        "description": "energy",
                        "data_type": "energy_consumption",
                        "processor_type": "ieee754_or_friendly",
                        "unit_of_measurement": "kWh",
                        "device_class": "energy",
                        "state_class": "total_increasing",
                    },
                    "EP": {
                        "description": "power",
                        "data_type": "power",
                        "processor_type": "ieee754_or_friendly",
                        "unit_of_measurement": "W",
                        "device_class": "power",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.10.4 485控制器 =================
    # PDF v2.32 §2.10.4 485控制器（p.66-68）：
    # 属性集合与实际接入的设备有关，以接口返回为准，所以全部口都只在设备数据里
    # 有时才建实体。default_name_key 对应 PDF p.66-68 的 IO 名称，接口没给名称
    # 时使用。
    "V_485_P": {
        "name": "485控制器",
        "category": "sensor",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": switch_io(only_if_reported=True),
                    "L*": switch_io(only_if_reported=True),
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
                        **_measurement_attrs(
                            "ppm", "volatile_organic_compounds_parts"
                        ),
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
    # ================= PDF v2.33 §2.15 赛博林系列（SUBLIME Series） =================
    # PDF v2.33 §2.15.1 CoTP子网（p.76）：自身无 IO 属性，具体组件见 V_COTP。
    "SL_COLW": {
        "name": "CoTP子网",
        "category": "controller",
        "platforms": {},
    },
    # ================= PDF v2.33 §3.6 第三方设备通过控制器接入列表 =================
    # PDF v2.33 §3.6（p.93-94）对 V_SZJSXR_P、V_T8600_P 标注「该规格属性参考
    # V_AIR_P」，二者的 climate 配置与 §2.9.1 的 V_AIR_P 结构一致，每台设备各自
    # 构造全新的 dict。命令 type 与温度范围的依据同 §2.9.1。
    # PDF v2.33 §3.6 SZJSXR新风（p.93）
    "V_SZJSXR_P": {
        "name": "SZJSXR新风",
        "category": "climate",
        "climate_config": build_v_air_p_climate_config(),
        "platforms": {"climate": {"io_configs": build_v_air_p_climate_ios()}},
    },
    # PDF v2.33 §3.6 YORK温控器T8600（p.93-94）
    "V_T8600_P": {
        "name": "YORK温控器T8600",
        "category": "climate",
        "climate_config": build_v_air_p_climate_config(),
        "platforms": {"climate": {"io_configs": build_v_air_p_climate_ios()}},
    },
}
