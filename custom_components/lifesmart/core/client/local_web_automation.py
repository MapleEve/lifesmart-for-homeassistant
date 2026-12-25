"""LifeSmart 本地 Web 自动化、收藏与超级碗红外子协议 Mixin。

本模块承接 ``LifeSmartLocalWebClient`` 的三组专有子协议域：
- AIAPI 分册：GetAllAIs / GetAI / CreateAI / ModifyAI / DeleteAI / ControlAI；
- FavAPI 分册：FavGetAll / FavGetOne / FavAddOne / FavSetOne / FavRemoveOne；
- 超级碗分册：本地红外遥控器管理、按键/原始码发送与学习等 14 个接口。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from ..const import (
    DEVICE_ID_KEY,
    DOMAIN,
    HTTP_TIMEOUT,
    HUB_ID_KEY,
    IR_CODE_TYPE_STANDARD,
)
from ..exceptions import LifeSmartResponseError


class LocalWebAutomationMixin:
    """本地 Web AIAPI、FavAPI 与超级碗红外子协议 Mixin。"""

    # -------------------------------------------------------------- 序列化辅助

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

    # --------------------------------------------------------------- AI 管理

    async def _async_get_all_ais(self, agt: str) -> list[dict[str, Any]]:
        """GetAllAIs（AIAPI PDF p17-18）：返回全部 AI 配置并转换网关公开标识。"""
        self._real_gateway(agt)
        message = await self._request("GetAllAIs", {})
        if not isinstance(message, list):
            raise LifeSmartResponseError("GetAllAIs 的应答里没有 AI 列表")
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

    async def _async_get_favorite(self, agt: str, fav_id: str) -> dict[str, Any]:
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

    # ------------------------------------------------------------ 本地超级碗红外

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

    async def _async_get_custom_ir_keys(self, agt: str, ai: str) -> dict[str, str]:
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
            local_items.append({k: v for k, v in item.items() if k != "brand"})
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
        raw_codes = ir_data.get("keys", ir_data.get("codes", ir_data.get("data")))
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
        message = await self._request("GetRemote", {"ai": ai, "needKeys": need_keys})
        return message if isinstance(message, dict) else {}

    async def _async_get_ac_remote_state(self, agt: str, ai: str) -> dict[str, Any]:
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
