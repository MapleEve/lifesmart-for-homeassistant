"""
Gen2 Feature Extraction — 统一接口，从 source_mapping 提取平台特性配置。

由 @MapleEve 创建和维护

Gen2 原则:
- no feature definition → FeatureExtractionError，no fallback
- 所有平台（cover/climate/lock）通过此接口消费 device_specs.py 中的
  cover_features / climate_config / lock_features
"""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import HomeAssistantError


class FeatureExtractionError(HomeAssistantError):
    """Gen2 特性提取失败（缺失特性定义或非 Gen2 设备）。"""


# 平台名 → source_mapping 中的特性键名映射
_PLATFORM_FEATURE_KEY: dict[str, str] = {
    "cover": "cover_features",
    "climate": "climate_config",
    "lock": "lock_features",
}


def get_generation2_features(
    device: dict[str, Any],
    platform: str,
) -> dict[str, Any]:
    """从 Gen2 source_mapping 提取指定平台的特性配置。

    Args:
        device: 设备原始字典（包含 me/agt/devtype 等字段）。
        platform: 目标平台名 ("cover" / "climate" / "lock")。

    Returns:
        对应平台的特性配置字典（cover_features / climate_config / lock_features）。

    Raises:
        FeatureExtractionError: 设备非 Gen2、缺 source_mapping、
            或目标平台没有对应特性定义时。
    """
    from ...resolver import get_device_resolver

    device_id = device.get("me", "unknown")

    resolver = get_device_resolver()
    result = resolver.resolve_device_config(device)

    raw_mapping = result.source_mapping if result else None
    if not raw_mapping:
        raise FeatureExtractionError(
            f"Missing Gen2 device config / source_mapping for {device_id}"
        )

    generation = raw_mapping.get("_generation")

    if generation != 2:
        raise FeatureExtractionError(
            f"Device {device_id} is not Gen2 (generation={generation!r})"
        )

    feature_key = _PLATFORM_FEATURE_KEY.get(platform)
    if feature_key is None:
        raise FeatureExtractionError(
            f"Unsupported platform {platform!r} for Gen2 feature extraction"
        )

    features = raw_mapping.get(feature_key)
    if not features:
        raise FeatureExtractionError(
            f"Missing Gen2 {feature_key} for device {device_id}"
        )

    return features


def has_generation2_features(
    device: dict[str, Any],
    platform: str,
) -> bool:
    """检查设备是否有指定平台的 Gen2 特性配置（不抛出异常）。"""
    try:
        get_generation2_features(device, platform)
        return True
    except FeatureExtractionError:
        return False
