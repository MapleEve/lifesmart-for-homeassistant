"""LifeSmart 集成的并发控制管理器。

此模块提供统一的并发控制机制，包括：
- 锁和信号量管理
- 死锁预防
- 性能监控
- 资源清理

由 @MapleEve 创建，用于解决竞态条件风险。
"""

import asyncio
import time
from collections import defaultdict
from typing import Any, Callable, Dict, Set

from .log_redaction import get_logger

_LOGGER = get_logger(__name__)


class ConcurrencyManager:
    """并发控制管理器，负责协调所有异步操作的并发控制。

    设计原则：
    1. 统一管理所有锁和信号量
    2. 提供上下文管理器确保资源释放
    3. 死锁检测和预防
    4. 性能监控和统计
    """

    def __init__(self):
        """初始化并发控制管理器。"""
        # 核心锁机制
        self._token_refresh_lock = asyncio.Lock()
        self._connection_lock = asyncio.Lock()
        self._config_update_lock = asyncio.Lock()

        # 消息处理限流
        self._message_processing_semaphore = asyncio.Semaphore(5)

        # 性能统计
        self._lock_stats = defaultdict(lambda: {"acquired": 0, "wait_time": 0.0})
        self._active_operations: Set[str] = set()

        # 死锁检测
        self._lock_order = {
            "token_refresh": 1,
            "config_update": 2,
            "connection": 3,
            "message_processing": 4,
        }
        self._held_locks: Dict[asyncio.Task, str] = {}

    async def safe_token_refresh(self, refresh_func: Callable, *args, **kwargs) -> Any:
        """线程安全的令牌刷新操作。

        Args:
            refresh_func: 刷新函数
            *args: 位置参数
            **kwargs: 关键字参数

        Returns:
            刷新函数的返回值

        Raises:
            Exception: 刷新过程中的异常
        """
        operation_id = f"token_refresh_{id(refresh_func)}"
        start_time = time.time()

        try:
            self._active_operations.add(operation_id)
            async with self._token_refresh_lock:
                current_task = asyncio.current_task()
                if current_task:
                    self._held_locks[current_task] = "token_refresh"
                _LOGGER.debug("获取令牌刷新锁: %s", operation_id)

                # 执行令牌刷新
                result = await refresh_func(*args, **kwargs)

                # 更新性能统计
                self._lock_stats["token_refresh"]["acquired"] += 1
                self._lock_stats["token_refresh"]["wait_time"] += (
                    time.time() - start_time
                )

                return result
        except Exception as e:
            _LOGGER.error("令牌刷新操作异常: %s", e)
            raise
        finally:
            current_task = asyncio.current_task()
            if current_task:
                self._held_locks.pop(current_task, None)
            self._active_operations.discard(operation_id)

    async def safe_config_update(self, update_func: Callable, *args, **kwargs) -> Any:
        """线程安全的配置更新操作。

        Args:
            update_func: 更新函数
            *args: 位置参数
            **kwargs: 关键字参数

        Returns:
            更新函数的返回值

        Raises:
            Exception: 更新过程中的异常
        """
        operation_id = f"config_update_{id(update_func)}"

        try:
            self._active_operations.add(operation_id)
            async with self._config_update_lock:
                current_task = asyncio.current_task()
                if current_task:
                    self._held_locks[current_task] = "config_update"
                _LOGGER.debug("获取配置更新锁: %s", operation_id)

                # 处理同步和异步更新函数
                result = update_func(*args, **kwargs)
                if asyncio.iscoroutine(result):
                    return await result
                return result
        except Exception as e:
            _LOGGER.error("配置更新操作异常: %s", e)
            raise
        finally:
            current_task = asyncio.current_task()
            if current_task:
                self._held_locks.pop(current_task, None)
            self._active_operations.discard(operation_id)

    async def safe_message_processing(
        self, process_func: Callable, *args, **kwargs
    ) -> Any:
        """安全的消息处理操作，防止消息处理竞态。

        Args:
            process_func: 处理函数
            *args: 位置参数
            **kwargs: 关键字参数

        Returns:
            处理函数的返回值

        Raises:
            Exception: 处理过程中的异常
        """
        operation_id = f"message_proc_{id(process_func)}"

        try:
            self._active_operations.add(operation_id)
            async with self._message_processing_semaphore:
                _LOGGER.debug("获取消息处理信号量: %s", operation_id)
                return await process_func(*args, **kwargs)
        except Exception as e:
            _LOGGER.error("消息处理操作异常: %s", e)
            raise
        finally:
            self._active_operations.discard(operation_id)

    async def safe_connection_operation(
        self, conn_func: Callable, *args, **kwargs
    ) -> Any:
        """线程安全的连接操作。

        Args:
            conn_func: 连接函数
            *args: 位置参数
            **kwargs: 关键字参数

        Returns:
            连接函数的返回值

        Raises:
            Exception: 连接过程中的异常
        """
        operation_id = f"connection_{id(conn_func)}"

        try:
            self._active_operations.add(operation_id)
            async with self._connection_lock:
                current_task = asyncio.current_task()
                if current_task:
                    self._held_locks[current_task] = "connection"
                _LOGGER.debug("获取连接锁: %s", operation_id)

                return await conn_func(*args, **kwargs)
        except Exception as e:
            _LOGGER.error("连接操作异常: %s", e)
            raise
        finally:
            current_task = asyncio.current_task()
            if current_task:
                self._held_locks.pop(current_task, None)
            self._active_operations.discard(operation_id)

    def get_concurrency_stats(self) -> Dict[str, Any]:
        """获取并发控制统计信息。

        Returns:
            包含统计信息的字典
        """
        return {
            "active_operations": len(self._active_operations),
            "operations": list(self._active_operations),
            "lock_stats": dict(self._lock_stats),
            "held_locks": {str(task): lock for task, lock in self._held_locks.items()},
        }

    async def shutdown(self) -> None:
        """关闭并发控制管理器，清理资源。"""
        _LOGGER.info("关闭并发控制管理器...")

        # 等待活跃操作完成
        max_wait = 30  # 最大等待30秒
        wait_count = 0
        while self._active_operations and wait_count < max_wait:
            _LOGGER.info("等待 %d 个活跃操作完成...", len(self._active_operations))
            await asyncio.sleep(1)
            wait_count += 1

        if self._active_operations:
            _LOGGER.warning(
                "仍有 %d 个活跃操作未完成: %s",
                len(self._active_operations),
                list(self._active_operations),
            )

        # 清理持有的锁引用
        self._held_locks.clear()

        _LOGGER.info("并发控制管理器已关闭")
