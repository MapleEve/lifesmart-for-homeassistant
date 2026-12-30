"""由 @MapleEve 实现的 LifeSmart 云端客户端。

此模块提供 ``LifeSmartOpenAPIClient`` 类，用于封装与 LifeSmart 云端 API 的核心交互：
- 认证、令牌刷新、WSS 鉴权与请求签名；
- 集中 HTTP 传输、错误码映射与日志脱敏；
- 基础设备读写、单/多 IO 命令与场景控制。

超级碗红外接口见 ``openapi_ir.py``，扩展网关/设备/Nature 与 ZigBeeCtl 接口见
``openapi_devices.py``。
"""

from collections.abc import Collection, Mapping
import hashlib
import json
import re
import time
from typing import Any, Optional
from urllib.parse import urlsplit

from aiohttp import ClientTimeout
from aiohttp.client_exceptions import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..client_base import LifeSmartClientBase
from ..const import (
    CONF_LIFESMART_SVRRGNID,
    CONF_LIFESMART_SVRURL,
    DEVICE_ID_KEY,
    HTTP_TIMEOUT,
    HUB_ID_KEY,
    SUBDEVICE_INDEX_KEY,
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
from .openapi_devices import OpenAPIDevicesMixin
from .openapi_ir import OpenAPIIRMixin

_LOGGER = get_logger(__name__)

_IR_CATALOG_FIXED_IDENTITY = "10001"
_IR_CATALOG_METHODS = {
    "GetCategory",
    "GetBrands",
    "GetRemoteIdxs",
    "GetCodes",
    "GetACCodes",
}

# 服务代号对应的主机（云平台服务接口 PDF v1.40 p126、p150）；欧洲区在这两页写作
# EUROPE，在附录 1（p146-149）写作 EUR。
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
    "MIDEAST": "mideast.api.ilifesmart.com",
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


class LifeSmartOpenAPIClient(
    OpenAPIIRMixin,
    OpenAPIDevicesMixin,
    LifeSmartClientBase,
):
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

        这是一个两步认证过程，首先用密码获取临时令牌，然后用临时令牌换取长期的用户令牌 (usertoken)。
        此方法处理 /auth.login 和 /auth.do_auth 两个特殊的、无签名的端点。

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
    # 基础设备读写、命令与场景接口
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

    # ====================================================================
    # 基类核心抽象方法与场景能力实现
    # ====================================================================

    async def _async_get_all_devices(
        self, timeout=HTTP_TIMEOUT
    ) -> list[dict[str, Any]]:
        """[云端实现] 通过调用 EpGetAll API 获取所有设备信息。"""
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
        raise LifeSmartResponseError("EpGetAll 未返回设备列表")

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
        """[云端实现] 发送单个IO口命令。"""
        if non_volatile:
            return await self.set_single_ep_async(
                agt, me, idx, command_type, val, non_volatile=True
            )
        return await self.set_single_ep_async(agt, me, idx, command_type, val)

    async def _async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """[云端实现] 同时发送多个IO口的命令。"""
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

    async def _async_add_scene(self, agt: str, scene_name: str, actions: str) -> int:
        """[云端实现] 创建新场景。"""
        params = {
            HUB_ID_KEY: agt,
            "name": scene_name,
            "actions": actions,
        }
        response = await self._async_call_api("SceneAdd", params, api_path="/api")
        return self._get_code_from_response(response, "SceneAdd")

    async def _async_delete_scene(self, agt: str, scene_name: str) -> int:
        """[云端实现] 删除场景（按名称查找场景 ID 后调用 SceneDel）。"""
        scenes = await self._async_get_scene_list(agt)

        scene_id = next(
            (scene.get("id") for scene in scenes if scene.get("name") == scene_name),
            None,
        )
        if not scene_id:
            _LOGGER.error("未找到名为 '%s' 的场景", scene_name)
            return -1

        _LOGGER.info("找到场景 '%s'，ID: %s，正在删除...", scene_name, scene_id)

        params = {
            HUB_ID_KEY: agt,
            "id": scene_id,
        }
        response = await self._async_call_api("SceneDel", params, api_path="/api")
        return self._get_code_from_response(response, "SceneDel")

    async def _async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """[云端实现] 获取场景列表。(API: SceneGet)"""
        return await self.get_scene_list_async(agt)

    async def _async_get_room_list(self, agt: str) -> list[dict[str, Any]]:
        """[云端实现] 获取房间列表。(API: RoomGet)"""
        return await self.get_room_list_async(agt)

    async def _async_get_hub_list(self) -> list[dict[str, Any]]:
        """[云端实现] 获取中枢列表。(API: AgtGetList)"""
        return await self.get_agt_list_async()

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
        if self._region.lower() == "mideast":
            return "https://mideast.api.ilifesmart.com/app"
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
            return cls._dump_json_param(normalized) if normalized is not None else None
        raise ValueError("ext_loc 必须是字典或字符串")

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
