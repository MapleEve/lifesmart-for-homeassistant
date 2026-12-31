"""LifeSmart 本地 Web 安防、云防键盘、RF4CE、门锁与 ZigBee 子协议 Mixin。

本模块承接 ``LifeSmartLocalWebClient`` 的安全与底层控制子协议域：
- DEFED 分册：DfGetAreas / DfGetArea / DfCreateSubArea / DfModifyArea /
  DfDeleteSubArea / DfSwitchAreaMode / EpSetAttrs；
- DEFED_Keypad 分册：DfKeypadQueryUsers / DfKeypadOperUser；
- RF4CEAPI 分册：RF4CECtl（仅限 ShutterCmd 开/关/停/常用位与 CancelCommand）；
- 门锁分册：GetDoorLockUsers / UnlockDoor / SetDoorLockTempPwUser /
  CtlDoorLockV3 / CtlDoorLockSwifte（不含固件升级）；
- ZigBeeAPI 分册：ZigBeeCtl 白名单动作（ExecuteDoorLockCommand /
  CancelCommand / RefreshNodeInfo）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..const import DEVICE_ID_KEY, HUB_ID_KEY
from ..exceptions import LifeSmartResponseError
from ..validation import is_strict_int, normalize_attr_metas


class LocalWebSecurityMixin:
    """本地 Web DEFED 安防、云防键盘、RF4CE、本地门锁与 ZigBeeCtl Mixin。"""

    # ------------------------------------------------------------------ 安防

    async def _async_get_area_list(self) -> list[dict[str, Any]]:
        """DfGetAreas（DEFED 分册 p17-19）；记录原样保留，只改网关标识。"""
        message = await self._request("DfGetAreas", {"detailed": 1})
        if not isinstance(message, list):
            raise LifeSmartResponseError("DfGetAreas 的应答里没有防区表")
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
        normalized_name = name if isinstance(name, str) and name.strip() else None
        normalized_devices: str | None = None
        if devices is not None and not (
            isinstance(devices, str) and not devices.strip()
        ):
            normalized_devices = self._dump_json(self._validate_area_devices(devices))
        if normalized_name is None and normalized_devices is None:
            raise ValueError("必须提供 name 或 devices 至少一个参数")
        params: dict[str, Any] = {"ty": area_type, "id": area_id}
        if normalized_name is not None:
            params["name"] = normalized_name
        if normalized_devices is not None:
            params["list"] = normalized_devices
        await self._request("DfModifyArea", params)
        return 0

    async def _async_delete_security_sub_area(self, agt: str, area_id: str) -> int:
        """DfDeleteSubArea（DEFED 分册 p21-22）：删除指定子防区。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(area_id, "area_id")
        await self._request("DfDeleteSubArea", {"id": area_id})
        return 0

    async def _async_set_device_attrs(
        self,
        agt: str,
        me: str,
        attrs: Mapping[str, Any] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> int:
        """EpSetAttrs（DEFED 分册 p25-26；云平台 v1.40 p76-79）：设置或删除 P 属性。"""
        self._real_gateway(agt)
        self._validate_non_empty_str(me, "me")
        parsed_attrs = self._parse_json_object(attrs)
        if not parsed_attrs:
            raise ValueError("attrs 不能为空对象")
        params: dict[str, Any] = {
            DEVICE_ID_KEY: me,
            "attrs": self._dump_json(parsed_attrs),
        }
        normalized_metas = normalize_attr_metas(attr_metas)
        if normalized_metas is not None:
            params["attrMetas"] = self._dump_json(normalized_metas)
        await self._request("EpSetAttrs", params)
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
        if is_strict_int(message):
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
    _DOOR_LOCK_V3_ALLOWED_ACTS = frozenset({"Info", "GetUsers", "AddUser", "DelUser"})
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
            raise ValueError("oper 必须为 'create'、'modify' 或 'delete'") from None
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
        parsed = self._validate_temp_pw_args(self._parse_sensitive_json_object(args))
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
            self._validate_digits_secret(parsed.get("userpwd"), "userpwd", 6, 24)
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
            has_raw = "userpwdRaw" in parsed and parsed["userpwdRaw"] is not None
            has_pwd = "userpwd" in parsed and parsed["userpwd"] is not None
            if not has_raw and not has_pwd:
                raise ValueError("AddUser 必须提供 userpwd 或 userpwdRaw") from None
            if has_raw:
                parsed["userpwdRaw"] = self._validate_byte_list_secret(
                    parsed["userpwdRaw"], "userpwdRaw"
                )
            if has_pwd and not has_raw:
                self._validate_digits_secret(parsed["userpwd"], "userpwd", 4, 12)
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
            raise ValueError("operType 必须为 'Open'、'Close' 或 'KeepOpen'") from None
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
            raise ValueError(f"不允许的 CtlDoorLockSwifte 动作: {act!r}") from None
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
            params["actargs"] = self._dump_json(dict(actargs))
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
