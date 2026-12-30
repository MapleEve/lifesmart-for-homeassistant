"""LifeSmart 本地 Web API 模块，由 @MapleEve 初始创建和维护。

页码出处：
- 主文档《智慧中心本地 web 服务接口》：请求与应答格式 p4-6、错误码 p7、EpAdd
  p11-13、EpRemove p14-15、EpGetAll p15-16、EpGet p17-18、EpGetDD p18-19、EpSet
  p19-20、EpsSet p22-23、EpBatchSet p23-26、EpSearchSmart p29-31、EpAddSmart
  p31-32、EpGetAgtState p32-33、EpGetAttrs p35-37、状态推送 p60-75；
- AIAPI / FavAPI / 超级碗分册实现见 ``local_web_automation.py``；
- DEFED / DEFED_Keypad / RF4CEAPI / 门锁 / ZigBeeAPI 分册实现见
  ``local_web_security.py``。

网关标识转换规则：
- 所有发往本网关的请求均先经 ``self._real_gateway(agt)`` 校验防跨网关误操作；
  写入网关载荷中的 ``agt``（含 EpsSet、CreateAI、ModifyAI、FavAddOne、FavSetOne
  内嵌条目的 ``agt``）一律剥离 ``LOCAL_WEB_GATEWAY_SUFFIX``；
- 返回结果中的网关 ``agt``（含 EpGetAll、EpGet、DfGetAreas、DfGetArea、
  GetAllAIs、GetAI、FavGetAll、FavGetOne 内嵌条目的 ``agt``）统一经
  ``self._public_gateway(...)`` 转为本通道公开标识。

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
from ..exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
    LifeSmartConnectionError,
    LifeSmartResponseError,
)
from ..log_redaction import get_logger
from ..reconnect import calculate_reconnect_delay
from ..validation import (
    blank_str_to_none,
    is_non_empty_str,
    is_strict_int,
    normalize_attr_metas,
    normalize_optional_json_object,
    parse_json_object,
)
from .jl_codec import (
    PKG_AUTH,
    PKG_AUTH_REPLY,
    PKG_HEARTBEAT,
    PKG_NOTIFY,
    JLDecoder,
    encode_frame,
)
from .local_web_automation import LocalWebAutomationMixin
from .local_web_security import LocalWebSecurityMixin

_LOGGER = get_logger(__name__)

# 用户没有授权、授权已经过期（PDF p7）
_CREDENTIAL_CODES = frozenset({10005, 10006})
# 推送重连退避的起始秒数，与 WebSocket 状态管理器的 normal 档一致
_RECONNECT_BASE = 5

_Callback = Callable[[dict[str, Any]], Awaitable[None]] | None


def _check_code(body: dict[str, Any], action: str) -> None:
    """应答的 code 不为 0 时抛异常；不带服务端原文，免得回显出请求里的密码。"""
    code = body.get("code")
    is_int_code = is_strict_int(code)
    if is_int_code and code == 0:
        return
    display_code = code if is_int_code else "unknown"
    message = f"{action} 失败，错误码 {display_code}"
    if is_int_code and code in _CREDENTIAL_CODES:
        raise LifeSmartAuthError(message, code)
    raise LifeSmartAPIError(message, code if is_int_code else None)


class LifeSmartLocalWebClient(
    LocalWebAutomationMixin,
    LocalWebSecurityMixin,
    LifeSmartClientBase,
):
    """经智慧中心本地 web 接口取数、下发命令并接收推送。

    网关给出的标识可能与云端逐字相同，直接使用会让两条通道的实体与设备标识相撞。
    所以对外的网关标识一律加上本通道的后缀，下发命令与收推送时在这里换回、换上。
    """

    _send_remotes_keys_requires_brand: bool = False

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
            # 用显式传输异常子类区分连接失败与应答格式错，并剥离底层异常链防凭据泄露
            raise LifeSmartConnectionError(
                f"{method} 请求失败: {type(err).__name__}"
            ) from None
        try:
            reply = json.loads(text)
        except ValueError:
            reply = None
        if not isinstance(reply, dict):
            raise LifeSmartResponseError(f"{method} 的应答不是 JSON 对象")
        _check_code(reply, method)
        return reply.get("message")

    async def _async_get_all_devices(
        self, timeout=HTTP_TIMEOUT
    ) -> list[dict[str, Any]]:
        """EpGetAll（PDF p15-16）；记录的字段原样保留，只改网关标识。"""
        message = await self._request("EpGetAll", timeout=timeout)
        if not isinstance(message, list):
            raise LifeSmartResponseError("EpGetAll 的应答里没有设备表")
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

    @staticmethod
    def _dump_json(value: Any) -> str:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def _parse_json_object(cls, value: Mapping[str, Any] | str) -> dict[str, Any]:
        return parse_json_object(value)

    @classmethod
    def _normalize_optional_json_object(
        cls, value: Mapping[str, Any] | str | None
    ) -> str | None:
        normalized = normalize_optional_json_object(value, allow_empty=True)
        if normalized is None:
            return None
        if isinstance(normalized, str):
            return normalized
        return cls._dump_json(normalized)

    @classmethod
    def _normalize_optional_ext_loc(
        cls, value: Mapping[str, Any] | str | None
    ) -> str | None:
        """归一化可选 ext_loc：None、空白、空字典 {} 与空 JSON 对象串 '{}' 均返回 None。"""
        if value is None:
            return None
        if isinstance(value, str):
            if blank_str_to_none(value) is None:
                return None
            try:
                normalized = normalize_optional_json_object(value, allow_empty=False)
            except ValueError:
                return value
            return normalized if isinstance(normalized, str) else None
        if isinstance(value, Mapping):
            normalized = normalize_optional_json_object(value, allow_empty=False)
            return cls._dump_json(normalized) if normalized is not None else None
        raise ValueError("ext_loc 必须是字典或字符串")

    # ZigBee（cls="ZG"）与 RF4CE（cls="RC"）配对/移除均需按 period 放宽 HTTP 超时
    _LONG_OPTARG_CLASSES = frozenset({"ZG", "RC"})

    @classmethod
    def _optarg_timeout(
        cls,
        optarg: Mapping[str, Any] | str | None,
        default_zg_period: float = 60.0,
        max_zg_period: float = 254.0,
    ) -> float:
        """计算 EpAdd/EpRemove 请求超时：ZigBee(ZG) 与 RF4CE(RC) 按 period+15s 放宽。"""
        if optarg is None or (isinstance(optarg, str) and not optarg.strip()):
            return HTTP_TIMEOUT
        try:
            parsed = cls._parse_json_object(optarg)
        except ValueError:
            return HTTP_TIMEOUT
        dev_cls = parsed.get("cls")
        if (
            not isinstance(dev_cls, str)
            or dev_cls.strip().upper() not in cls._LONG_OPTARG_CLASSES
        ):
            return HTTP_TIMEOUT
        period_val: float | None = None
        exarg = parsed.get("exarg")
        if isinstance(exarg, Mapping):
            raw_period = exarg.get("period")
            if (
                isinstance(raw_period, (int, float))
                and not isinstance(raw_period, bool)
                and math.isfinite(raw_period)
                and raw_period > 0
            ):
                period_val = min(float(raw_period), float(max_zg_period))
        effective_period = (
            period_val if period_val is not None else float(default_zg_period)
        )
        return max(float(HTTP_TIMEOUT), effective_period + 15.0)

    @staticmethod
    def _parse_sensitive_json_object(value: Mapping[str, Any] | str) -> dict[str, Any]:
        """解析含敏感凭据的 JSON 对象参数；报错绝不回显原文且剥离 __cause__。"""
        if isinstance(value, Mapping):
            return dict(value)
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                raise ValueError("参数不是合法 JSON 对象字符串") from None
            if isinstance(parsed, dict):
                return parsed
        raise ValueError("参数必须是字典或合法 JSON 对象字符串") from None

    @staticmethod
    def _validate_non_empty_str(value: Any, name: str) -> str:
        if not is_non_empty_str(value):
            raise ValueError(f"{name} 必须为非空字符串") from None
        return value

    @staticmethod
    def _validate_int_range(
        value: Any, name: str, min_value: int, max_value: int | None = None
    ) -> int:
        if type(value) is not int or value < min_value:
            raise ValueError(f"{name} 超出允许整数范围") from None
        if max_value is not None and value > max_value:
            raise ValueError(f"{name} 超出允许整数范围") from None
        return value

    @staticmethod
    def _validate_digits_secret(
        value: Any, name: str, min_len: int, max_len: int
    ) -> str:
        """校验数字密码字符串；报错绝不回显密码明文。"""
        if (
            not isinstance(value, str)
            or not value.isascii()
            or not value.isdigit()
            or not min_len <= len(value) <= max_len
        ):
            raise ValueError(
                f"{name} 必须为 {min_len}-{max_len} 位数字字符串"
            ) from None
        return value

    @staticmethod
    def _validate_byte_list_secret(
        value: Any,
        name: str,
        *,
        allow_empty: bool = False,
        exact_len: int | None = None,
    ) -> list[int]:
        """校验敏感字节数组（0-255）；报错绝不回显原始值。"""
        if isinstance(value, (str, bytes, bytearray)) or not isinstance(
            value, Sequence
        ):
            raise ValueError(f"{name} 必须为 0-255 字节整数列表") from None
        items = list(value)
        if not allow_empty and not items:
            raise ValueError(f"{name} 不能为空") from None
        if exact_len is not None and len(items) != exact_len:
            raise ValueError(f"{name} 长度必须为 {exact_len} 字节") from None
        for item in items:
            if type(item) is not int or not 0 <= item <= 255:
                raise ValueError(f"{name} 必须为 0-255 字节整数列表") from None
        return items

    @staticmethod
    def _validate_area_devices(
        devices: Sequence[Mapping[str, Any]] | str,
    ) -> list[dict[str, str]]:
        """解析并校验 DEFED 防区设备列表（[{me}, {me, idx}, ...]）。"""
        if isinstance(devices, str):
            try:
                parsed = json.loads(devices)
            except ValueError as err:
                raise ValueError(f"devices 不是合法 JSON 数组: {err}") from err
            if not isinstance(parsed, list):
                raise ValueError("devices JSON 字符串必须解码为数组")
            raw_list = parsed
        elif isinstance(devices, Sequence) and not isinstance(
            devices, (str, bytes, bytearray)
        ):
            raw_list = list(devices)
        else:
            raise ValueError("devices 必须是设备字典列表或 JSON 数组字符串")
        normalized: list[dict[str, str]] = []
        for item in raw_list:
            if not isinstance(item, Mapping):
                raise ValueError("devices 每项必须是包含 me 的字典")
            me = item.get(DEVICE_ID_KEY)
            if not isinstance(me, str) or not me.strip():
                raise ValueError("devices 每项必须提供非空字符串 me")
            entry: dict[str, str] = {DEVICE_ID_KEY: me}
            if SUBDEVICE_INDEX_KEY in item and item[SUBDEVICE_INDEX_KEY] is not None:
                idx = item[SUBDEVICE_INDEX_KEY]
                if not isinstance(idx, str) or not idx.strip():
                    raise ValueError("devices 项中的 idx 必须为非空字符串")
                entry[SUBDEVICE_INDEX_KEY] = idx
            normalized.append(entry)
        return normalized

    @staticmethod
    def _strip_none_values(data: Mapping[str, Any]) -> dict[str, Any]:
        """剔除值为 None 的可选子键，避免序列化出 null。"""
        return {key: val for key, val in data.items() if val is not None}

    @classmethod
    def _rewrite_nested_gateways(
        cls, node: Any, transform: Callable[[str], str]
    ) -> Any:
        """递归复制所有 Mapping/list/tuple，并将任意层级非空字符串 agt 字段经 transform 转换。"""
        if isinstance(node, Mapping):
            copied: dict[Any, Any] = {}
            for key, value in node.items():
                if key == HUB_ID_KEY and isinstance(value, str) and value.strip():
                    copied[key] = transform(value)
                else:
                    copied[key] = cls._rewrite_nested_gateways(value, transform)
            return copied
        if isinstance(node, (list, tuple)):
            return [cls._rewrite_nested_gateways(item, transform) for item in node]
        return node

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

    # ------------------------------------------------------------ 设备查询与管理

    async def _async_get_device(self, agt: str, me: str) -> dict[str, Any]:
        """EpGet（主文档 PDF p17-18）：按 me 查询单个设备，仅重写网关公开标识。"""
        self._real_gateway(agt)
        message = await self._request("EpGet", {DEVICE_ID_KEY: me})
        device: dict[str, Any] | None = None
        if isinstance(message, list) and message and isinstance(message[0], dict):
            device = message[0]
        elif isinstance(message, dict):
            device = message
        if device is None:
            return {}
        if device.get(HUB_ID_KEY):
            return {
                **device,
                HUB_ID_KEY: self._public_gateway(device[HUB_ID_KEY]),
            }
        return dict(device)

    async def _async_get_device_dd(
        self, agt: str, me: str, idx: int | str | None = None
    ) -> list[dict[str, Any]]:
        """EpGetDD（主文档 PDF p18-19）：直接向子设备查询 IO 状态。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {DEVICE_ID_KEY: me}
        if idx is not None:
            params[SUBDEVICE_INDEX_KEY] = idx
        message = await self._request("EpGetDD", params)
        if not isinstance(message, list):
            return []
        return [dict(item) for item in message if isinstance(item, Mapping)]

    async def _async_batch_set(
        self,
        agt: str,
        io_items: Sequence[Mapping[str, Any]] | str,
        *,
        speed: int | None = None,
        retry: int | None = None,
        check_io_stat: int | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]:
        """EpBatchSet（主文档 PDF p23-26）：本地不传 agt，ioItems 为 JSON 数组串。"""
        self._real_gateway(agt)
        serialized = (
            io_items
            if isinstance(io_items, str)
            else self._dump_json([dict(item) for item in io_items])
        )
        params: dict[str, Any] = {"ioItems": serialized}
        if speed is not None:
            params["speed"] = speed
        if retry is not None:
            params["retry"] = retry
        if check_io_stat is not None:
            params["checkIoStat"] = check_io_stat
        if uid is not None:
            params["uid"] = uid
        message = await self._request("EpBatchSet", params)
        return message if isinstance(message, dict) else {}

    async def _async_add_device(
        self, agt: str, optarg: Mapping[str, Any] | str | None = None
    ) -> dict[str, Any]:
        """EpAdd（主文档 PDF p11-13）：本地 params 不带 agt，可选 optarg 序列化串。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {}
        normalized = self._normalize_optional_json_object(optarg)
        if normalized is not None:
            params["optarg"] = normalized
        message = await self._request(
            "EpAdd",
            params,
            timeout=self._optarg_timeout(
                optarg, default_zg_period=60, max_zg_period=254
            ),
        )
        return message if isinstance(message, dict) else {}

    async def _async_remove_device(
        self,
        agt: str,
        me: str,
        optarg: Mapping[str, Any] | str | None = None,
    ) -> int:
        """EpRemove（主文档 PDF p14-15）：删除子设备，兼容可选 optarg。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {DEVICE_ID_KEY: me}
        normalized = self._normalize_optional_json_object(optarg)
        if normalized is not None:
            params["optarg"] = normalized
        await self._request(
            "EpRemove",
            params,
            timeout=self._optarg_timeout(
                optarg, default_zg_period=30, max_zg_period=60
            ),
        )
        return 0

    async def _async_search_smart(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """EpSearchSmart（主文档 PDF p29-31）：搜索附近 Wi-Fi 智慧设备。"""
        self._real_gateway(agt)
        message = await self._request("EpSearchSmart", {"mode": mode})
        return message if isinstance(message, list) else []

    async def _async_add_smart(
        self,
        agt: str,
        lsid: str,
        ip: str,
        name: str,
        *,
        user: str | None = None,
        pwd: str | None = None,
    ) -> str:
        """EpAddSmart（主文档 PDF p31-32）：添加附近智慧设备，支持可选 user/pwd。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {"lsid": lsid, "ip": ip, "name": name}
        if user is not None:
            params["user"] = user
        if pwd is not None:
            params["pwd"] = pwd
        message = await self._request("EpAddSmart", params)
        return str(message) if message is not None else ""

    async def _async_get_agt_state(self, agt: str) -> dict[str, Any]:
        """EpGetAgtState（主文档 PDF p32-33）：查询本智慧中心状态与固件版本。"""
        self._real_gateway(agt)
        message = await self._request("EpGetAgtState", {})
        return message if isinstance(message, dict) else {}

    async def _async_get_device_attrs(
        self,
        agt: str,
        me: str,
        attr_names: Sequence[str] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any]:
        """EpGetAttrs（主文档 p35-37；云平台 v1.40 p73-75）：获取设备扩展属性。"""
        self._real_gateway(agt)
        if isinstance(attr_names, str):
            try:
                parsed = json.loads(attr_names)
            except ValueError:
                parsed = None
            serialized = (
                attr_names
                if isinstance(parsed, list)
                else self._dump_json([attr_names])
            )
        else:
            serialized = self._dump_json(list(attr_names))
        params: dict[str, Any] = {DEVICE_ID_KEY: me, "attrNames": serialized}
        normalized_metas = normalize_attr_metas(attr_metas)
        if normalized_metas is not None:
            params["attrMetas"] = self._dump_json(normalized_metas)
        message = await self._request("EpGetAttrs", params)
        return message if isinstance(message, dict) else {}

    # ------------------------------------------------------------------ 场景

    async def _async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """GetAllAIs（AIAPI p17-18）里本网关的场景。"""
        real = self._real_gateway(agt)
        message = await self._request("GetAllAIs", {})
        if not isinstance(message, list):
            raise LifeSmartResponseError("GetAllAIs 的应答里没有 AI 列表")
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
                calculate_reconnect_delay(self._attempt, _RECONNECT_BASE)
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
