"""由 @MapleEve 实现的 LifeSmart 云端客户端。

此模块提供了一个 LifeSmartOAPIClient 类，用于封装与 LifeSmart 云端 API 的所有交互。
它负责构建请求、处理签名、发送命令，并为上层平台（如 switch, light）
提供了一套清晰、易于使用的异步方法来控制设备。
"""

from collections.abc import Collection, Mapping, Sequence
import hashlib
import json
import math
import re
import time
from typing import Any, Optional
from urllib.parse import urlsplit

from aiohttp import ClientTimeout
from aiohttp.client_exceptions import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..client_base import LifeSmartClientBase
from ..const import HTTP_TIMEOUT
from ..const import (
    CONF_LIFESMART_SVRRGNID,
    CONF_LIFESMART_SVRURL,
    # --- 设备类型和映射 ---
    HUB_ID_KEY,
    DEVICE_ID_KEY,
    SUBDEVICE_INDEX_KEY,
    # --- 红外码API类型常量 ---
    IR_CODE_TYPE_STANDARD,
)
from ..error_mapping import get_error_advice
from ..exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
    LifeSmartConnectionError,
    LifeSmartCredentialError,
    LifeSmartResponseError,
)
from ..log_redaction import REDACTED, get_logger
from ..validation import blank_str_to_none, normalize_optional_json_object

_LOGGER = get_logger(__name__)

_IR_CATALOG_FIXED_IDENTITY = "10001"
_IR_CATALOG_METHODS = {
    "GetCategory",
    "GetBrands",
    "GetRemoteIdxs",
    "GetCodes",
    "GetACCodes",
}

# ZigBeeCtl 云端允许的用户态动作白名单（云端 ZigBeeAPI PDF v2.4 p11-26、p42-50）；
# 显式白名单隔离 report.md §7.2 运维/诊断/危险指令，不提供任意 act 透传。
_CLOUD_ZIGBEE_ALLOWED_ACTS = frozenset(
    {
        "ExecuteDoorLockCommand",
        "SetCommand",
        "CancelCommand",
        "RefreshNodeInfo",
    }
)

# 云端 ZigBeeAPI PDF v2.4 p31（EpAdd）/ p34（EpRemove）配对/移除超时配置与 HTTP 余量
_ZIGBEE_EP_ADD_DEFAULT_PERIOD = 60
_ZIGBEE_EP_ADD_MAX_PERIOD = 254
_ZIGBEE_EP_REMOVE_DEFAULT_PERIOD = 30
_ZIGBEE_EP_REMOVE_MAX_PERIOD = 60
_ZIGBEE_OPTARG_TIMEOUT_BUFFER = 15

# 服务代号对应的主机（云平台服务接口 PDF p117、p141）；欧洲区在这两页写作 EUROPE，
# 在附录 1（p137-140）写作 EUR。
_SERVER_HOSTS = {
    "GS": "api.ilifesmart.com",
    "CN0": "api.cn0.ilifesmart.com",
    "VIP1": "api.cn1.ilifesmart.com",
    "CN2": "api.cn2.ilifesmart.com",
    "AME": "api.us.ilifesmart.com",
    "EUROPE": "api.eur.ilifesmart.com",
    "EUR": "api.eur.ilifesmart.com",
    "JAP": "api.jp.ilifesmart.com",
    "APZ": "api.apz.ilifesmart.com",
}
# 推送地址不带 8443 端口的主机（同上 p117，只有欧洲区）
_WSS_DEFAULT_PORT_HOSTS = {"api.eur.ilifesmart.com"}

# auth.login 没有官方错误码表。已知的密码错误应答为
# {"code": "error", "message": "failed to login: wrong_password:<数字>"}，
# 出处：https://community.home-assistant.io/t/lifesmart-integration/375995
_WRONG_PASSWORD_MARK = "wrong_password"


def authorized_server(auth_response: dict[str, Any]) -> dict[str, str]:
    """取出授权应答中的服务地址与服务代号，没有返回的字段不写入。"""
    return {
        key: auth_response[key]
        for key in (CONF_LIFESMART_SVRURL, CONF_LIFESMART_SVRRGNID)
        if isinstance(auth_response.get(key), str) and auth_response[key]
    }


class LifeSmartOpenAPIClient(LifeSmartClientBase):
    """一个用于高效、健壮地管理 LifeSmart API 调用的类。

    此类封装了所有与 LifeSmart API 的通信细节，包括认证、签名生成、
    请求发送和响应处理。

    Attributes:
        hass: Home Assistant 的核心实例。
        _region (str): 服务器区域代码。
        _appkey (str): 应用 AppKey。
        _apptoken (str): 应用 AppToken。
        _usertoken (str): 用户 UserToken。
        _userid (str): 用户 UserID。
        _apppassword (Optional[str]): App 用户密码（仅用于登录获取令牌）。
        _svrurl (Optional[str]): 授权返回的服务地址；没有时按区域代码拼接。
        _svrrgnid (Optional[str]): 授权返回的服务代号，决定推送地址。
    """

    def __init__(
        self,
        hass: HomeAssistant,
        region: str,
        appkey: str,
        apptoken: str,
        usertoken: str,
        userid: str,
        user_password: Optional[str] = None,
        svrurl: Optional[str] = None,
        svrrgnid: Optional[str] = None,
    ) -> None:
        """初始化 LifeSmart 客户端。"""
        self.hass = hass
        self._region = region
        self._appkey = appkey
        self._apptoken = apptoken
        self._usertoken = usertoken
        self._userid = userid
        self._apppassword = user_password
        self._svrurl = svrurl
        self._svrrgnid = svrrgnid

    @property
    def usertoken(self) -> str:
        """当前使用的用户令牌。"""
        return self._usertoken

    # ====================================================================
    # 核心 API 调用器
    # ====================================================================

    async def _async_call_api(
        self,
        method: str,
        params: Optional[dict] = None,
        api_path: str = "/api",
        *,
        exclude_sign_keys: Collection[str] | None = None,
        sensitive_payload: bool = False,
        timeout: float = HTTP_TIMEOUT,
    ) -> dict[str, Any]:
        """一个集中的方法，用于构建、签名和发送 API 请求。

        Args:
            method: API 方法名称 (例如 "EpGetAll")。
            params: 请求的参数字典。
            api_path: API 的路径 (默认为 "/api", 红外为 "/irapi")。
            exclude_sign_keys: 不参与签名拼接的 params 键名集合（例如
                SendRemotesKeys 的多级表字段 ``keys``，超级碗 PDF p29-30）；
                对应字段仍保留在请求体 ``params`` 中正常发送。
            sensitive_payload: 为 True 时表示请求参数或响应载荷可能包含门锁
                PIN/卡密等高敏凭据，调试日志与错误日志均脱敏不写出原始载荷。
            timeout: 本次 HTTP 请求超时（秒），默认 HTTP_TIMEOUT。

        Returns:
            API 响应中的 "message" 部分，或整个响应字典。

        Raises:
            LifeSmartAPIError: 当 API 返回非零错误码时引发。
        """
        url = f"{self._get_api_url()}{api_path}.{method}"
        tick = int(time.time())
        params = params or {}
        signature_userid = self._userid
        signature_usertoken = self._usertoken or ""

        if api_path == "/irapi" and method in _IR_CATALOG_METHODS:
            # Official SuperBowl IR documentation states these catalogue/code
            # lookup APIs do not operate on user state. Their signature must use
            # fixed userid/usertoken="10001"; user-scoped APIs such as
            # SendKeys/SendACKeys/SendCodes must keep the real user identity.
            signature_userid = _IR_CATALOG_FIXED_IDENTITY
            signature_usertoken = _IR_CATALOG_FIXED_IDENTITY

        sdata_parts = [f"method:{method}"]
        excluded = set(exclude_sign_keys) if exclude_sign_keys else ()

        # 只有 params 字典内部的字段需要按 key 升序排列（跳过显式排除的键）
        if params:
            for key in sorted(params.keys()):
                if key in excluded:
                    continue
                sdata_parts.append(f"{key}:{params[key]}")

        sdata_parts.extend(
            [
                f"time:{tick}",
                f"userid:{signature_userid}",
                f"usertoken:{signature_usertoken}",
                f"appkey:{self._appkey}",
                f"apptoken:{self._apptoken}",
            ]
        )

        sdata = ",".join(sdata_parts)
        signature = self._get_signature(sdata)
        if sensitive_payload:
            _LOGGER.debug("签名原始串: [已脱敏: %s]", method)
        else:
            _LOGGER.debug("签名原始串: %s", sdata)
        # --- 签名逻辑结束 ---

        send_values = {
            "id": tick,
            "method": method,
            "system": {
                "ver": "1.0",
                "lang": "en",
                "userid": signature_userid,
                "appkey": self._appkey,
                "time": tick,
                "sign": signature,
            },
        }
        if params:
            send_values["params"] = params

        if sensitive_payload:
            logged_request = (
                {**send_values, "params": REDACTED} if params else send_values
            )
            _LOGGER.debug("通用API 请求 -> %s: %s", method, logged_request)
        else:
            _LOGGER.debug("通用API 请求 -> %s: %s", method, send_values)
        headers = self._generate_header()
        if timeout != HTTP_TIMEOUT:
            response = await self._post_and_parse(
                url, send_values, headers, timeout=timeout
            )
        else:
            response = await self._post_and_parse(url, send_values, headers)
        if sensitive_payload:
            logged_response = {
                key: (REDACTED if key == "message" else value)
                for key, value in response.items()
            }
            _LOGGER.debug("通用API 响应 <- %s: %s", method, logged_response)
        else:
            _LOGGER.debug("通用API 响应 <- %s: %s", method, response)

        code = response.get("code")
        if code != 0:
            error_code = response.get("code")
            raw_message = REDACTED if sensitive_payload else response.get("message")
            desc, advice, category = get_error_advice(error_code)
            log_message = (
                f"API 调用 '{method}' 失败! [错误码: {error_code}] "
                f"[分类: {category or '未知'}] [描述: {desc}] [原始消息: {raw_message}]"
            )
            _LOGGER.error(log_message)
            if error_code in {10004, 10005, 10006}:
                raise LifeSmartAuthError(advice, error_code)
            raise LifeSmartAPIError(advice, error_code)

        return response

    # ====================================================================
    # 认证 API 的专属实现
    # ====================================================================
    async def login_async(self) -> dict[str, Any]:
        """登录到 LifeSmart 服务以获取用户令牌。

        这是一个两步认证过程，首先用密码获取临时令牌，然后用临时令牌换取长期的用户令牌 (usertoken)
        此方法处理 /auth.login 和 /auth.do_auth 两个特殊的、无签名的端点。

        Returns:
            如果登录成功，则返回 True。

        Raises:
            LifeSmartCredentialError: 服务端明确表示密码错误。
            LifeSmartAuthError: 如果任何一步认证失败。
        """
        if not self._userid or not self._apppassword:
            raise LifeSmartAuthError("用户名或应用密码无效，无法登录。")

        header = self._generate_header()

        # 步骤 1: /auth.login (无签名)
        url_step1 = f"{self._get_api_url()}/auth.login"
        body_step1 = {
            "uid": self._userid,
            "pwd": self._apppassword,
            "appkey": self._appkey,
        }
        _LOGGER.debug("登录请求 (步骤1) -> %s", body_step1)
        response1 = await self._post_and_parse(url_step1, body_step1, header)
        _LOGGER.debug("登录响应 (步骤1) <- %s", response1)

        if response1.get("code") != "success" or "token" not in response1:
            message = str(response1.get("message", "无消息"))
            error_type = (
                LifeSmartCredentialError
                if _WRONG_PASSWORD_MARK in message
                else LifeSmartAuthError
            )
            raise error_type(
                f"登录失败 (步骤1): {self._mask_identity(message)}",
                response1.get("code"),
            )

        # --- 步骤 2: /auth.do_auth ---
        if "rgn" not in response1:
            raise LifeSmartAuthError("登录响应缺少 rgn，无法执行区域绑定认证。")

        url_step2 = f"{self._get_api_url()}/auth.do_auth"
        body_step2 = {
            "userid": response1["userid"],
            "token": response1["token"],
            "appkey": self._appkey,
            "rgn": response1["rgn"],
        }
        _LOGGER.debug("认证请求 (步骤2) -> %s", body_step2)
        response2 = await self._post_and_parse(url_step2, body_step2, header)
        _LOGGER.debug("认证响应 (步骤2) <- %s", response2)

        if response2.get("code") == "success" and "usertoken" in response2:
            if "rgn" not in response2:
                raise LifeSmartAuthError("认证响应缺少 rgn，无法确认区域绑定。")
            self._usertoken = response2["usertoken"]
            self._region = response2["rgn"]
            server = authorized_server(response2)
            self._svrurl = server.get(CONF_LIFESMART_SVRURL)
            self._svrrgnid = server.get(CONF_LIFESMART_SVRRGNID)
            if self._userid != response2["userid"]:
                self._userid = response2["userid"]
            _LOGGER.info("成功登录并获取用户令牌。")
            return response2

        raise LifeSmartAuthError(
            "认证失败 (步骤2): "
            f"{self._mask_identity(str(response2.get('message', '无消息')))}",
            response2.get("code"),
        )

    async def async_refresh_token(self) -> dict[str, Any]:
        """刷新用户令牌 (usertoken) 以延长其有效期。

        此方法处理 /auth.refreshtoken 这个特殊的、带顶层签名的端点。

        Returns:
            一个包含新 'usertoken' 和 'expiredtime' 的字典。

        Raises:
            LifeSmartAuthError: 如果刷新失败。
        """
        url = f"{self._get_api_url()}/auth.refreshtoken"
        tick = int(time.time())

        # 1. 构造签名原始串
        sdata_params = {"appkey": self._appkey, "time": tick, "userid": self._userid}
        sdata = "&".join([f"{k}={v}" for k, v in sorted(sdata_params.items())])
        sdata += f"&apptoken={self._apptoken}&usertoken={self._usertoken or ''}"
        signature = self._get_signature(sdata)
        _LOGGER.debug("刷新令牌签名原始串 (sdata): %s", sdata)
        _LOGGER.debug("生成刷新令牌签名 (sign): %s", signature)

        # 2. 构造扁平化的请求体
        send_values = {
            "id": tick,
            "appkey": self._appkey,
            "time": tick,
            "userid": self._userid,
            "sign": signature,
        }

        # 3. 发送请求
        _LOGGER.debug("刷新令牌请求 -> %s", send_values)
        response = await self._post_and_parse(url, send_values, self._generate_header())
        _LOGGER.debug("刷新令牌响应 <- %s", response)

        if response.get("code") == 0 and "usertoken" in response:
            self._usertoken = response["usertoken"]
            _LOGGER.info("用户令牌刷新成功。")
            return response

        raise LifeSmartAuthError(
            "刷新令牌失败: "
            f"{self._mask_identity(str(response.get('message', '未知错误')))}",
            response.get("code"),
        )

    def get_wss_url(self) -> str:
        """返回 WebSocket (WSS) URL。

        按授权返回的服务代号查表（云平台服务接口 PDF p117）；没有代号或代号不在表中时
        沿用 HTTP 服务地址的主机，两者在 p117 与 p141 中逐项相同。
        """
        host = (
            _SERVER_HOSTS.get(self._svrrgnid) or urlsplit(self._get_api_url()).hostname
        )
        port = "" if host in _WSS_DEFAULT_PORT_HOSTS else ":8443"
        return f"wss://{host}{port}/wsapp/"

    def generate_wss_auth(self) -> str:
        """为 WebSocket 连接生成认证消息。"""
        tick = int(time.time())

        sdata_parts = [
            "method:WbAuth",
            f"time:{tick}",
            f"userid:{self._userid}",
            f"usertoken:{self._usertoken or ''}",
            f"appkey:{self._appkey}",
            f"apptoken:{self._apptoken}",
        ]
        sdata = ",".join(sdata_parts)

        send_values = {
            "id": 1,
            "method": "WbAuth",
            "system": {
                "ver": "1.0",
                "lang": "en",
                "userid": self._userid,
                "appkey": self._appkey,
                "time": tick,
                "sign": self._get_signature(sdata),
            },
        }
        return json.dumps(send_values)

    # ====================================================================
    # 接口：所有管理和查询接口
    # ====================================================================

    async def get_agt_list_async(self) -> list[dict[str, Any]]:
        """获取用户下的所有中枢（网关）列表。(历史接口: AgtGetList)

        保留以兼容历史调用；官方云平台文档标准接口为 ``EpGetAllAgts``，
        见 ``async_get_all_agts``（云平台服务接口 PDF p26-27）。
        """
        response = await self._async_call_api("AgtGetList", api_path="/api")
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def get_agt_details_async(self, agt: str) -> dict[str, Any]:
        """获取指定中枢的详细信息。(历史接口: AgtGet)

        保留以兼容历史调用；官方云平台文档标准接口为 ``EpGetAgtState``，
        见 ``async_get_agt_state``（云平台服务接口 PDF p62-63）。
        """
        response = await self._async_call_api(
            "AgtGet", {HUB_ID_KEY: agt}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def get_all_device_async(self) -> list[dict[str, Any]]:
        """获取当前用户下的所有设备。(API: EpGetAll)"""
        response = await self._async_call_api("EpGetAll", api_path="/api")
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def get_scene_list_async(self, agt: str) -> list[dict[str, Any]]:
        """获取指定中枢下的所有场景。(API: SceneGet)"""
        response = await self._async_call_api(
            "SceneGet", {HUB_ID_KEY: agt}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def get_room_list_async(self, agt: str) -> list[dict[str, Any]]:
        """获取指定中枢下配置的房间列表。(API: RoomGet)"""
        response = await self._async_call_api(
            "RoomGet", {HUB_ID_KEY: agt}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def set_single_ep_async(
        self,
        agt: str,
        me: str,
        idx: str,
        command_type: int,
        val: Any,
        *,
        non_volatile: bool = False,
    ) -> int:
        params = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            SUBDEVICE_INDEX_KEY: idx,
            "type": command_type,
            "val": val,
        }
        if non_volatile:
            params["nonVolatile"] = 1
        response = await self._async_call_api("EpSet", params, api_path="/api")
        return self._get_code_from_response(response, "EpSet")

    async def set_multi_eps_async(self, agt: str, me: str, io_list: list[dict]) -> int:
        """向设备端点同时发送多个IO口的命令。(API: EpsSet)

        云平台服务接口 PDF p43-44：params 只有 args（另有可选的 nonVolatile、
        bandResult），值是列表的 JSON 字符串；列表每一项参照 EpSet 的 params，
        所以 agt、me 写在每一项里，不写在 params 顶层。

        Args:
            agt: 中枢ID。
            me: 设备ID。
            io_list: 一个包含多个IO设置的列表，
                     例如: [{"idx": "RGBW", "type": 255, "val": 65535},
                            {"idx": "DYN", "type": 128, "val": 0}]
        """
        args = [{HUB_ID_KEY: agt, DEVICE_ID_KEY: me, **io} for io in io_list]
        response = await self._async_call_api(
            "EpsSet", {"args": self._dump_json_param(args)}, api_path="/api"
        )
        return self._get_code_from_response(response, "EpsSet")

    async def get_epget_async(self, agt: str, me: str) -> dict[str, Any]:
        """获取指定设备的详细信息。(API: EpGet)"""
        response = await self._async_call_api(
            "EpGet", {HUB_ID_KEY: agt, DEVICE_ID_KEY: me}, api_path="/api"
        )

        message = response.get("message")

        if isinstance(message, list) and message:
            device_data = message[0]
            if isinstance(device_data, dict):
                return device_data

        return {}

    async def get_ir_remote_list_async(self, agt: str) -> dict[str, Any]:
        """获取指定中枢下的红外遥控器列表。(API: GetRemoteList)"""
        response = await self._async_call_api(
            "GetRemoteList", {HUB_ID_KEY: agt}, api_path="/irapi"
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def get_ir_categories_async(self) -> list[str]:
        """获取支持的红外遥控器种类。(API: GetCategory)"""
        response = await self._async_call_api("GetCategory", api_path="/irapi")
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def get_ir_brands_async(self, category: str) -> dict[str, int]:
        """获取指定种类的红外遥控器品牌列表。(API: GetBrands)"""
        response = await self._async_call_api(
            "GetBrands", {"category": category}, api_path="/irapi"
        )
        message = response.get("message", {})
        return message.get("data", {}) if isinstance(message, dict) else {}

    async def get_ir_remote_indexes_async(self, category: str, brand: str) -> list[str]:
        """获取指定品牌的遥控器索引列表。(API: GetRemoteIdxs)"""
        response = await self._async_call_api(
            "GetRemoteIdxs", {"category": category, "brand": brand}, api_path="/irapi"
        )
        message = response.get("message", {})
        return message.get("data", []) if isinstance(message, dict) else []

    async def get_ir_codes_async(
        self, category: str, brand: str, idx: str, keys: list[str] = None
    ) -> dict[str, Any]:
        """获取普通遥控器的红外码。(API: GetCodes)"""
        params = {"category": category, "brand": brand, "idx": idx}
        if keys:
            params["keys"] = json.dumps(keys)
        response = await self._async_call_api("GetCodes", params, api_path="/irapi")
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def get_ir_ac_codes_async(
        self,
        category: str,
        brand: str,
        idx: str,
        key: str = "power",
        power: int = 1,
        mode: int = 1,
        temp: int = 25,
        wind: int = 0,
        swing: int = 0,
    ) -> list[dict[str, Any]]:
        """获取空调遥控器的红外码。(API: GetACCodes)"""
        params = {
            "category": category,
            "brand": brand,
            "idx": idx,
            "key": key,
            "power": power,
            "mode": mode,
            "temp": temp,
            "wind": wind,
            "swing": swing,
        }
        response = await self._async_call_api("GetACCodes", params, api_path="/irapi")
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def get_ir_custom_keys_async(
        self, agt: str, ai: str, category: str, brand: str
    ) -> dict[str, str]:
        """获取自定义遥控器按键列表。(API: GetCustomKeys)"""
        params = {
            HUB_ID_KEY: agt,
            "ai": ai,
            "category": category,
            "brand": brand,
        }
        response = await self._async_call_api(
            "GetCustomKeys", params, api_path="/irapi"
        )
        message = response.get("message", {})
        return message.get("data", {}) if isinstance(message, dict) else {}

    async def get_ir_remote_feature_async(
        self,
        category: str,
        brand: str,
        idx: str = "",
        agt: str = "",
        ai: str = "",
    ) -> dict[str, Any]:
        """获取遥控器特性。(API: GetRemoteFeature)

        Args:
            category: 遥控器类别
            brand: 品牌类别，查询已创建遥控器时可为空字符串
            idx: 遥控器索引，查询码库遥控器时必需
            agt: 中枢ID，查询已创建遥控器时必需
            ai: 遥控器ID，查询已创建遥控器时必需
        """
        params = {"category": category, "brand": brand}

        if idx:
            # 查询码库遥控器特性
            params["idx"] = idx
        elif agt and ai:
            # 查询已创建遥控器特性
            params[HUB_ID_KEY] = agt
            params["ai"] = ai
        else:
            raise ValueError("必须提供idx参数或agt+ai参数组合")

        response = await self._async_call_api(
            "GetRemoteFeature", params, api_path="/irapi"
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    # ====================================================================
    # 基类抽象方法的实现
    # ====================================================================

    async def _async_get_all_devices(
        self, timeout=HTTP_TIMEOUT
    ) -> list[dict[str, Any]]:
        """
        [云端实现] 通过调用 EpGetAll API 获取所有设备信息。
        """
        _LOGGER.debug("通过云端 API (EpGetAll) 获取设备列表...")
        response = await self._async_call_api("EpGetAll", api_path="/api")
        message = response.get("message")
        if isinstance(message, list):
            return message

        # 官方文档没给出账号下没有设备时的格式，缺省与空值都按没有设备处理
        if message is None or message == "" or message == {}:
            return []
        # 有内容却不是设备列表按取数失败处理
        _LOGGER.warning("EpGetAll 未返回预期的设备列表: %s", message)
        raise LifeSmartAPIError("EpGetAll 未返回设备列表")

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
        """
        [云端实现] 发送单个IO口命令。
        此方法通过调用 set_single_ep_async 来实现基类的抽象方法。
        """
        if non_volatile:
            return await self.set_single_ep_async(
                agt, me, idx, command_type, val, non_volatile=True
            )
        return await self.set_single_ep_async(agt, me, idx, command_type, val)

    async def _async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """
        [云端实现] 同时发送多个IO口的命令。
        此方法通过调用 set_multi_eps_async 来实现基类的抽象方法。
        """
        return await self.set_multi_eps_async(agt, me, io_list)

    async def _async_set_scene(self, agt: str, scene_id: str) -> int:
        """[云端实现] 按场景 ID 激活场景。(API: SceneSet，云平台服务接口 PDF p47-48)"""
        response = await self._async_call_api(
            "SceneSet", {HUB_ID_KEY: agt, "id": scene_id}, api_path="/api"
        )
        return self._get_code_from_response(response, "SceneSet")

    async def _async_set_scene_with_args(
        self,
        agt: str,
        scene_id: str,
        *,
        scene_type: int | None = None,
        rgbw: int | None = None,
    ) -> int:
        """[云端实现] 带可选 type 与 RGBW 激活场景。(API: SceneSet，云平台 PDF p47-49)"""
        params: dict[str, Any] = {HUB_ID_KEY: agt, "id": scene_id}
        if scene_type is not None:
            params["type"] = scene_type
        if rgbw is not None:
            params["RGBW"] = rgbw
        response = await self._async_call_api("SceneSet", params, api_path="/api")
        return self._get_code_from_response(response, "SceneSet")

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
        """
        [云端实现] 发送一个红外按键命令。(API: SendKeys)
        此方法通过调用底层的 _async_call_api 来实现基类的抽象方法。
        """
        params = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "category": category,
            "brand": brand,
            "keys": self._dump_ir_keys(keys),
        }

        # 根据官方API文档，ai和idx二选一
        if ai:
            params["ai"] = ai
        elif idx:
            params["idx"] = idx
        else:
            raise ValueError("ai和idx参数必须提供其中一个")

        response = await self._async_call_api("SendKeys", params, api_path="/irapi")
        return self._get_code_from_response(response, "SendKeys")

    async def _async_add_scene(self, agt: str, scene_name: str, actions: str) -> int:
        """
        [云端实现] 创建新场景。
        注意：此方法可能需要特殊权限，如果API不支持将返回错误。
        """
        # 由于缺乏具体的API文档，我们尝试使用可能的端点
        params = {
            HUB_ID_KEY: agt,
            "name": scene_name,
            "actions": actions,
        }
        response = await self._async_call_api("SceneAdd", params, api_path="/api")
        return self._get_code_from_response(response, "SceneAdd")

    async def _async_delete_scene(self, agt: str, scene_name: str) -> int:
        """
        [云端实现] 删除场景。

        由于云端API需要场景ID而不是名字，这里会先获取场景列表，
        根据场景名字查找对应的ID，然后删除场景。
        注意：此方法可能需要特殊权限，如果API不支持将返回错误。
        """
        # 首先获取场景列表以找到对应的场景ID
        scenes = await self._async_get_scene_list(agt)

        scene_id = next(
            (scene.get("id") for scene in scenes if scene.get("name") == scene_name),
            None,
        )
        if not scene_id:
            _LOGGER.error("未找到名为 '%s' 的场景", scene_name)
            return -1

        _LOGGER.info("找到场景 '%s'，ID: %s，正在删除...", scene_name, scene_id)

        # 使用场景ID删除场景
        params = {
            HUB_ID_KEY: agt,
            "id": scene_id,
        }
        response = await self._async_call_api("SceneDel", params, api_path="/api")
        return self._get_code_from_response(response, "SceneDel")

    async def _async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """
        [云端实现] 获取场景列表。(API: SceneGet)
        此方法通过调用已存在的 get_scene_list_async 来实现基类的抽象方法。
        """
        return await self.get_scene_list_async(agt)

    async def _async_get_room_list(self, agt: str) -> list[dict[str, Any]]:
        """
        [云端实现] 获取房间列表。(API: RoomGet)
        此方法通过调用已存在的 get_room_list_async 来实现基类的抽象方法。
        """
        return await self.get_room_list_async(agt)

    async def _async_get_hub_list(self) -> list[dict[str, Any]]:
        """
        [云端实现] 获取中枢列表。(API: AgtGetList)
        此方法通过调用已存在的 get_agt_list_async 来实现基类的抽象方法。
        """
        return await self.get_agt_list_async()

    async def _async_change_device_icon(self, device_id: str, icon: str) -> int:
        """
        [云端实现] 修改设备图标。
        注意：此功能可能需要特殊权限，如果API不支持将返回错误。
        """
        # 尝试使用可能的API端点进行设备图标修改
        params = {
            DEVICE_ID_KEY: device_id,
            "icon": icon,
        }
        response = await self._async_call_api("EpSetIcon", params, api_path="/api")
        return self._get_code_from_response(response, "EpSetIcon")

    async def _async_set_device_eeprom(
        self, device_id: str, key: str, value: Any
    ) -> int:
        """
        [云端实现] 设置设备EEPROM。
        注意：此功能可能需要特殊权限，如果API不支持将返回错误。
        """
        params = {
            DEVICE_ID_KEY: device_id,
            "key": key,
            "value": value,
        }
        response = await self._async_call_api("EpSetEeprom", params, api_path="/api")
        return self._get_code_from_response(response, "EpSetEeprom")

    async def _async_add_device_timer(
        self, device_id: str, cron_info: str, key: str
    ) -> int:
        """
        [云端实现] 为设备添加定时器。
        注意：此功能可能需要特殊权限，如果API不支持将返回错误。
        """
        params = {
            DEVICE_ID_KEY: device_id,
            "cron": cron_info,
            "key": key,
        }
        response = await self._async_call_api("EpAddTimer", params, api_path="/api")
        return self._get_code_from_response(response, "EpAddTimer")

    async def _async_ir_control(self, device_id: str, options: dict) -> int:
        """
        [云端实现] 通过SuperBowl红外API控制红外设备。
        使用documented SendKeys或SendACKeys API根据设备类型发送控制命令。
        """
        # 从options中提取必要参数
        agt = options.get("agt")
        me = options.get("me") or device_id
        category = options.get("category")
        brand = options.get("brand")

        if not all([agt, category, brand]):
            _LOGGER.error(
                "红外控制缺少必要参数: agt=%s, category=%s, brand=%s",
                agt,
                category,
                brand,
            )
            return -1

        # 确保options中包含正确的me参数
        options = dict(options)  # 创建副本避免修改原始字典
        options["me"] = me

        # 如果是空调类型，使用SendACKeys API
        if category == "ac":
            return await self._send_ac_keys_api(options)
        else:
            # 普通设备使用SendKeys API
            return await self._send_ir_keys_api(options)

    async def _send_ir_keys_api(self, options: dict) -> int:
        """发送普通红外按键API调用。"""
        send_params = {
            "agt": options["agt"],
            "me": options["me"],
            "category": options["category"],
            "brand": options["brand"],
            "keys": self._dump_ir_keys(options.get("keys", "POWER")),
        }

        # 如果指定了ai参数，使用已有遥控器
        if "ai" in options:
            send_params["ai"] = options["ai"]
        elif "idx" in options:
            send_params["idx"] = options["idx"]

        response = await self._async_call_api(
            "SendKeys", send_params, api_path="/irapi"
        )
        return self._get_code_from_response(response, "SendKeys")

    async def _send_ac_keys_api(self, options: dict) -> int:
        """发送空调红外按键API调用。(API: SendACKeys，超级碗 PDF p23-26)

        只发送调用方给出的状态字段，不代填默认值。
        """
        ac_params = {
            "agt": options["agt"],
            "me": options["me"],
            "category": options["category"],
            "brand": options["brand"],
        }
        for field in ("key", "power", "mode", "temp", "wind", "swing"):
            if field in options:
                ac_params[field] = options[field]

        # 处理可选的keyDetail参数 (根据官方API文档)
        if "keyDetail" in options:
            ac_params["keyDetail"] = options["keyDetail"]

        # 如果指定了ai参数，使用已有遥控器
        if "ai" in options:
            ac_params["ai"] = options["ai"]
        elif "idx" in options:
            ac_params["idx"] = options["idx"]

        response = await self._async_call_api(
            "SendACKeys", ac_params, api_path="/irapi"
        )
        return self._get_code_from_response(response, "SendACKeys")

    async def _async_send_ir_code(
        self, device_id: str, ir_data: list | bytes | dict
    ) -> int:
        """
        [云端实现] 使用SuperBowl SendCodes API发送原始红外码。
        根据文档，此API用于发射获取到的红外码数据，且必须提供超级碗
        agt 和 me。没有 agt 时不能构造合法请求。
        """
        agt = ""
        me = device_id
        raw_codes = ir_data

        if isinstance(ir_data, dict):
            agt = str(ir_data.get("agt") or "")
            me = str(ir_data.get("me") or device_id)
            raw_codes = ir_data.get(
                "codes", ir_data.get("data", ir_data.get("keys", b""))
            )

        if not agt:
            _LOGGER.error(
                "SendCodes requires documented SuperBowl agt; refusing to send "
                "raw IR code for me=%s without agt",
                me,
            )
            return -1

        # 准备红外码数据格式
        if isinstance(raw_codes, str):
            keys_data = raw_codes
        elif isinstance(raw_codes, bytes):
            hex_data = raw_codes.hex().upper()
            keys_data = json.dumps(
                [{"param": {"data": hex_data, "type": IR_CODE_TYPE_STANDARD}}]
            )
        elif isinstance(raw_codes, list):
            if raw_codes and all(isinstance(item, dict) for item in raw_codes):
                keys_data = json.dumps(raw_codes)
            else:
                hex_data = "".join(f"{int(b):02X}" for b in raw_codes)
                keys_data = json.dumps(
                    [{"param": {"data": hex_data, "type": IR_CODE_TYPE_STANDARD}}]
                )
        else:
            hex_data = str(raw_codes)
            keys_data = json.dumps(
                [{"param": {"data": hex_data, "type": IR_CODE_TYPE_STANDARD}}]
            )

        params = {
            "agt": agt,
            "me": me,
            "keys": keys_data,
        }

        response = await self._async_call_api("SendCodes", params, api_path="/irapi")
        return self._get_code_from_response(response, "SendCodes")

    async def _async_ir_raw_control(self, device_id: str, raw_data: str) -> int:
        """
        [云端实现] 发送原始红外控制数据。
        注意：此功能可能需要特殊权限，如果API不支持将返回错误。
        """
        params = {
            DEVICE_ID_KEY: device_id,
            "rawdata": raw_data,
        }
        response = await self._async_call_api("IrRawControl", params, api_path="/irapi")
        return self._get_code_from_response(response, "IrRawControl")

    async def _async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """
        [云端实现] 使用SuperBowl GetRemoteList API获取红外遥控器列表。
        根据文档，此API用于获取超级碗上的遥控器列表。
        """
        return await self.get_ir_remote_list_async(agt)

    # ====================================================================
    # F2b 补齐：云平台服务接口与云端超级碗标准可选能力
    # ====================================================================

    async def _async_get_all_agts(self) -> list[dict[str, Any]]:
        """[云端实现] 获取账号下所有智慧中心。(API: EpGetAllAgts，云平台 PDF p26-27)"""
        response = await self._async_call_api("EpGetAllAgts", api_path="/api")
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def _async_get_agt_state(self, agt: str) -> dict[str, Any]:
        """[云端实现] 获取智慧中心状态。(API: EpGetAgtState，云平台 PDF p62-63)"""
        response = await self._async_call_api(
            "EpGetAgtState", {HUB_ID_KEY: agt}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def _async_add_agt(self, sn: str, name: str) -> list[dict[str, Any]]:
        """[云端实现] 增加智慧中心。(API: EpAddAgt，云平台 PDF p22-23)"""
        response = await self._async_call_api(
            "EpAddAgt", {"sn": sn, "name": name}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def _async_add_device(
        self, agt: str, optarg: Mapping[str, Any] | str | None = None
    ) -> dict[str, Any]:
        """[云端实现] 添加射频或 ZigBee 设备。(API: EpAdd，云平台 PDF p28-31、ZigBee PDF p30-32)"""
        params: dict[str, Any] = {HUB_ID_KEY: agt}
        normalized_optarg = self._normalize_optional_json_object_param(optarg)
        if normalized_optarg is not None:
            params["optarg"] = normalized_optarg
        timeout = self._resolve_zigbee_optarg_timeout(
            optarg,
            default_period=_ZIGBEE_EP_ADD_DEFAULT_PERIOD,
            max_period=_ZIGBEE_EP_ADD_MAX_PERIOD,
        )
        if timeout != HTTP_TIMEOUT:
            response = await self._async_call_api(
                "EpAdd", params, api_path="/api", timeout=timeout
            )
        else:
            response = await self._async_call_api("EpAdd", params, api_path="/api")
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def _async_remove_device(
        self,
        agt: str,
        me: str,
        optarg: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[云端实现] 删除设备。(API: EpRemove，云平台 PDF p32-33、ZigBee PDF p33-35)"""
        params: dict[str, Any] = {HUB_ID_KEY: agt, DEVICE_ID_KEY: me}
        normalized_optarg = self._normalize_optional_json_object_param(optarg)
        if normalized_optarg is not None:
            params["optarg"] = normalized_optarg
        timeout = self._resolve_zigbee_optarg_timeout(
            optarg,
            default_period=_ZIGBEE_EP_REMOVE_DEFAULT_PERIOD,
            max_period=_ZIGBEE_EP_REMOVE_MAX_PERIOD,
        )
        if timeout != HTTP_TIMEOUT:
            response = await self._async_call_api(
                "EpRemove", params, api_path="/api", timeout=timeout
            )
        else:
            response = await self._async_call_api("EpRemove", params, api_path="/api")
        return self._get_code_from_response(response, "EpRemove")

    async def _async_search_smart(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """[云端实现] 搜索附近智慧设备。(API: EpSearchSmart，云平台 PDF p57-59)"""
        response = await self._async_call_api(
            "EpSearchSmart", {HUB_ID_KEY: agt, "mode": mode}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def _async_add_smart(
        self, agt: str, lsid: str, ip: str, name: str
    ) -> str:
        """[云端实现] 添加附近智慧设备。(API: EpAddSmart，云平台 PDF p60-61)"""
        response = await self._async_call_api(
            "EpAddSmart",
            {HUB_ID_KEY: agt, "lsid": lsid, "ip": ip, "name": name},
            api_path="/api",
        )
        message = response.get("message")
        return str(message) if message is not None else ""

    async def _async_search_idev(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """[云端实现] 搜索附近 IP 网络设备。(API: EpSearchIDev，云平台 PDF p79-81)"""
        response = await self._async_call_api(
            "EpSearchIDev", {HUB_ID_KEY: agt, "mode": mode}, api_path="/api"
        )
        message = response.get("message")
        return message if isinstance(message, list) else []

    async def _async_add_idev(
        self,
        agt: str,
        uuid: str,
        dev_type: str,
        host: str,
        port: int,
        name: str,
        *,
        user: str | None = None,
        pwd: str | None = None,
    ) -> str:
        """[云端实现] 添加附近 IP 网络设备。(API: EpAddIDev，云平台 PDF p81-84)"""
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            "uuid": uuid,
            "devType": dev_type,
            "host": host,
            "port": port,
            "name": name,
        }
        if user is not None:
            params["user"] = user
        if pwd is not None:
            params["pwd"] = pwd
        response = await self._async_call_api("EpAddIDev", params, api_path="/api")
        message = response.get("message")
        return str(message) if message is not None else ""

    async def _async_ep_cmd(
        self,
        agt: str,
        me: str,
        cmd: str,
        cmdargs: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[云端实现] 控制设备高级命令。(API: EpCmd，云平台 PDF p64-66)"""
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "cmd": cmd,
        }
        if cmdargs is not None:
            params["cmdargs"] = self._dump_json_object_param(cmdargs)
        response = await self._async_call_api("EpCmd", params, api_path="/api")
        return self._get_code_from_response(response, "EpCmd")

    async def _async_get_device_attrs(
        self, agt: str, me: str, attr_names: Sequence[str] | str
    ) -> dict[str, Any]:
        """[云端实现] 获取设备扩展属性。(API: EpGetAttrs，云平台 PDF p70-71)"""
        params = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "attrNames": self._dump_ir_keys(
                attr_names if isinstance(attr_names, str) else list(attr_names)
            ),
        }
        response = await self._async_call_api("EpGetAttrs", params, api_path="/api")
        message = response.get("message")
        return message if isinstance(message, dict) else {}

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
        """[云端实现] 批量快速设置多个设备属性。(API: EpBatchSet，云平台 PDF p74-78)"""
        serialized = (
            io_items
            if isinstance(io_items, str)
            else self._dump_json_param([dict(item) for item in io_items])
        )
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            "ioItems": serialized,
        }
        if speed is not None:
            params["speed"] = speed
        if retry is not None:
            params["retry"] = retry
        if check_io_stat is not None:
            params["checkIoStat"] = check_io_stat
        if uid is not None:
            params["uid"] = uid
        response = await self._async_call_api("EpBatchSet", params, api_path="/api")
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def _async_nature_ctl(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """[云端实现] 查询/设置 Nature 面板配置。(API: NatureCtl，云平台 PDF p108-114)"""
        params: dict[str, Any] = {HUB_ID_KEY: agt, "act": act}
        if actargs is not None:
            params["actargs"] = self._dump_json_object_param(actargs)
        response = await self._async_call_api("NatureCtl", params, api_path="/api")
        message = response.get("message")
        if isinstance(message, (dict, str)):
            return message
        return {} if message is None else str(message)

    async def _async_add_ir_remote(
        self,
        agt: str,
        me: str,
        category: str,
        brand: str,
        idx: str,
        name: str,
        *,
        ext_loc: Mapping[str, Any] | str | None = None,
    ) -> str:
        """[云端实现] 添加遥控器到超级碗。(API: AddRemote，超级碗 PDF p14-15)"""
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "category": category,
            "brand": brand,
            "idx": idx,
            "name": name,
        }
        normalized_ext_loc = self._normalize_optional_ext_loc_param(ext_loc)
        if normalized_ext_loc is not None:
            params["ext_loc"] = normalized_ext_loc
        response = await self._async_call_api("AddRemote", params, api_path="/irapi")
        message = response.get("message")
        return str(message) if message is not None else ""

    async def _async_del_ir_remote(self, agt: str, remote_id: str) -> int:
        """[云端实现] 从超级碗删除遥控器。(API: DelRemote，超级碗 PDF p16-17)"""
        response = await self._async_call_api(
            "DelRemote",
            {HUB_ID_KEY: agt, "id": remote_id},
            api_path="/irapi",
        )
        return self._get_code_from_response(response, "DelRemote")

    async def _async_set_ir_remote_name(
        self,
        agt: str,
        remote_id: str,
        name: str | None = None,
        *,
        ext_loc: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[云端实现] 修改超级碗遥控器名称或 ext_loc。(API: SetRemoteName，超级碗 PDF p18-19)

        注：p18 参数表误印为 ai，但 p19 的请求范例、签名原始串与 ext_loc 提示
        （及本地 Web 超级碗 PDF p5-6）均统一使用 id。
        """
        normalized_name = (
            name if isinstance(name, str) and name.strip() else None
        )
        normalized_ext_loc = self._normalize_optional_ext_loc_param(ext_loc)
        if normalized_name is None and normalized_ext_loc is None:
            raise ValueError("必须提供 name 或 ext_loc 参数")
        params: dict[str, Any] = {HUB_ID_KEY: agt, "id": remote_id}
        if normalized_name is not None:
            params["name"] = normalized_name
        if normalized_ext_loc is not None:
            params["ext_loc"] = normalized_ext_loc
        response = await self._async_call_api(
            "SetRemoteName", params, api_path="/irapi"
        )
        return self._get_code_from_response(response, "SetRemoteName")

    async def _async_send_remotes_keys(
        self,
        agt: str,
        me: str,
        keys: Sequence[Mapping[str, Any]],
    ) -> int:
        """[云端实现] 一次下发多遥控器多按键指令。(API: SendRemotesKeys，超级碗 PDF p29-31)

        文档规定多级表字段 ``keys`` 不参与签名，仅随请求体 params 原样发送。
        """
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "keys": [dict(item) for item in keys],
        }
        response = await self._async_call_api(
            "SendRemotesKeys",
            params,
            api_path="/irapi",
            exclude_sign_keys=("keys",),
        )
        return self._get_code_from_response(response, "SendRemotesKeys")

    async def _async_get_ir_remote(
        self, agt: str, ai: str, need_keys: int = 0
    ) -> dict[str, Any]:
        """[云端实现] 获取超级碗遥控器信息。(API: GetRemote，超级碗 PDF p38-40)"""
        response = await self._async_call_api(
            "GetRemote",
            {HUB_ID_KEY: agt, "ai": ai, "needKeys": need_keys},
            api_path="/irapi",
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def _async_get_ac_remote_state(
        self, agt: str, ai: str
    ) -> dict[str, Any]:
        """[云端实现] 获取空调遥控器当前设置。(API: GetACRemoteState，超级碗 PDF p41-42)"""
        response = await self._async_call_api(
            "GetACRemoteState",
            {HUB_ID_KEY: agt, "ai": ai},
            api_path="/irapi",
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    # ====================================================================
    # F2c-2 补齐：云端 ZigBeeCtl 用户态白名单接口（ZigBeeAPI PDF v2.4）
    # ====================================================================

    async def _async_zigbee_ctl(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | None = None,
        *,
        sensitive_payload: bool = False,
    ) -> dict[str, Any]:
        """[云端实现] 受白名单保护的 ZigBeeCtl 内部调度（ZigBeeAPI PDF p9-12）。"""
        if act not in _CLOUD_ZIGBEE_ALLOWED_ACTS:
            raise ValueError(f"不允许的云端 ZigBeeCtl 动作: {act!r}")
        params: dict[str, Any] = {HUB_ID_KEY: agt, "act": act}
        if actargs is not None:
            params["actargs"] = self._dump_json_object_param(actargs)
        return await self._async_call_api(
            "ZigBeeCtl",
            params,
            api_path="/api",
            sensitive_payload=sensitive_payload,
        )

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
        """[云端实现] ZigBeeCtl.ExecuteDoorLockCommand（ZigBeeAPI PDF p18-22、p42-50）。"""
        actargs: dict[str, Any] = {
            **self._build_zigbee_target_args(me, idx),
            "zcl": self._validate_zigbee_uint(zcl, "zcl", 0xFFFF),
            "endpoint": self._validate_zigbee_uint(endpoint, "endpoint", 0xFF),
            "command": self._validate_zigbee_uint(command, "command", 0xFFFF),
            "command_data": self._validate_zigbee_byte_sequence(
                command_data, allow_empty=True
            ),
        }
        response = await self._async_zigbee_ctl(
            agt,
            "ExecuteDoorLockCommand",
            actargs,
            sensitive_payload=True,
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def _async_zigbee_set_command(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
        zcl: int,
        endpoint: int,
        command_data: Sequence[int],
    ) -> int:
        """[云端实现] ZigBeeCtl.SetCommand（ZigBeeAPI PDF v2.4 p12、p24-26）。"""
        actargs: dict[str, Any] = {
            **self._build_zigbee_target_args(me, idx),
            "zcl": self._validate_zigbee_uint(zcl, "zcl", 0xFFFF),
            "endpoint": self._validate_zigbee_uint(endpoint, "endpoint", 0xFF),
            "commandData": self._validate_zigbee_byte_sequence(
                command_data, allow_empty=False
            ),
        }
        response = await self._async_zigbee_ctl(agt, "SetCommand", actargs)
        return self._get_code_from_response(response, "ZigBeeCtl")

    async def _async_zigbee_cancel_command(self, agt: str) -> int:
        """[云端实现] ZigBeeCtl.CancelCommand（ZigBeeAPI PDF p11、p15）。"""
        response = await self._async_zigbee_ctl(agt, "CancelCommand")
        return self._get_code_from_response(response, "ZigBeeCtl")

    async def _async_zigbee_refresh_node_info(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
    ) -> int:
        """[云端实现] ZigBeeCtl.RefreshNodeInfo（ZigBeeAPI PDF p12、p18）。"""
        actargs = self._build_zigbee_target_args(me, idx)
        response = await self._async_zigbee_ctl(agt, "RefreshNodeInfo", actargs)
        return self._get_code_from_response(response, "ZigBeeCtl")

    # ====================================================================
    # 高层 cover/climate 等设备控制方法现已移至 `client_base.py` 中，
    # 并由该类继承；light/switch/button 写路径由各平台通过 Gen2
    # command metadata 派发。
    # ====================================================================

    # ====================================================================
    # 内部工具方法
    # ====================================================================

    async def _post_and_parse(
        self,
        url: str,
        data: dict,
        headers: dict,
        *,
        timeout: float = HTTP_TIMEOUT,
    ) -> dict:
        """一个辅助函数，用于发送POST请求并解析JSON响应。"""
        try:
            payload = json.dumps(data)
            if timeout != HTTP_TIMEOUT:
                response_text = await self._post_async(
                    url, payload, headers, timeout=timeout
                )
            else:
                response_text = await self._post_async(url, payload, headers)
            return json.loads(response_text)
        except TimeoutError as e:
            _LOGGER.error("POST请求到 %s 超时（%g 秒）", url, timeout)
            raise LifeSmartConnectionError(f"请求超时（{timeout:g} 秒）") from e
        except ClientError as e:
            _LOGGER.error("POST请求到 %s 时发生网络错误: %s", url, e)
            raise LifeSmartConnectionError(f"网络请求失败: {e}") from e
        except json.JSONDecodeError as e:
            _LOGGER.error("解析来自 %s 的响应时发生JSON错误: %s", url, e)
            raise LifeSmartResponseError(f"JSON解析失败: {e}") from e

    async def _post_async(
        self,
        url: str,
        data: str,
        headers: dict,
        *,
        timeout: float = HTTP_TIMEOUT,
    ) -> str:
        """使用 Home Assistant 的共享客户端会话发送 POST 请求。"""
        session = async_get_clientsession(self.hass)
        async with session.post(
            url,
            data=data,
            headers=headers,
            timeout=ClientTimeout(total=timeout),
        ) as response:
            response.raise_for_status()
            return await response.text()

    def _get_api_url(self) -> str:
        """返回基础 API URL：优先用授权返回的服务地址，没有时按区域代码拼接。

        PDF 范例的服务地址以斜杠结尾（云平台服务接口 p10），实际返回过不带斜杠的，
        两种都接受。协议固定为 HTTPS（p13），其他取值不使用。
        """
        if self._svrurl and self._svrurl.startswith("https://"):
            return self._svrurl.rstrip("/")
        if not self._region or self._region.upper() == "AUTO":
            return "https://api.ilifesmart.com/app"
        return f"https://api.{self._region.lower()}.ilifesmart.com/app"

    def _mask_identity(self, message: str) -> str:
        """遮掉服务端错误原文中的账号与凭据；原文会显示在界面上。

        原文里的账号可能是数字 ID，与登录填写的手机号或邮箱不同，所以长数字也遮掉。
        """
        for value in (
            self._userid,
            self._apppassword,
            self._usertoken,
            self._apptoken,
            self._appkey,
        ):
            if value:
                message = message.replace(str(value), "***")
        return re.sub(r"\d{6,}", "***", message)

    @staticmethod
    def _dump_json_param(value: list | dict) -> str:
        """把列表或字典参数转成 JSON 字符串；与 PDF 签名范例一致，不含空格。"""
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def _dump_json_object_param(cls, value: Mapping[str, Any] | str) -> str:
        """把字典参数转成紧凑 JSON 字符串，已是字符串时原样返回。"""
        if isinstance(value, str):
            return value
        return cls._dump_json_param(dict(value))

    @classmethod
    def _normalize_optional_json_object_param(
        cls, value: Mapping[str, Any] | str | None
    ) -> str | None:
        """将可选的 JSON 对象参数归一化：None、空串与纯空白返回 None，其余序列化。"""
        normalized = normalize_optional_json_object(value, allow_empty=True)
        if normalized is None:
            return None
        return cls._dump_json_object_param(normalized)

    @classmethod
    def _normalize_optional_ext_loc_param(
        cls, value: Mapping[str, Any] | str | None
    ) -> str | None:
        """归一化可选 ext_loc：None、空白、空字典 {} 与空对象串 '{}' 均返回 None。"""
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
            return (
                cls._dump_json_param(normalized) if normalized is not None else None
            )
        raise ValueError("ext_loc 必须是字典或字符串")

    @staticmethod
    def _resolve_zigbee_optarg_timeout(
        optarg: Mapping[str, Any] | str | None,
        *,
        default_period: int,
        max_period: int,
    ) -> float:
        """按云端 ZigBeeAPI PDF v2.4 p31/p34 计算 EpAdd/EpRemove 请求超时。"""
        if optarg is None:
            return HTTP_TIMEOUT
        parsed: Any
        if isinstance(optarg, Mapping):
            parsed = optarg
        elif isinstance(optarg, str):
            text = optarg.strip()
            if not text:
                return HTTP_TIMEOUT
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return HTTP_TIMEOUT
            if not isinstance(parsed, Mapping):
                return HTTP_TIMEOUT
        else:
            return HTTP_TIMEOUT

        cls_value = parsed.get("cls")
        if not isinstance(cls_value, str) or cls_value.strip().upper() != "ZG":
            return HTTP_TIMEOUT

        exarg = parsed.get("exarg")
        raw_period = exarg.get("period") if isinstance(exarg, Mapping) else None
        if (
            isinstance(raw_period, (int, float))
            and not isinstance(raw_period, bool)
            and math.isfinite(raw_period)
            and raw_period > 0
        ):
            period: float = min(raw_period, max_period)
        else:
            period = default_period
        return max(HTTP_TIMEOUT, period + _ZIGBEE_OPTARG_TIMEOUT_BUFFER)

    @classmethod
    def _dump_ir_keys(cls, keys: str | list[str]) -> str:
        """把按键转成 SendKeys 要求的 JSON 列表字符串（超级碗 PDF p20-22）。

        已经是 JSON 列表的字符串原样使用，其他字符串视为单个按键名。
        """
        if isinstance(keys, list):
            return cls._dump_json_param(keys)
        try:
            if isinstance(json.loads(keys), list):
                return keys
        except json.JSONDecodeError:
            pass
        return cls._dump_json_param([keys])

    @staticmethod
    def _get_code_from_response(response: dict, method_name: str) -> int:
        """用于从“设置”类API的响应中安全地提取和转换'code'。"""
        if not isinstance(response, dict):
            _LOGGER.warning("%s: API响应不是预期的字典类型: %s", method_name, response)
            return -1

        code_val = response.get("code")
        if code_val is None:
            _LOGGER.warning("%s: API响应中缺少 'code' 字段: %s", method_name, response)
            return -1

        try:
            return int(code_val)
        except (ValueError, TypeError):
            _LOGGER.error(
                "%s: API返回的 'code' 字段不是有效的整数: %s", method_name, code_val
            )
            return -1

    @staticmethod
    def _get_signature(data: str) -> str:
        """根据传入的原始串计算MD5签名。"""
        return hashlib.md5(data.encode("utf-8")).hexdigest()

    @staticmethod
    def _generate_header() -> dict[str, str]:
        """生成默认的 HTTP 头部。"""
        return {"Content-Type": "application/json"}
