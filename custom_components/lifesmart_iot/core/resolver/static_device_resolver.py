"""
静态设备解析器 - O(1)性能设备配置解析
由 @MapleEve 创建，基于Phase 5.5.7.3纯静态map架构设计

此模块实现纯静态的设备配置解析，完全消除动态逻辑，实现：
- O(1)设备类型查找
- 预计算模式条件匹配
- 零表达式解析开销
- 完全可预测的解析结果
"""

from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from enum import Enum

from ..device_identity import identify_spec_model
from ..log_redaction import get_logger
from .cotp_resolver import build_cotp_device_spec, is_cotp_devtype
from .zigbee_resolver import build_zigbee_device_spec, is_zigbee_devtype

_LOGGER = get_logger(__name__)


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
    model: Optional[str] = None

    def __post_init__(self):
        self.category = self.category or self.features.get("category")
        self.model = self.model or self.features.get("model")

    def get_platform_config(self, platform_type: str) -> Optional[Dict[str, Any]]:
        """获取特定平台配置"""
        return self.platforms.get(platform_type)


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


class StaticDeviceResolver:
    """纯静态设备解析器 - O(1)性能"""

    def __init__(self, static_configs: Dict[str, Any]):
        """
        初始化静态解析器

        Args:
            static_configs: 由ExtendedStaticConfigPreprocessor生成的静态配置
        """
        self.configs = dict(static_configs)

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
        device_type = device.get("devtype")
        if not device_type:
            return ResolutionResult.error_result("Missing device type")

        device_data = device.get("data", {})

        # 规格码只用于选 IO 表，不写回设备字典；标识型号仍是 devtype
        identified = identify_spec_model(device, self.configs)
        if identified is None:
            if is_zigbee_devtype(device_type):
                return self._resolve_zigbee_device(device, device_type)
            if is_cotp_devtype(device_type):
                return self._resolve_cotp_device(device)
            return ResolutionResult.error_result(f"Unknown device type: {device_type}")
        device_type, version = identified
        config = self.configs[device_type]

        # 检查是否为多模式设备
        features = config["_features"]
        if features["is_versioned"]:
            return self._resolve_versioned_device_static(config, version, device_type)

        if features["is_dynamic"]:
            return self._resolve_dynamic_device_static(config, device_data, device_type)

        # 直接返回静态配置
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=device_type,
                name=config["name"],
                platforms=config["platforms"],
                features=features,
                source_mapping=config,
            )
        )

    def _resolve_zigbee_device(
        self, device: Dict[str, Any], device_type: str
    ) -> ResolutionResult:
        """动态解析官方 ZigBee 设备（仅在静态规格未命中时进入）。"""
        spec = build_zigbee_device_spec(device)
        if spec is None:
            return ResolutionResult.error_result(
                f"No supported ZigBee IOs found for device {device_type}"
            )
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=spec["device_type"],
                name=spec["name"],
                platforms=spec["platforms"],
                features=spec["features"],
                source_mapping=spec["source_mapping"],
                category=spec["category"],
                model=spec["model"],
            )
        )

    def _resolve_cotp_device(self, device: Dict[str, Any]) -> ResolutionResult:
        """动态解析官方 CoTP 组件设备 ``V_COTP``（PDF v2.33 §2.15）。"""
        spec = build_cotp_device_spec(device)
        if spec is None:
            return ResolutionResult.error_result(
                f"Invalid CoTP device payload for {device.get('devtype')}"
            )
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=spec["device_type"],
                name=spec["name"],
                platforms=spec["platforms"],
                features=spec["features"],
                source_mapping=spec["source_mapping"],
                category=spec["category"],
                model=spec["model"],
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
        mode_configs = config["_mode_configs"]
        features = config["_features"]
        # 通过静态条件匹配确定模式
        matched_mode = self._find_matching_mode(mode_configs, device_data)

        if matched_mode:
            mode_config = mode_configs[matched_mode]
            return ResolutionResult.success_result(
                DeviceConfig(
                    device_type=device_type,
                    name=config["name"],
                    platforms=mode_config["platforms"],
                    features=features,
                    device_mode=matched_mode,
                    source_mapping=config,
                )
            )

        return ResolutionResult.error_result(
            f"No matching strict dynamic mode for device {device_type}"
        )

    def _resolve_versioned_device_static(
        self, config: Dict[str, Any], version: Optional[str], device_type: str
    ) -> ResolutionResult:
        """按识别出的版本解析多版本设备。

        没有版本或版本未在 version_modes 声明时，``_features["version_required"]``
        为假则回到基础规格，为真则严格报错。选中版本时，platforms 是 preprocessor
        按差异覆盖合并后的结果，model 由 preprocessor 推导为 ``<规格码>_<Vn>``。
        """
        version_configs = config["_version_configs"]
        features = config["_features"]
        normalized_version = None if version is None else version.upper()
        selected_key = next(
            (key for key in version_configs if str(key).upper() == normalized_version),
            None,
        )
        if selected_key is None:
            if not features["version_required"]:
                return self._resolve_versioned_root_static(config, device_type)
            if version is None:
                return ResolutionResult.error_result(
                    "Missing explicit version evidence for versioned device "
                    f"{device_type}"
                )
            return ResolutionResult.error_result(
                f"No strict configuration found for {device_type} version {version}"
            )

        selected_config = version_configs[selected_key]
        selected_features = dict(features)
        selected_features["resolved_version"] = str(selected_key).upper()
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=device_type,
                name=selected_config["name"],
                platforms=selected_config["platforms"],
                features=selected_features,
                device_mode=str(selected_key).upper(),
                source_mapping=config,
                model=selected_config["model"],
            )
        )

    def _resolve_versioned_root_static(
        self, config: Dict[str, Any], device_type: str
    ) -> ResolutionResult:
        """解析到基础规格；规格声明 ``default_version`` 时取该版本的 IO 表。

        name、model 取基础码，device_mode 为 None，不虚构版本。
        """
        default_version = config["_features"].get("default_version")
        platforms = (
            config["platforms"]
            if default_version is None
            else config["_version_configs"][default_version]["platforms"]
        )
        return ResolutionResult.success_result(
            DeviceConfig(
                device_type=device_type,
                name=config["name"],
                platforms=platforms,
                features=config["_features"],
                source_mapping=config,
            )
        )

    def _find_matching_mode(
        self, mode_configs: Dict[str, Any], device_data: Dict[str, Any]
    ) -> Optional[str]:
        """
        查找匹配的设备模式

        Args:
            mode_configs: 模式配置字典
            device_data: 设备数据

        Returns:
            匹配的模式名称或None。所有条件都不匹配时，选择声明
            ``default_when_missing`` 且条件字段在设备数据中缺失（键不存在）的模式。
        """
        for mode_name, mode_config in mode_configs.items():
            condition = mode_config["condition"]
            if self._check_static_condition(condition, device_data):
                return mode_name
        for mode_name, mode_config in mode_configs.items():
            field = mode_config["condition"].get("field")
            if (
                mode_config.get("default_when_missing") is True
                and field
                and field not in device_data
            ):
                return mode_name
        return None

    def _check_static_condition(
        self, condition: Dict[str, Any], device_data: Dict[str, Any]
    ) -> bool:
        """
        O(1)静态条件检查 - 无表达式解析

        Args:
            condition: 预处理器给出的条件描述，解析不出 field 时一律不匹配
            device_data: 设备数据

        Returns:
            条件是否匹配
        """
        if not condition:
            return False

        # 预处理器的条件描述，例如：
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

        return False

    def get_platform_config(
        self, device: Dict[str, Any], platform_type: str
    ) -> Optional[Dict[str, Any]]:
        """解析设备并返回平台映射。"""
        result = self.resolve_device_config(device)
        if result.status == ResolutionStatus.ERROR or result.device_config is None:
            return None
        platform_config = result.device_config.get_platform_config(platform_type)
        return platform_config if isinstance(platform_config, dict) else None
