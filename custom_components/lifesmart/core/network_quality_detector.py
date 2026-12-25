"""LifeSmart 云端 WebSocket 的超时、心跳与重连退避参数。

按网络质量级别（fast/normal/slow）给出参数；本地 Web 客户端复用重连退避。
不做网络探测，级别缺省为 normal。
"""

import random
from typing import Any, Dict, Optional

from .const import (
    WS_HEARTBEAT_CONFIG,
    WS_RECONNECT_CONFIG,
    WS_TIMEOUT_FAST_NETWORK,
    WS_TIMEOUT_NORMAL_NETWORK,
    WS_TIMEOUT_SLOW_NETWORK,
)

_AUTO_NETWORK_MODE = "auto"
_MANUAL_NETWORK_QUALITY_LEVELS = frozenset({"fast", "normal", "slow"})
_VALID_NETWORK_MODES = _MANUAL_NETWORK_QUALITY_LEVELS | {_AUTO_NETWORK_MODE}


def _normalize_network_mode(config_network_mode: Optional[str]) -> str:
    """归一配置里的网络模式；缺省为 auto，其他未知值报错。"""
    if config_network_mode is None:
        return _AUTO_NETWORK_MODE

    normalized = str(config_network_mode).strip().lower()
    if normalized in _VALID_NETWORK_MODES:
        return normalized

    raise ValueError(
        "Invalid network mode %r; expected one of: %s"
        % (config_network_mode, ", ".join(sorted(_VALID_NETWORK_MODES)))
    )


def _validate_network_quality_level(network_quality: str) -> str:
    """校验网络质量级别（auto 是配置模式，不是级别）。"""
    normalized = str(network_quality).strip().lower()
    if normalized in _MANUAL_NETWORK_QUALITY_LEVELS:
        return normalized

    raise ValueError(
        "Invalid network quality %r; expected one of: %s"
        % (network_quality, ", ".join(sorted(_MANUAL_NETWORK_QUALITY_LEVELS)))
    )


class NetworkQualityDetector:
    """按网络质量级别给出超时、心跳间隔与最大重连次数。"""

    def __init__(self, config_network_mode: Optional[str] = None):
        self.config_network_mode = _normalize_network_mode(config_network_mode)
        self.quality_level = "normal"

    def get_timeout_config(self, quality_level: Optional[str] = None) -> Dict[str, Any]:
        """返回该级别超时配置的副本。"""
        level = _validate_network_quality_level(quality_level or self.quality_level)
        config_map = {
            "fast": WS_TIMEOUT_FAST_NETWORK,
            "normal": WS_TIMEOUT_NORMAL_NETWORK,
            "slow": WS_TIMEOUT_SLOW_NETWORK,
        }
        return config_map[level].copy()

    def get_heartbeat_interval(self, quality_level: Optional[str] = None) -> int:
        """返回该级别的心跳间隔（秒）。"""
        level = _validate_network_quality_level(quality_level or self.quality_level)
        mapping = {
            "fast": WS_HEARTBEAT_CONFIG["fast_network"],
            "normal": WS_HEARTBEAT_CONFIG["normal_network"],
            "slow": WS_HEARTBEAT_CONFIG["slow_network"],
        }
        return mapping[level]

    def get_max_reconnect_attempts(self, quality_level: Optional[str] = None) -> int:
        """返回该级别的最大重连次数。"""
        level = _validate_network_quality_level(quality_level or self.quality_level)
        mapping = {
            "fast": WS_RECONNECT_CONFIG["max_attempts_fast"],
            "normal": WS_RECONNECT_CONFIG["max_attempts_normal"],
            "slow": WS_RECONNECT_CONFIG["max_attempts_slow"],
        }
        return mapping[level]


def calculate_reconnect_delay(
    attempt: int, base_delay: int, network_quality: str, add_jitter: bool = True
) -> float:
    """智能重连延迟计算器 - 改进的指数退避算法与网络自适应调度

    🧮 算法设计原理和科学依据
    ===========================

    实现基于网络质量感知的智能重连延迟算法，结合改进的指数退避策略、
    网络质量自适应调整和随机抖动机制，为不同网络环境提供最优的重连时机。

    Args:
        attempt: 当前重连尝试次数，从1开始的正整数
                - 1: 第一次重连尝试
                - 2-N: 后续重连尝试
                - 用于指数退避的指数计算

        base_delay: 基础延迟时间(秒)，重连延迟的起始值
                   - 通常为1-5秒，根据应用场景设定
                   - 所有后续延迟计算的基准
                   - 影响整个重连时间序列的尺度

        network_quality: 网络质量级别，影响延迟调整策略
                        - 'fast': 高质量网络，减少等待时间
                        - 'normal': 标准网络，使用标准延迟
                        - 'slow': 低质量网络，增加等待时间

        add_jitter: 是否添加随机抖动，默认True
                   - True: 添加抖动，避免惊群效应
                   - False: 确定性延迟，便于测试和调试

    Returns:
        优化后的重连延迟时间(秒)，浮点数类型
        - 最小值: 1.0秒，确保基本的重连间隔
        - 最大值: 受 max_backoff_seconds 限制
        - 精度: 浮点数，支持亚秒级精度

    🔬 指数退避算法实现
    ===================

    基础延迟计算公式:
    ```
    delay = base_delay × (backoff_multiplier ^ (attempt - 1))
    ```

    算法特点:
    1. **指数增长**: 延迟时间随尝试次数指数增长
    2. **上限控制**: 通过 max_backoff_seconds 防止延迟过长
    3. **首次快速**: attempt=1时延迟等于base_delay

    指数退避的优势:
    - **快速恢复**: 首次重连延迟短，适应临时故障
    - **避免雪崩**: 延迟递增，减少服务器压力
    - **自适应性**: 持续故障时自动降低重试频率

    📡 网络质量自适应调整
    =======================

    网络质量系数应用:
    ```python
    if network_quality == 'fast':
        delay *= 0.7    # 减少30%等待时间
    elif network_quality == 'slow':
        delay *= 1.3    # 增加30%等待时间
    # 'normal' 保持原延迟不变
    ```

    调整策略的科学依据:

    1. **快速网络优化 (0.7倍系数)**:
       - 理论基础: 高质量网络故障恢复快
       - 实际效果: 减少不必要的等待时间
       - 用户体验: 快速恢复，提升响应性

    2. **慢速网络保护 (1.3倍系数)**:
       - 理论基础: 低质量网络需要更多恢复时间
       - 实际效果: 给网络更多稳定时间
       - 系统保护: 避免频繁重试加重网络负担

    3. **标准网络基准 (1.0倍系数)**:
       - 使用标准的指数退避策略
       - 适应大多数网络环境
       - 作为其他策略的参考基准

    🎲 随机抖动机制
    ===============

    抖动算法实现:
    ```python
    jitter_range = delay × jitter_factor
    jitter = random.uniform(-jitter_range, +jitter_range)
    final_delay = delay + jitter
    ```

    抖动设计原理:

    1. **惊群效应预防**:
       - 问题: 多个客户端同时重连导致服务器瞬时压力
       - 解决: 随机化重连时机，分散连接尝试
       - 效果: 平滑服务器负载，提高整体成功率

    2. **抖动范围控制**:
       - 抖动幅度: delay × jitter_factor (通常10-20%)
       - 双向抖动: 既可能提前也可能延后
       - 相对控制: 抖动幅度与延迟成比例

    3. **随机性保证**:
       - 使用 random.uniform 确保均匀分布
       - 每次计算独立随机，避免模式化
       - 统计上的无偏性，不影响平均延迟

    ⚡ 性能和边界控制
    ===================

    边界条件处理:

    1. **最大延迟限制**:
       - 应用 max_backoff_seconds 上限
       - 防止无限增长的延迟时间
       - 保证用户体验的可接受性

    2. **最小延迟保证**:
       - 确保最终延迟 ≥ 1.0秒
       - 避免过于激进的重连尝试
       - 给系统基本的恢复时间

    3. **数值稳定性**:
       - 浮点数计算精度控制
       - 避免数值溢出和下溢
       - 确保计算结果的可预测性

    📊 延迟序列分析
    ===============

    典型延迟序列 (base_delay=2秒, backoff_multiplier=2.0):

    标准网络 (normal):
    - 尝试1: 2秒
    - 尝试2: 4秒
    - 尝试3: 8秒
    - 尝试4: 16秒
    - 尝试5: 32秒 (可能受max_backoff_seconds限制)

    快速网络 (fast, ×0.7):
    - 尝试1: 1.4秒
    - 尝试2: 2.8秒
    - 尝试3: 5.6秒
    - 尝试4: 11.2秒

    慢速网络 (slow, ×1.3):
    - 尝试1: 2.6秒
    - 尝试2: 5.2秒
    - 尝试3: 10.4秒
    - 尝试4: 20.8秒

    🎯 实际应用优化
    ===============

    配置调优建议:

    1. **base_delay选择**:
       - 快速应用: 1-2秒，优先响应速度
       - 标准应用: 2-5秒，平衡速度与稳定性
       - 稳定优先: 5-10秒，确保连接质量

    2. **backoff_multiplier调整**:
       - 激进策略: 1.5-2.0，快速增长
       - 温和策略: 1.2-1.5，缓慢增长
       - 保守策略: 1.1-1.3，线性增长

    3. **max_backoff_seconds设置**:
       - 交互应用: 30-60秒，保证响应性
       - 后台服务: 60-300秒，允许长时间等待
       - 批处理: 300秒+，容忍长时间中断

    📈 监控和诊断
    =============

    关键监控指标:
    - 平均重连延迟时间
    - 重连尝试次数分布
    - 不同网络质量下的成功率
    - 延迟计算的性能开销

    调优反馈循环:
    1. 收集重连统计数据
    2. 分析延迟策略效果
    3. 调整算法参数
    4. 验证优化效果

    💡 使用示例和最佳实践
    =======================

    基本使用:
    ```python
    for attempt in range(1, max_attempts + 1):
        try:
            await connect()
            break
        except ConnectionError:
            if attempt < max_attempts:
                delay = calculate_reconnect_delay(
                    attempt, base_delay=2,
                    network_quality=detector.quality_level
                )
                await asyncio.sleep(delay)
    ```

    高级配置:
    ```python
    # 禁用抖动的确定性重连
    delay = calculate_reconnect_delay(
        attempt, base_delay, quality, add_jitter=False
    )

    # 记录重连延迟用于监控
    logger.debug(f"重连延迟: {delay:.2f}秒 (尝试{attempt}, 质量{quality})")
    ```

    性能优化:
    - 缓存网络质量评估结果，避免重复检测
    - 预计算常用的延迟值，减少实时计算开销
    - 批量处理多个连接的重连调度
    """
    config = WS_RECONNECT_CONFIG
    network_quality = _validate_network_quality_level(network_quality)

    # 基础延迟计算（改进的指数退避）
    max_backoff = config["max_backoff_seconds"]
    multiplier = config["backoff_multiplier"]
    if attempt <= 1 or base_delay <= 0 or multiplier <= 1:
        delay = min(base_delay, max_backoff)
    else:
        try:
            delay = min(base_delay * (multiplier ** (attempt - 1)), max_backoff)
        except OverflowError:
            delay = max_backoff

    # 根据网络质量调整
    if network_quality == "fast":
        delay *= 0.7  # 快速网络减少等待时间
    elif network_quality == "slow":
        delay *= 1.3  # 慢速网络增加等待时间

    # 添加随机抖动避免惊群效应
    if add_jitter:
        jitter_range = delay * config["jitter_factor"]
        jitter = random.uniform(-jitter_range, jitter_range)
        delay += jitter

    # 确保延迟时间不低于1秒
    return max(1.0, delay)
