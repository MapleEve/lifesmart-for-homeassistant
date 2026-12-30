"""LifeSmart 云端 OpenAPI 扩展设备管理与 ZigBeeCtl 子协议 Mixin。

本模块承接 ``LifeSmartOpenAPIClient`` 的扩展管理接口：
- 网关/子设备/智慧设备/IDev 管理（EpGetAllAgts / EpGetAgtState / EpAddAgt /
  EpAdd / EpRemove / EpSearchSmart / EpAddSmart / EpSearchIDev / EpAddIDev）；
- 设备扩展命令/属性/批量设置/Nature 面板/只读配置（EpCmd / EpSetVar / EpGetAttrs /
  EpSetAttrs / EpBatchSet / NatureCtl / EpConfigAgt 只读查询 / EpSetIcon /
  EpSetEeprom / EpAddTimer）；
- ZigBeeCtl 白名单动作（ExecuteDoorLockCommand / SetCommand / CancelCommand /
  RefreshNodeInfo）。
"""

from collections.abc import Mapping, Sequence
import json
import math
from typing import Any

from ..const import DEVICE_ID_KEY, HTTP_TIMEOUT, HUB_ID_KEY
from ..validation import (
    is_non_empty_str,
    normalize_attr_metas,
    normalize_byte_array,
    normalize_need_detailed,
    parse_json_object,
    validate_hub_config_query,
    validate_int32,
)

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


class OpenAPIDevicesMixin:
    """云端 OpenAPI 扩展设备/网关/Nature 管理与 ZigBeeCtl Mixin。"""

    # ====================================================================
    # 扩展设备配置接口
    # ====================================================================

    async def _async_change_device_icon(self, device_id: str, icon: str) -> int:
        """[云端实现] 修改设备图标。"""
        params = {
            DEVICE_ID_KEY: device_id,
            "icon": icon,
        }
        response = await self._async_call_api("EpSetIcon", params, api_path="/api")
        return self._get_code_from_response(response, "EpSetIcon")

    async def _async_set_device_eeprom(
        self, device_id: str, key: str, value: Any
    ) -> int:
        """[云端实现] 设置设备EEPROM。"""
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
        """[云端实现] 为设备添加定时器。"""
        params = {
            DEVICE_ID_KEY: device_id,
            "cron": cron_info,
            "key": key,
        }
        response = await self._async_call_api("EpAddTimer", params, api_path="/api")
        return self._get_code_from_response(response, "EpAddTimer")

    # ====================================================================
    # 云平台标准网关 / 设备 / 智慧设备 / IDev / Nature 接口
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

    async def _async_add_smart(self, agt: str, lsid: str, ip: str, name: str) -> str:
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
        *,
        need_detailed: bool | int | None = None,
    ) -> int | Any:
        """[云端实现] 控制设备高级命令。(API: EpCmd，PDF v1.40 p65-68)"""
        detailed = normalize_need_detailed(need_detailed)
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "cmd": cmd,
        }
        if cmdargs is not None:
            params["cmdargs"] = self._dump_json_object_param(cmdargs)
        if detailed == 1:
            params["needDetailed"] = 1
        response = await self._async_call_api("EpCmd", params, api_path="/api")
        if detailed == 1:
            return response.get("message")
        return self._get_code_from_response(response, "EpCmd")

    async def _async_ep_set_var(
        self,
        agt: str,
        me: str,
        idx: int,
        cmd: int,
        cmddata: Sequence[int] | str,
        *,
        need_detailed: bool | int | None = None,
    ) -> int | Any:
        """[云端实现] 控制设备低级命令。(API: EpSetVar，PDF v1.40 p69-71)"""
        if not is_non_empty_str(agt):
            raise ValueError("agt must be a non-empty string")
        if not is_non_empty_str(me):
            raise ValueError("me must be a non-empty string")
        idx_val = validate_int32(idx, "idx")
        cmd_val = validate_int32(cmd, "cmd")
        bytes_val = normalize_byte_array(cmddata, "cmddata", allow_empty=False)
        detailed = normalize_need_detailed(need_detailed)
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "idx": idx_val,
            "cmd": cmd_val,
            "cmddata": self._dump_json_param(bytes_val),
        }
        if detailed == 1:
            params["needDetailed"] = 1
        response = await self._async_call_api(
            "EpSetVar", params, api_path="/api", sensitive_payload=True
        )
        if detailed == 1:
            return response.get("message")
        return self._get_code_from_response(response, "EpSetVar")

    async def _async_query_hub_config(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> Any:
        """[云端实现] 只读查询智慧中心配置。(API: EpConfigAgt，PDF v1.40 p107-115)"""
        if not is_non_empty_str(agt):
            raise ValueError("agt must be a non-empty string")
        validated_act, validated_args = validate_hub_config_query(act, actargs)
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            "act": validated_act,
        }
        if validated_args is not None:
            params["actargs"] = self._dump_json_param(validated_args)
        response = await self._async_call_api(
            "EpConfigAgt", params, api_path="/api", sensitive_payload=True
        )
        return response.get("message")

    async def _async_get_device_attrs(
        self,
        agt: str,
        me: str,
        attr_names: Sequence[str] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any]:
        """[云端实现] 获取设备扩展属性。(API: EpGetAttrs，PDF v1.40 p73-75)"""
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "attrNames": self._dump_ir_keys(
                attr_names if isinstance(attr_names, str) else list(attr_names)
            ),
        }
        normalized_metas = normalize_attr_metas(attr_metas)
        if normalized_metas is not None:
            params["attrMetas"] = self._dump_json_param(normalized_metas)
        response = await self._async_call_api(
            "EpGetAttrs", params, api_path="/api", sensitive_payload=True
        )
        message = response.get("message")
        return message if isinstance(message, dict) else {}

    async def _async_set_device_attrs(
        self,
        agt: str,
        me: str,
        attrs: Mapping[str, Any] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[云端实现] 设置或删除设备 P 扩展属性。(API: EpSetAttrs，PDF v1.40 p76-79)"""
        if not is_non_empty_str(agt):
            raise ValueError("agt must be a non-empty string")
        if not is_non_empty_str(me):
            raise ValueError("me must be a non-empty string")
        parsed_attrs = parse_json_object(attrs, allow_empty=False)
        params: dict[str, Any] = {
            HUB_ID_KEY: agt,
            DEVICE_ID_KEY: me,
            "attrs": self._dump_json_param(parsed_attrs),
        }
        normalized_metas = normalize_attr_metas(attr_metas)
        if normalized_metas is not None:
            params["attrMetas"] = self._dump_json_param(normalized_metas)
        response = await self._async_call_api(
            "EpSetAttrs", params, api_path="/api", sensitive_payload=True
        )
        return self._get_code_from_response(response, "EpSetAttrs")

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

    # ====================================================================
    # 云端 ZigBeeCtl 用户态白名单接口（ZigBeeAPI PDF v2.4）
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
