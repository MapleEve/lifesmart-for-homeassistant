"""LifeSmart 云端 WebSocket 状态管理器。

负责维护与 LifeSmart 云端的 WebSocket 长连接、认证、心跳、断线指数退避持续重连、
重连后全量补同步、凭据失效暂停与恢复，以及后台令牌刷新。
"""

from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..const import (
    CONF_LIFESMART_USERTOKEN,
    WS_HEARTBEAT_CONFIG,
    WS_RECONNECT_CONFIG,
    WS_TIMEOUT_NORMAL_NETWORK,
)
from ..error_mapping import is_credential_error
from ..exceptions import LifeSmartAPIError, LifeSmartAuthError
from ..log_redaction import get_logger
from ..reconnect import calculate_reconnect_delay
from ..validation import parse_api_code

if TYPE_CHECKING:
    from .openapi_client import LifeSmartOpenAPIClient

_LOGGER = get_logger(__name__)

# 并发活跃操作诊断编号
_OP_SEQ = itertools.count(1)


class LifeSmartStateManager:
    """LifeSmart WebSocket 状态管理器。

    负责维护与 LifeSmart 云端的 WebSocket 长连接，处理实时状态更新、
    认证、心跳维持以及连接中断后的自动重连。
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        client: LifeSmartOpenAPIClient,
        ws_url: str,
        refresh_callback: Callable[[], Awaitable[bool]],
        push_callback: Callable[[dict], Awaitable[None]],
        retry_interval: int = 10,
        max_retries: int = 60,
        *,
        token_refresh_lock: asyncio.Lock | None = None,
        config_update_lock: asyncio.Lock | None = None,
        connection_lock: asyncio.Lock | None = None,
        message_processing_semaphore: asyncio.Semaphore | None = None,
        active_operations: set[str] | None = None,
    ) -> None:
        """初始化 WebSocket 状态管理器。

        Args:
            hass: Home Assistant 核心实例
            config_entry: 集成配置条目
            client: OAPI 客户端实例
            ws_url: WebSocket 连接地址
            refresh_callback: 全量刷新回调函数，返回 False 表示要尽快再取
            push_callback: 实时推送（io 消息）回调函数
            retry_interval: 初始重试间隔（秒）
            max_retries: 最大重试次数
            token_refresh_lock: 可选共享令牌刷新锁
            config_update_lock: 可选共享配置更新锁
            connection_lock: 可选共享连接锁
            message_processing_semaphore: 可选共享消息处理信号量
            active_operations: 可选共享活跃操作集合
        """
        self.hass = hass
        self.config_entry = config_entry
        self.client = client
        self.ws_url = ws_url
        self.refresh_callback = refresh_callback
        self.push_callback = push_callback
        self.retry_interval = retry_interval
        self.max_retries = max_retries

        # WebSocket 连接与并发原语
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._token_refresh_lock = token_refresh_lock or asyncio.Lock()
        self._config_update_lock = config_update_lock or asyncio.Lock()
        self._connection_lock = connection_lock or asyncio.Lock()
        self._message_processing_semaphore = (
            message_processing_semaphore or asyncio.Semaphore(5)
        )
        self._active_operations: set[str] = (
            active_operations if active_operations is not None else set()
        )
        self._retry_count = 0
        # 本次中断是否已告警；认证成功后清零
        self._warned = False
        self._ws_task: Optional[asyncio.Task] = None
        self._token_task: Optional[asyncio.Task] = None
        self._should_stop = False
        self._last_disconnect_time: Optional[datetime] = None
        self._token_expiry_time: int = 0
        # 凭据可能已恢复：刷新到新令牌，或 HTTP 接口用现有令牌请求成功
        self._credentials_event = asyncio.Event()
        self._reconnect_refresh_task: Optional[asyncio.Task] = None

    def start(self) -> None:
        """启动 WebSocket 连接和令牌刷新管理循环。"""
        if not self._ws_task or self._ws_task.done():
            self._should_stop = False
            self._ws_task = self.config_entry.async_create_background_task(
                self.hass,
                self._connection_handler(),
                name=f"lifesmart_ws_{self.config_entry.entry_id}",
            )
            _LOGGER.info("LifeSmart WebSocket 状态管理器已启动。")
        if not self._token_task or self._token_task.done():
            self._token_task = self.config_entry.async_create_background_task(
                self.hass,
                self._token_refresh_handler(),
                name=f"lifesmart_token_{self.config_entry.entry_id}",
            )
            _LOGGER.info("LifeSmart 令牌刷新管理器已启动。")

    def set_token_expiry(self, expiry_timestamp: int):
        """设置令牌的过期时间戳。

        Args:
            expiry_timestamp: 过期时间戳
        """
        self._token_expiry_time = expiry_timestamp
        _LOGGER.info(
            "令牌过期时间已设置为: %s", datetime.fromtimestamp(expiry_timestamp)
        )

    def credentials_confirmed(self) -> None:
        """凭据可用：推送因凭据失效暂停时恢复连接。"""
        self._credentials_event.set()

    async def _connection_handler(self):
        """主连接处理循环：除停止或取消外不退出，任何失败都按退避重试。"""
        while not self._should_stop:
            try:
                op_id = f"connection_{next(_OP_SEQ)}"
                self._active_operations.add(op_id)
                try:
                    async with self._connection_lock:
                        await self._run_connection()
                finally:
                    self._active_operations.discard(op_id)

            except asyncio.CancelledError:
                _LOGGER.info("WebSocket 连接任务被取消")
                raise  # 不应该捕获取消异常

            except LifeSmartAPIError as e:
                if is_credential_error(e):
                    await self._wait_for_credentials(e)
                    continue
                self._log_interruption("WebSocket 认证未通过，将重试: %s", e)

            except (aiohttp.ClientError, OSError, json.JSONDecodeError) as e:
                self._log_interruption(
                    "WebSocket 连接失败，将进行第 %d 次重试: %s",
                    self._retry_count + 1,
                    e or type(e).__name__,
                )

            except Exception as e:
                _LOGGER.error(
                    "WebSocket连接处理器发生未预期的%s异常: %s",
                    type(e).__name__,
                    e,
                    exc_info=True,
                )

            if not self._should_stop:
                await self._schedule_retry()

    def _log_interruption(self, message: str, *args: Any) -> None:
        """连接中断只告警一次，认证成功之前的后续重试记 debug。"""
        log = _LOGGER.debug if self._warned else _LOGGER.warning
        self._warned = True
        log(message, *args)

    async def _run_connection(self) -> None:
        """建立一条连接，认证后持续接收，直到连接结束；结束时关闭这条连接。"""
        _LOGGER.info("正在尝试建立 WebSocket 连接...")
        ws = self._ws = await self._create_websocket()
        try:
            _LOGGER.info("WebSocket 底层连接已建立，正在进行认证...")
            await self._perform_auth()
            _LOGGER.info("认证成功，开始监听消息...")
            await self._message_consumer()
        finally:
            # 认证未通过或接收出错时连接仍打开，不关闭会与重连后的连接并存
            if not ws.closed:
                await ws.close()

    async def _wait_for_credentials(self, err: Exception) -> None:
        """凭据失效：发起重新认证，暂停重连，直到凭据可用。

        用户重新认证后条目会重载，由新的状态管理器连接；认证期间后台恰好换了令牌时
        事件已置位，立即用新令牌重连。
        """
        if self._last_disconnect_time is None:
            self._last_disconnect_time = datetime.now()
        if not self._credentials_event.is_set():
            _LOGGER.error("凭据已失效，暂停推送连接并提示重新认证: %s", err)
            self.config_entry.async_start_reauth(self.hass)
        await self._credentials_event.wait()

    async def _create_websocket(self) -> aiohttp.ClientWebSocketResponse:
        """创建新的 WebSocket 连接。

        Returns:
            WebSocket 连接实例

        Raises:
            aiohttp.ClientConnectorCertificateError: SSL 证书验证失败
        """
        session = async_get_clientsession(self.hass)

        heartbeat_interval = self._get_heartbeat_interval()
        receive_timeout = WS_TIMEOUT_NORMAL_NETWORK["receive"]

        _LOGGER.debug(
            "创建WebSocket连接 - 心跳间隔: %ds, 接收超时: %ds",
            heartbeat_interval,
            receive_timeout,
        )

        try:
            return await session.ws_connect(
                self.ws_url,
                heartbeat=heartbeat_interval,
                compress=15,
                timeout=aiohttp.ClientWSTimeout(
                    ws_receive=receive_timeout, ws_close=10.0
                ),
            )
        except aiohttp.ClientConnectorCertificateError as e:
            _LOGGER.error("证书验证失败，请检查服务器区域设置: %s", e)
            raise

    async def _perform_auth(self):
        """执行 WebSocket 认证流程。

        收到并校验认证成功的应答之后才算已连接。

        Raises:
            LifeSmartAuthError: 被服务端拒绝；10005、10006 表示凭据失效
            ConnectionError: 认证阶段连接被关闭或收到非文本帧
        """
        auth_timeout = WS_TIMEOUT_NORMAL_NETWORK["auth"]

        self._credentials_event.clear()
        auth_payload = self.client.generate_wss_auth()
        _LOGGER.debug("发送 WebSocket 认证载荷: %s", auth_payload)
        await self._ws.send_str(auth_payload)

        response = await self._ws.receive(timeout=auth_timeout)
        if response.type != aiohttp.WSMsgType.TEXT:
            raise ConnectionError(f"服务器返回了非预期的响应类型: {response.type}")

        data = json.loads(response.data)
        _LOGGER.debug("收到 WebSocket 认证响应: %s", data)

        code = parse_api_code(data.get("code"))
        if not (code == 0 and data.get("message") == "success"):
            error_msg = data.get("message", "未知认证错误")
            raise LifeSmartAuthError(f"认证被服务器拒绝: {error_msg}", code)

        _LOGGER.info("✅ WebSocket 认证成功。")

        # 处理断线重连后的全量刷新
        if self._last_disconnect_time is not None:
            disconnect_duration = datetime.now() - self._last_disconnect_time
            _LOGGER.warning(
                "WebSocket 已断开 %d 秒后重连，将触发一次全量设备刷新。",
                int(disconnect_duration.total_seconds()),
            )
            # 上一次重连的补刷新还没返回时作废，只保留最近一次重连发起的
            if self._reconnect_refresh_task:
                self._reconnect_refresh_task.cancel()
            self._reconnect_refresh_task = (
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._refresh_after_reconnect(),
                    name=f"lifesmart_reconnect_refresh_{self.config_entry.entry_id}",
                )
            )

        # 连接成功后重置状态
        self._last_disconnect_time = None
        self._retry_count = 0
        self._warned = False

    async def _refresh_after_reconnect(self) -> None:
        """重连后补取设备表；失败时按重连的退避间隔再取，不等定时刷新。"""
        attempt = 0
        while await self.refresh_callback() is False:
            attempt += 1
            base_delay = WS_TIMEOUT_NORMAL_NETWORK["reconnect_base"]
            await asyncio.sleep(calculate_reconnect_delay(attempt, base_delay))

    async def _message_consumer(self):
        """持续消费来自 WebSocket 的消息。

        Raises:
            asyncio.CancelledError: 任务被取消
        """
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    op_id = f"message_proc_{next(_OP_SEQ)}"
                    self._active_operations.add(op_id)
                    try:
                        async with self._message_processing_semaphore:
                            await self._process_text_message(msg.data)
                    finally:
                        self._active_operations.discard(op_id)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    _LOGGER.warning("WebSocket 连接已关闭或出错，将重新连接。")
                    break
        except asyncio.CancelledError:
            _LOGGER.info("WebSocket 消息监听任务已被取消。")
            raise
        except Exception:
            _LOGGER.error("在消息消费循环中发生异常，将重新连接。")
            raise

    async def _process_text_message(self, raw_data: str):
        """处理单条文本消息。

        Args:
            raw_data: 原始消息数据
        """
        try:
            _LOGGER.debug("收到 WebSocket 消息: %s", raw_data)
            data = json.loads(raw_data)
            if data.get("type") == "io":
                await self.push_callback(data)
        except json.JSONDecodeError:
            _LOGGER.warning("无法解析收到的 WebSocket 消息: %s", raw_data[:200])
        except Exception as err:
            _LOGGER.exception("处理 WebSocket 消息时发生错误: %s", err)

    async def _schedule_retry(self):
        """调度下一次重连尝试。"""
        if self._last_disconnect_time is None:
            self._last_disconnect_time = datetime.now()

        self._retry_count += 1
        max_attempts = self._get_max_reconnect_attempts()
        base_delay = WS_TIMEOUT_NORMAL_NETWORK["reconnect_base"]
        delay = calculate_reconnect_delay(self._retry_count, base_delay)

        if max_attempts < self._retry_count:
            # 只在首次超过时告警，之后记 debug
            first = self._retry_count == max_attempts + 1
            log = _LOGGER.warning if first else _LOGGER.debug
            log(
                "WebSocket 重试已超过 %s 次，将以封顶退避 %.1f 秒持续重试 (第 %d 次)。",
                max_attempts,
                delay,
                self._retry_count,
            )
        else:
            _LOGGER.info(
                "WebSocket 连接断开，将在 %.1f 秒后进行第 %d 次重试。",
                delay,
                self._retry_count,
            )
        await asyncio.sleep(delay)

    async def _token_refresh_handler(self):
        """后台任务，定期检查和刷新令牌。"""
        await asyncio.sleep(60)  # 启动后等待

        # 配置常量 - 避免硬编码
        TOKEN_CHECK_INTERVAL_SECONDS = 3600  # 1小时检查一次
        TOKEN_REFRESH_THRESHOLD_DAYS = 275  # 275天提前刷新

        check_interval_seconds = TOKEN_CHECK_INTERVAL_SECONDS

        while not self._should_stop:
            try:
                # 等待令牌过期时间设置
                if self._token_expiry_time == 0:
                    await asyncio.sleep(check_interval_seconds)
                    continue

                now = int(time.time())
                time_to_expiry = self._token_expiry_time - now
                refresh_threshold = TOKEN_REFRESH_THRESHOLD_DAYS * 24 * 3600

                if time_to_expiry < refresh_threshold:
                    _LOGGER.info(
                        "令牌即将在 %.1f 小时内过期，开始刷新...", time_to_expiry / 3600
                    )

                    # 使用互斥锁进行令牌刷新和配置更新
                    old_token = self.config_entry.data.get(CONF_LIFESMART_USERTOKEN)
                    try:
                        op_id = f"token_refresh_{next(_OP_SEQ)}"
                        self._active_operations.add(op_id)
                        try:
                            async with self._token_refresh_lock:
                                new_token_data = await self.client.async_refresh_token()
                        finally:
                            self._active_operations.discard(op_id)

                        # 更新配置并设置新的过期时间；刷新期间用户已改过凭据时不覆盖
                        current_data = dict(self.config_entry.data)
                        if current_data.get(CONF_LIFESMART_USERTOKEN) == old_token:
                            current_data[CONF_LIFESMART_USERTOKEN] = new_token_data[
                                "usertoken"
                            ]
                            op_id = f"config_update_{next(_OP_SEQ)}"
                            self._active_operations.add(op_id)
                            try:
                                async with self._config_update_lock:
                                    update_res = (
                                        self.hass.config_entries.async_update_entry(
                                            self.config_entry, data=current_data
                                        )
                                    )
                                    if asyncio.iscoroutine(update_res):
                                        await update_res
                            finally:
                                self._active_operations.discard(op_id)
                        self.credentials_confirmed()

                        self.set_token_expiry(new_token_data["expiredtime"])
                        _LOGGER.info("令牌刷新成功。")

                    except LifeSmartAuthError as e:
                        _LOGGER.error("自动刷新令牌失败: %s。将在1小时后重试。", e)
                        if is_credential_error(e):
                            self.config_entry.async_start_reauth(self.hass)
                else:
                    _LOGGER.debug(
                        "令牌有效期充足 (剩余 %.1f 小时)。",
                        time_to_expiry / 3600,
                    )

                await asyncio.sleep(check_interval_seconds)

            except asyncio.CancelledError:
                _LOGGER.info("令牌刷新任务已被取消。")
                break
            except Exception as e:
                _LOGGER.error("令牌刷新处理器发生异常: %s。", e)
                await asyncio.sleep(check_interval_seconds)

    async def stop(self):
        """停止 WebSocket 连接和管理任务。"""
        _LOGGER.info("正在停止 LifeSmart WebSocket 状态管理器...")
        self._should_stop = True

        close_timeout = WS_TIMEOUT_NORMAL_NETWORK["close"]
        heartbeat_timeout = WS_TIMEOUT_NORMAL_NETWORK["heartbeat"]

        # 1. 安全关闭 WebSocket 连接，改进资源清理
        if self._ws and not self._ws.closed:
            try:
                # 发送关闭帧并等待对端关闭
                await asyncio.wait_for(self._ws.close(code=1000), timeout=close_timeout)
                _LOGGER.debug("WebSocket连接已正常关闭")
            except asyncio.TimeoutError:
                _LOGGER.warning("WebSocket关闭超时，进行强制清理")
            except Exception as e:
                _LOGGER.error("WebSocket关闭异常: %s", e)
            finally:
                # 清理引用但不直接设置为None（避免内存泄漏）
                self._ws = None

        # 2. 取消所有任务并等待结束；超时未结束的任务放在 pending 中返回
        tasks = [
            t
            for t in (self._ws_task, self._token_task)
            if t is not None and not t.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=heartbeat_timeout)
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    _LOGGER.warning("任务异常结束: %s", task.exception())
            if pending:
                _LOGGER.warning("任务取消超时，仍有 %d 个任务未完成", len(pending))

        _LOGGER.info("LifeSmart 状态管理器已完全停止。")

    def _get_max_reconnect_attempts(self) -> int:
        """获取最大重连次数。"""
        return WS_RECONNECT_CONFIG["max_attempts_normal"]

    def _get_heartbeat_interval(self) -> int:
        """获取心跳间隔。"""
        return WS_HEARTBEAT_CONFIG["normal_network"]
