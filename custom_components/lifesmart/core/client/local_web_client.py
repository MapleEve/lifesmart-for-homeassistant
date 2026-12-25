"""LifeSmart 本地 Web API 模块，由 @MapleEve 初始创建和维护。

页码出处：
- 主文档《智慧中心本地 web 服务接口》：请求与应答格式 p4-6、错误码 p7、EpAdd
  p11-13、EpRemove p14-15、EpGetAll p15-16、EpGet p17-18、EpGetDD p18-19、EpSet
  p19-20、EpsSet p22-23、EpBatchSet p23-26、EpSearchSmart p29-31、EpAddSmart
  p31-32、EpGetAgtState p32-33、EpGetAttrs p35-37、状态推送 p60-75；
- AIAPI 分册：GetAllAIs p17-18、GetAI p18-21、CreateAI p21-22、ModifyAI p22-23、
  DeleteAI p23-24、ControlAI p24-25；
- FavAPI 分册：FavGetAll p4-6、FavGetOne p6-7、FavAddOne p8-9、FavSetOne p10-11、
  FavRemoveOne p11-12；
- 超级碗分册：GetRemoteList p3-4、DelRemote p4-5、SetRemoteName p5-6、SendKeys
  p6-7、GetCustomKeys p7-8、SendRemotesKeys p8-9、SendCodes p9-10、GetRemote
  p11-12、GetACRemoteState p12、GetRemoteFeature p13-16、LearnCode p17、
  AddCustomRemote p18-19、SetRemoteCodes p19-20；
- DEFED 分册：DfGetAreas p17-19、DfGetArea p19-20、DfCreateSubArea p20-21、
  DfDeleteSubArea p21-22、DfModifyArea p22-23、DfSwitchAreaMode p24、
  EpSetAttrs p25-26；
- DEFED_Keypad 分册：DfKeypadQueryUsers p7-9、DfKeypadOperUser p10-12；
- RF4CEAPI 分册：RF4CECtl（仅限 ShutterCmd 开/关/停/常用位与 CancelCommand）p5-9、
  EpAdd/EpRemove RF4CE 扩展超时 p10-12；
- 门锁分册：GetDoorLockUsers p3-5、UnlockDoor p5-6、SetDoorLockTempPwUser p6-9、
  CtlDoorLockV3 p9-14、CtlDoorLockSwifte（不含固件升级）p14-23。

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
    IR_CODE_TYPE_STANDARD,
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
    is_int_code = isinstance(code, int) and not isinstance(code, bool)
    if is_int_code and code == 0:
        return
    display_code = code if is_int_code else "unknown"
    message = f"{action} 失败，错误码 {display_code}"
    if is_int_code and code in _CREDENTIAL_CODES:
        raise LifeSmartAuthError(message, code)
    raise LifeSmartAPIError(message, code if is_int_code else None)


class LifeSmartLocalWebClient(LifeSmartClientBase):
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
            # 保留脱敏后的传输异常类型作为 __cause__：既让上层（如配置流）区分传输失败与
            # 应答格式错误，又避免底层异常文案或回溯携带请求体中的密码或门锁凭据
            raise LifeSmartAPIError(
                f"{method} 请求失败: {type(err).__name__}"
            ) from OSError(type(err).__name__)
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

    @staticmethod
    def _dump_json(value: Any) -> str:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def _parse_json_object(cls, value: Mapping[str, Any] | str) -> dict[str, Any]:
        if isinstance(value, Mapping):
            return dict(value)
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError as err:
                raise ValueError(f"参数不是合法 JSON 对象: {err}") from err
            if isinstance(parsed, dict):
                return parsed
        raise ValueError("参数必须是字典或合法 JSON 对象字符串")

    @classmethod
    def _normalize_optional_json_object(
        cls, value: Mapping[str, Any] | str | None
    ) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            if not value.strip():
                return None
            return value
        return cls._dump_json(dict(value))

    @classmethod
    def _normalize_optional_ext_loc(
        cls, value: Mapping[str, Any] | str | None
    ) -> str | None:
        """归一化可选 ext_loc：None、空白、空字典 {} 与空 JSON 对象串 '{}' 均返回 None。"""
        if value is None:
            return None
        if isinstance(value, Mapping):
            return cls._dump_json(dict(value)) if value else None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                parsed = json.loads(text)
            except ValueError:
                return value
            if isinstance(parsed, dict) and not parsed:
                return None
            return value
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
        if not isinstance(value, str) or not value.strip():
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

    def _serialize_favorite_items(
        self, items: Sequence[Mapping[str, Any]] | str
    ) -> str:
        """解析、校验并转换嵌套 agt 后序列化 Favorite items 为紧凑 JSON 数组字符串。"""
        if isinstance(items, str):
            try:
                parsed = json.loads(items)
            except ValueError as err:
                raise ValueError(f"items 不是合法 JSON 数组: {err}") from err
            if not isinstance(parsed, list):
                raise ValueError("items JSON 字符串必须解码为数组")
            raw_list = parsed
        else:
            raw_list = list(items)
        sanitized = self._rewrite_nested_gateways(raw_list, self._real_gateway)
        return self._dump_json(sanitized)

    @classmethod
    def _serialize_send_codes(cls, raw_codes: Any) -> str:
        """把原始红外码统一转为 SendCodes 要求的 JSON 数组字符串（超级碗 PDF p9-10）。"""
        if isinstance(raw_codes, str):
            text = raw_codes.strip()
            if not text:
                raise ValueError("keys 不能为空")
            if text.startswith(("[", "{")):
                try:
                    parsed = json.loads(text)
                except ValueError as err:
                    raise ValueError(f"keys JSON 字符串解析失败: {err}") from err
                if isinstance(parsed, list):
                    raw_codes = parsed
                else:
                    raise ValueError("keys JSON 字符串必须解码为数组")
            else:
                return cls._dump_json(
                    [{"param": {"data": text, "type": IR_CODE_TYPE_STANDARD}}]
                )
        if isinstance(raw_codes, bytes):
            if not raw_codes:
                raise ValueError("keys 不能为空")
            return cls._dump_json(
                [
                    {
                        "param": {
                            "data": raw_codes.hex().upper(),
                            "type": IR_CODE_TYPE_STANDARD,
                        }
                    }
                ]
            )
        if isinstance(raw_codes, Sequence) and not isinstance(
            raw_codes, (str, bytes, bytearray)
        ):
            items = list(raw_codes)
            if not items:
                raise ValueError("keys 不能为空")
            if all(isinstance(item, Mapping) for item in items):
                normalized: list[dict[str, Any]] = []
                for item in items:
                    if "param" in item:
                        raw_param = item["param"]
                        if isinstance(raw_param, Mapping):
                            param = dict(raw_param)
                            param.setdefault("type", IR_CODE_TYPE_STANDARD)
                            normalized.append({**dict(item), "param": param})
                        else:
                            normalized.append(dict(item))
                    else:
                        param = dict(item)
                        param.setdefault("type", IR_CODE_TYPE_STANDARD)
                        normalized.append({"param": param})
                return cls._dump_json(normalized)
            hex_data = "".join(f"{int(byte):02X}" for byte in items)
            return cls._dump_json(
                [{"param": {"data": hex_data, "type": IR_CODE_TYPE_STANDARD}}]
            )
        raise ValueError("keys 必须是红外码数组、字节串或 JSON 数组字符串")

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
        self, agt: str, me: str, attr_names: Sequence[str] | str
    ) -> dict[str, Any]:
        """EpGetAttrs（主文档 PDF p35-37）：获取设备扩展属性（attrNames 为数组串）。"""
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
        message = await self._request(
            "EpGetAttrs",
            {DEVICE_ID_KEY: me, "attrNames": serialized},
        )
        return message if isinstance(message, dict) else {}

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

    # --------------------------------------------------------------- AI 管理

    async def _async_get_all_ais(self, agt: str) -> list[dict[str, Any]]:
        """GetAllAIs（AIAPI PDF p17-18）：返回全部 AI 配置并转换网关公开标识。"""
        self._real_gateway(agt)
        message = await self._request("GetAllAIs", {})
        if not isinstance(message, list):
            raise LifeSmartAPIError("GetAllAIs 的应答里没有 AI 列表")
        return [
            self._rewrite_nested_gateways(item, self._public_gateway)
            for item in message
            if isinstance(item, Mapping)
        ]

    async def _async_get_ai(
        self, agt: str, ai_id: str, *, lang: str | None = None
    ) -> dict[str, Any]:
        """GetAI（AIAPI PDF p18-21）：获取单个 AI 详细配置。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {"id": ai_id}
        if isinstance(lang, str) and lang.strip():
            params["lang"] = lang
        message = await self._request("GetAI", params)
        if not isinstance(message, Mapping):
            return {}
        return self._rewrite_nested_gateways(message, self._public_gateway)

    async def _async_create_ai(
        self, agt: str, ai: Mapping[str, Any] | str
    ) -> dict[str, Any]:
        """CreateAI（AIAPI PDF p21-22）：创建 AI，递归校验并转换嵌套 agt 后序列化。"""
        self._real_gateway(agt)
        parsed_ai = self._parse_json_object(ai)
        if not parsed_ai:
            raise ValueError("ai 不能为空对象")
        ai_obj = self._rewrite_nested_gateways(parsed_ai, self._real_gateway)
        message = await self._request("CreateAI", {"ai": self._dump_json(ai_obj)})
        return message if isinstance(message, dict) else {}

    async def _async_modify_ai(
        self,
        agt: str,
        ai_id: str,
        *,
        name: str | None = None,
        ext_loc: Mapping[str, Any] | str | None = None,
        config: Mapping[str, Any] | str | None = None,
    ) -> int:
        """ModifyAI（AIAPI PDF p22-23）：修改 AI 名称、ext_loc 或 config。"""
        self._real_gateway(agt)
        normalized_name = name if isinstance(name, str) and name.strip() else None
        normalized_ext_loc = self._normalize_optional_ext_loc(ext_loc)
        normalized_config: str | None = None
        if config is not None and not (isinstance(config, str) and not config.strip()):
            parsed_config = self._parse_json_object(config)
            if parsed_config:
                config_obj = self._rewrite_nested_gateways(
                    parsed_config, self._real_gateway
                )
                normalized_config = self._dump_json(config_obj)
        if (
            normalized_name is None
            and normalized_ext_loc is None
            and normalized_config is None
        ):
            raise ValueError("必须提供 name、ext_loc 或 config 至少一个参数")
        params: dict[str, Any] = {"id": ai_id}
        if normalized_name is not None:
            params["name"] = normalized_name
        if normalized_ext_loc is not None:
            params["ext_loc"] = normalized_ext_loc
        if normalized_config is not None:
            params["config"] = normalized_config
        await self._request("ModifyAI", params)
        return 0

    async def _async_delete_ai(self, agt: str, ai_id: str) -> int:
        """DeleteAI（AIAPI PDF p23-24）：删除指定 AI。"""
        self._real_gateway(agt)
        await self._request("DeleteAI", {"id": ai_id})
        return 0

    async def _async_control_ai(
        self,
        agt: str,
        ai_id: str,
        control: Mapping[str, Any] | str,
        *,
        non_resp: bool = False,
    ) -> int:
        """ControlAI（AIAPI PDF p24-25）：向 AI 下发 pause/resume/runOnce/turn 指令。"""
        self._real_gateway(agt)
        control_obj = self._parse_json_object(control)
        params: dict[str, Any] = {
            "id": ai_id,
            "control": self._dump_json(control_obj),
        }
        if non_resp:
            params["nonResp"] = 1
        await self._request("ControlAI", params)
        return 0

    # ------------------------------------------------------------- 收藏 FavAPI

    async def _async_get_all_favorites(
        self, agt: str, degree: int = 2
    ) -> dict[str, Any]:
        """FavGetAll（FavAPI PDF p4-6）：获取所有 Favorite 配置并转换条目 agt。"""
        self._real_gateway(agt)
        message = await self._request("FavGetAll", {"degree": degree})
        if not isinstance(message, Mapping):
            return {}
        return self._rewrite_nested_gateways(message, self._public_gateway)

    async def _async_get_favorite(
        self, agt: str, fav_id: str
    ) -> dict[str, Any]:
        """FavGetOne（FavAPI PDF p6-7）：获取单个 Favorite 配置并转换条目 agt。"""
        self._real_gateway(agt)
        message = await self._request("FavGetOne", {"favId": fav_id})
        if not isinstance(message, Mapping):
            return {}
        return self._rewrite_nested_gateways(message, self._public_gateway)

    async def _async_create_favorite(
        self,
        agt: str,
        name: str,
        *,
        loc: str | None = None,
        index: int | None = None,
        items: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> dict[str, Any]:
        """FavAddOne（FavAPI PDF p8-9）：创建 Favorite，items 剥离 agt 后缀并序列化。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {"name": name}
        if isinstance(loc, str) and loc.strip():
            params["loc"] = loc
        if index is not None:
            params["index"] = index
        if items is not None and not (isinstance(items, str) and not items.strip()):
            params["items"] = self._serialize_favorite_items(items)
        message = await self._request("FavAddOne", params)
        return message if isinstance(message, dict) else {}

    async def _async_modify_favorite(
        self,
        agt: str,
        fav_id: str,
        *,
        name: str | None = None,
        loc: str | None = None,
        index: int | None = None,
        items: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> int:
        """FavSetOne（FavAPI PDF p10-11）：修改已存在的 Favorite 配置。"""
        self._real_gateway(agt)
        normalized_name = name if isinstance(name, str) and name.strip() else None
        normalized_loc = loc if isinstance(loc, str) and loc.strip() else None
        normalized_items: str | None = None
        if items is not None and not (isinstance(items, str) and not items.strip()):
            normalized_items = self._serialize_favorite_items(items)
        if (
            normalized_name is None
            and normalized_loc is None
            and index is None
            and normalized_items is None
        ):
            raise ValueError("必须提供 name、loc、index 或 items 至少一个参数")
        params: dict[str, Any] = {"favId": fav_id}
        if normalized_name is not None:
            params["name"] = normalized_name
        if normalized_loc is not None:
            params["loc"] = normalized_loc
        if index is not None:
            params["index"] = index
        if normalized_items is not None:
            params["items"] = normalized_items
        await self._request("FavSetOne", params)
        return 0

    async def _async_delete_favorite(self, agt: str, fav_id: str) -> int:
        """FavRemoveOne（FavAPI PDF p11-12）：删除已存在的 Favorite。"""
        self._real_gateway(agt)
        await self._request("FavRemoveOne", {"favId": fav_id})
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

    _AREA_TYPES = frozenset({"main", "sub"})

    async def _async_get_security_area(
        self,
        agt: str,
        area_type: str,
        area_id: str,
        *,
        detailed: int | None = None,
    ) -> dict[str, Any]:
        """DfGetArea（DEFED 分册 p19-20）：查询单个防区并转换网关公开标识。"""
        self._real_gateway(agt)
        if area_type not in self._AREA_TYPES:
            raise ValueError("area_type 必须为 'main' 或 'sub'")
        self._validate_non_empty_str(area_id, "area_id")
        params: dict[str, Any] = {"ty": area_type, "id": area_id}
        if detailed is not None:
            if type(detailed) is not int or detailed not in (0, 1):
                raise ValueError("detailed 必须为 0 或 1")
            params["detailed"] = detailed
        message = await self._request("DfGetArea", params)
        if not isinstance(message, Mapping):
            return {}
        return self._rewrite_nested_gateways(message, self._public_gateway)

    async def _async_create_security_sub_area(
        self,
        agt: str,
        area_id: str,
        name: str,
        devices: Sequence[Mapping[str, Any]] | str,
    ) -> int:
        """DfCreateSubArea（DEFED 分册 p20-21）：创建新子防区。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(area_id, "area_id")
        self._validate_non_empty_str(name, "name")
        normalized_devices = self._validate_area_devices(devices)
        await self._request(
            "DfCreateSubArea",
            {
                "id": area_id,
                "name": name,
                "list": self._dump_json(normalized_devices),
            },
        )
        return 0

    async def _async_modify_security_area(
        self,
        agt: str,
        area_type: str,
        area_id: str,
        *,
        name: str | None = None,
        devices: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> int:
        """DfModifyArea（DEFED 分册 p22-23）：修改防区名称或成员设备列表。"""
        self._real_gateway(agt)
        if area_type not in self._AREA_TYPES:
            raise ValueError("area_type 必须为 'main' 或 'sub'")
        self._validate_non_empty_str(area_id, "area_id")
        normalized_name = (
            name if isinstance(name, str) and name.strip() else None
        )
        normalized_devices: str | None = None
        if devices is not None and not (
            isinstance(devices, str) and not devices.strip()
        ):
            normalized_devices = self._dump_json(
                self._validate_area_devices(devices)
            )
        if normalized_name is None and normalized_devices is None:
            raise ValueError("必须提供 name 或 devices 至少一个参数")
        params: dict[str, Any] = {"ty": area_type, "id": area_id}
        if normalized_name is not None:
            params["name"] = normalized_name
        if normalized_devices is not None:
            params["list"] = normalized_devices
        await self._request("DfModifyArea", params)
        return 0

    async def _async_delete_security_sub_area(
        self, agt: str, area_id: str
    ) -> int:
        """DfDeleteSubArea（DEFED 分册 p21-22）：删除指定子防区。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(area_id, "area_id")
        await self._request("DfDeleteSubArea", {"id": area_id})
        return 0

    async def _async_set_device_attrs(
        self, agt: str, me: str, attrs: Mapping[str, Any] | str
    ) -> int:
        """EpSetAttrs（DEFED 分册 p25-26）：设置或删除（值填 'NULL'）设备 P 属性。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        parsed_attrs = self._parse_json_object(attrs)
        if not parsed_attrs:
            raise ValueError("attrs 不能为空对象")
        await self._request(
            "EpSetAttrs",
            {DEVICE_ID_KEY: me, "attrs": self._dump_json(parsed_attrs)},
        )
        return 0

    # ------------------------------------------------------------ DEFED_Keypad

    _KEYPAD_ALLOWED_ACTS = frozenset({"Add", "Modify", "Delete"})
    _KEYPAD_USER_TYPES = frozenset({"key", "km5", "nfc"})
    _KEYPAD_MODIFY_FIELDS = ("st", "ty", "tk", "kp", "pl", "mn")

    async def _async_query_keypad_users(
        self,
        agt: str,
        *,
        page: int | None = None,
        page_size: int | None = None,
        column_mode: int | None = None,
        where_cond: Mapping[str, Any] | str | None = None,
        sort_column: str | None = None,
        sort_descending: int | None = None,
    ) -> dict[str, Any]:
        """DfKeypadQueryUsers（DEFED_Keypad 分册 p7-9）：返回含明文密钥，绝不记日志。"""
        self._real_gateway(agt)
        params: dict[str, Any] = {}
        if page is not None:
            params["page"] = self._validate_int_range(page, "page", 1)
        if page_size is not None:
            params["pageSize"] = self._validate_int_range(
                page_size, "page_size", 1, 200
            )
        if column_mode is not None:
            params["columnMode"] = self._validate_int_range(
                column_mode, "column_mode", 0, 1
            )
        if where_cond is not None and not (
            isinstance(where_cond, str) and not where_cond.strip()
        ):
            parsed_where = self._parse_sensitive_json_object(where_cond)
            if parsed_where:
                params["whereCond"] = self._dump_json(parsed_where)
        if isinstance(sort_column, str) and sort_column.strip():
            params["sortColumn"] = sort_column
        if sort_descending is not None:
            params["sortDescending"] = self._validate_int_range(
                sort_descending, "sort_descending", 0, 1
            )
        message = await self._request("DfKeypadQueryUsers", params)
        return dict(message) if isinstance(message, Mapping) else {}

    def _validate_keypad_oper_actargs(
        self, act: str, parsed: dict[str, Any]
    ) -> dict[str, Any]:
        """按 DEFED_Keypad 分册 p10-12 校验操作参数；报错绝不回显密钥原文。"""
        if not parsed:
            raise ValueError("actargs 不能为空对象") from None
        if act in ("Add", "Modify"):
            if act == "Modify":
                if "id" not in parsed:
                    raise ValueError("Modify 操作必须提供用户 id") from None
                self._validate_int_range(parsed["id"], "id", 1, 2000)
            elif parsed.get("id") is not None:
                self._validate_int_range(parsed["id"], "id", 1, 2000)
            if parsed.get("st") is not None:
                self._validate_int_range(parsed["st"], "st", 0, 3)
            if act == "Add":
                if parsed.get("ty") not in self._KEYPAD_USER_TYPES:
                    raise ValueError(
                        "Add 操作必须提供合法用户类型 ty（key/km5/nfc）"
                    ) from None
                if not isinstance(parsed.get("tk"), str) or not parsed["tk"].strip():
                    raise ValueError("Add 操作必须提供非空密钥 tk") from None
            else:
                if (
                    parsed.get("ty") is not None
                    and parsed["ty"] not in self._KEYPAD_USER_TYPES
                ):
                    raise ValueError("ty 必须为 key、km5 或 nfc") from None
                if parsed.get("tk") is not None and (
                    not isinstance(parsed["tk"], str) or not parsed["tk"].strip()
                ):
                    raise ValueError("tk 必须为非空字符串") from None
            for field in ("kp", "pl"):
                if parsed.get(field) is not None:
                    raw_val = parsed[field]
                    if not isinstance(raw_val, str):
                        raise ValueError(f"{field} 必须为字符串") from None
                    if raw_val != "" and not raw_val.strip():
                        raise ValueError(f"{field} 不能为纯空白字符串") from None
            if parsed.get("mn") is not None:
                self._validate_int_range(parsed["mn"], "mn", 0)
            cleaned = self._strip_none_values(parsed)
            if act == "Modify" and not any(
                key in cleaned for key in self._KEYPAD_MODIFY_FIELDS
            ):
                raise ValueError(
                    "Modify 操作除 id 外必须至少提供 st/ty/tk/kp/pl/mn 之一"
                ) from None
            return cleaned

        # Delete: {ids, tks} 至少提供其一且非空
        has_ids = False
        has_tks = False
        if "ids" in parsed and parsed["ids"] is not None:
            raw_ids = parsed["ids"]
            if not isinstance(raw_ids, list):
                raise ValueError("ids 必须为整数数组") from None
            for uid in raw_ids:
                self._validate_int_range(uid, "ids", 1, 2000)
            has_ids = bool(raw_ids)
        if "tks" in parsed and parsed["tks"] is not None:
            raw_tks = parsed["tks"]
            if not isinstance(raw_tks, list):
                raise ValueError("tks 必须为字符串数组") from None
            for token in raw_tks:
                if not isinstance(token, str) or not token.strip():
                    raise ValueError("tks 每项必须为非空字符串") from None
            has_tks = bool(raw_tks)
        if not has_ids and not has_tks:
            raise ValueError("Delete 操作必须提供非空 ids 或 tks") from None
        return self._strip_none_values(parsed)

    async def _async_operate_keypad_user(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str,
    ) -> int | list[int]:
        """DfKeypadOperUser（DEFED_Keypad 分册 p10-12）：管理云防键盘用户。"""
        if act not in self._KEYPAD_ALLOWED_ACTS:
            raise ValueError("不允许的 DfKeypadOperUser 操作类型") from None
        self._real_gateway(agt)
        parsed = self._validate_keypad_oper_actargs(
            act, self._parse_sensitive_json_object(actargs)
        )
        message = await self._request(
            "DfKeypadOperUser",
            {"act": act, "actargs": self._dump_json(parsed)},
        )
        if isinstance(message, list):
            return list(message)
        if isinstance(message, int) and not isinstance(message, bool):
            return message
        return 0

    # -------------------------------------------------------------- RF4CE 控制

    # RF4CEAPI 分册 p5-9 允许的用户态动作白名单（严禁运维、诊断、重置、升级与检验模式）
    _RF4CE_ALLOWED_ACTS = frozenset({"ShutterCmd", "CancelCommand"})
    _RF4CE_ALLOWED_SHUTTER_COMMANDS = frozenset(
        {
            "open",
            "close",
            "stop",
            "setFavorite1",
            "setFavorite2",
            "favorite1",
            "favorite2",
        }
    )

    async def _async_rf4ce_ctl(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | None = None,
    ) -> Any:
        """受白名单保护的本地 Web RF4CECtl 内部调度（RF4CEAPI 分册 p5-9）。"""
        if act not in self._RF4CE_ALLOWED_ACTS:
            raise ValueError(f"不允许的本地 RF4CECtl 动作: {act!r}")
        self._real_gateway(agt)
        params: dict[str, Any] = {"act": act}
        if actargs is not None:
            params["actargs"] = self._dump_json(dict(actargs))
        return await self._request("RF4CECtl", params)

    async def _async_rf4ce_shutter_command(
        self, agt: str, me: str, command: str
    ) -> int:
        """RF4CECtl ShutterCmd（RF4CEAPI 分册 p8-9）：仅允许开、关、停与常用位。"""
        if command not in self._RF4CE_ALLOWED_SHUTTER_COMMANDS:
            raise ValueError(f"不允许的 RF4CE 卷帘门子指令: {command!r}")
        self._validate_non_empty_str(me, "me")
        await self._async_rf4ce_ctl(
            agt,
            "ShutterCmd",
            {DEVICE_ID_KEY: me, "command": command},
        )
        return 0

    async def _async_rf4ce_cancel_command(self, agt: str) -> int:
        """RF4CECtl CancelCommand（RF4CEAPI 分册 p6-7）：取消正在执行的 RF4CE 命令。"""
        await self._async_rf4ce_ctl(agt, "CancelCommand")
        return 0

    # ---------------------------------------------------------------- 本地门锁

    _TEMP_PW_ALLOWED_OPERS = frozenset({"create", "modify", "delete"})
    _DOOR_LOCK_V3_ALLOWED_ACTS = frozenset(
        {"Info", "GetUsers", "AddUser", "DelUser"}
    )
    # 门锁分册 p15-22 允许的 SWIFTE 用户态动作白名单（严禁固件升级指令）
    _SWIFTE_ALLOWED_ACTS = frozenset(
        {
            "Sync",
            "Info",
            "GetUsers",
            "AddUser",
            "DelUser",
            "GetUser",
            "SetMode",
            "GetMode",
            "Oper",
            "HwInfo",
        }
    )
    _SWIFTE_NO_ARG_ACTS = frozenset({"Sync", "Info", "GetMode", "HwInfo"})
    _SWIFTE_ALLOWED_OPER_TYPES = frozenset({"Open", "Close", "KeepOpen"})

    async def _async_get_door_lock_users(
        self, agt: str, me: str
    ) -> list[dict[str, Any]]:
        """GetDoorLockUsers（门锁分册 p3-5）：获取门锁用户列表。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        message = await self._request("GetDoorLockUsers", {DEVICE_ID_KEY: me})
        if not isinstance(message, list):
            return []
        return [dict(item) for item in message if isinstance(item, Mapping)]

    async def _async_unlock_door(
        self, agt: str, me: str, *, tag: str | None = None
    ) -> int:
        """UnlockDoor（门锁分册 p5-6）：远程打开门锁模块。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        params: dict[str, Any] = {DEVICE_ID_KEY: me}
        if isinstance(tag, str) and tag.strip():
            params["tag"] = tag
        await self._request("UnlockDoor", params)
        return 0

    def _validate_temp_pw_args(self, parsed: dict[str, Any]) -> dict[str, Any]:
        """按门锁分册 p6-9 校验临时密码用户参数；报错绝不回显密码明文。"""
        oper = parsed.get("oper")
        if oper not in self._TEMP_PW_ALLOWED_OPERS:
            raise ValueError(
                "oper 必须为 'create'、'modify' 或 'delete'"
            ) from None
        if oper == "delete":
            self._validate_non_empty_str(parsed.get("sn"), "sn")
            return self._strip_none_values(parsed)
        if oper == "modify":
            self._validate_non_empty_str(parsed.get("sn"), "sn")
            if "en" not in parsed:
                raise ValueError("modify 操作必须提供 en（0 或 1）") from None
            self._validate_int_range(parsed["en"], "en", 0, 1)
        self._validate_non_empty_str(parsed.get("name"), "name")
        self._validate_digits_secret(parsed.get("pw"), "pw", 6, 12)
        if "cnt" in parsed and parsed["cnt"] is not None:
            self._validate_int_range(parsed["cnt"], "cnt", 0)
        has_sts = "sts" in parsed and parsed["sts"] is not None
        has_ets = "ets" in parsed and parsed["ets"] is not None
        if has_sts != has_ets:
            raise ValueError("sts 与 ets 必须成对提供") from None
        if has_sts and has_ets:
            sts = self._validate_int_range(parsed["sts"], "sts", 0)
            ets = self._validate_int_range(parsed["ets"], "ets", 0)
            if ets <= sts:
                raise ValueError("ets 必须大于 sts") from None
        for cron_key in ("sprd", "eprd"):
            if cron_key in parsed and parsed[cron_key] is not None:
                self._validate_non_empty_str(parsed[cron_key], cron_key)
        return self._strip_none_values(parsed)

    async def _async_set_door_lock_temp_password(
        self, agt: str, me: str, args: Mapping[str, Any] | str
    ) -> str:
        """SetDoorLockTempPwUser（门锁分册 p6-9）：创建、修改或删除临时密码用户。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        parsed = self._validate_temp_pw_args(
            self._parse_sensitive_json_object(args)
        )
        message = await self._request(
            "SetDoorLockTempPwUser",
            {DEVICE_ID_KEY: me, "args": self._dump_json(parsed)},
        )
        return str(message) if message is not None else ""

    def _validate_door_lock_v3_actargs(
        self, act: str, actargs: Mapping[str, Any] | str | None
    ) -> dict[str, Any] | None:
        """按门锁分册 p9-14 校验 CtlDoorLockV3 动作参数；报错绝不回显密码。"""
        raw_present = actargs is not None and not (
            isinstance(actargs, str) and not actargs.strip()
        )
        if act == "Info":
            if not raw_present or actargs is None:
                return None
            parsed = self._parse_sensitive_json_object(actargs)
            if parsed:
                raise ValueError("Info 指令不接受 actargs 参数") from None
            return None
        if not raw_present or actargs is None:
            raise ValueError(f"{act} 指令必须提供 actargs") from None
        parsed = self._parse_sensitive_json_object(actargs)
        if act == "GetUsers":
            if "fromAID" not in parsed:
                raise ValueError("GetUsers 必须提供 fromAID") from None
            self._validate_int_range(parsed["fromAID"], "fromAID", 0)
            if "maxcnt" in parsed and parsed["maxcnt"] is not None:
                self._validate_int_range(parsed["maxcnt"], "maxcnt", 1, 10)
            return self._strip_none_values(parsed)
        if act == "AddUser":
            if "userid" not in parsed:
                raise ValueError("AddUser 必须提供 userid") from None
            self._validate_int_range(parsed["userid"], "userid", 0)
            self._validate_digits_secret(
                parsed.get("userpwd"), "userpwd", 6, 24
            )
            return self._strip_none_values(parsed)
        # DelUser
        if "userid" not in parsed:
            raise ValueError("DelUser 必须提供 userid") from None
        self._validate_int_range(parsed["userid"], "userid", 0)
        return self._strip_none_values(parsed)

    async def _async_control_door_lock_v3(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """CtlDoorLockV3（门锁分册 p9-14）：控制 LifeSmart V3 门锁。"""
        if act not in self._DOOR_LOCK_V3_ALLOWED_ACTS:
            raise ValueError(f"不允许的 CtlDoorLockV3 动作: {act!r}") from None
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        parsed = self._validate_door_lock_v3_actargs(act, actargs)
        params: dict[str, Any] = {DEVICE_ID_KEY: me, "act": act}
        if parsed is not None:
            params["actargs"] = self._dump_json(parsed)
        message = await self._request("CtlDoorLockV3", params)
        if isinstance(message, Mapping):
            return dict(message)
        return str(message) if message is not None else ""

    def _validate_door_lock_swifte_actargs(
        self, act: str, actargs: Mapping[str, Any] | str | None
    ) -> dict[str, Any] | None:
        """按门锁分册 p15-22 校验 CtlDoorLockSwifte 参数；报错绝不回显密码。"""
        raw_present = actargs is not None and not (
            isinstance(actargs, str) and not actargs.strip()
        )
        if act in self._SWIFTE_NO_ARG_ACTS:
            if not raw_present or actargs is None:
                return None
            parsed = self._parse_sensitive_json_object(actargs)
            if parsed:
                raise ValueError(f"{act} 指令不接受 actargs 参数") from None
            return None
        if not raw_present or actargs is None:
            raise ValueError(f"{act} 指令必须提供 actargs") from None
        parsed = self._parse_sensitive_json_object(actargs)
        if act == "GetUsers":
            if "fromAID" not in parsed:
                raise ValueError("GetUsers 必须提供 fromAID") from None
            self._validate_int_range(parsed["fromAID"], "fromAID", 0)
            if "maxcnt" in parsed and parsed["maxcnt"] is not None:
                self._validate_int_range(parsed["maxcnt"], "maxcnt", 1, 7)
            return self._strip_none_values(parsed)
        if act == "AddUser":
            if "userid" not in parsed:
                raise ValueError("AddUser 必须提供 userid") from None
            self._validate_int_range(parsed["userid"], "userid", 0, 0xFFFF)
            has_raw = (
                "userpwdRaw" in parsed and parsed["userpwdRaw"] is not None
            )
            has_pwd = "userpwd" in parsed and parsed["userpwd"] is not None
            if not has_raw and not has_pwd:
                raise ValueError(
                    "AddUser 必须提供 userpwd 或 userpwdRaw"
                ) from None
            if has_raw:
                parsed["userpwdRaw"] = self._validate_byte_list_secret(
                    parsed["userpwdRaw"], "userpwdRaw"
                )
            if has_pwd and not has_raw:
                self._validate_digits_secret(
                    parsed["userpwd"], "userpwd", 4, 12
                )
            elif has_pwd and not isinstance(parsed["userpwd"], str):
                raise ValueError("userpwd 必须为字符串") from None
            if (
                "userTimeLimitRaw" in parsed
                and parsed["userTimeLimitRaw"] is not None
            ):
                parsed["userTimeLimitRaw"] = self._validate_byte_list_secret(
                    parsed["userTimeLimitRaw"],
                    "userTimeLimitRaw",
                    exact_len=10,
                )
            if "update" in parsed and parsed["update"] is not None:
                self._validate_int_range(parsed["update"], "update", 0, 1)
            return self._strip_none_values(parsed)
        if act in ("DelUser", "GetUser"):
            if "userid" not in parsed:
                raise ValueError(f"{act} 必须提供 userid") from None
            self._validate_int_range(parsed["userid"], "userid", 0, 0xFFFF)
            return self._strip_none_values(parsed)
        if act == "SetMode":
            cleaned = self._strip_none_values(parsed)
            if not cleaned:
                raise ValueError("SetMode 的 actargs 不能为空对象") from None
            return cleaned
        # Oper
        oper_type = parsed.get("operType")
        if oper_type not in self._SWIFTE_ALLOWED_OPER_TYPES:
            raise ValueError(
                "operType 必须为 'Open'、'Close' 或 'KeepOpen'"
            ) from None
        return self._strip_none_values(parsed)

    async def _async_control_door_lock_swifte(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """CtlDoorLockSwifte（门锁分册 p14-23）：白名单控制 SWIFTE 门锁（不含固件升级）。"""
        if act not in self._SWIFTE_ALLOWED_ACTS:
            raise ValueError(
                f"不允许的 CtlDoorLockSwifte 动作: {act!r}"
            ) from None
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        parsed = self._validate_door_lock_swifte_actargs(act, actargs)
        params: dict[str, Any] = {DEVICE_ID_KEY: me, "act": act}
        if parsed is not None:
            params["actargs"] = self._dump_json(parsed)
        message = await self._request("CtlDoorLockSwifte", params)
        if isinstance(message, Mapping):
            return dict(message)
        return str(message) if message is not None else ""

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

    async def _async_del_ir_remote(self, agt: str, remote_id: str) -> int:
        """DelRemote（超级碗分册 p4-5）：删除超级碗遥控器，本地不传 agt。"""
        self._real_gateway(agt)
        await self._request("DelRemote", {"id": remote_id})
        return 0

    async def _async_set_ir_remote_name(
        self,
        agt: str,
        remote_id: str,
        name: str | None = None,
        *,
        ext_loc: Mapping[str, Any] | str | None = None,
    ) -> int:
        """SetRemoteName（超级碗分册 p5-6）：修改遥控器名称或 ext_loc，不传 agt。"""
        self._real_gateway(agt)
        normalized_name = name if isinstance(name, str) and name.strip() else None
        normalized_ext_loc = self._normalize_optional_ext_loc(ext_loc)
        if normalized_name is None and normalized_ext_loc is None:
            raise ValueError("必须提供 name 或 ext_loc 参数")
        params: dict[str, Any] = {"id": remote_id}
        if normalized_name is not None:
            params["name"] = normalized_name
        if normalized_ext_loc is not None:
            params["ext_loc"] = normalized_ext_loc
        await self._request("SetRemoteName", params)
        return 0

    async def _async_get_custom_ir_keys(
        self, agt: str, ai: str
    ) -> dict[str, str]:
        """GetCustomKeys（超级碗分册 p7-8）：本地只需 ai，返回按键映射 data。"""
        self._real_gateway(agt)
        message = await self._request("GetCustomKeys", {"ai": ai})
        if isinstance(message, Mapping):
            data = message.get("data")
            if isinstance(data, Mapping):
                return {str(k): str(v) for k, v in data.items()}
        return {}

    async def _async_send_remotes_keys(
        self,
        agt: str,
        me: str,
        keys: Sequence[Mapping[str, Any]],
    ) -> int:
        """SendRemotesKeys（超级碗分册 p8-9）：本地不传 agt 与 brand，keys 为对象数组。"""
        self._real_gateway(agt)
        local_items: list[dict[str, Any]] = []
        for item in keys:
            if "keys" not in item:
                # 本地无 SendACKeys，不支持空调全状态指令项
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="capability_unsupported",
                    translation_placeholders={"capability": "ir_control"},
                )
            local_items.append(
                {k: v for k, v in item.items() if k != "brand"}
            )
        await self._request(
            "SendRemotesKeys",
            {DEVICE_ID_KEY: me, "keys": local_items},
        )
        return 0

    async def _async_send_ir_code(
        self,
        device_id: str,
        ir_data: list | bytes | Mapping[str, Any] | str,
    ) -> int:
        """SendCodes（超级碗分册 p9-10）：发射原始红外码，须带 agt 校验本网关。"""
        if not isinstance(ir_data, Mapping):
            raise ValueError("SendCodes 需要提供包含 agt 与 keys 的映射参数")
        agt = ir_data.get(HUB_ID_KEY)
        if not isinstance(agt, str) or not agt.strip():
            raise ValueError("SendCodes 缺少必需的 agt 参数")
        self._real_gateway(agt)
        me = str(ir_data.get(DEVICE_ID_KEY) or device_id)
        raw_codes = ir_data.get(
            "keys", ir_data.get("codes", ir_data.get("data"))
        )
        serialized = self._serialize_send_codes(raw_codes)
        await self._request(
            "SendCodes",
            {DEVICE_ID_KEY: me, "keys": serialized},
        )
        return 0

    async def _async_get_ir_remote(
        self, agt: str, ai: str, need_keys: int = 0
    ) -> dict[str, Any]:
        """GetRemote（超级碗分册 p11-12）：获取遥控器详情及可选按键/红外码。"""
        self._real_gateway(agt)
        message = await self._request(
            "GetRemote", {"ai": ai, "needKeys": need_keys}
        )
        return message if isinstance(message, dict) else {}

    async def _async_get_ac_remote_state(
        self, agt: str, ai: str
    ) -> dict[str, Any]:
        """GetACRemoteState（超级碗分册 p12）：获取空调遥控器当前设置。"""
        self._real_gateway(agt)
        message = await self._request("GetACRemoteState", {"ai": ai})
        return message if isinstance(message, dict) else {}

    async def _async_get_ir_remote_feature(
        self, agt: str, category: str, ai: str
    ) -> dict[str, Any]:
        """GetRemoteFeature（超级碗分册 p13-16）：按 category 与已建遥控器 ai 查询特性。"""
        self._real_gateway(agt)
        message = await self._request(
            "GetRemoteFeature", {"category": category, "ai": ai}
        )
        return message if isinstance(message, dict) else {}

    async def _async_learn_ir_code(self, agt: str, me: str) -> dict[str, Any]:
        """LearnCode（超级碗分册 p17）：开始学习遥控器键码。"""
        self._real_gateway(agt)
        message = await self._request(
            "LearnCode",
            {DEVICE_ID_KEY: me},
            timeout=max(HTTP_TIMEOUT, 60),
        )
        return message if isinstance(message, dict) else {}

    async def _async_add_custom_ir_remote(
        self,
        agt: str,
        me: str,
        name: str,
        keys: Mapping[str, Any] | str,
    ) -> str:
        """AddCustomRemote（超级碗分册 p18-19）：添加自定义遥控器，keys 为嵌套字典。"""
        self._real_gateway(agt)
        parsed_keys = self._parse_json_object(keys)
        if not parsed_keys:
            raise ValueError("keys 不能为空")
        normalized_keys = {
            str(k): dict(v) if isinstance(v, Mapping) else v
            for k, v in parsed_keys.items()
        }
        message = await self._request(
            "AddCustomRemote",
            {DEVICE_ID_KEY: me, "name": name, "keys": normalized_keys},
        )
        return str(message) if message is not None else ""

    async def _async_set_ir_remote_codes(
        self, agt: str, ai: str, codes: Mapping[str, Any] | str
    ) -> int:
        """SetRemoteCodes（超级碗分册 p19-20）：修改/新增/删除遥控器键红外码。"""
        self._real_gateway(agt)
        parsed_codes = self._parse_json_object(codes)
        if not parsed_codes:
            raise ValueError("codes 不能为空")
        await self._request(
            "SetRemoteCodes",
            {"ai": ai, "codes": self._dump_json(parsed_codes)},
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
