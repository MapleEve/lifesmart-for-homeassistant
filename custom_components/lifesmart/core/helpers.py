"""
LifeSmart 集成的业务协调辅助函数模块。

此模块专注于业务协调层逻辑，包括实体ID生成、更新信号与平台检查。
数据转换和平台检测功能已迁移到utils/模块。

重构说明:
- 平台检测功能 -> utils/platform_detection.py
- 数据转换功能 -> utils/conversion.py
- 保留业务协调和实体生成功能
"""

import re

from homeassistant.const import Platform

from .log_redaction import get_logger
from .platform import get_device_platform_mapping

_LOGGER = get_logger(__name__)


# ====================================================================
# 实体ID生成和管理 (Entity ID Generation and Management)
# ====================================================================
def generate_unique_id(
    devtype: str,
    agt: str,
    me: str,
    sub_key: str = None,
) -> str:
    """
    为 LifeSmart 设备生成唯一ID。

    此函数为每个设备子部件生成一个唯一标识符，用于在Home Assistant中标识实体。
    确保即使设备重命名，实体仍能保持其历史状态和配置。

    Args:
        devtype: 设备类型，如'SL_SW_IF1'
        agt: 智慧中心的ID (来自设备的'agt'字段)
        me: 设备的唯一ID (来自设备的'me'字段)
        sub_key: 子设备键，如'L1', 'P2'等 (可选)

    Returns:
        格式化的唯一ID字符串，格式为小写并去除特殊字符

    Examples:
        generate_unique_id("SL_SW_IF1", "agt123", "dev456", "L1") -> (
            "sl_sw_if1_agt123_dev456_l1"
        )
        generate_unique_id("SL_P_IR", "agt123", "dev789") -> "sl_p_ir_agt123_dev789"
    """
    # 组合所有部分
    parts = [devtype, agt, me]
    if sub_key:
        parts.append(sub_key)

    # 连接并处理
    combined = "_".join(str(part) for part in parts)

    # 转换为小写并移除特殊字符（保留字母、数字和下划线）
    unique_id = re.sub(r"\W", "", combined.lower().replace("-", "").replace("/", ""))

    return unique_id


# ====================================================================
# 实体更新信号 (Entity Update Signals)
# ====================================================================
def refresh_signal(entry_id: str) -> str:
    """返回该配置条目设备表整表刷新的信号名。"""
    return f"lifesmart_refresh_{entry_id}"


def area_event_signal(entry_id: str) -> str:
    """返回该配置条目安防事件（devtype 为 elog）的信号名。"""
    return f"lifesmart_area_event_{entry_id}"


def push_signal(entry_id: str, unique_id: str) -> str:
    """返回该配置条目下某个 IO 状态推送的信号名；unique_id 由 generate_unique_id 生成。"""
    return f"lifesmart_push_{entry_id}_{unique_id}"


# ====================================================================
# 平台兼容性检查 (Platform Compatibility Checking)
# ====================================================================
def get_supported_platforms(device: dict) -> set[Platform]:
    """
    获取设备支持的所有平台。

    Args:
        device: 设备字典

    Returns:
        设备支持的平台集合
    """
    platform_mapping = get_device_platform_mapping(device)
    platforms = set()

    for platform_name in platform_mapping.keys():
        try:
            platform = Platform(platform_name)
            platforms.add(platform)
        except ValueError:
            _LOGGER.warning("Unknown platform: %s", platform_name)

    return platforms
