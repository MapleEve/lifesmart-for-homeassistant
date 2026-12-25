"""LifeSmart 本地 Web API 模块，由 @MapleEve 初始创建和维护。

页码出处：
- 主文档《智慧中心本地 web 服务接口》：请求与应答格式 p4-6、错误码 p7、EpGetAll
  p15-16、EpSet p19-20、EpsSet p22-23、状态推送 p60-75；
- 超级碗分册：GetRemoteList p3-4、SendKeys p6-7；
- AIAPI 分册：GetAllAIs p17-18、ControlAI p24-25；
- DEFED 分册：DfGetAreas p17-19、DfSwitchAreaMode p24。

待真机确认：账号或密码错误时返回哪个错误码（这里按 10005、10006）；推送认证应答的
正文（这里认 ``code`` 为 0，或没有 ``code`` 时 ``message`` 为 success）；收到事件
后是否要回 NOTIFY-REPLY（这里不回）；EpGetAll 是否只返回本网关的设备。
"""

from __future__ import annotations

import asyncio
import itertools
import json
import math
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from aiohttp import ClientError, ClientTimeout
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..client_base import LifeSmartClientBase
from ..const import (
    DEVICE_ID_KEY,
    DOMAIN,
    HTTP_TIMEOUT,
    HUB_ID_KEY,
    LOCAL_WEB_GATEWAY_SUFFIX,
    LOCAL_WEB_HEARTBEAT_INTERVAL,
    LOCAL_WEB_PUSH_PORT,
    SUBDEVICE_INDEX_KEY,
    TCP_CONNECT_TIMEOUT,
    TCP_READ_TIMEOUT,
)
from ..exceptions import LifeSmartAPIError, LifeSmartAuthError
from ..log_redaction import get_logger
from ..network_quality_detector import calculate_reconnect_delay
from .jl_codec import (
    PKG_AUTH,
    PKG_AUTH_REPLY,
    PKG_HEARTBEAT,
    PKG_NOTIFY,
    JLDecoder,
    encode_frame,
)

_LOGGER = get_logger(__name__)

# 用户没有授权、授权已经过期（PDF p7）
_CREDENTIAL_CODES = frozenset({10005, 10006})
# 推送重连退避的起始秒数，与 WebSocket 状态管理器的 normal 档一致
_RECONNECT_BASE = 5

_Callback = Callable[[dict[str, Any]], Awaitable[None]] | None


def _check_code(body: dict[str, Any], action: str) -> None:
    """应答的 code 不为 0 时抛异常；不带服务端原文，免得回显出请求里的密码。"""
    code = body.get("code")
    if code == 0:
        return
    message = f"{action} 失败，错误码 {code}"
    if code in _CREDENTIAL_CODES:
        raise LifeSmartAuthError(message, code)
    raise LifeSmartAPIError(message, code if isinstance(code, int) else None)


class LifeSmartLocalWebClient(LifeSmartClientBase):
    """经智慧中心本地 web 接口取数、下发命令并接收推送。

    网关给出的标识可能与云端逐字相同，直接使用会让两条通道的实体与设备标识相撞。
    所以对外的网关标识一律加上本通道的后缀，下发命令与收推送时在这里换回、换上。
    """

    def __init__(self, hass, host: str, port: int, username: str, password: str):
        self.hass = hass
        self.host = host
        self.port = port
        self._username = username
        self._password = password
        self._request_ids = itertools.count(1)
        # 最近一次设备表里的网关（真实标识）；None 表示还没有取到过
        self._gateways: set[str] | None = None

        self._disconnected = False
        self._push_task: asyncio.Task | None = None
        self._push_up = False
        # 推送已中断且记过日志；恢复时补一次全量
        self._push_lost = False
        # 连续失败次数与是否已告警；连接稳定后才清零
        self._attempt = 0
        self._warned = False

    # ------------------------------------------------------------------ HTTP

    async def _request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = HTTP_TIMEOUT,
    ) -> Any:
        """调用一个接口，返回应答的 message（PDF p4-6）。

        Raises:
            LifeSmartAuthError: 凭据失败
            LifeSmartAPIError: 传输失败、应答无法解析或其他错误码
        """
        body = {
            "user": self._username,
            "password": self._password,
            "id": next(self._request_ids),
            "method": method,
        }
        if params is not None:
            body["params"] = params
        try:
            async with async_get_clientsession(self.hass).post(
                f"http://{self.host}:{self.port}/mgaweb/api.{method}",
                json=body,
                timeout=ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                text = await response.text(errors="replace")
        except (ClientError, TimeoutError, OSError) as err:
            raise LifeSmartAPIError(f"{method} 请求失败: {type(err).__name__}") from err
        try:
            reply = json.loads(text)
        except ValueError:
            reply = None
        if not isinstance(reply, dict):
            raise LifeSmartAPIError(f"{method} 的应答不是 JSON 对象")
        _check_code(reply, method)
        return reply.get("message")

    async def _async_get_all_devices(
        self, timeout=HTTP_TIMEOUT
    ) -> list[dict[str, Any]]:
        """EpGetAll（PDF p15-16）；记录的字段原样保留，只改网关标识。"""
        message = await self._request("EpGetAll", timeout=timeout)
        if not isinstance(message, list):
            raise LifeSmartAPIError("EpGetAll 的应答里没有设备表")
        devices = [
            device
            for device in message
            if isinstance(device, dict)
            and device.get(HUB_ID_KEY)
            and device.get(DEVICE_ID_KEY)
        ]
        self._gateways = {str(device[HUB_ID_KEY]) for device in devices}
        return [
            {**device, HUB_ID_KEY: self._public_gateway(device[HUB_ID_KEY])}
            for device in devices
        ]

    # ---------------------------------------------------------------- 网关标识

    @staticmethod
    def _public_gateway(agt: Any) -> str:
        return f"{agt}{LOCAL_WEB_GATEWAY_SUFFIX}"

    def _real_gateway(self, agt: str) -> str:
        """换回网关的真实标识；不是本网关时拒绝。

        EpSet 等接口的请求里不带网关号，不拦下的话，发给别的网关的命令会落到本网关
        同号的设备上。
        """
        real = str(agt).removesuffix(LOCAL_WEB_GATEWAY_SUFFIX)
        if self._gateways is not None and real not in self._gateways:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="foreign_hub_device",
                translation_placeholders={"agt": str(agt)},
            )
        return real

    # ------------------------------------------------------------------ 命令

    async def _async_send_single_command(
        self,
        agt: str,
        me: str,
        idx: str,
        command_type: int,
        val: Any,
        *,
        non_volatile: bool = False,
    ) -> int:
        """EpSet（PDF p19-20）。"""
        self._real_gateway(agt)
        params = {
            DEVICE_ID_KEY: me,
            SUBDEVICE_INDEX_KEY: idx,
            "type": command_type,
            "val": val,
        }
        if non_volatile:
            params["nonVolatile"] = 1
        await self._request("EpSet", params)
        return 0

    async def _async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """EpsSet（PDF p22-23）：args 是 JSON 字符串，agt、me 写在每一项里。"""
        real = self._real_gateway(agt)
        args = [{HUB_ID_KEY: real, DEVICE_ID_KEY: me, **io} for io in io_list]
        await self._request("EpsSet", {"args": json.dumps(args)})
        return 0

    # ------------------------------------------------------------------ 场景

    async def _async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """GetAllAIs（AIAPI p17-18）里本网关的场景。"""
        real = self._real_gateway(agt)
        message = await self._request("GetAllAIs", {})
        if not isinstance(message, list):
            raise LifeSmartAPIError("GetAllAIs 的应答里没有 AI 列表")
        return [
            {**item, HUB_ID_KEY: self._public_gateway(real)}
            for item in message
            if isinstance(item, dict)
            and item.get("cls") == "scene"
            and item.get(HUB_ID_KEY) == real
        ]

    async def _async_set_scene(self, agt: str, scene_id: str) -> int:
        """ControlAI 运行一次，不等场景执行完（nonResp，AIAPI p24-25）。"""
        self._real_gateway(agt)
        await self._request(
            "ControlAI",
            {
                "id": scene_id,
                "control": json.dumps({"command": "runOnce"}),
                "nonResp": 1,
            },
        )
        return 0

    # ------------------------------------------------------------------ 安防

    async def _async_get_area_list(self) -> list[dict[str, Any]]:
        """DfGetAreas（DEFED 分册 p17-19）；记录原样保留，只改网关标识。"""
        message = await self._request("DfGetAreas", {"detailed": 1})
        if not isinstance(message, list):
            raise LifeSmartAPIError("DfGetAreas 的应答里没有防区表")
        return [
            {**area, HUB_ID_KEY: self._public_gateway(area[HUB_ID_KEY])}
            for area in message
            if isinstance(area, dict) and area.get(HUB_ID_KEY) and area.get("id")
        ]

    async def _async_switch_area_mode(
        self, agt: str, area_type: str, area_id: str, mode: str
    ) -> int:
        """DfSwitchAreaMode（DEFED 分册 p24）。

        主防区带 includeSubs:1，同 p24 的主防区范例；子防区不带，即缺省 0。
        """
        self._real_gateway(agt)
        params = {"ty": area_type, "id": area_id, "mode": mode}
        if area_type == "main":
            params["includeSubs"] = 1
        await self._request("DfSwitchAreaMode", params)
        return 0

    # ------------------------------------------------------------------ 红外

    async def _async_send_ir_key(
        self,
        agt: str,
        me: str,
        category: str,
        brand: str,
        keys: str | list[str],
        ai: str = "",
        idx: str = "",
    ) -> int:
        """SendKeys（超级碗分册 p6-7）：只认已建好的遥控器 ai，不用 brand。"""
        if not ai:
            if not idx:
                raise ValueError("ai和idx参数必须提供其中一个")
            # 本地接口没有按码库索引发码的方式
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="capability_unsupported",
                translation_placeholders={"capability": "ir_library_index"},
            )
        self._real_gateway(agt)
        if isinstance(keys, str):
            try:
                parsed = json.loads(keys)
            except ValueError:
                parsed = None
            keys = parsed if isinstance(parsed, list) else [keys]
        await self._request(
            "SendKeys",
            {
                DEVICE_ID_KEY: me,
                "category": category,
                "ai": ai,
                "keys": json.dumps(keys),
            },
        )
        return 0

    async def _async_ir_control(self, device_id: str, options: dict) -> int:
        """本地接口没有 SendACKeys，不能下发空调整套状态。"""
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="capability_unsupported",
            translation_placeholders={"capability": "ir_control"},
        )

    async def _async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """GetRemoteList（超级碗分册 p3-4）。"""
        self._real_gateway(agt)
        message = await self._request("GetRemoteList", {})
        return message if isinstance(message, dict) else {}

    # -------------------------------------------------------------- ZigBee 控制

    # 本地 Web ZigBeeAPI PDF v1.0 p9-42 允许的用户态动作白名单（不含 SetCommand；
    # 严禁放行 report.md §7.2 运维/诊断/危险指令）。
    _ZIGBEE_ALLOWED_ACTS = frozenset(
        {
            "ExecuteDoorLockCommand",
            "CancelCommand",
            "RefreshNodeInfo",
        }
    )

    async def _async_zigbee_ctl(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | None = None,
    ) -> Any:
        """受白名单保护的本地 Web ZigBeeCtl 内部调度（ZigBeeAPI 分册 p9-11）。"""
        if act not in self._ZIGBEE_ALLOWED_ACTS:
            raise ValueError(f"不允许的本地 ZigBeeCtl 动作: {act!r}")
        self._real_gateway(agt)
        params: dict[str, Any] = {"act": act}
        if actargs is not None:
            params["actargs"] = json.dumps(
                dict(actargs), separators=(",", ":"), ensure_ascii=False
            )
        return await self._request("ZigBeeCtl", params)

    async def _async_zigbee_door_lock_command(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
        zcl: int,
        endpoint: int,
        command: int,
        command_data: Sequence[int] = (),
    ) -> dict[str, Any]:
        """ExecuteDoorLockCommand（本地 ZigBeeAPI 分册 p17-21、p34-42）。"""
        actargs: dict[str, Any] = {
            **self._build_zigbee_target_args(me, idx),
            "zcl": self._validate_zigbee_uint(zcl, "zcl", 0xFFFF),
            "endpoint": self._validate_zigbee_uint(endpoint, "endpoint", 0xFF),
            "command": self._validate_zigbee_uint(command, "command", 0xFFFF),
            "command_data": self._validate_zigbee_byte_sequence(
                command_data, allow_empty=True
            ),
        }
        message = await self._async_zigbee_ctl(agt, "ExecuteDoorLockCommand", actargs)
        return message if isinstance(message, dict) else {}

    async def _async_zigbee_cancel_command(self, agt: str) -> int:
        """CancelCommand（本地 ZigBeeAPI 分册 p14）。"""
        await self._async_zigbee_ctl(agt, "CancelCommand")
        return 0

    async def _async_zigbee_refresh_node_info(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
    ) -> int:
        """RefreshNodeInfo（本地 ZigBeeAPI 分册 p17）。"""
        actargs = self._build_zigbee_target_args(me, idx)
        await self._async_zigbee_ctl(agt, "RefreshNodeInfo", actargs)
        return 0

    # ------------------------------------------------------------------ 推送

    @property
    def push_connected(self) -> bool:
        return self._push_up

    def disconnect(self) -> None:
        self._disconnected = True
        if self._push_task and not self._push_task.done():
            self._push_task.cancel()

    async def async_connect(self, callback: _Callback) -> None:
        """维持推送连接，断开后退避重连。

        推送中断不影响取数，所以不发 disconnected。消息见基类；另有
        ``{"type": "resync"}``：推送中断后恢复，需要补一次全量。
        """
        self._push_task = asyncio.current_task()
        while not self._disconnected:
            try:
                await self._async_push_session(callback)
            except LifeSmartAuthError as err:
                # 首次取到设备表之前的凭据错误由加载流程上报
                if self._gateways is not None:
                    _LOGGER.error("本地 web 推送登录被拒，不再重连: %s", err)
                    await self._notify(callback, {"type": "login_rejected"})
                    return
                reason = str(err)
            except (LifeSmartAPIError, OSError) as err:
                reason = str(err) or type(err).__name__
            except Exception as err:
                _LOGGER.debug("本地 web 推送异常", exc_info=True)
                reason = type(err).__name__
            self._attempt += 1
            log = _LOGGER.debug if self._warned else _LOGGER.warning
            self._warned = True
            log("本地 web 推送中断，设备状态改由定时刷新更新，将继续重连: %s", reason)
            self._push_lost = True
            await asyncio.sleep(
                calculate_reconnect_delay(self._attempt, _RECONNECT_BASE, "normal")
            )

    async def _async_push_session(self, callback: _Callback) -> None:
        """一次推送连接，只以异常结束。"""
        # 推送服务默认关闭，网关重启后是否保留没有说明，所以每次都先开启（PDF p60-63）
        await self._request("EpConfigAgt", {"act": "notifyTcpCfg"})
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, LOCAL_WEB_PUSH_PORT),
            timeout=TCP_CONNECT_TIMEOUT,
        )
        try:
            # 账号密码认证（PDF p64-65）
            auth = {"uid": self._username, "pwd": self._password}
            writer.write(
                encode_frame(
                    PKG_AUTH,
                    {
                        "req": "Auth",
                        "act": "Login",
                        "args": auth,
                        "id": next(self._request_ids),
                    },
                )
            )
            await writer.drain()
            decoder = JLDecoder()
            loop = asyncio.get_running_loop()
            # 认证与心跳发出后须在时限内收到完整帧。按完整帧而不是字节判断：长度
            # 字段损坏时后续数据都被当成同一帧的正文，只有这样才能发现并重连
            deadline: float = loop.time() + TCP_READ_TIMEOUT
            next_heartbeat = math.inf
            heartbeat_sent = False
            while True:
                now = loop.time()
                if now >= deadline:
                    raise LifeSmartAPIError("推送服务没有应答")
                if now >= next_heartbeat:
                    # 认证后至少每 5 分钟要有一次心跳（PDF p60、p65）
                    writer.write(
                        encode_frame(
                            PKG_HEARTBEAT,
                            {
                                "req": "Heartbeat",
                                "args": {"ts": int(time.time())},
                                "id": next(self._request_ids),
                            },
                        )
                    )
                    await writer.drain()
                    heartbeat_sent = True
                    next_heartbeat = now + LOCAL_WEB_HEARTBEAT_INTERVAL
                    deadline = min(deadline, now + TCP_READ_TIMEOUT)
                try:
                    data = await asyncio.wait_for(
                        reader.read(4096),
                        timeout=min(deadline, next_heartbeat) - now,
                    )
                except TimeoutError:
                    continue
                if not data:
                    raise LifeSmartAPIError("推送连接被网关关闭")
                bad = decoder.bad_frames
                frames = decoder.feed(data)
                if decoder.bad_frames > bad:
                    _LOGGER.debug("丢弃了无法解析的推送帧")
                for pkg_type, body in frames:
                    if heartbeat_sent:
                        # 心跳之后还收得到帧才算稳定；刚认证就断的连接继续退避
                        self._attempt = 0
                        self._warned = False
                    if not self._push_up:
                        if pkg_type != PKG_AUTH_REPLY:
                            continue
                        if "code" in body or body.get("message") != "success":
                            _check_code(body, "推送认证")
                        next_heartbeat = loop.time() + LOCAL_WEB_HEARTBEAT_INTERVAL
                        await self._on_push_up(callback)
                    elif pkg_type == PKG_NOTIFY:
                        await self._dispatch(body, callback)
                    deadline = math.inf
        finally:
            self._push_up = False
            writer.close()

    async def _on_push_up(self, callback: _Callback) -> None:
        self._push_up = True
        if self._push_lost:
            self._push_lost = False
            _LOGGER.info("本地 web 推送已恢复。")
            await self._notify(callback, {"type": "resync"})

    async def _dispatch(self, body: dict[str, Any], callback: _Callback) -> None:
        """把一条事件换成 hub 的消息；事件种类见 PDF p66-75，由 hub 区分。"""
        msg = body.get("msg")
        if body.get("type") != "io" or not isinstance(msg, dict):
            return
        if not msg.get(HUB_ID_KEY):
            return
        msg = {**msg, HUB_ID_KEY: self._public_gateway(msg[HUB_ID_KEY])}
        await self._notify(callback, {"type": "io", "msg": msg})

    @staticmethod
    async def _notify(callback: _Callback, message: dict[str, Any]) -> None:
        if callback is None:
            return
        try:
            await callback(message)
        except Exception:
            # 一条消息处理失败不应让推送停下
            _LOGGER.exception("处理本地 web 推送时出错")
