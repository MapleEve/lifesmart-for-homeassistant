"""设备品类规格模块的配置自检。

只遍历 ``core/config/specs`` 中 ``CATEGORIES`` 列出的 10 个设备品类模块；尚未归类
的余量不在自检范围内，各型号迁入品类模块时随之进入。

每项检查写成一个只对传入数据断言的函数：正例对品类模块的全部条目参数化到
(型号, 根级或 Vn, 平台, IO)，反例用 ``copy.deepcopy`` 造坏一份数据，断言检查
函数报错，防止检查本身写成恒真。
"""

from __future__ import annotations

import copy
import re
import types
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.cover import CoverDeviceClass
from homeassistant.components.event import EventDeviceClass
from homeassistant.components.number import (
    DEVICE_CLASS_UNITS as NUMBER_DEVICE_CLASS_UNITS,
    NumberDeviceClass,
)
from homeassistant.components.sensor import (
    DEVICE_CLASS_STATE_CLASSES,
    DEVICE_CLASS_UNITS as SENSOR_DEVICE_CLASS_UNITS,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.components.sensor.const import NON_NUMERIC_DEVICE_CLASSES
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.const import EntityCategory

from custom_components.lifesmart_iot.binary_sensor import build_binary_sensor_description
from custom_components.lifesmart_iot.button import build_button_description
from custom_components.lifesmart_iot.climate import build_climate_description
from custom_components.lifesmart_iot.core import const
from custom_components.lifesmart_iot.core.config import device_specs, specs
from custom_components.lifesmart_iot.core.config.extended_static_config_preprocessor import (
    DeviceSpecProcessor,
    ExtendedStaticConfigPreprocessor,
)
from custom_components.lifesmart_iot.core.config.specs import command_types
from custom_components.lifesmart_iot.core.config.static_config_validator import (
    StaticConfigValidator,
)
from custom_components.lifesmart_iot.core.data.processors import get_processor_registry
from custom_components.lifesmart_iot.core.resolver import (
    DeviceConfig,
    StaticDeviceResolver,
    get_device_resolver,
)
from custom_components.lifesmart_iot.cover import build_cover_description
from custom_components.lifesmart_iot.event import build_event_description
from custom_components.lifesmart_iot.light import build_light_description
from custom_components.lifesmart_iot.lock import build_lock_description
from custom_components.lifesmart_iot.number import build_number_description
from custom_components.lifesmart_iot.select import build_select_description
from custom_components.lifesmart_iot.sensor import build_sensor_description
from custom_components.lifesmart_iot.siren import build_siren_description
from custom_components.lifesmart_iot.switch import build_switch_description

Spec = dict[str, Any]

# 根级键的封闭集合与各键的消费方（extended_static_config_preprocessor.py）：
# name :49、platforms :51、version_modes :64、category :93、
# version_required :97、default_version :98-99；cover_features 为平台级元数据，复制见
# extended_static_config_preprocessor.py:58，消费见 cover.py 的 build_cover_description、
# platform_detection.py 的 get_cover_subdevices；lock_features 同为平台级元数据，复制见
# extended_static_config_preprocessor.py:59，消费见 tests/platforms/test_lock.py:342；
# climate_config 为 climate 平台级元数据，复制见
# extended_static_config_preprocessor.py:57，消费见 climate.py 的 async_setup_entry；
# dynamic 为动态模式开关，消费见 extended_static_config_preprocessor.py:69、:91；
# switch_mode 与 climate_mode 为动态模式块，消费见
# extended_static_config_preprocessor.py:198-208。
_ROOT_KEYS = frozenset(
    {
        "name",
        "category",
        "dynamic",
        "platforms",
        "version_modes",
        "version_required",
        "default_version",
        "cover_features",
        "lock_features",
        "climate_config",
        "switch_mode",
        "climate_mode",
    }
)
# cover_features.control_modes 的消费见 extended_static_config_preprocessor.py:217-231。
_COVER_FEATURE_KEYS = frozenset(
    {
        "position_feedback",
        "optimistic_mode",
        "status_io",
        "control_mapping",
        "control_modes",
    }
)
_CONTROL_MODE_PLATFORMS = frozenset(
    {
        "switch",
        "sensor",
        "binary_sensor",
        "light",
        "cover",
        "climate",
        "select",
        "number",
    }
)
_LOCK_FEATURE_KEYS = frozenset({"virtual_entities"})
_LOCK_VIRTUAL_ENTITY_KEYS = frozenset({"alm_bitmask", "evtlo_data"})
_COVER_ACTIONS = frozenset({"open", "close", "stop", "set_position"})
_CLIMATE_CONFIG_KEYS = frozenset(
    {
        "template",
        "power_mode",
        "hvac_modes",
        "preset_modes",
        "fan_modes",
        "temperature",
        "cfg_mode_gating",
    }
)
_CLIMATE_HVAC_KEYS = frozenset({"io_field", "modes", "bit_shift", "bit_mask"})
_CLIMATE_FAN_KEYS = frozenset(
    {"io_field", "modes", "bit_shift", "bit_mask", "requires_preset"}
)
_CLIMATE_TEMP_KEYS = frozenset({"target_io", "current_io", "range", "precision"})
_CLIMATE_HVAC_MODE_NAMES = frozenset(
    {"auto", "cool", "heat", "dry", "fan_only", "heat_cool"}
)
_CLIMATE_FAN_MODE_NAMES = frozenset({"off", "low", "medium", "high", "auto"})
_CLIMATE_CFG_GATING_KEYS = frozenset({"io_field", "bit_shift", "bit_mask", "modes"})
_CLIMATE_CFG_GATING_MODE_KEYS = frozenset({"hvac_modes", "fan_modes"})
# 预设名须在 translations 的 entity.climate.thermostat 里有翻译
_CLIMATE_PRESET_NAMES = frozenset(
    {
        "auto",
        "manual",
        "timer",
        "eco",
        "heating",
        "floor_heating",
    }
)
_DYNAMIC_MODE_META_KEYS = frozenset({"condition", "default_when_missing"})
_REQUIRED_ROOT_KEYS = frozenset({"name", "category", "platforms"})
_VERSION_ITEM_KEYS = frozenset({"name", "platforms"})
_VERSION_KEY = re.compile(r"V\d+")
_SPECS_DIR = Path(specs.__file__).resolve().parent
_NON_CATEGORY_SPEC_FILES = frozenset({"command_types", "setting_fields"})

# 灯 IO 上的状态处理器字段（core/data/processors/io_processors.py:331、:348、
# :357、:371 按这些字段到处理器注册表取处理器）。
_LIGHT_PROCESSOR_KEYS = (
    "switch_processor",
    "brightness_processor",
    "color_processor",
    "temp_processor",
)
_STATE_RULE_KEYS = frozenset({"state_processor_type", "on", "off"})
_CMD_TYPE_VALUES = frozenset(
    value for name, value in vars(const).items() if name.startswith("CMD_TYPE_")
)

_DEVICE_CLASSES: dict[str, frozenset[str]] = {
    "binary_sensor": frozenset(BinarySensorDeviceClass),
    "cover": frozenset(CoverDeviceClass),
    "event": frozenset(EventDeviceClass),
    "switch": frozenset(SwitchDeviceClass),
    "sensor": frozenset(SensorDeviceClass),
    "number": frozenset(NumberDeviceClass),
}
_DEVICE_CLASS_UNITS = {
    "sensor": SENSOR_DEVICE_CLASS_UNITS,
    "number": NUMBER_DEVICE_CLASS_UNITS,
}

# 每个 IO 单独构造一个实体描述的平台；描述的 key 就是 IO 键。
_SINGLE_IO_DESCRIPTION_BUILDERS: dict[str, Callable[[str, Mapping[str, Any]], Any]] = {
    "switch": build_switch_description,
    "binary_sensor": build_binary_sensor_description,
    "sensor": build_sensor_description,
    "number": build_number_description,
    "select": build_select_description,
    "button": build_button_description,
    "siren": build_siren_description,
    "lock": build_lock_description,
    "event": build_event_description,
}

CATEGORY_DEVICES: Mapping[str, Spec] = specs.CATEGORY_DEVICES
VERSIONED_DEVTYPES = [
    devtype for devtype, spec in CATEGORY_DEVICES.items() if "version_modes" in spec
]


# ============================================================================
# === 规格格式规则 ===
# ============================================================================


def _merged_platforms(spec: Spec, version: str) -> dict[str, dict[str, Any]]:
    """按差异覆盖规则算出某版本解析后的 platforms（平台到 io_configs）。

    基础为根级共有 IO；版本项 platforms 中的 IO 整体新增或替换同名 IO，
    被替换的 IO 留在原位，新增的平台与 IO 接在末尾。
    """
    merged = {
        platform: dict(platform_config["io_configs"])
        for platform, platform_config in spec["platforms"].items()
    }
    overrides = spec["version_modes"][version].get("platforms", {})
    for platform, platform_config in overrides.items():
        merged.setdefault(platform, {}).update(platform_config["io_configs"])
    return merged


def _root_platforms(spec: Spec) -> dict[str, dict[str, Any]]:
    return {
        platform: platform_config["io_configs"]
        for platform, platform_config in spec["platforms"].items()
    }


def _ordered(platforms: Mapping[str, Mapping[str, Any]]) -> list[Any]:
    """平台与 IO 的顺序决定实体创建顺序，比较时连同顺序一起比较。"""
    return [(platform, list(ios.items())) for platform, ios in platforms.items()]


def _scoped_platforms(spec: Spec) -> list[tuple[str, dict[str, Any]]]:
    """根级与每个写了 platforms 的版本项，各自的规格 platforms。"""
    scopes = [("root", spec["platforms"])]
    for version, item in spec.get("version_modes", {}).items():
        if "platforms" in item:
            scopes.append((version, item["platforms"]))
    return scopes


# ============================================================================
# === 检查函数 ===
# ============================================================================


def _public_category_module_names(specs_dir: Path) -> set[str]:
    """specs/ 目录下所有公开品类 .py 文件名（排除下划线模块与公共工具模块）。"""
    return {
        path.stem
        for path in specs_dir.glob("*.py")
        if not path.stem.startswith("_")
        and path.stem not in _NON_CATEGORY_SPEC_FILES
    }


def check_category_registry(
    categories: Sequence[types.ModuleType],
    specs_dir: Path = _SPECS_DIR,
) -> None:
    """1. specs/ 下每个公开品类 .py 文件均已唯一登记在 CATEGORIES，且导出非空 DEVICES。"""
    expected_names = _public_category_module_names(specs_dir)
    assert expected_names, f"{specs_dir} 未发现任何公开品类模块"
    registered_names: list[str] = []
    for module in categories:
        short_name = module.__name__.rpartition(".")[2]
        assert short_name not in registered_names, f"品类模块重复登记：{short_name}"
        registered_names.append(short_name)
        devices = getattr(module, "DEVICES", None)
        assert (
            isinstance(devices, Mapping) and devices
        ), f"{module.__name__} 必须导出非空 DEVICES 映射"
    registered_set = set(registered_names)
    unregistered = sorted(expected_names - registered_set)
    assert not unregistered, (
        f"specs/ 存在未登记到 CATEGORIES 的品类模块：{unregistered}"
    )
    unknown = sorted(registered_set - expected_names)
    assert not unknown, (
        f"CATEGORIES 包含不在 specs/ 公开品类清单中的模块：{unknown}"
    )


def check_categories_disjoint(
    category_devices: Sequence[Mapping[str, Spec]],
    unsplit_devices: Mapping[str, Spec],
    merged_devices: Mapping[str, Spec],
) -> None:
    """2. 各品类 DEVICES 两两不相交、与余量不相交，合并结果长度等于各品类之和。"""
    seen: set[str] = set()
    for devices in category_devices:
        repeated = seen & set(devices)
        assert not repeated, f"型号在多个品类模块中出现：{sorted(repeated)}"
        in_unsplit = set(devices) & set(unsplit_devices)
        assert not in_unsplit, f"型号同时在品类模块与余量中：{sorted(in_unsplit)}"
        seen |= set(devices)
    assert len(merged_devices) == sum(len(devices) for devices in category_devices)


def _check_dynamic_mode(mode_name: str, mode: Any) -> None:
    """动态模式：有非空 condition 与至少一个平台，可选的 default_when_missing 为
    bool，平台内 IO 逐个过处理器、命令与实体属性检查。"""
    assert isinstance(mode, dict) and mode, f"{mode_name} 须为非空 dict"
    unknown = set(mode) - _CONTROL_MODE_PLATFORMS - _DYNAMIC_MODE_META_KEYS
    assert not unknown, f"{mode_name} 出现未登记的键：{sorted(unknown)}"
    condition = mode.get("condition")
    assert (
        isinstance(condition, str) and condition
    ), f"{mode_name}.condition 须为非空 str"
    descriptor = DeviceSpecProcessor()._extract_static_condition(mode)
    assert descriptor.get("field") and (
        "value" in descriptor or descriptor.get("values")
    ), f"{mode_name}.condition 解析不出 IO 或取值：{condition}"
    if "default_when_missing" in mode:
        flag = mode["default_when_missing"]
        assert type(flag) is bool, f"{mode_name}.default_when_missing 须为 bool：{flag!r}"
    platforms = set(mode) - _DYNAMIC_MODE_META_KEYS
    assert platforms, f"{mode_name} 没有任何平台"
    for platform in platforms:
        ios = mode[platform]
        assert isinstance(ios, dict) and ios, f"{mode_name}.{platform} 须为非空 dict"
        for io_key, io_config in ios.items():
            assert isinstance(
                io_config, dict
            ), f"{mode_name}.{platform}.{io_key} 须为 dict"
            check_processor_references(io_config)
            check_commands(io_config)
            check_entity_attributes(platform, io_config)


def _check_control_modes(control_modes: Any) -> None:
    """control_modes：每个模式过动态模式检查。"""
    assert (
        isinstance(control_modes, dict) and control_modes
    ), "control_modes 须为非空 dict"
    for mode_name, mode in control_modes.items():
        _check_dynamic_mode(mode_name, mode)


def _check_cover_features(spec: Spec) -> None:
    """cover_features：键为封闭子集，开关项为 bool，映射的 IO 在 cover 平台内。"""
    features = spec["cover_features"]
    assert isinstance(features, dict) and features, "cover_features 须为非空 dict"
    unknown = set(features) - _COVER_FEATURE_KEYS
    assert not unknown, f"cover_features 出现未登记的键：{sorted(unknown)}"
    for key in ("position_feedback", "optimistic_mode"):
        if key in features:
            assert type(features[key]) is bool, f"{key} 须为 bool：{features[key]!r}"
    if "control_modes" in features:
        _check_control_modes(features["control_modes"])
    if "status_io" in features:
        status_ios = spec["platforms"].get("cover", {}).get("io_configs", {})
        assert (
            features["status_io"] in status_ios
        ), f"status_io 不在 cover：{features['status_io']!r}"
    if "control_mapping" not in features:
        return
    mapping = features["control_mapping"]
    assert isinstance(mapping, dict) and mapping, "control_mapping 须为非空 dict"
    unknown = set(mapping) - _COVER_ACTIONS
    assert not unknown, f"control_mapping 出现未登记的动作：{sorted(unknown)}"
    cover_ios = spec["platforms"].get("cover", {}).get("io_configs", {})
    for action, io_key in mapping.items():
        assert io_key in cover_ios, f"{action} 映射的 IO 不在 cover：{io_key!r}"


def _check_lock_features(spec: Spec) -> None:
    """lock_features：键为封闭子集，virtual_entities 为非空 dict 且值均为非空 dict。"""
    features = spec["lock_features"]
    assert isinstance(features, dict) and features, "lock_features 须为非空 dict"
    unknown = set(features) - _LOCK_FEATURE_KEYS
    assert not unknown, f"lock_features 出现未登记的键：{sorted(unknown)}"
    entities = features.get("virtual_entities")
    assert isinstance(entities, dict) and entities, "virtual_entities 须为非空 dict"
    unknown = set(entities) - _LOCK_VIRTUAL_ENTITY_KEYS
    assert not unknown, f"virtual_entities 出现未登记的键：{sorted(unknown)}"
    for name, entity in entities.items():
        assert isinstance(entity, dict) and entity, f"{name} 须为非空 dict"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_climate_io(
    name: str, config: Mapping[str, Any], key: str, known_ios: set[str]
) -> None:
    """climate_config 引用的 IO 键为非空 str；known_ios 非空时须在其中。"""
    io_key = config[key]
    assert isinstance(io_key, str) and io_key, f"{name}.{key} 须为非空 str"
    if known_ios:
        assert io_key in known_ios, f"{name}.{key} 引用了不存在的 IO：{io_key!r}"


def _check_climate_modes(
    name: str,
    config: Any,
    allowed_keys: frozenset[str],
    mode_names: frozenset[str],
    known_ios: set[str],
) -> None:
    """hvac_modes、preset_modes 与 fan_modes 共用：键集合、io_field、modes 映射与位段
    参数。"""
    assert isinstance(config, dict) and config, f"{name} 须为非空 dict"
    unknown = set(config) - allowed_keys
    assert not unknown, f"{name} 出现未登记的键：{sorted(unknown)}"
    assert "io_field" in config, f"{name} 缺 io_field"
    _check_climate_io(name, config, "io_field", known_ios)
    modes = config.get("modes")
    assert isinstance(modes, dict) and modes, f"{name}.modes 须为非空 dict"
    for mode_value, mode_name in modes.items():
        assert type(mode_value) is int, f"{name}.modes 的键须为 int：{mode_value!r}"
        assert mode_name in mode_names, f"{name}.modes 出现未登记的模式：{mode_name!r}"
    for key in ("bit_shift", "bit_mask"):
        if key in config:
            value = config[key]
            assert type(value) is int and value >= 0, f"{name}.{key} 须为非负 int"


def _check_climate_cfg_mode_gating(
    config: Any,
    hvac_codes: Collection[int],
    fan_codes: Collection[int],
    known_ios: set[str],
) -> None:
    """cfg_mode_gating：键集合、CFG IO、位段参数，以及每个 CFG 取值下的 hvac_modes、
    fan_modes 模式码都登记在 climate_config 对应的 modes 里。"""
    name = "cfg_mode_gating"
    assert isinstance(config, dict) and config, f"{name} 须为非空 dict"
    unknown = set(config) - _CLIMATE_CFG_GATING_KEYS
    assert not unknown, f"{name} 出现未登记的键：{sorted(unknown)}"
    assert "io_field" in config, f"{name} 缺 io_field"
    _check_climate_io(name, config, "io_field", known_ios)
    shift, mask = config.get("bit_shift"), config.get("bit_mask")
    assert type(shift) is int and shift >= 0, f"{name}.bit_shift 须为非负 int"
    assert type(mask) is int and mask > 0, f"{name}.bit_mask 须为正 int"
    modes = config.get("modes")
    assert isinstance(modes, dict) and modes, f"{name}.modes 须为非空 dict"
    for cfg_value, entry in modes.items():
        assert type(cfg_value) is int, f"{name}.modes 的键须为 int：{cfg_value!r}"
        assert (
            isinstance(entry, dict)
            and set(entry) - {"power_mode"} == _CLIMATE_CFG_GATING_MODE_KEYS
        ), f"{name}.modes[{cfg_value}] 键集合须为 hvac_modes、fan_modes 与可选 power_mode"
        if "power_mode" in entry:
            assert (
                entry["power_mode"] in _CLIMATE_HVAC_MODE_NAMES
                and not entry["hvac_modes"]
            ), f"{name}.modes[{cfg_value}].power_mode 只用于没有可选模式的取值"
        for key, known in (("hvac_modes", hvac_codes), ("fan_modes", fan_codes)):
            codes = entry[key]
            assert isinstance(codes, list) and all(
                type(code) is int and code in known for code in codes
            ), f"{name}.modes[{cfg_value}].{key} 须为已登记模式码的 int 列表：{codes!r}"


def _check_climate_temperature(config: Any, known_ios: set[str]) -> None:
    """temperature：键集合、目标与当前温度 IO、范围与精度。"""
    assert isinstance(config, dict) and config, "temperature 须为非空 dict"
    unknown = set(config) - _CLIMATE_TEMP_KEYS
    assert not unknown, f"temperature 出现未登记的键：{sorted(unknown)}"
    for key in ("target_io", "current_io"):
        if key in config:
            _check_climate_io("temperature", config, key, known_ios)
    if "range" in config:
        bounds = config["range"]
        assert (
            isinstance(bounds, (list, tuple))
            and len(bounds) == 2
            and all(_is_number(bound) for bound in bounds)
            and bounds[0] < bounds[1]
        ), f"temperature.range 须为 [低, 高] 且低于高：{bounds!r}"
    if "precision" in config:
        precision = config["precision"]
        assert (
            _is_number(precision) and precision > 0
        ), f"temperature.precision 须为正数：{precision!r}"


def _check_climate_config(spec: Spec) -> None:
    """climate_config：键为封闭子集，引用的 IO 在 climate 与 sensor 平台内（根级
    没有 climate 平台时取 climate_mode 内的 climate 与 sensor），且能构造出
    climate 实体描述。"""
    config = spec["climate_config"]
    assert isinstance(config, dict) and config, "climate_config 须为非空 dict"
    unknown = set(config) - _CLIMATE_CONFIG_KEYS
    assert not unknown, f"climate_config 出现未登记的键：{sorted(unknown)}"
    if "template" in config:
        template = config["template"]
        assert isinstance(template, str) and template, "template 须为非空 str"
    if "climate" not in spec["platforms"] and "climate_mode" in spec:
        climate_ios = spec["climate_mode"].get("climate", {})
        sensor_ios = spec["climate_mode"].get("sensor", {})
    else:
        climate_ios = spec["platforms"].get("climate", {}).get("io_configs", {})
        sensor_ios = spec["platforms"].get("sensor", {}).get("io_configs", {})
    available_ios = set(climate_ios) | set(sensor_ios)
    if "hvac_modes" in config:
        _check_climate_modes(
            "hvac_modes",
            config["hvac_modes"],
            _CLIMATE_HVAC_KEYS,
            _CLIMATE_HVAC_MODE_NAMES,
            set(climate_ios),
        )
    if "power_mode" in config:
        assert (
            config["power_mode"] in _CLIMATE_HVAC_MODE_NAMES
        ), f"power_mode 出现未登记的模式：{config['power_mode']!r}"
        assert "hvac_modes" not in config, "power_mode 只用于没有模式 IO 的型号"
    if "preset_modes" in config:
        _check_climate_modes(
            "preset_modes",
            config["preset_modes"],
            _CLIMATE_HVAC_KEYS,
            _CLIMATE_PRESET_NAMES,
            set(climate_ios),
        )
    if "fan_modes" in config:
        if "requires_preset" in config["fan_modes"]:
            assert (
                config["fan_modes"]["requires_preset"]
                in config["preset_modes"]["modes"].values()
            ), "requires_preset 须为 preset_modes 里的预设"
        _check_climate_modes(
            "fan_modes",
            config["fan_modes"],
            _CLIMATE_FAN_KEYS,
            _CLIMATE_FAN_MODE_NAMES,
            available_ios,
        )
    if "temperature" in config:
        _check_climate_temperature(config["temperature"], available_ios)
    if "cfg_mode_gating" in config:
        _check_climate_cfg_mode_gating(
            config["cfg_mode_gating"],
            config.get("hvac_modes", {}).get("modes", {}),
            config.get("fan_modes", {}).get("modes", {}),
            set(climate_ios),
        )
    if climate_ios:
        build_climate_description(
            climate_ios, sensor_ios=sensor_ios, climate_config=config
        )


def check_root(spec: Spec) -> None:
    """3. 根级键：必填键、封闭键集合、version_required 与 version_modes 同在，
    default_version 是已声明版本且只用于可兜底的型号。"""
    keys = set(spec)
    assert keys <= _ROOT_KEYS, f"根级出现未登记的键：{sorted(keys - _ROOT_KEYS)}"
    assert (
        _REQUIRED_ROOT_KEYS <= keys
    ), f"根级缺键：{sorted(_REQUIRED_ROOT_KEYS - keys)}"
    assert isinstance(spec["name"], str) and spec["name"], "name 须为非空 str"
    assert isinstance(spec["category"], str), "category 须为 str"
    assert isinstance(spec["platforms"], dict), "platforms 须为 dict"
    if "dynamic" in spec:
        assert type(spec["dynamic"]) is bool, f"dynamic 须为 bool：{spec['dynamic']!r}"
    assert ("version_required" in spec) == (
        "version_modes" in spec
    ), "version_required 当且仅当存在 version_modes 时出现"
    if "default_version" in spec:
        assert spec["default_version"] in spec.get(
            "version_modes", {}
        ), f"default_version 须为已声明版本：{spec['default_version']!r}"
        assert spec["version_required"] is False, "default_version 只用于可兜底的型号"
    if "cover_features" in spec:
        _check_cover_features(spec)
    if "lock_features" in spec:
        _check_lock_features(spec)
    for mode_name in ("switch_mode", "climate_mode"):
        if mode_name in spec:
            assert spec.get("dynamic") is True, f"{mode_name} 须配 dynamic=True"
            _check_dynamic_mode(mode_name, spec[mode_name])
    if "climate_config" in spec:
        _check_climate_config(spec)
    if "version_modes" not in spec:
        return
    assert isinstance(spec["version_required"], bool), "version_required 须为 bool"
    if spec["version_required"]:
        for version in spec["version_modes"]:
            assert _merged_platforms(
                spec, version
            ), f"{version} 合并后的 platforms 为空"
    else:
        assert spec["platforms"], "基础码可单独解析时根级 platforms 不能为空"


def check_platform(platform_config: Any) -> None:
    """4. 平台值为 {"io_configs": 非空 dict}。"""
    assert isinstance(platform_config, dict) and set(platform_config) == {
        "io_configs"
    }, f"平台值只允许 io_configs 一个键：{platform_config!r}"
    io_configs = platform_config["io_configs"]
    assert isinstance(io_configs, dict) and io_configs, "io_configs 须为非空 dict"


def check_processor_references(io_config: Spec) -> None:
    """5. IO 引用的处理器都已在处理器注册表注册。"""
    assert "processor_type" in io_config, "IO 缺 processor_type"
    referenced = [io_config["processor_type"]]
    referenced += [io_config[key] for key in _LIGHT_PROCESSOR_KEYS if key in io_config]
    if "set_command_by_state" in io_config:
        referenced.append(io_config["set_command_by_state"]["state_processor_type"])
    registry = get_processor_registry()
    for processor_type in referenced:
        assert (
            registry.get_processor(processor_type) is not None
        ), f"处理器未注册：{processor_type!r}"


def check_commands(io_config: Spec) -> None:
    """6. 命令类型取自 core/const.py 的 CMD_TYPE_*，或声明 type_from_state 且不带
    type；fallback_type 同样取自 CMD_TYPE_*，只与 type_from_state 同时出现；
    set_command_by_state 指向本 IO 命令。"""
    commands = io_config.get("commands", {})
    for command_name, command in commands.items():
        for flag in ("type_from_state", "non_volatile"):
            if flag in command:
                assert (
                    type(command[flag]) is bool
                ), f"命令 {command_name} 的 {flag} 须为 bool：{command[flag]!r}"
        if command.get("type_from_state") is True:
            assert (
                "type" not in command
            ), f"命令 {command_name} 同时声明 type 与 type_from_state"
            if "fallback_type" in command:
                fallback = command["fallback_type"]
                assert (
                    type(fallback) is int and fallback in _CMD_TYPE_VALUES
                ), f"命令 {command_name} 的 fallback_type 不是 CMD_TYPE_*：{fallback!r}"
        else:
            assert (
                "fallback_type" not in command
            ), f"命令 {command_name} 的 fallback_type 须配 type_from_state"
            command_type = command.get("type")
            assert (
                type(command_type) is int and command_type in _CMD_TYPE_VALUES
            ), f"命令 {command_name} 的 type 不是 CMD_TYPE_* 取值：{command_type!r}"
        if "val" in command:
            assert (
                type(command["val"]) is int
            ), f"命令 {command_name} 的 val 须为 int：{command['val']!r}"
    if "set_command_by_state" in io_config:
        state_rule = io_config["set_command_by_state"]
        assert (
            set(state_rule) == _STATE_RULE_KEYS
        ), f"set_command_by_state 键集合须为 {sorted(_STATE_RULE_KEYS)}：{state_rule!r}"
        for state in ("on", "off"):
            assert (
                state_rule[state] in commands
            ), f"set_command_by_state.{state} 指向不存在的命令：{state_rule[state]!r}"


def _check_free_unit(io_config: Spec) -> None:
    """HA 单位表未约束时，单位若出现须为非空 str。"""
    if "unit_of_measurement" in io_config:
        unit = io_config["unit_of_measurement"]
        assert isinstance(unit, str) and unit, f"单位须为非空 str：{unit!r}"


def _check_device_class_unit(platform: str, device_class: str, io_config: Spec) -> None:
    """单位按 HA 单位表核对；表外的非数值 sensor 类不带单位，其余表外类按无约束单位核。"""
    units = _DEVICE_CLASS_UNITS[platform]
    if device_class in units:
        unit = io_config.get("unit_of_measurement")
        assert (
            unit in units[device_class]
        ), f"device_class {device_class!r} 不接受单位 {unit!r}"
    elif platform == "sensor" and device_class in NON_NUMERIC_DEVICE_CLASSES:
        assert (
            "unit_of_measurement" not in io_config
        ), f"非数值 device_class {device_class!r} 不带单位"
    else:
        _check_free_unit(io_config)


def check_entity_attributes(platform: str, io_config: Spec) -> None:
    """7. device_class、单位、state_class、entity_category 是 HA 认可的取值。"""
    if "device_class" in io_config:
        device_class = io_config["device_class"]
        assert (
            platform in _DEVICE_CLASSES
        ), f"{platform} 平台在本检查中没有登记 HA device_class 枚举"
        assert (
            device_class in _DEVICE_CLASSES[platform]
        ), f"{platform} 平台没有 device_class {device_class!r}"
        if platform in _DEVICE_CLASS_UNITS:
            _check_device_class_unit(platform, device_class, io_config)
        else:
            _check_free_unit(io_config)
    else:
        _check_free_unit(io_config)
    if platform == "sensor" and "state_class" in io_config:
        state_class = io_config["state_class"]
        assert state_class in frozenset(
            SensorStateClass
        ), f"没有 state_class {state_class!r}"
        if "device_class" in io_config:
            device_class = io_config["device_class"]
            assert (
                state_class in DEVICE_CLASS_STATE_CLASSES[device_class]
            ), f"device_class {device_class!r} 不接受 state_class {state_class!r}"
    if "entity_category" in io_config:
        assert io_config["entity_category"] in frozenset(
            EntityCategory
        ), f"没有 entity_category {io_config['entity_category']!r}"


def check_version_modes(spec: Spec) -> None:
    """8. version_modes 非空，键为 Vn，版本项只有 name 与可选的 platforms。"""
    version_modes = spec["version_modes"]
    assert isinstance(version_modes, dict) and version_modes, "version_modes 为空"
    for version, item in version_modes.items():
        assert _VERSION_KEY.fullmatch(version), f"版本键须为 V<数字>：{version!r}"
        extra_keys = set(item) - _VERSION_ITEM_KEYS
        assert not extra_keys, f"{version} 出现未登记的键：{sorted(extra_keys)}"
        assert (
            isinstance(item.get("name"), str) and item["name"]
        ), f"{version} 的 name 须为非空 str"


def check_no_copied_io(spec: Spec) -> None:
    """9. 版本项只写差异：不得重复基础 IO；version_required 为真时各版本共有的 IO
    必须提到根级。

    version_required 为假时根级 platforms 就是基础码的解析结果，各版本都新增的
    IO 留在版本项（编排层裁决 2026-11-30，plan-a1 §7.4 第 9 项）。
    """
    base = spec["platforms"]
    declared: list[dict[tuple[str, str], Any]] = []
    for version, item in spec["version_modes"].items():
        version_ios: dict[tuple[str, str], Any] = {}
        for platform, platform_config in item.get("platforms", {}).items():
            base_ios = base[platform]["io_configs"] if platform in base else {}
            for io_key, io_config in platform_config["io_configs"].items():
                assert (
                    base_ios.get(io_key) != io_config
                ), f"{version} 的 {platform}.{io_key} 与根级同名 IO 完全相等"
                version_ios[(platform, io_key)] = io_config
        declared.append(version_ios)

    if not spec["version_required"]:
        return
    common = set.intersection(*(set(version_ios) for version_ios in declared))
    for platform, io_key in common:
        if platform in base and io_key in base[platform]["io_configs"]:
            continue
        values = [version_ios[(platform, io_key)] for version_ios in declared]
        assert any(
            value != values[0] for value in values[1:]
        ), f"{platform}.{io_key} 在每个版本项都相同，应提到根级 platforms"


def _check_platform_descriptions(devtype: str, config: DeviceConfig) -> None:
    """解析结果中每个平台都能构造出实体描述，且描述与平台 IO 键一一对应。

    cover_features、climate_config 与运行时一致，取自 source_mapping。
    """
    source_mapping = config.source_mapping or {}
    for platform, platform_ios in config.platforms.items():
        if platform in _SINGLE_IO_DESCRIPTION_BUILDERS:
            builder = _SINGLE_IO_DESCRIPTION_BUILDERS[platform]
            for io_key, io_config in platform_ios.items():
                desc = builder(io_key, io_config)
                assert desc.key == io_key, f"{devtype} {platform}.{io_key}"
        elif platform == "light":
            for sub_key in platform_ios:
                desc = build_light_description(sub_key, platform_ios, devtype=devtype)
                expected_key = "" if desc.is_device_level else sub_key
                assert desc.key == expected_key, f"{devtype} light.{sub_key}"
        elif platform == "cover":
            for sub_key in platform_ios:
                desc = build_cover_description(
                    sub_key, platform_ios, source_mapping.get("cover_features")
                )
                assert desc.key == sub_key, f"{devtype} cover.{sub_key}"
        elif platform == "climate":
            build_climate_description(
                platform_ios,
                sensor_ios=config.platforms.get("sensor"),
                climate_config=source_mapping.get("climate_config"),
            )


def check_version_resolution(
    resolver: StaticDeviceResolver, devtype: str, spec: Spec
) -> None:
    """10. 每个版本按 fullCls 解析；基础码按 version_required 回退或严格报错。

    回退时取根级 platforms；声明 default_version 的型号取该版本合并后的 platforms。
    """
    for version, item in spec["version_modes"].items():
        result = resolver.resolve_device_config(
            {"devtype": devtype, "fullCls": f"{devtype}_{version}"}
        )
        assert result.success, result.error_message
        config = result.device_config
        assert config.device_mode == version
        assert config.model == f"{devtype}_{version}"
        assert config.name == item["name"]
        assert _ordered(config.platforms) == _ordered(_merged_platforms(spec, version))
        _check_platform_descriptions(devtype, config)

    no_evidence = resolver.resolve_device_config({"devtype": devtype})
    undeclared = resolver.resolve_device_config(
        {"devtype": devtype, "fullCls": f"{devtype}_V99"}
    )
    if spec["version_required"]:
        # static_device_resolver.py:237-244 的严格报错。
        assert not no_evidence.success
        assert no_evidence.error_message.startswith("Missing explicit version evidence")
        assert not undeclared.success
        assert "No strict configuration found" in undeclared.error_message
        return
    fallback_platforms = (
        _merged_platforms(spec, spec["default_version"])
        if "default_version" in spec
        else _root_platforms(spec)
    )
    for result in (no_evidence, undeclared):
        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.model == devtype
        assert _ordered(result.device_config.platforms) == _ordered(fallback_platforms)
        _check_platform_descriptions(devtype, result.device_config)


def check_command_type_copies(copies: Mapping[str, Any]) -> None:
    """11. 数据层 CMD_TYPE 副本与 core/const.py 同名同值。"""
    assert copies, "没有 CMD_TYPE 副本"
    for name, value in copies.items():
        assert name in vars(const), f"core/const.py 没有 {name}"
        assert vars(const)[name] == value, f"{name} 与 core/const.py 的值不同"


# ============================================================================
# === 参数表 ===
# ============================================================================

PLATFORM_CASES = [
    pytest.param(platform_config, id=f"{devtype}-{scope}-{platform}")
    for devtype, spec in CATEGORY_DEVICES.items()
    for scope, platforms in _scoped_platforms(spec)
    for platform, platform_config in platforms.items()
]
IO_CASES = [
    pytest.param(platform, io_config, id=f"{devtype}-{scope}-{platform}-{io_key}")
    for devtype, spec in CATEGORY_DEVICES.items()
    for scope, platforms in _scoped_platforms(spec)
    for platform, platform_config in platforms.items()
    for io_key, io_config in platform_config["io_configs"].items()
]
COMMAND_TYPE_COPIES = {
    name: value
    for name, value in vars(command_types).items()
    if name.startswith("CMD_TYPE_")
}


def _io(devtype: str, platform: str, io_key: str) -> Spec:
    """取一份品类模块中的 IO 副本，供反例改坏。"""
    return copy.deepcopy(
        CATEGORY_DEVICES[devtype]["platforms"][platform]["io_configs"][io_key]
    )


def _version_io(devtype: str, version: str, platform: str, io_key: str) -> Spec:
    """取一份版本项中的 IO 副本，供反例改坏。"""
    return copy.deepcopy(
        CATEGORY_DEVICES[devtype]["version_modes"][version]["platforms"][platform][
            "io_configs"
        ][io_key]
    )


_MISSING = object()


def _corrupt_dm1_p5(field_path: tuple[str, ...], value: Any) -> Spec:
    """SL_SW_DM1 V1 number.P5_min_brightness（type_from_state 命令）副本中改写或删除字段。"""
    io_config = _version_io("SL_SW_DM1", "V1", "number", "P5_min_brightness")
    target = io_config
    for key in field_path[:-1]:
        target = target[key]
    if value is _MISSING:
        del target[field_path[-1]]
    else:
        target[field_path[-1]] = value
    return io_config


def _corrupt_io(
    devtype: str, platform: str, io_key: str, field_path: tuple[str, ...], value: Any
) -> Spec:
    """IO 副本中按 field_path 写入 value；value 为 _MISSING 时删除该字段。"""
    io_config = _io(devtype, platform, io_key)
    target = io_config
    for key in field_path[:-1]:
        target = target[key]
    if value is _MISSING:
        del target[field_path[-1]]
    else:
        target[field_path[-1]] = value
    return io_config


def _spec(devtype: str) -> Spec:
    return copy.deepcopy(CATEGORY_DEVICES[devtype])


def _resolver_for(devtype: str, spec: Spec) -> StaticDeviceResolver:
    static_configs = ExtendedStaticConfigPreprocessor(
        {devtype: spec}
    ).generate_static_configs()
    return StaticDeviceResolver(static_configs)


# ============================================================================
# === 1. 品类模块完整性与防漏注册守卫 ===
# ============================================================================


def _fake_category_module(name: str, devices: Any = None) -> types.ModuleType:
    module = types.ModuleType(f"specs.{name}")
    if devices is not None:
        module.DEVICES = devices
    return module


def test_categories_registry_is_complete() -> None:
    check_category_registry(specs.CATEGORIES)
    assert len(specs.CATEGORIES) == 10


def test_category_registry_check_rejects_unregistered_file(tmp_path: Path) -> None:
    (tmp_path / "outlets.py").write_text("", encoding="utf-8")
    (tmp_path / "forgotten.py").write_text("", encoding="utf-8")
    (tmp_path / "_builders.py").write_text("", encoding="utf-8")
    (tmp_path / "command_types.py").write_text("", encoding="utf-8")

    with pytest.raises(AssertionError, match="未登记"):
        check_category_registry(
            [_fake_category_module("outlets", {"SL_OL": {}})],
            specs_dir=tmp_path,
        )


def test_category_registry_check_rejects_duplicate_registration(
    tmp_path: Path,
) -> None:
    (tmp_path / "outlets.py").write_text("", encoding="utf-8")
    outlets_mod = _fake_category_module("outlets", {"SL_OL": {}})

    with pytest.raises(AssertionError, match="重复登记"):
        check_category_registry([outlets_mod, outlets_mod], specs_dir=tmp_path)


@pytest.mark.parametrize(
    "bad_devices",
    [
        pytest.param(None, id="missing-devices-attr"),
        pytest.param({}, id="empty-devices-dict"),
    ],
)
def test_category_registry_check_rejects_missing_or_empty_devices(
    tmp_path: Path, bad_devices: Any
) -> None:
    (tmp_path / "outlets.py").write_text("", encoding="utf-8")

    with pytest.raises(AssertionError, match="非空 DEVICES"):
        check_category_registry(
            [_fake_category_module("outlets", bad_devices)],
            specs_dir=tmp_path,
        )


def test_category_registry_check_rejects_unknown_module(tmp_path: Path) -> None:
    (tmp_path / "outlets.py").write_text("", encoding="utf-8")

    with pytest.raises(AssertionError, match="不在 specs/"):
        check_category_registry(
            [
                _fake_category_module("outlets", {"SL_OL": {}}),
                _fake_category_module("ghost", {"SL_GHOST": {}}),
            ],
            specs_dir=tmp_path,
        )


# ============================================================================
# === 2. 品类不相交与总数匹配 ===
# ============================================================================


def test_categories_are_disjoint() -> None:
    check_categories_disjoint(
        [category.DEVICES for category in specs.CATEGORIES],
        device_specs._UNSPLIT_DEVICES,
        specs.CATEGORY_DEVICES,
    )
    assert len(specs.CATEGORY_DEVICES) == 119


@pytest.mark.parametrize(
    ("category_devices", "unsplit_devices", "merged_devices"),
    [
        pytest.param(
            [{"SL_OL": {}}, {"SL_OL": {}}], {}, {"SL_OL": {}}, id="same-devtype-in-two"
        ),
        pytest.param(
            [{"SL_OL": {}}], {"SL_OL": {}}, {"SL_OL": {}}, id="devtype-also-unsplit"
        ),
        pytest.param([{"SL_OL": {}}], {}, {}, id="merged-length-mismatch"),
    ],
)
def test_categories_disjoint_check_rejects(
    category_devices: list[dict[str, Spec]],
    unsplit_devices: dict[str, Spec],
    merged_devices: dict[str, Spec],
) -> None:
    with pytest.raises(AssertionError):
        check_categories_disjoint(category_devices, unsplit_devices, merged_devices)


# ============================================================================
# === 3. 根级键 ===
# ============================================================================


@pytest.mark.parametrize("devtype", list(CATEGORY_DEVICES))
def test_root_keys(devtype: str) -> None:
    check_root(CATEGORY_DEVICES[devtype])


def _drop_version_required(spec: Spec) -> None:
    del spec["version_required"]


def _add_version_required(spec: Spec) -> None:
    spec["version_required"] = False


def _empty_root_platforms(spec: Spec) -> None:
    spec["platforms"] = {}


def _require_version_with_empty_versions(spec: Spec) -> None:
    spec["version_required"] = True
    spec["platforms"] = {}


def _non_bool_version_required(spec: Spec) -> None:
    spec["version_required"] = 0


def _undeclared_default_version(spec: Spec) -> None:
    spec["default_version"] = "V9"


def _default_version_with_required_version(spec: Spec) -> None:
    spec["version_required"] = True


def _add_root_model(spec: Spec) -> None:
    spec["model"] = "SL_OL"


def _drop_category(spec: Spec) -> None:
    del spec["category"]


def _add_cover_features_key(spec: Spec) -> None:
    spec["cover_features"]["travel_time"] = 30


def _non_bool_position_feedback(spec: Spec) -> None:
    spec["cover_features"]["position_feedback"] = 1


def _status_io_missing_io(spec: Spec) -> None:
    spec["cover_features"]["status_io"] = "P9"


def _unknown_control_action(spec: Spec) -> None:
    spec["cover_features"]["control_mapping"]["toggle"] = "OP"


def _control_mapping_missing_io(spec: Spec) -> None:
    spec["cover_features"]["control_mapping"]["open"] = "P9"


def _non_bool_dynamic(spec: Spec) -> None:
    spec["dynamic"] = 1


def _control_mode_missing_condition(spec: Spec) -> None:
    del spec["cover_features"]["control_modes"]["free_mode"]["condition"]


def _control_mode_unknown_platform(spec: Spec) -> None:
    spec["cover_features"]["control_modes"]["free_mode"]["fan"] = {
        "P5": {"processor_type": "direct_value"}
    }


def _control_mode_missing_processor(spec: Spec) -> None:
    del spec["cover_features"]["control_modes"]["switch_mode"]["switch"]["P2"][
        "processor_type"
    ]


def _add_climate_config_key(spec: Spec) -> None:
    spec["climate_config"]["power_control"] = {}


def _unknown_hvac_mode(spec: Spec) -> None:
    spec["climate_config"]["hvac_modes"]["modes"][9] = "eco"


def _hvac_io_missing(spec: Spec) -> None:
    spec["climate_config"]["hvac_modes"]["io_field"] = "P99"


def _unknown_fan_mode(spec: Spec) -> None:
    spec["climate_config"]["fan_modes"]["modes"][99] = "turbo"


def _power_mode_with_hvac_modes(spec: Spec) -> None:
    spec["climate_config"]["power_mode"] = "heat"


def _unknown_preset_mode(spec: Spec) -> None:
    spec["climate_config"]["preset_modes"]["modes"][3] = "sleep"


def _unknown_required_preset(spec: Spec) -> None:
    spec["climate_config"]["fan_modes"]["requires_preset"] = "eco"


def _cfg_power_mode_with_hvac_codes(spec: Spec) -> None:
    spec["climate_config"]["cfg_mode_gating"]["modes"][1]["power_mode"] = "heat"


def _inverted_temperature_range(spec: Spec) -> None:
    spec["climate_config"]["temperature"]["range"] = [30, 16]


def _bool_bit_shift(spec: Spec) -> None:
    spec["climate_config"]["hvac_modes"]["bit_shift"] = True


def _non_int_cfg_gating_value(spec: Spec) -> None:
    modes = spec["climate_config"]["cfg_mode_gating"]["modes"]
    modes["1"] = modes.pop(1)


def _unknown_cfg_gating_hvac_code(spec: Spec) -> None:
    spec["climate_config"]["cfg_mode_gating"]["modes"][1]["hvac_modes"].append(9)


def _bool_cfg_gating_bit_shift(spec: Spec) -> None:
    spec["climate_config"]["cfg_mode_gating"]["bit_shift"] = True


def _non_bool_default_when_missing(spec: Spec) -> None:
    spec["switch_mode"]["default_when_missing"] = 1


def _switch_mode_missing_condition(spec: Spec) -> None:
    del spec["switch_mode"]["condition"]


def _climate_mode_missing_processor(spec: Spec) -> None:
    del spec["climate_mode"]["climate"]["P6"]["processor_type"]


def _clear_dynamic_flag(spec: Spec) -> None:
    spec["dynamic"] = False


def _add_lock_features_key(spec: Spec) -> None:
    spec["lock_features"]["door_state"] = {}


def _empty_lock_virtual_entities(spec: Spec) -> None:
    spec["lock_features"]["virtual_entities"] = {}


def _add_lock_virtual_entity(spec: Spec) -> None:
    spec["lock_features"]["virtual_entities"]["battery_data"] = {"x": 1}


@pytest.mark.parametrize(
    ("devtype", "corrupt"),
    [
        pytest.param(
            "SL_SW_IF3", _drop_version_required, id="missing-version-required"
        ),
        pytest.param("SL_OL", _add_version_required, id="version-required-unversioned"),
        pytest.param("SL_SW_IF3", _empty_root_platforms, id="resolvable-base-empty"),
        pytest.param(
            "SL_SW_IF3",
            _require_version_with_empty_versions,
            id="required-version-without-io",
        ),
        pytest.param("SL_SW_IF3", _non_bool_version_required, id="non-bool-flag"),
        pytest.param(
            "SL_SW_DM1", _undeclared_default_version, id="undeclared-default-version"
        ),
        pytest.param(
            "SL_OL", _undeclared_default_version, id="default-version-unversioned"
        ),
        pytest.param(
            "SL_SW_DM1",
            _default_version_with_required_version,
            id="default-version-with-required-version",
        ),
        pytest.param("SL_OL", _add_root_model, id="root-model"),
        pytest.param("SL_OL", _drop_category, id="missing-category"),
        pytest.param(
            "SL_DOOYA", _add_cover_features_key, id="cover-features-unknown-key"
        ),
        pytest.param(
            "SL_DOOYA", _non_bool_position_feedback, id="cover-features-non-bool"
        ),
        pytest.param("SL_DOOYA", _status_io_missing_io, id="status-io-missing-io"),
        pytest.param(
            "SL_SW_WIN", _unknown_control_action, id="control-mapping-unknown-action"
        ),
        pytest.param(
            "SL_SW_WIN", _control_mapping_missing_io, id="control-mapping-missing-io"
        ),
        pytest.param("SL_P", _non_bool_dynamic, id="dynamic-non-bool"),
        pytest.param(
            "SL_P",
            _control_mode_missing_condition,
            id="control-modes-missing-condition",
        ),
        pytest.param(
            "SL_P",
            _control_mode_unknown_platform,
            id="control-modes-unknown-platform",
        ),
        pytest.param(
            "SL_P",
            _control_mode_missing_processor,
            id="control-modes-missing-processor",
        ),
        pytest.param(
            "SL_LK_LS", _add_lock_features_key, id="lock-features-unknown-key"
        ),
        pytest.param(
            "SL_LK_LS", _empty_lock_virtual_entities, id="lock-features-empty-virtual"
        ),
        pytest.param(
            "SL_LK_LS", _add_lock_virtual_entity, id="lock-features-unknown-virtual"
        ),
        pytest.param(
            "V_AIR_P", _add_climate_config_key, id="climate-config-unknown-key"
        ),
        pytest.param(
            "V_AIR_P", _unknown_hvac_mode, id="climate-config-unknown-hvac-mode"
        ),
        pytest.param(
            "V_AIR_P", _hvac_io_missing, id="climate-config-missing-hvac-io"
        ),
        pytest.param(
            "V_AIR_P", _unknown_fan_mode, id="climate-config-unknown-fan-mode"
        ),
        pytest.param(
            "V_AIR_P",
            _power_mode_with_hvac_modes,
            id="climate-config-power-mode-with-hvac-modes",
        ),
        pytest.param(
            "SL_TR_ACIPM", _unknown_preset_mode, id="climate-config-unknown-preset"
        ),
        pytest.param(
            "SL_TR_ACIPM",
            _unknown_required_preset,
            id="climate-config-unknown-required-preset",
        ),
        pytest.param(
            "SL_FCU",
            _cfg_power_mode_with_hvac_codes,
            id="cfg-mode-gating-power-mode-with-hvac-codes",
        ),
        pytest.param(
            "V_AIR_P",
            _inverted_temperature_range,
            id="climate-config-invalid-temp-range",
        ),
        pytest.param(
            "SL_CP_AIR", _bool_bit_shift, id="climate-config-non-int-bit-shift"
        ),
        pytest.param(
            "SL_NATURE",
            _switch_mode_missing_condition,
            id="switch-mode-missing-condition",
        ),
        pytest.param(
            "SL_NATURE",
            _climate_mode_missing_processor,
            id="climate-mode-missing-processor",
        ),
        pytest.param(
            "SL_NATURE", _hvac_io_missing, id="climate-mode-config-missing-hvac-io"
        ),
        pytest.param(
            "SL_NATURE", _non_int_cfg_gating_value, id="cfg-mode-gating-bad-cfg-key"
        ),
        pytest.param(
            "SL_NATURE",
            _unknown_cfg_gating_hvac_code,
            id="cfg-mode-gating-unknown-hvac-code",
        ),
        pytest.param(
            "SL_NATURE", _bool_cfg_gating_bit_shift, id="cfg-mode-gating-non-int-shift"
        ),
        pytest.param(
            "SL_NATURE",
            _non_bool_default_when_missing,
            id="default-when-missing-non-bool",
        ),
        pytest.param(
            "SL_NATURE",
            _clear_dynamic_flag,
            id="dynamic-mode-requires-dynamic-true",
        ),
    ],
)
def test_root_check_rejects(devtype: str, corrupt: Callable[[Spec], None]) -> None:
    spec = _spec(devtype)
    corrupt(spec)
    with pytest.raises(AssertionError):
        check_root(spec)


# ============================================================================
# === 4. 平台值 ===
# ============================================================================


@pytest.mark.parametrize("platform_config", PLATFORM_CASES)
def test_platform_value(platform_config: Spec) -> None:
    check_platform(platform_config)


@pytest.mark.parametrize(
    "platform_config",
    [
        pytest.param({"io_configs": {}}, id="empty-io-configs"),
        pytest.param({}, id="missing-io-configs"),
        pytest.param(
            {"io_configs": {"O": {}}, "supported": True}, id="extra-platform-key"
        ),
    ],
)
def test_platform_check_rejects(platform_config: Spec) -> None:
    with pytest.raises(AssertionError):
        check_platform(platform_config)


# ============================================================================
# === 5. 处理器引用 ===
# ============================================================================


@pytest.mark.parametrize(("platform", "io_config"), IO_CASES)
def test_processor_references(platform: str, io_config: Spec) -> None:
    check_processor_references(io_config)


@pytest.mark.parametrize(
    "io_config",
    [
        pytest.param(
            _corrupt_io("SL_OL", "switch", "O", ("processor_type",), "no_such"),
            id="unregistered-processor-type",
        ),
        pytest.param(
            _corrupt_io("SL_OL", "switch", "O", ("processor_type",), _MISSING),
            id="missing-processor-type",
        ),
        pytest.param(
            _corrupt_io("SL_SW_IF3", "light", "dark1", ("color_processor",), "no_such"),
            id="unregistered-light-processor",
        ),
        pytest.param(
            _corrupt_io(
                "SL_OE_3C",
                "number",
                "P4",
                ("set_command_by_state", "state_processor_type"),
                "no_such",
            ),
            id="unregistered-state-processor",
        ),
    ],
)
def test_processor_reference_check_rejects(io_config: Spec) -> None:
    with pytest.raises(AssertionError):
        check_processor_references(io_config)


# ============================================================================
# === 6. 命令 ===
# ============================================================================


@pytest.mark.parametrize(("platform", "io_config"), IO_CASES)
def test_commands(platform: str, io_config: Spec) -> None:
    check_commands(io_config)


@pytest.mark.parametrize(
    "io_config",
    [
        pytest.param(
            _corrupt_io(
                "SL_OL", "switch", "O", ("commands", "on", "type"), "CMD_TYPE_ON"
            ),
            id="type-as-name-string",
        ),
        pytest.param(
            _corrupt_io("SL_OL", "switch", "O", ("commands", "on", "type"), 0x01),
            id="type-not-a-cmd-type",
        ),
        pytest.param(
            _corrupt_io("SL_OL", "switch", "O", ("commands", "on", "val"), True),
            id="bool-val",
        ),
        pytest.param(
            _corrupt_io(
                "SL_OE_3C",
                "number",
                "P4",
                ("set_command_by_state", "fallback"),
                "enable_and_set",
            ),
            id="extra-state-rule-key",
        ),
        pytest.param(
            _corrupt_io(
                "SL_OE_3C", "number", "P4", ("set_command_by_state", "on"), "set_value"
            ),
            id="state-rule-unknown-command",
        ),
        pytest.param(
            _corrupt_dm1_p5(
                ("commands", "set_value", "type"), command_types.CMD_TYPE_SET_CONFIG
            ),
            id="type-and-type-from-state",
        ),
        pytest.param(
            _corrupt_dm1_p5(("commands", "set_value", "type_from_state"), _MISSING),
            id="neither-type-nor-type-from-state",
        ),
        pytest.param(
            _corrupt_dm1_p5(("commands", "set_value", "non_volatile"), 1),
            id="non-bool-non-volatile",
        ),
        pytest.param(
            _corrupt_dm1_p5(("commands", "set_value", "type_from_state"), 1),
            id="non-bool-type-from-state",
        ),
        pytest.param(
            _corrupt_dm1_p5(("commands", "set_value", "type_from_state"), False),
            id="type-from-state-false-without-type",
        ),
        pytest.param(
            _corrupt_io(
                "V_AIR_P",
                "climate",
                "MODE",
                ("commands", "set_mode", "fallback_type"),
                0x01,
            ),
            id="fallback-type-not-a-cmd-type",
        ),
        pytest.param(
            _corrupt_io(
                "V_AIR_P", "climate", "O", ("commands", "on", "fallback_type"), 0x81
            ),
            id="fallback-type-without-type-from-state",
        ),
    ],
)
def test_commands_check_rejects(io_config: Spec) -> None:
    with pytest.raises(AssertionError):
        check_commands(io_config)


# ============================================================================
# === 7. HA 实体属性 ===
# ============================================================================


@pytest.mark.parametrize(("platform", "io_config"), IO_CASES)
def test_entity_attributes(platform: str, io_config: Spec) -> None:
    check_entity_attributes(platform, io_config)


@pytest.mark.parametrize(
    ("platform", "io_config"),
    [
        pytest.param(
            "switch",
            _corrupt_io("SL_OL", "switch", "O", ("device_class",), "socket"),
            id="unknown-switch-device-class",
        ),
        pytest.param(
            "light",
            _corrupt_io("SL_SW_IF3", "light", "dark1", ("device_class",), "outlet"),
            id="device-class-on-light",
        ),
        pytest.param(
            "sensor",
            _corrupt_io("SL_OE_3C", "sensor", "P3", ("unit_of_measurement",), "kWh"),
            id="sensor-unit-not-for-device-class",
        ),
        pytest.param(
            "number",
            _corrupt_io("SL_OE_3C", "number", "P4", ("unit_of_measurement",), "kWh"),
            id="number-unit-not-for-device-class",
        ),
        pytest.param(
            "sensor",
            _corrupt_io("SL_OE_3C", "sensor", "P4", ("unit_of_measurement",), ""),
            id="empty-unit-without-device-class",
        ),
        pytest.param(
            "sensor",
            _corrupt_io("SL_OE_3C", "sensor", "P2", ("state_class",), "measurement"),
            id="state-class-not-for-device-class",
        ),
        pytest.param(
            "sensor",
            _corrupt_io("SL_OE_3C", "sensor", "P4", ("state_class",), "sometimes"),
            id="unknown-state-class",
        ),
        pytest.param(
            "switch",
            _corrupt_io("SL_OL", "switch", "O", ("entity_category",), "settings"),
            id="unknown-entity-category",
        ),
        pytest.param(
            "sensor",
            _corrupt_io("SL_OE_3C", "sensor", "P4", ("device_class",), "enum"),
            id="unit-on-non-numeric-sensor",
        ),
        pytest.param(
            "switch",
            _corrupt_io("SL_OL", "switch", "O", ("unit_of_measurement",), ""),
            id="empty-unit-with-device-class",
        ),
    ],
)
def test_entity_attributes_check_rejects(platform: str, io_config: Spec) -> None:
    with pytest.raises(AssertionError):
        check_entity_attributes(platform, io_config)


def test_entity_attributes_check_rejects_unknown_binary_sensor_device_class() -> None:
    io_config = _corrupt_io("SL_OL", "switch", "O", ("device_class",), "socket")
    with pytest.raises(AssertionError, match="binary_sensor 平台没有 device_class"):
        check_entity_attributes("binary_sensor", io_config)


@pytest.mark.parametrize(
    ("platform", "device_class"),
    [
        pytest.param("binary_sensor", "door", id="binary-sensor"),
        pytest.param("cover", "curtain", id="cover"),
        pytest.param("event", "button", id="event"),
    ],
)
def test_entity_attributes_allow_registered_platform_device_class(
    platform: str, device_class: str
) -> None:
    io_config = _corrupt_io("SL_OL", "switch", "O", ("device_class",), device_class)
    check_entity_attributes(platform, io_config)


def test_entity_attributes_allow_non_numeric_sensor_without_unit() -> None:
    io_config = _corrupt_io(
        "SL_OE_3C", "sensor", "P4", ("unit_of_measurement",), _MISSING
    )
    io_config["device_class"] = "enum"
    check_entity_attributes("sensor", io_config)


# ============================================================================
# === 8. version_modes ===
# ============================================================================


@pytest.mark.parametrize("devtype", VERSIONED_DEVTYPES)
def test_version_modes(devtype: str) -> None:
    check_version_modes(CATEGORY_DEVICES[devtype])


def _empty_version_modes(spec: Spec) -> None:
    spec["version_modes"] = {}


def _lowercase_version_key(spec: Spec) -> None:
    spec["version_modes"]["v9"] = {"name": "小写版本键"}


def _version_item_model(spec: Spec) -> None:
    spec["version_modes"]["V2"]["model"] = "SL_SW_IF3_V2"


def _empty_version_name(spec: Spec) -> None:
    spec["version_modes"]["V2"]["name"] = ""


def _missing_version_name(spec: Spec) -> None:
    del spec["version_modes"]["V2"]["name"]


@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(_empty_version_modes, id="empty"),
        pytest.param(_lowercase_version_key, id="lowercase-key"),
        pytest.param(_version_item_model, id="version-item-model"),
        pytest.param(_empty_version_name, id="empty-name"),
        pytest.param(_missing_version_name, id="missing-name"),
    ],
)
def test_version_modes_check_rejects(corrupt: Callable[[Spec], None]) -> None:
    spec = _spec("SL_SW_IF3")
    corrupt(spec)
    with pytest.raises(AssertionError):
        check_version_modes(spec)


# ============================================================================
# === 9. 整份拷贝回流 ===
# ============================================================================


@pytest.mark.parametrize("devtype", VERSIONED_DEVTYPES)
def test_version_items_only_hold_differences(devtype: str) -> None:
    check_no_copied_io(CATEGORY_DEVICES[devtype])


def test_copied_io_check_allows_differing_version_io() -> None:
    spec = _spec("SL_SW_IF3")
    spec["version_required"] = True
    for index, version in enumerate(spec["version_modes"]):
        io_config = _io("SL_SW_IF3", "light", "dark1")
        io_config["description"] = f"variant {index}"
        spec["version_modes"][version]["platforms"] = {
            "light": {"io_configs": {"extra": io_config}}
        }
    check_no_copied_io(spec)


def test_copied_io_check_allows_resolvable_base_single_version_io() -> None:
    """version_required 为假、只声明一个版本且该版本新增 IO 时通过。"""
    spec = _spec("SL_SW_IF3")
    assert spec["version_required"] is False
    spec["version_modes"] = {
        "V2": {
            "name": spec["version_modes"]["V2"]["name"],
            "platforms": {
                "light": {"io_configs": {"extra": _io("SL_SW_IF3", "light", "dark1")}}
            },
        }
    }
    check_no_copied_io(spec)


def _override_with_root_copy(spec: Spec) -> None:
    spec["version_modes"]["V2"]["platforms"] = {
        "switch": {
            "io_configs": {
                "L1": copy.deepcopy(spec["platforms"]["switch"]["io_configs"]["L1"])
            }
        }
    }


def _common_io_in_every_version(spec: Spec) -> None:
    for item in spec["version_modes"].values():
        item["platforms"] = copy.deepcopy(spec["platforms"])
    spec["platforms"] = {}
    spec["version_required"] = True


@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(_override_with_root_copy, id="override-equals-base-io"),
        pytest.param(_common_io_in_every_version, id="common-io-not-in-root"),
    ],
)
def test_copied_io_check_rejects(corrupt: Callable[[Spec], None]) -> None:
    spec = _spec("SL_SW_IF3")
    corrupt(spec)
    with pytest.raises(AssertionError):
        check_no_copied_io(spec)


# ============================================================================
# === 10. 版本解析 ===
# ============================================================================


@pytest.mark.parametrize("devtype", VERSIONED_DEVTYPES)
def test_version_resolution(devtype: str) -> None:
    check_version_resolution(get_device_resolver(), devtype, CATEGORY_DEVICES[devtype])


def test_version_resolution_check_rejects_required_version() -> None:
    spec = _spec("SL_SW_IF3")
    spec["version_required"] = True
    resolver = _resolver_for("SL_SW_IF3", spec)

    assert not resolver.resolve_device_config({"devtype": "SL_SW_IF3"}).success
    with pytest.raises(AssertionError):
        check_version_resolution(resolver, "SL_SW_IF3", CATEGORY_DEVICES["SL_SW_IF3"])


def test_version_resolution_check_rejects_unexpected_platforms() -> None:
    spec = _spec("SL_SW_IF3")
    io_config = _io("SL_SW_IF3", "switch", "L1")
    io_config["description"] = "overridden"
    spec["version_modes"]["V2"]["platforms"] = {
        "switch": {"io_configs": {"L1": io_config}}
    }
    resolver = _resolver_for("SL_SW_IF3", spec)

    with pytest.raises(AssertionError):
        check_version_resolution(resolver, "SL_SW_IF3", CATEGORY_DEVICES["SL_SW_IF3"])


# ============================================================================
# === 11. CMD_TYPE 副本 ===
# ============================================================================


def test_command_type_copies_match_const() -> None:
    check_command_type_copies(COMMAND_TYPE_COPIES)


@pytest.mark.parametrize(
    "copies",
    [
        pytest.param({**COMMAND_TYPE_COPIES, "CMD_TYPE_ON": 0x80}, id="value-differs"),
        pytest.param({"CMD_TYPE_NO_SUCH": 0x81}, id="name-not-in-const"),
        pytest.param({}, id="no-copies"),
    ],
)
def test_command_type_copy_check_rejects(copies: dict[str, Any]) -> None:
    with pytest.raises(AssertionError):
        check_command_type_copies(copies)


# ============================================================================
# === 12. StaticConfigValidator 全量门禁 ===
# ============================================================================


def test_production_static_configs_pass_static_config_validator() -> None:
    """全量生产规格经预处理后必须通过 StaticConfigValidator 校验。

    生产启动路径 _build_static_resolver() 跳过重复全量校验，由本门禁在 CI 中
    保障全部生产型号的静态配置结构完整无误。
    """
    static_configs = ExtendedStaticConfigPreprocessor(
        copy.deepcopy(device_specs.DEVICE_SPECS_DATA)
    ).generate_static_configs()

    result = StaticConfigValidator().validate_all_configs(static_configs)

    assert result.valid is True, f"StaticConfigValidator failed: {result.errors}"
    assert result.errors == []
    assert result.total_devices == device_specs.TOTAL_DEVICES


def test_static_config_validator_rejects_corrupted_static_config() -> None:
    """反例：损坏必需字段后 StaticConfigValidator 必须返回 valid=False。"""
    static_configs = ExtendedStaticConfigPreprocessor(
        {"SL_OL": _spec("SL_OL")}
    ).generate_static_configs()
    del static_configs["SL_OL"]["platforms"]

    result = StaticConfigValidator().validate_all_configs(static_configs)

    assert result.valid is False
    assert result.errors
