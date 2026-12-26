"""
ExtendedStaticConfigPreprocessor - 设备规格到静态配置的预处理器

核心功能:
- 把设备规格转成 StaticDeviceResolver 直接解析的静态配置
- 版本项按差异覆盖合并到根级共有 IO
"""

import ast
import re
from typing import Dict, Any

from ..log_redaction import get_logger

_LOGGER = get_logger(__name__)

# VIRTUAL_TEST 是显式测试条目，不进静态配置。
_EXPLICIT_TEST_ONLY_NON_DEVICE_ENTRIES = frozenset({"VIRTUAL_TEST"})


class DeviceSpecProcessor:
    """设备规格处理器"""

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
        return platforms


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
