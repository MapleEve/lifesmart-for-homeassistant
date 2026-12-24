"""
ExtendedStaticConfigPreprocessor - 设备规格到静态配置的预处理器

核心功能:
- 把设备规格转成 StaticDeviceResolver 直接解析的静态配置
- 版本项按差异覆盖合并到根级共有 IO
- 处理嵌入的climate_config/bitmask_config/cover_config/fan_config
"""

import ast
import re
from typing import Dict, Any

from ..log_redaction import get_logger
from .specs.command_types import CMD_TYPE_OFF, CMD_TYPE_ON

_LOGGER = get_logger(__name__)

# VIRTUAL_TEST 是显式测试条目，不进静态配置。
_EXPLICIT_TEST_ONLY_NON_DEVICE_ENTRIES = frozenset({"VIRTUAL_TEST"})


class DeviceSpecProcessor:
    """设备规格处理器"""

    def __init__(self):
        """初始化处理器"""
        self.processing_stats = {
            "climate_configs": 0,
            "bitmask_configs": 0,
            "cover_configs": 0,
            "fan_configs": 0,
        }

    def process_device_spec(
        self, device_type: str, raw_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        处理单个设备规格

        Args:
            device_type: 设备类型
            raw_config: 设备规格

        Returns:
            处理后的静态配置
        """
        static_config = {
            "name": raw_config["name"],
            "_features": self._extract_features(device_type, raw_config),
            "platforms": self._process_platforms(raw_config["platforms"]),
        }

        # 复制规格中声明的平台级元数据，供从解析后
        # DeviceConfig.source_mapping 初始化的运行时实体使用。
        for metadata_key in (
            "climate_config",
            "cover_features",
            "lock_features",
        ):
            if metadata_key in raw_config:
                static_config[metadata_key] = raw_config[metadata_key]

        if "version_modes" in raw_config:
            static_config["_version_configs"] = self._process_version_modes(
                device_type, static_config["platforms"], raw_config["version_modes"]
            )

        if raw_config.get("dynamic"):
            static_config["_mode_configs"] = self._process_dynamic_modes(raw_config)

        # 处理特殊配置嵌入
        self._process_embedded_configs(device_type, raw_config, static_config)

        return static_config

    def _extract_features(
        self, device_type: str, raw_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        从设备规格提取设备特性

        Args:
            device_type: 设备类型
            raw_config: 设备规格

        Returns:
            设备特性字典
        """
        features = {
            "is_dynamic": bool(raw_config.get("dynamic")),
            "is_versioned": "version_modes" in raw_config,
            "category": raw_config["category"],
            "model": device_type,
        }
        if "version_modes" in raw_config:
            features["version_required"] = raw_config["version_required"]
            if "default_version" in raw_config:
                features["default_version"] = raw_config["default_version"]

        # 从capabilities字段提取能力
        if "capabilities" in raw_config:
            for capability in raw_config["capabilities"]:
                features[f"has_{capability}"] = True

        # 从嵌入配置提取特殊能力
        if "climate_config" in raw_config:
            features["has_climate_config"] = True
            climate_config = raw_config["climate_config"]

            if "hvac_modes" in climate_config:
                features["hvac_mode_count"] = len(
                    climate_config["hvac_modes"].get("modes", {})
                )
                features["hvac_io_field"] = climate_config["hvac_modes"].get("io_field")

            if "temperature" in climate_config:
                temp_config = climate_config["temperature"]
                features["temp_range"] = temp_config.get("range", [10, 35])
                features["temp_precision"] = temp_config.get("precision", 0.1)

            features["climate_template"] = climate_config.get("template", "standard")

        if "bitmask_config" in raw_config:
            features["has_bitmask_config"] = True
            # 统计bit数量和配置复杂度
            total_bits = 0
            io_fields = []
            for io_field, bitmask_config in raw_config["bitmask_config"].items():
                io_fields.append(io_field)
                if "bit_definitions" in bitmask_config:
                    total_bits += len(bitmask_config["bit_definitions"])
                elif "field_definitions" in bitmask_config:
                    total_bits += len(bitmask_config["field_definitions"])

            features["total_bitmask_bits"] = total_bits
            features["bitmask_io_fields"] = io_fields

        if "cover_config" in raw_config:
            features["has_cover_config"] = True
            cover_config = raw_config["cover_config"]
            features["has_positioning"] = cover_config.get("position_feedback", False)
            features["cover_device_class"] = cover_config.get("device_class", "curtain")
            features["cover_control_type"] = cover_config.get(
                "control_type", "optimistic"
            )

        if "fan_config" in raw_config:
            features["has_fan_config"] = True
            fan_config = raw_config["fan_config"]
            features["fan_speed_control"] = fan_config.get("speed_control", "discrete")
            features["supports_oscillation"] = fan_config.get(
                "supports_oscillation", False
            )
            features["fan_speed_count"] = len(fan_config.get("speed_modes", {}))

        return features

    @staticmethod
    def _process_platforms(platforms: Dict[str, Any]) -> Dict[str, Any]:
        """把规格的 platforms 展开为平台到 io_configs 的映射。"""
        return {
            platform_type: platform_config["io_configs"]
            for platform_type, platform_config in platforms.items()
        }

    def _process_version_modes(
        self,
        device_type: str,
        base_platforms: Dict[str, Any],
        version_modes: Dict[str, Any],
    ) -> Dict[str, Any]:
        """按差异覆盖合并各版本的静态配置。

        每个版本的 platforms 以根级共有 IO 为基础，版本项 platforms 中声明的
        IO 整体新增或替换同名 IO；被替换的 IO 留在原位，新增的平台与 IO 接在
        末尾。版本 model 推导为 ``<devtype>_<Vn>``。
        """
        processed_versions = {}
        for version, version_config in version_modes.items():
            platforms = {
                platform_type: dict(io_configs)
                for platform_type, io_configs in base_platforms.items()
            }
            overrides = self._process_platforms(version_config.get("platforms", {}))
            for platform_type, io_configs in overrides.items():
                platforms.setdefault(platform_type, {}).update(io_configs)
            processed_versions[version] = {
                "name": version_config["name"],
                "platforms": platforms,
                "model": f"{device_type}_{version}",
            }
        return processed_versions

    def _process_dynamic_modes(self, raw_config: Dict[str, Any]) -> Dict[str, Any]:
        """Process current dynamic mode records into strict static mode descriptors."""
        mode_configs = {}
        for mode_name in ["switch_mode", "climate_mode"]:
            if mode_name in raw_config:
                mode_config = raw_config[mode_name]
                platforms = self._process_mode_platforms(mode_config)
                self._merge_root_dynamic_platform_ios(raw_config, platforms)
                mode_configs[mode_name] = {
                    "condition": self._extract_static_condition(mode_config),
                    "platforms": platforms,
                }
                if mode_config.get("default_when_missing") is True:
                    mode_configs[mode_name]["default_when_missing"] = True
        if "control_modes" in raw_config:
            for mode_name, mode_config in raw_config["control_modes"].items():
                platforms = self._process_mode_platforms(mode_config)
                self._merge_root_dynamic_platform_ios(raw_config, platforms)
                mode_configs[mode_name] = {
                    "condition": self._extract_static_condition(mode_config),
                    "platforms": platforms,
                }
        cover_features = raw_config.get("cover_features")
        if isinstance(cover_features, dict) and isinstance(
            cover_features.get("control_modes"), dict
        ):
            for mode_name, mode_config in cover_features["control_modes"].items():
                if not isinstance(mode_config, dict):
                    continue
                platforms = self._process_mode_platforms(mode_config)
                self._merge_root_dynamic_platform_ios(raw_config, platforms)
                mode_configs[mode_name] = {
                    "condition": self._extract_static_condition(mode_config),
                    "platforms": platforms,
                }
                if mode_config.get("default_when_missing") is True:
                    mode_configs[mode_name]["default_when_missing"] = True
        return mode_configs

    def _merge_root_dynamic_platform_ios(
        self, raw_config: Dict[str, Any], platforms: Dict[str, Any]
    ) -> None:
        """Preserve root-level ``sensor`` IOs for each resolved mode.

        Dynamic devices keep the canonical IO metadata at the root ``platforms``
        block while mode descriptors select the platform subset to expose.  Root
        ``sensor`` IOs are mode selector/status metadata and must be available in
        every resolved mode.  Every other platform is declared explicitly by each
        mode, so root switch/cover/etc. IOs are never copied into a mode (they
        would leak IOs the mode does not expose, e.g. ``SL_P`` cover ``P2-P4``).
        ``raw_config`` is never mutated; the mode sensor block is a fresh dict.
        """
        root_platforms = raw_config.get("platforms", {})
        if not isinstance(root_platforms, dict):
            return

        root_sensor = root_platforms.get("sensor")
        if not isinstance(root_sensor, dict):
            return
        root_ios = root_sensor.get("io_configs", {})
        if not isinstance(root_ios, dict) or not root_ios:
            return

        mode_sensor = dict(platforms.get("sensor", {}))
        for io_key, io_config in root_ios.items():
            mode_sensor.setdefault(io_key, io_config)
        platforms["sensor"] = mode_sensor

    def _extract_static_condition(self, mode_config: Dict[str, Any]) -> Dict[str, Any]:
        condition_str = mode_config.get("condition", "")
        static_condition = {
            "type": "expression",
            "expression": condition_str,
            "evaluation_method": "bitwise_and" if "&" in condition_str else "equality",
        }
        self._populate_expression_descriptor(static_condition, condition_str)
        return static_condition

    @staticmethod
    def _parse_static_int(value: str) -> int:
        return int(str(value).strip(), 0)

    def _populate_expression_descriptor(
        self, static_condition: Dict[str, Any], condition_str: str
    ) -> None:
        """Convert known mode expressions into strict static descriptors."""
        normalized = re.sub(r"\s+", "", condition_str or "")
        # Examples:
        #   P5&0xFF==1
        #   (P1>>24)&0xe in [2,4]
        pattern = re.compile(
            r"^\(?(?P<field>P\d+)(?:>>(?P<shift>\d+))?\)?&(?P<mask>0x[0-9a-fA-F]+|\d+)"
            r"(?P<op>==|in)(?P<rhs>.+)$"
        )
        match = pattern.match(normalized)
        if not match:
            return

        static_condition["field"] = match.group("field")
        static_condition["mask"] = self._parse_static_int(match.group("mask"))
        static_condition["bitwise_and"] = static_condition["mask"]
        shift = match.group("shift")
        if shift is not None:
            static_condition["shift"] = int(shift)

        rhs = match.group("rhs")
        if match.group("op") == "==":
            static_condition["value"] = self._parse_static_int(rhs)
            return

        try:
            values = ast.literal_eval(rhs)
        except (SyntaxError, ValueError):
            return
        if isinstance(values, (list, tuple, set)):
            static_condition["values"] = [int(value) for value in values]

    def _process_mode_platforms(self, mode_config: Dict[str, Any]) -> Dict[str, Any]:
        platforms = {}
        for platform_type in [
            "switch",
            "sensor",
            "binary_sensor",
            "light",
            "cover",
            "climate",
            "camera",
            "fan",
            "select",
            "number",
        ]:
            if platform_type in mode_config:
                platforms[platform_type] = dict(mode_config[platform_type])
        if "io" in mode_config:
            platforms["switch"] = {
                io_key: {
                    "description": f"开关控制 {io_key}",
                    "rw": "RW",
                    "data_type": "binary_switch",
                    "conversion": "type_bit_0",
                    "processor_type": "type_bit_0_switch",
                    "commands": {
                        "on": {"type": CMD_TYPE_ON, "val": 1},
                        "off": {"type": CMD_TYPE_OFF, "val": 0},
                    },
                }
                for io_key in mode_config["io"]
            }
        if "sensor_io" in mode_config:
            platforms["sensor"] = {
                io_key: {
                    "description": f"传感器数据 {io_key}",
                    "rw": "R",
                    "data_type": "sensor",
                }
                for io_key in mode_config["sensor_io"]
            }
        self._ensure_switch_processor_configs(platforms)
        return platforms

    @staticmethod
    def _ensure_switch_processor_configs(platforms: Dict[str, Any]) -> None:
        """Ensure switch IO configs declare their data processor."""
        switch_configs = platforms.get("switch")
        if not isinstance(switch_configs, dict):
            return
        for io_config in switch_configs.values():
            if not isinstance(io_config, dict) or io_config.get("processor_type"):
                continue
            conversion = io_config.get("conversion")
            if conversion == "type_bit_0":
                io_config["processor_type"] = "type_bit_0_switch"
            elif conversion == "direct_value":
                io_config["processor_type"] = "direct_value"

    def _process_embedded_configs(
        self,
        device_type: str,
        raw_config: Dict[str, Any],
        static_config: Dict[str, Any],
    ):
        """
        处理嵌入的特殊配置 (climate_config, bitmask_config等)

        Args:
            device_type: 设备类型
            raw_config: 原始配置
            static_config: 静态配置（输出）
        """

        # Climate配置处理
        if "climate_config" in raw_config:
            static_config["_climate_config"] = self._process_climate_config(
                device_type, raw_config["climate_config"]
            )
            self.processing_stats["climate_configs"] += 1

        # Bitmask配置处理
        if "bitmask_config" in raw_config:
            static_config["_bitmask_config"] = self._process_bitmask_config(
                device_type, raw_config["bitmask_config"]
            )
            self.processing_stats["bitmask_configs"] += 1

        # Cover配置处理
        if "cover_config" in raw_config:
            static_config["_cover_config"] = self._process_cover_config(
                device_type, raw_config["cover_config"]
            )
            self.processing_stats["cover_configs"] += 1

        # Fan配置处理
        if "fan_config" in raw_config:
            static_config["_fan_config"] = self._process_fan_config(
                device_type, raw_config["fan_config"]
            )
            self.processing_stats["fan_configs"] += 1

    def _process_climate_config(
        self, device_type: str, climate_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        处理climate_config嵌入配置

        Args:
            device_type: 设备类型
            climate_config: climate配置

        Returns:
            处理后的climate配置
        """
        processed_config = {
            "template": climate_config.get("template", "standard_ac"),
            "capabilities": climate_config.get("capabilities", []),
        }

        # 处理HVAC模式映射
        if "hvac_modes" in climate_config:
            hvac_config = climate_config["hvac_modes"]
            processed_config["hvac_modes"] = {
                "io_field": hvac_config.get("io_field"),
                "modes": hvac_config.get("modes", {}),
                # 生成反向映射以支持set_hvac_mode
                "reverse_modes": {
                    v: k for k, v in hvac_config.get("modes", {}).items()
                },
            }

        # 处理温度配置
        if "temperature" in climate_config:
            temp_config = climate_config["temperature"]
            processed_config["temperature"] = {
                "target_io": temp_config.get("target_io"),
                "current_io": temp_config.get("current_io"),
                "range": temp_config.get("range", [10, 35]),
                "precision": temp_config.get("precision", 0.1),
                "conversion": temp_config.get("conversion", {"source": "v"}),
            }

        # 处理风扇模式配置
        if "fan_modes" in climate_config:
            fan_config = climate_config["fan_modes"]
            processed_config["fan_modes"] = {
                "io_field": fan_config.get("io_field"),
                "modes": fan_config.get("modes", {}),
                "reverse_modes": {v: k for k, v in fan_config.get("modes", {}).items()},
            }

        _LOGGER.debug(f"处理{device_type}的climate_config: {processed_config}")
        return processed_config

    def _process_bitmask_config(
        self, device_type: str, bitmask_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        处理bitmask_config嵌入配置

        Args:
            device_type: 设备类型
            bitmask_config: bitmask配置

        Returns:
            处理后的bitmask配置
        """
        processed_config = {}

        for io_field, field_config in bitmask_config.items():
            processed_field = {
                "type": field_config.get("type", "multi_bit_switch"),
                "virtual_device_template": field_config.get(
                    "virtual_device_template", f"{device_type}_{io_field}_{{name}}"
                ),
            }

            # 处理bit_definitions（SL_FCU类型）
            if "bit_definitions" in field_config:
                bit_defs = {}
                for bit_pos, bit_config in field_config["bit_definitions"].items():
                    bit_defs[int(bit_pos)] = {
                        "name": bit_config.get("name"),
                        "platform": bit_config.get("platform", "switch"),
                        "description": bit_config.get("description"),
                        "translation_key": bit_config.get("translation_key"),
                        "commands": bit_config.get("commands", {}),
                    }
                processed_field["bit_definitions"] = bit_defs

            # 处理field_definitions（SL_DN类型）
            if "field_definitions" in field_config:
                field_defs = {}
                for field_name, field_def in field_config["field_definitions"].items():
                    field_defs[field_name] = {
                        "platform": field_def.get("platform"),
                        "bit_range": field_def.get("bit_range"),
                        "transform": field_def.get("transform"),
                        "reverse_transform": field_def.get("reverse_transform"),
                        "options_mapping": field_def.get("options_mapping"),
                        "min_value": field_def.get("min_value"),
                        "max_value": field_def.get("max_value"),
                        "step": field_def.get("step"),
                        "commands": field_def.get("commands", {}),
                    }
                processed_field["field_definitions"] = field_defs

            # 处理secondary_platforms
            if "secondary_platforms" in field_config:
                processed_field["secondary_platforms"] = field_config[
                    "secondary_platforms"
                ]

            processed_config[io_field] = processed_field

        _LOGGER.debug(f"处理{device_type}的bitmask_config: {processed_config}")
        return processed_config

    def _process_cover_config(
        self, device_type: str, cover_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        处理cover_config嵌入配置

        Args:
            device_type: 设备类型
            cover_config: cover配置

        Returns:
            处理后的cover配置
        """
        processed_config = {
            "device_class": cover_config.get("device_class", "curtain"),
            "position_feedback": cover_config.get("position_feedback", False),
            "control_type": cover_config.get("control_type", "optimistic"),
            "capabilities": cover_config.get("capabilities", ["open", "close", "stop"]),
        }

        # 位置相关配置
        if processed_config["position_feedback"]:
            processed_config.update(
                {
                    "position_io": cover_config.get("position_io"),
                    "position_range": cover_config.get("position_range", [0, 100]),
                    "travel_time": cover_config.get("travel_time", 30),
                }
            )
        else:
            processed_config["travel_time"] = cover_config.get("travel_time", 30)

        # 命令配置
        if "commands" in cover_config:
            processed_config["commands"] = cover_config["commands"]

        _LOGGER.debug(f"处理{device_type}的cover_config: {processed_config}")
        return processed_config

    def _process_fan_config(
        self, device_type: str, fan_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        处理fan_config嵌入配置

        Args:
            device_type: 设备类型
            fan_config: fan配置

        Returns:
            处理后的fan配置
        """
        processed_config = {
            "speed_control": fan_config.get("speed_control", "discrete"),
            "supports_oscillation": fan_config.get("supports_oscillation", False),
            "capabilities": fan_config.get("capabilities", ["speed_control"]),
        }

        # 速度模式配置
        if "speed_modes" in fan_config:
            speed_modes = fan_config["speed_modes"]
            processed_config["speed_modes"] = speed_modes
            processed_config["reverse_speed_modes"] = {
                v: k for k, v in speed_modes.items()
            }

        # 预设模式配置
        if "preset_modes" in fan_config:
            processed_config["preset_modes"] = fan_config["preset_modes"]

        # 百分比控制配置
        if processed_config["speed_control"] == "percentage":
            processed_config["percentage_step"] = fan_config.get("percentage_step", 5)

        _LOGGER.debug(f"处理{device_type}的fan_config: {processed_config}")
        return processed_config

    def get_processing_stats(self) -> Dict[str, Any]:
        """获取处理统计信息"""
        return self.processing_stats.copy()


class ExtendedStaticConfigPreprocessor:
    """把设备规格转成 resolver 使用的静态配置。"""

    def __init__(self, raw_device_data: Dict[str, Any]):
        """
        初始化预处理器。

        Args:
            raw_device_data: 原始设备规格；显式非设备条目会被忽略。
        """
        self.raw_data = raw_device_data
        self.static_configs = {}
        self.preprocessing_stats = {
            "total_devices": 0,
            "dynamic_devices": 0,
            "versioned_devices": 0,
            "ignored_non_device_entries": 0,
        }
        self.spec_processor = DeviceSpecProcessor()

    def generate_static_configs(self) -> Dict[str, Any]:
        """生成全部设备的静态配置。"""
        _LOGGER.info("开始生成静态配置")

        for device_type, raw_config in self.raw_data.items():
            if self._is_explicit_non_device_entry(device_type):
                self.preprocessing_stats["ignored_non_device_entries"] += 1
                continue

            static_config = self.spec_processor.process_device_spec(
                device_type, raw_config
            )
            self.static_configs[device_type] = static_config

            self.preprocessing_stats["total_devices"] += 1
            if static_config["_features"]["is_dynamic"]:
                self.preprocessing_stats["dynamic_devices"] += 1
            if static_config["_features"]["is_versioned"]:
                self.preprocessing_stats["versioned_devices"] += 1

        self.preprocessing_stats.update(self.spec_processor.get_processing_stats())
        _LOGGER.info("静态配置生成完成: %s", self.preprocessing_stats)
        return self.static_configs

    @staticmethod
    def _is_explicit_non_device_entry(device_type: str) -> bool:
        """VIRTUAL_TEST 与非全大写的条目不是设备规格。"""
        return (
            device_type in _EXPLICIT_TEST_ONLY_NON_DEVICE_ENTRIES
            or not device_type.isupper()
        )

    def get_preprocessing_stats(self) -> Dict[str, Any]:
        """获取预处理统计信息"""
        return self.preprocessing_stats.copy()
