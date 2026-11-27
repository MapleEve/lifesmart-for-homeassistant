"""
静态设备解析器 - O(1)性能设备配置解析
由 @MapleEve 创建，基于Phase 5.5.7.3纯静态map架构设计

此模块实现纯静态的设备配置解析，完全消除动态逻辑，实现：
- O(1)设备类型查找
- 预计算模式条件匹配
- 零表达式解析开销
- 完全可预测的解析结果
"""

import logging
import re
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from enum import Enum

_LOGGER = logging.getLogger(__name__)


class ResolutionStatus(Enum):
    """解析状态枚举"""

    SUCCESS = "success"
    ERROR = "error"
    WARNING = "warning"


@dataclass
class DeviceConfig:
    """设备配置数据结构"""

    device_type: str
    name: str
    platforms: Dict[str, Any]
    features: Dict[str, Any]
    device_mode: Optional[str] = None
    source_mapping: Optional[Dict[str, Any]] = None
    category: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None

    def __post_init__(self):
        self.category = self.category or self.features.get("category")
        self.manufacturer = self.manufacturer or self.features.get("manufacturer")
        self.model = self.model or self.features.get("model")

    def get_platform_config(self, platform_type: str) -> Optional[Dict[str, Any]]:
        """获取特定平台配置"""
        return self.platforms.get(platform_type)

    def has_feature(self, feature_name: str) -> bool:
        """检查是否具有特定特性"""
        return self.features.get(feature_name, False)

    def get_feature_value(self, feature_name: str, default=None):
        """获取特性值"""
        return self.features.get(feature_name, default)


@dataclass
class ResolutionResult:
    """设备解析结果"""

    status: ResolutionStatus
    device_config: Optional[DeviceConfig]
    error_message: Optional[str] = None
    warnings: List[str] = None

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []

    @property
    def success(self) -> bool:
        """返回严格原生解析是否产出了设备配置。"""
        return self.status in {
            ResolutionStatus.SUCCESS,
            ResolutionStatus.WARNING,
        }

    @property
    def source_mapping(self) -> Optional[Dict[str, Any]]:
        if self.device_config is None:
            return None
        return self.device_config.source_mapping

    @classmethod
    def success_result(cls, device_config: DeviceConfig, warnings: List[str] = None):
        """创建成功结果"""
        return cls(
            status=ResolutionStatus.SUCCESS,
            device_config=device_config,
            warnings=warnings or [],
        )

    @classmethod
    def error_result(cls, error_message: str):
        """创建错误结果"""
        return cls(
            status=ResolutionStatus.ERROR,
            device_config=None,
            error_message=error_message,
        )

    @classmethod
    def warning_result(cls, device_config: DeviceConfig, warning_message: str):
        """创建警告结果"""
        return cls(
            status=ResolutionStatus.WARNING,
            device_config=device_config,
            warnings=[warning_message],
        )


class StaticDeviceResolver:
    """纯静态设备解析器 - O(1)性能"""

    def __init__(self, static_configs: Dict[str, Any]):
        """
        初始化静态解析器

        Args:
            static_configs: 由ExtendedStaticConfigPreprocessor生成的静态配置
        """
        self.configs = dict(static_configs)
        self._stats = {
            "total_requests": 0,
            "successful_resolutions": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "mode_switches": 0,
        }

        _LOGGER.info(
            f"StaticDeviceResolver initialized with {len(static_configs)} "
            "device configs"
        )

    def resolve_device_config(self, device: Dict[str, Any]) -> ResolutionResult:
        """
        O(1)设备配置解析 - 核心解析入口

        Args:
            device: 设备数据，包含devtype和data字段

        Returns:
            解析结果，包含配置或错误信息
        """
        self._stats["total_requests"] += 1

        device_type = device.get("devtype")
        if not device_type:
            return ResolutionResult.error_result("Missing device type")

        device_data = device.get("data", {})

        # O(1)配置查找
        config = self.configs.get(device_type)
        if not config:
            self._stats["cache_misses"] += 1
            return ResolutionResult.error_result(f"Unknown device type: {device_type}")

        self._stats["cache_hits"] += 1

        # 检查是否为多模式设备
        features = config.get("_features", {})
        if features.get("is_versioned"):
            return self._resolve_versioned_device_static(config, device, device_type)

        if features.get("is_dynamic"):
            return self._resolve_dynamic_device_static(config, device_data, device_type)

        # 直接返回静态配置
        self._stats["successful_resolutions"] += 1
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=device_type,
                name=config.get("name", device_type),
                platforms=config.get("platforms", {}),
                features=features,
                source_mapping=config,
            )
        )

    def _resolve_dynamic_device_static(
        self, config: Dict[str, Any], device_data: Dict[str, Any], device_type: str
    ) -> ResolutionResult:
        """
        静态解析多模式设备 - 无表达式计算

        Args:
            config: 设备静态配置
            device_data: 设备实时数据
            device_type: 设备类型

        Returns:
            解析结果
        """
        mode_configs = config.get("_mode_configs", {})
        features = config.get("_features", {})
        # 通过静态条件匹配确定模式
        matched_mode = self._find_matching_mode(mode_configs, device_data)

        if matched_mode:
            self._stats["mode_switches"] += 1
            self._stats["successful_resolutions"] += 1

            mode_config = mode_configs[matched_mode]
            return ResolutionResult.success_result(
                DeviceConfig(
                    device_type=device_type,
                    name=config.get("name", device_type),
                    platforms=mode_config.get("platforms", {}),
                    features=features,
                    device_mode=matched_mode,
                    source_mapping=config,
                )
            )

        return ResolutionResult.error_result(
            f"No matching strict dynamic mode for device {device_type}"
        )

    def _resolve_versioned_device_static(
        self, config: Dict[str, Any], device: Dict[str, Any], device_type: str
    ) -> ResolutionResult:
        """根据显式版本证据解析多版本设备。

        根级 platforms 非空的版本化设备（基础码自身即为一个可用配置），
        没有版本证据或证据版本未在 version_modes 声明时解析到根级（基础码）配置；
        根级 platforms 为空的版本化设备在这两种情况下保持严格报错。
        选中版本时，版本项声明的 model 优先于根级 model。
        """
        version_configs = config.get("_version_configs", {})
        if not version_configs:
            return ResolutionResult.error_result(
                f"No version configurations found for versioned device {device_type}"
            )

        root_platforms = config.get("platforms") or {}
        device_version = self._extract_version_from_device(device, device_type)
        if not device_version:
            if root_platforms:
                return self._resolve_versioned_root_static(config, device_type)
            return ResolutionResult.error_result(
                f"Missing explicit version evidence for versioned device {device_type}"
            )

        selected_key = None
        normalized_version = str(device_version).upper()
        for version_key in version_configs:
            if str(version_key).upper() == normalized_version:
                selected_key = version_key
                break

        if selected_key is None:
            if root_platforms:
                return self._resolve_versioned_root_static(config, device_type)
            return ResolutionResult.error_result(
                f"No strict configuration found for {device_type} "
                f"version {device_version}"
            )

        self._stats["successful_resolutions"] += 1
        selected_config = version_configs[selected_key]
        selected_features = dict(config.get("_features", {}))
        selected_features["resolved_version"] = str(selected_key).upper()
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=device_type,
                name=selected_config.get("name", config.get("name", device_type)),
                platforms=selected_config.get("platforms", {}),
                features=selected_features,
                device_mode=str(selected_key).upper(),
                source_mapping=config,
                model=selected_config.get("model"),
            )
        )

    def _resolve_versioned_root_static(
        self, config: Dict[str, Any], device_type: str
    ) -> ResolutionResult:
        """把版本化设备解析到根级（基础码）配置，与非版本化设备的返回一致。"""
        self._stats["successful_resolutions"] += 1
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=device_type,
                name=config.get("name", device_type),
                platforms=config.get("platforms", {}),
                features=config.get("_features", {}),
                source_mapping=config,
            )
        )

    def _extract_version_from_device(
        self, device: Dict[str, Any], device_type: str
    ) -> Optional[str]:
        """从 fullCls 或 version 中提取显式 Vn 证据，忽略大小写。

        fullCls 按 ``<设备码>_V<数字>`` 匹配（数字后不再接数字），取任意 Vn。
        """
        normalized_device_type = str(device_type).upper()
        full_cls = str(device.get("fullCls") or "").upper()
        if full_cls:
            match = re.search(
                re.escape(normalized_device_type) + r"_(V\d+)(?!\d)", full_cls
            )
            if match:
                return match.group(1)

        version = device.get("version")
        if version is not None and str(version).strip():
            return str(version).strip().upper()
        return None

    def _find_matching_mode(
        self, mode_configs: Dict[str, Any], device_data: Dict[str, Any]
    ) -> Optional[str]:
        """
        查找匹配的设备模式

        Args:
            mode_configs: 模式配置字典
            device_data: 设备数据

        Returns:
            匹配的模式名称或None
        """
        for mode_name, mode_config in mode_configs.items():
            condition = mode_config.get("condition", {})
            if self._check_static_condition(condition, device_data):
                return mode_name
        return None

    def _check_static_condition(
        self, condition: Dict[str, Any], device_data: Dict[str, Any]
    ) -> bool:
        """
        O(1)静态条件检查 - 无表达式解析

        Args:
            condition: 静态条件字典，格式: {"field": [expected_values]}
            device_data: 设备数据

        Returns:
            条件是否匹配
        """
        if not condition:
            return False

        # 新预处理表达式描述，例如：
        # {"type":"expression", "field":"P5", "value":1} 表示 P5&0xFF==1，
        # {"values":[3,6]} 表示 P5&0xFF in [3,6]。
        if condition.get("type") == "expression" and condition.get("field"):
            field = condition.get("field")
            io_data = device_data.get(field, {})
            actual_value = None
            if isinstance(io_data, dict):
                for value_key in ("val", "v", "type"):
                    if io_data.get(value_key) is not None:
                        actual_value = io_data.get(value_key)
                        break
            elif io_data is not None:
                actual_value = io_data
            if actual_value is None:
                return False
            if condition.get("evaluation_method") == "bitwise_and":
                try:
                    actual_value = int(actual_value)
                    if "shift" in condition:
                        actual_value >>= int(condition.get("shift", 0))
                    actual_value &= int(
                        condition.get("mask", condition.get("bitwise_and", 0xFF))
                    )
                except (TypeError, ValueError):
                    return False
            if "values" in condition:
                return actual_value in condition.get("values", [])
            if "value" in condition:
                return actual_value == condition.get("value")
            return False

        for field, expected_values in condition.items():
            if field in {
                "type",
                "expression",
                "evaluation_method",
                "field",
                "value",
                "values",
            }:
                continue
            # 获取设备字段的实际值
            io_data = device_data.get(field, {})
            actual_value = io_data.get("val")

            # 检查值是否在期望列表中
            if actual_value not in expected_values:
                return False

        return True

    def resolve_batch_devices(
        self, devices: List[Dict[str, Any]]
    ) -> List[ResolutionResult]:
        """
        批量解析设备配置

        Args:
            devices: 设备列表

        Returns:
            解析结果列表
        """
        results = []
        for device in devices:
            result = self.resolve_device_config(device)
            results.append(result)

        return results

    def get_platform_config(
        self, device: Dict[str, Any], platform_type: str
    ) -> Optional[Dict[str, Any]]:
        """解析设备并返回原生 Gen2 平台映射。"""
        result = self.resolve_device_config(device)
        if result.status == ResolutionStatus.ERROR or result.device_config is None:
            return None
        platform_config = result.device_config.get_platform_config(platform_type)
        return platform_config if isinstance(platform_config, dict) else None

    def get_io_config(
        self, device: Dict[str, Any], platform_type: str, io_key: str
    ) -> Optional[Dict[str, Any]]:
        """解析设备并返回原生 Gen2 IO 映射。"""
        platform_config = self.get_platform_config(device, platform_type)
        if not isinstance(platform_config, dict):
            return None
        io_config = platform_config.get(io_key)
        return io_config if isinstance(io_config, dict) else None

    def validate_device_support(
        self, device: Dict[str, Any], platform_type: str
    ) -> bool:
        """返回严格原生配置是否包含请求的平台。"""
        return bool(self.get_platform_config(device, platform_type))

    def get_supported_platforms(self, device: Dict[str, Any]) -> List[str]:
        """从原生 Gen2 解析结果中返回平台名称。"""
        result = self.resolve_device_config(device)
        if result.status == ResolutionStatus.ERROR or result.device_config is None:
            return []
        return [
            platform
            for platform, config in result.device_config.platforms.items()
            if isinstance(config, dict) and config
        ]

    def get_device_features(self, device_type: str) -> Optional[Dict[str, Any]]:
        """
        O(1)获取设备特性

        Args:
            device_type: 设备类型

        Returns:
            设备特性字典或None
        """
        config = self.configs.get(device_type)
        if config:
            return config.get("_features", {})
        return None

    def check_device_capability(self, device_type: str, capability: str) -> bool:
        """
        检查设备是否具有特定能力

        Args:
            device_type: 设备类型
            capability: 能力名称

        Returns:
            是否具有该能力
        """
        features = self.get_device_features(device_type)
        if features:
            return features.get(capability, False)
        return False

    def get_available_modes(self, device_type: str) -> List[str]:
        """
        获取设备可用模式列表

        Args:
            device_type: 设备类型

        Returns:
            模式名称列表
        """
        config = self.configs.get(device_type)
        if config and config.get("_features", {}).get("is_dynamic"):
            mode_configs = config.get("_mode_configs", {})
            return list(mode_configs.keys())
        return []

    def get_resolver_stats(self) -> Dict[str, Any]:
        """
        获取解析器性能统计

        Returns:
            统计信息字典
        """
        total_requests = self._stats["total_requests"]
        hit_rate = (
            self._stats["cache_hits"] / total_requests if total_requests > 0 else 0
        )
        success_rate = (
            self._stats["successful_resolutions"] / total_requests
            if total_requests > 0
            else 0
        )

        return {
            "total_requests": total_requests,
            "successful_resolutions": self._stats["successful_resolutions"],
            "cache_hit_rate": f"{hit_rate:.2%}",
            "success_rate": f"{success_rate:.2%}",
            "cache_misses": self._stats["cache_misses"],
            "mode_switches": self._stats["mode_switches"],
            "average_resolution_time": "~0.1ms (O(1) static lookup)",
        }

    def reset_stats(self):
        """重置统计计数器"""
        for key in self._stats:
            self._stats[key] = 0
        _LOGGER.info("Resolver statistics reset")

    def validate_configuration_coverage(self) -> Dict[str, Any]:
        """
        验证配置覆盖率

        Returns:
            覆盖率统计
        """
        total_devices = len(self.configs)
        dynamic_devices = sum(
            1
            for config in self.configs.values()
            if config.get("_features", {}).get("is_dynamic")
        )
        versioned_devices = sum(
            1
            for config in self.configs.values()
            if config.get("_features", {}).get("is_versioned")
        )
        special_devices = sum(
            1
            for config in self.configs.values()
            if any(
                feature.startswith(("cover_", "light_", "virtual_"))
                for feature in config.get("_features", {}).keys()
            )
        )

        return {
            "total_devices": total_devices,
            "dynamic_devices": dynamic_devices,
            "versioned_devices": versioned_devices,
            "special_devices": special_devices,
            "static_devices": total_devices - dynamic_devices,
            "dynamic_percentage": (
                f"{dynamic_devices / total_devices:.1%}" if total_devices > 0 else "0%"
            ),
        }
