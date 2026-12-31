"""LifeSmart 云端 OpenAPI 超级碗与红外子协议 Mixin。

本模块承接 ``LifeSmartOpenAPIClient`` 的 ``/irapi`` 红外码库查询、遥控器管理与
按键/空调/原始红外码发送接口。核心 HTTP 请求与签名仍由 ``openapi_client.py``
的 ``_async_call_api`` 统一执行。
"""

from collections.abc import Mapping, Sequence
import json
from typing import Any

from ..const import DEVICE_ID_KEY, HUB_ID_KEY, IR_CODE_TYPE_STANDARD
from ..log_redaction import get_logger

_LOGGER = get_logger(__name__)


class OpenAPIIRMixin:
    """云端 OpenAPI 超级碗红外与码库子协议 Mixin。"""

    supports_ir_ac_control: bool = True

    # ====================================================================
    # 红外码库与遥控器查询接口 (/irapi)
    # ====================================================================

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
    # 红外发送与遥控器管理能力实现
    # ====================================================================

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
        """[云端实现] 发送一个红外按键命令。(API: SendKeys)"""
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

    async def _async_ir_control(self, device_id: str, options: dict) -> int:
        """[云端实现] 通过SuperBowl红外API控制红外设备。

        使用 documented SendKeys 或 SendACKeys API 根据设备类型发送控制命令。
        """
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

        options = dict(options)  # 创建副本避免修改原始字典
        options["me"] = me

        if category == "ac":
            return await self._send_ac_keys_api(options)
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

        if "keyDetail" in options:
            ac_params["keyDetail"] = options["keyDetail"]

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
        """[云端实现] 使用SuperBowl SendCodes API发送原始红外码。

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
        """[云端实现] 发送原始红外控制数据。"""
        params = {
            DEVICE_ID_KEY: device_id,
            "rawdata": raw_data,
        }
        response = await self._async_call_api("IrRawControl", params, api_path="/irapi")
        return self._get_code_from_response(response, "IrRawControl")

    async def _async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """[云端实现] 使用SuperBowl GetRemoteList API获取红外遥控器列表。"""
        return await self.get_ir_remote_list_async(agt)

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
        normalized_name = name if isinstance(name, str) and name.strip() else None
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

    async def _async_get_ac_remote_state(self, agt: str, ai: str) -> dict[str, Any]:
        """[云端实现] 获取空调遥控器当前设置。(API: GetACRemoteState，超级碗 PDF p41-42)"""
        response = await self._async_call_api(
            "GetACRemoteState",
            {HUB_ID_KEY: agt, "ai": ai},
            api_path="/irapi",
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}
