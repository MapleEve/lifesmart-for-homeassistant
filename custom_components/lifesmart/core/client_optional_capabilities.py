"""LifeSmart 客户端可选扩展能力 Mixin。

本模块声明所有按通道可选支持的扩展能力公共转发入口（``async_*``）及其受保护默认桩
（``_async_*``，默认抛出 ``self._unsupported(ClientCapability.XXX)``），以及跨通道共享
的 ZigBeeCtl 参数校验工具。具体客户端按能力覆盖对应的 ``_async_<capability>`` 即可。
"""

from collections.abc import Mapping, Sequence
import inspect
from typing import Any

from . import const as lifesmart_const
from .client_capabilities import ClientCapability


class OptionalCapabilitiesMixin:
    """所有可选客户端能力的声明式转发接口与默认未支持桩。"""

    # ==========================================================================
    # 公共转发接口：场景 / 房间 / 网关 / 设备管理 / 红外 / ZigBee / 本地扩展
    # ==========================================================================

    async def async_add_scene(self, agt: str, scene_name: str, actions: str) -> int:
        """创建新场景的公共接口。"""
        return await self._async_add_scene(agt, scene_name, actions)

    async def async_delete_scene(self, agt: str, scene_name: str) -> int:
        """删除场景的公共接口。"""
        return await self._async_delete_scene(agt, scene_name)

    async def async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """获取场景列表的公共接口。"""
        return await self._async_get_scene_list(agt)

    async def async_get_room_list(self, agt: str) -> list[dict[str, Any]]:
        """获取房间列表的公共接口。"""
        return await self._async_get_room_list(agt)

    async def async_get_hub_list(self) -> list[dict[str, Any]]:
        """获取智慧中心列表的公共接口。"""
        return await self._async_get_hub_list()

    async def async_get_area_list(self) -> list[dict[str, Any]]:
        """安防防区表；每项的 agt 是对外网关标识。"""
        return await self._async_get_area_list()

    async def async_switch_area_mode(
        self, agt: str, area_type: str, area_id: str, mode: str
    ) -> int:
        """切换一个安防防区的模式。"""
        return await self._async_switch_area_mode(agt, area_type, area_id, mode)

    async def async_change_device_icon(self, device_id: str, icon: str) -> int:
        """修改设备图标的公共接口。"""
        return await self._async_change_device_icon(device_id, icon)

    async def async_set_device_eeprom(
        self, device_id: str, key: str, value: Any
    ) -> int:
        """设置设备EEPROM的公共接口。"""
        return await self._async_set_device_eeprom(device_id, key, value)

    async def async_add_device_timer(
        self, device_id: str, cron_info: str, key: str
    ) -> int:
        """为设备添加定时器的公共接口。"""
        return await self._async_add_device_timer(device_id, cron_info, key)

    async def async_send_ir_code(
        self, device_id: str, ir_data: list | bytes | Mapping[str, Any] | str
    ) -> int:
        """发送原始红外码的公共接口。"""
        if isinstance(ir_data, Mapping) and not self.supports(
            ClientCapability.IR_REMOTE_LIST
        ):
            raise self._unsupported(ClientCapability.SEND_IR_CODE)
        return await self._async_send_ir_code(device_id, ir_data)

    async def async_ir_raw_control(self, device_id: str, raw_data: str) -> int:
        """发送原始红外控制数据的公共接口。"""
        return await self._async_ir_raw_control(device_id, raw_data)

    async def async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """获取红外遥控器列表的公共接口。"""
        return await self._async_get_ir_remote_list(agt)

    async def async_get_all_agts(self) -> list[dict[str, Any]]:
        """获取账号下所有智慧中心列表。(API: EpGetAllAgts)"""
        return await self._async_get_all_agts()

    async def async_get_agt_state(self, agt: str) -> dict[str, Any]:
        """获取指定智慧中心的状态。(API: EpGetAgtState)"""
        return await self._async_get_agt_state(agt)

    async def async_add_agt(self, sn: str, name: str) -> list[dict[str, Any]]:
        """向账号增加智慧中心。(API: EpAddAgt)"""
        return await self._async_add_agt(sn, name)

    async def async_add_device(
        self, agt: str, optarg: Mapping[str, Any] | str | None = None
    ) -> dict[str, Any]:
        """向指定智慧中心添加子设备。(API: EpAdd)"""
        return await self._async_add_device(agt, optarg)

    async def async_remove_device(
        self,
        agt: str,
        me: str,
        optarg: Mapping[str, Any] | str | None = None,
    ) -> int:
        """从指定智慧中心删除子设备。(API: EpRemove)"""
        if optarg is None:
            return await self._async_remove_device(agt, me)
        sig = inspect.signature(self._async_remove_device)
        if "optarg" not in sig.parameters:
            raise self._unsupported(ClientCapability.REMOVE_DEVICE)
        return await self._async_remove_device(agt, me, optarg=optarg)

    async def async_search_smart(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """获取智慧中心搜索到的附近智慧设备。(API: EpSearchSmart)"""
        return await self._async_search_smart(agt, mode)

    async def async_add_smart(
        self,
        agt: str,
        lsid: str,
        ip: str,
        name: str,
        *,
        user: str | None = None,
        pwd: str | None = None,
    ) -> str:
        """将附近智慧设备添加到智慧中心。(API: EpAddSmart)"""
        has_user = isinstance(user, str) and bool(user.strip())
        has_pwd = isinstance(pwd, str) and bool(pwd.strip())
        if not has_user and not has_pwd:
            return await self._async_add_smart(agt, lsid, ip, name)
        sig = inspect.signature(self._async_add_smart)
        if "user" not in sig.parameters or "pwd" not in sig.parameters:
            raise self._unsupported(ClientCapability.ADD_SMART)
        effective_user = user if has_user else None
        effective_pwd = pwd if (has_pwd or (has_user and pwd is not None)) else None
        return await self._async_add_smart(
            agt, lsid, ip, name, user=effective_user, pwd=effective_pwd
        )

    async def async_search_idev(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """获取智慧中心搜索到的附近 IP 网络设备。(API: EpSearchIDev)"""
        return await self._async_search_idev(agt, mode)

    async def async_add_idev(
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
        """将附近 IP 网络设备添加到智慧中心。(API: EpAddIDev)"""
        return await self._async_add_idev(
            agt, uuid, dev_type, host, port, name, user=user, pwd=pwd
        )

    async def async_ep_cmd(
        self,
        agt: str,
        me: str,
        cmd: str,
        cmdargs: Mapping[str, Any] | str | None = None,
        *,
        need_detailed: bool | int | None = None,
    ) -> int | Any:
        """向设备发送复合高级命令。(API: EpCmd)"""
        if need_detailed is None:
            return await self._async_ep_cmd(agt, me, cmd, cmdargs)
        return await self._async_ep_cmd(
            agt, me, cmd, cmdargs, need_detailed=need_detailed
        )

    async def async_ep_set_var(
        self,
        agt: str,
        me: str,
        idx: int,
        cmd: int,
        cmddata: Sequence[int] | str,
        *,
        need_detailed: bool | int | None = None,
    ) -> int | Any:
        """向设备发送低级命令（如计量插座清零、485 透传）。(API: EpSetVar)"""
        if need_detailed is None:
            return await self._async_ep_set_var(agt, me, idx, cmd, cmddata)
        return await self._async_ep_set_var(
            agt, me, idx, cmd, cmddata, need_detailed=need_detailed
        )

    async def async_query_hub_config(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> Any:
        """只读查询智慧中心配置（白名单动作）。(API: EpConfigAgt)"""
        return await self._async_query_hub_config(agt, act, actargs)

    async def async_get_device_attrs(
        self,
        agt: str,
        me: str,
        attr_names: Sequence[str] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any]:
        """获取设备的扩展属性。(API: EpGetAttrs)"""
        if attr_metas is None:
            return await self._async_get_device_attrs(agt, me, attr_names)
        return await self._async_get_device_attrs(
            agt, me, attr_names, attr_metas=attr_metas
        )

    async def async_batch_set(
        self,
        agt: str,
        io_items: Sequence[Mapping[str, Any]] | str,
        *,
        speed: int | None = None,
        retry: int | None = None,
        check_io_stat: int | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]:
        """批量快速设置同一智慧中心下多个设备的属性。(API: EpBatchSet)"""
        return await self._async_batch_set(
            agt,
            io_items,
            speed=speed,
            retry=retry,
            check_io_stat=check_io_stat,
            uid=uid,
        )

    async def async_nature_ctl(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """查询或设置 Nature 面板首页与快捷页配置。(API: NatureCtl)"""
        return await self._async_nature_ctl(agt, act, actargs)

    async def async_add_ir_remote(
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
        """添加红外遥控器到超级碗。(API: AddRemote)"""
        return await self._async_add_ir_remote(
            agt, me, category, brand, idx, name, ext_loc=ext_loc
        )

    async def async_del_ir_remote(self, agt: str, remote_id: str) -> int:
        """从超级碗删除红外遥控器。(API: DelRemote)"""
        return await self._async_del_ir_remote(agt, remote_id)

    async def async_set_ir_remote_name(
        self,
        agt: str,
        remote_id: str,
        name: str | None = None,
        *,
        ext_loc: Mapping[str, Any] | str | None = None,
    ) -> int:
        """修改超级碗上遥控器的名称或 ext_loc 属性。(API: SetRemoteName)"""
        return await self._async_set_ir_remote_name(
            agt, remote_id, name, ext_loc=ext_loc
        )

    async def async_send_remotes_keys(
        self,
        agt: str,
        me: str,
        keys: Sequence[Mapping[str, Any]],
    ) -> int:
        """一次下发多个遥控器的多按键指令。(API: SendRemotesKeys)"""
        if not self.supports(ClientCapability.SEND_REMOTES_KEYS):
            raise self._unsupported(ClientCapability.SEND_REMOTES_KEYS)
        if self._send_remotes_keys_requires_brand:
            for item in keys:
                brand = item.get("brand") if isinstance(item, Mapping) else None
                if not isinstance(brand, str) or not brand.strip():
                    raise ValueError(
                        "SendRemotesKeys 云端通道要求每项必须包含非空 brand 字段"
                    )
        return await self._async_send_remotes_keys(agt, me, keys)

    async def async_get_ir_remote(
        self, agt: str, ai: str, need_keys: int = 0
    ) -> dict[str, Any]:
        """获取超级碗上指定遥控器的详细信息。(API: GetRemote)"""
        return await self._async_get_ir_remote(agt, ai, need_keys)

    async def async_get_ac_remote_state(self, agt: str, ai: str) -> dict[str, Any]:
        """获取空调遥控器当前设置。(API: GetACRemoteState)"""
        return await self._async_get_ac_remote_state(agt, ai)

    async def async_zigbee_door_lock_command(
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
        """执行 ZigBee 门锁命令。(API: ZigBeeCtl.ExecuteDoorLockCommand)"""
        return await self._async_zigbee_door_lock_command(
            agt,
            me=me,
            idx=idx,
            zcl=zcl,
            endpoint=endpoint,
            command=command,
            command_data=command_data,
        )

    async def async_zigbee_set_command(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
        zcl: int,
        endpoint: int,
        command_data: Sequence[int],
    ) -> int:
        """下发 ZigBee ZCL 簇命令。(API: ZigBeeCtl.SetCommand)"""
        return await self._async_zigbee_set_command(
            agt,
            me=me,
            idx=idx,
            zcl=zcl,
            endpoint=endpoint,
            command_data=command_data,
        )

    async def async_zigbee_cancel_command(self, agt: str) -> int:
        """取消正在执行的 ZigBee 命令。(API: ZigBeeCtl.CancelCommand)"""
        return await self._async_zigbee_cancel_command(agt)

    async def async_zigbee_refresh_node_info(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
    ) -> int:
        """刷新 ZigBee 设备簇属性。(API: ZigBeeCtl.RefreshNodeInfo)"""
        return await self._async_zigbee_refresh_node_info(agt, me=me, idx=idx)

    # --- Local Web Core / AI / Fav / Spot ---

    async def async_get_device(self, agt: str, me: str) -> dict[str, Any]:
        """获取指定子设备信息。(API: EpGet)"""
        return await self._async_get_device(agt, me)

    async def async_get_device_dd(
        self, agt: str, me: str, idx: int | str | None = None
    ) -> list[dict[str, Any]]:
        """从指定子设备自身直接获取 IO 状态。(API: EpGetDD)"""
        return await self._async_get_device_dd(agt, me, idx)

    async def async_get_all_ais(self, agt: str) -> list[dict[str, Any]]:
        """获取智慧中心上所有 AI 配置列表。(API: GetAllAIs)"""
        return await self._async_get_all_ais(agt)

    async def async_get_ai(
        self, agt: str, ai_id: str, *, lang: str | None = None
    ) -> dict[str, Any]:
        """获取指定 AI 的详细配置。(API: GetAI)"""
        return await self._async_get_ai(agt, ai_id, lang=lang)

    async def async_create_ai(
        self, agt: str, ai: Mapping[str, Any] | str
    ) -> dict[str, Any]:
        """在智慧中心上创建 AI 实例。(API: CreateAI)"""
        return await self._async_create_ai(agt, ai)

    async def async_modify_ai(
        self,
        agt: str,
        ai_id: str,
        *,
        name: str | None = None,
        ext_loc: Mapping[str, Any] | str | None = None,
        config: Mapping[str, Any] | str | None = None,
    ) -> int:
        """修改指定 AI 的名称、扩展属性或配置。(API: ModifyAI)"""
        return await self._async_modify_ai(
            agt, ai_id, name=name, ext_loc=ext_loc, config=config
        )

    async def async_delete_ai(self, agt: str, ai_id: str) -> int:
        """删除指定 AI 实例。(API: DeleteAI)"""
        return await self._async_delete_ai(agt, ai_id)

    async def async_control_ai(
        self,
        agt: str,
        ai_id: str,
        control: Mapping[str, Any] | str,
        *,
        non_resp: bool = False,
    ) -> int:
        """向指定 AI 发送控制指令。(API: ControlAI)"""
        return await self._async_control_ai(agt, ai_id, control, non_resp=non_resp)

    async def async_get_all_favorites(
        self, agt: str, degree: int = 2
    ) -> dict[str, Any]:
        """获取所有 Favorite 区域组配置。(API: FavGetAll)"""
        return await self._async_get_all_favorites(agt, degree)

    async def async_get_favorite(self, agt: str, fav_id: str) -> dict[str, Any]:
        """获取单个 Favorite 区域组配置。(API: FavGetOne)"""
        return await self._async_get_favorite(agt, fav_id)

    async def async_create_favorite(
        self,
        agt: str,
        name: str,
        *,
        loc: str | None = None,
        index: int | None = None,
        items: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> dict[str, Any]:
        """创建新的 Favorite 区域组。(API: FavAddOne)"""
        return await self._async_create_favorite(
            agt, name, loc=loc, index=index, items=items
        )

    async def async_modify_favorite(
        self,
        agt: str,
        fav_id: str,
        *,
        name: str | None = None,
        loc: str | None = None,
        index: int | None = None,
        items: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> int:
        """修改已存在 Favorite 区域组配置。(API: FavSetOne)"""
        return await self._async_modify_favorite(
            agt, fav_id, name=name, loc=loc, index=index, items=items
        )

    async def async_delete_favorite(self, agt: str, fav_id: str) -> int:
        """删除已存在 Favorite 区域组。(API: FavRemoveOne)"""
        return await self._async_delete_favorite(agt, fav_id)

    async def async_get_custom_ir_keys(self, agt: str, ai: str) -> dict[str, str]:
        """获取超级碗自定义遥控器按键列表。(API: GetCustomKeys)"""
        return await self._async_get_custom_ir_keys(agt, ai)

    async def async_get_ir_remote_feature(
        self, agt: str, category: str, ai: str
    ) -> dict[str, Any]:
        """获取超级碗已创建遥控器特性。(API: GetRemoteFeature)"""
        return await self._async_get_ir_remote_feature(agt, category, ai)

    async def async_learn_ir_code(self, agt: str, me: str) -> dict[str, Any]:
        """通过超级碗学习一条红外键码。(API: LearnCode)"""
        return await self._async_learn_ir_code(agt, me)

    async def async_add_custom_ir_remote(
        self,
        agt: str,
        me: str,
        name: str,
        keys: Mapping[str, Any] | str,
    ) -> str:
        """在超级碗上创建自定义红外遥控器。(API: AddCustomRemote)"""
        return await self._async_add_custom_ir_remote(agt, me, name, keys)

    async def async_set_ir_remote_codes(
        self, agt: str, ai: str, codes: Mapping[str, Any] | str
    ) -> int:
        """新增、修改或删除超级碗遥控器键红外码。(API: SetRemoteCodes)"""
        return await self._async_set_ir_remote_codes(agt, ai, codes)

    # --- Local Web DEFED / Keypad / RF4CE / DoorLock ---

    async def async_get_security_area(
        self,
        agt: str,
        area_type: str,
        area_id: str,
        *,
        detailed: int | None = None,
    ) -> dict[str, Any]:
        """获取指定安防防区详细信息。(API: DfGetArea)"""
        return await self._async_get_security_area(
            agt, area_type, area_id, detailed=detailed
        )

    async def async_create_security_sub_area(
        self,
        agt: str,
        area_id: str,
        name: str,
        devices: Sequence[Mapping[str, Any]] | str,
    ) -> int:
        """创建新的安防子防区。(API: DfCreateSubArea)"""
        return await self._async_create_security_sub_area(agt, area_id, name, devices)

    async def async_modify_security_area(
        self,
        agt: str,
        area_type: str,
        area_id: str,
        *,
        name: str | None = None,
        devices: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> int:
        """修改指定安防防区的名称或成员设备列表。(API: DfModifyArea)"""
        return await self._async_modify_security_area(
            agt, area_type, area_id, name=name, devices=devices
        )

    async def async_delete_security_sub_area(self, agt: str, area_id: str) -> int:
        """删除指定的安防子防区。(API: DfDeleteSubArea)"""
        return await self._async_delete_security_sub_area(agt, area_id)

    async def async_set_device_attrs(
        self,
        agt: str,
        me: str,
        attrs: Mapping[str, Any] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> int:
        """设置或删除设备的 P 扩展属性。(API: EpSetAttrs)"""
        return await self._async_set_device_attrs(
            agt, me, attrs, attr_metas=attr_metas
        )

    async def async_query_keypad_users(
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
        """查询云防键盘用户列表（返回值含敏感密钥，禁止写入日志）。(API: DfKeypadQueryUsers)"""
        return await self._async_query_keypad_users(
            agt,
            page=page,
            page_size=page_size,
            column_mode=column_mode,
            where_cond=where_cond,
            sort_column=sort_column,
            sort_descending=sort_descending,
        )

    async def async_operate_keypad_user(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str,
    ) -> int | list[int]:
        """新增、修改或删除云防键盘用户。(API: DfKeypadOperUser)"""
        return await self._async_operate_keypad_user(agt, act, actargs)

    async def async_rf4ce_shutter_command(
        self, agt: str, me: str, command: str
    ) -> int:
        """发送 RF4CE 卷帘门用户态控制指令。(API: RF4CECtl.ShutterCmd)"""
        return await self._async_rf4ce_shutter_command(agt, me, command)

    async def async_rf4ce_cancel_command(self, agt: str) -> int:
        """取消正在执行的 RF4CE 命令。(API: RF4CECtl.CancelCommand)"""
        return await self._async_rf4ce_cancel_command(agt)

    async def async_get_door_lock_users(
        self, agt: str, me: str
    ) -> list[dict[str, Any]]:
        """获取本地门锁配置的用户列表。(API: GetDoorLockUsers)"""
        return await self._async_get_door_lock_users(agt, me)

    async def async_unlock_door(
        self, agt: str, me: str, *, tag: str | None = None
    ) -> int:
        """远程打开本地门锁模块。(API: UnlockDoor)"""
        return await self._async_unlock_door(agt, me, tag=tag)

    async def async_set_door_lock_temp_password(
        self, agt: str, me: str, args: Mapping[str, Any] | str
    ) -> str:
        """创建、修改或删除本地门锁临时密码用户。(API: SetDoorLockTempPwUser)"""
        return await self._async_set_door_lock_temp_password(agt, me, args)

    async def async_control_door_lock_v3(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """查询或管理 LifeSmart V3 门锁用户。(API: CtlDoorLockV3)"""
        return await self._async_control_door_lock_v3(agt, me, act, actargs=actargs)

    async def async_control_door_lock_swifte(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """查询、设置或控制 SWIFTE 门锁模块（不含固件升级）。(API: CtlDoorLockSwifte)"""
        return await self._async_control_door_lock_swifte(agt, me, act, actargs=actargs)

    # ==========================================================================
    # 受保护默认能力桩（未覆盖时统一抛 capability_unsupported）
    # ==========================================================================

    async def _async_add_scene(self, agt: str, scene_name: str, actions: str) -> int:
        """[可选能力] 创建新场景。"""
        raise self._unsupported(ClientCapability.ADD_SCENE)

    async def _async_delete_scene(self, agt: str, scene_name: str) -> int:
        """[可选能力] 删除场景。"""
        raise self._unsupported(ClientCapability.DELETE_SCENE)

    async def _async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """[可选能力] 获取场景列表。"""
        raise self._unsupported(ClientCapability.SCENE_LIST)

    async def _async_get_room_list(self, agt: str) -> list[dict[str, Any]]:
        """[可选能力] 获取房间列表。"""
        raise self._unsupported(ClientCapability.ROOM_LIST)

    async def _async_get_hub_list(self) -> list[dict[str, Any]]:
        """[可选能力] 获取中枢列表。"""
        raise self._unsupported(ClientCapability.HUB_LIST)

    async def _async_get_area_list(self) -> list[dict[str, Any]]:
        raise self._unsupported(ClientCapability.AREA_LIST)

    async def _async_switch_area_mode(
        self, agt: str, area_type: str, area_id: str, mode: str
    ) -> int:
        raise self._unsupported(ClientCapability.SWITCH_AREA_MODE)

    async def _async_change_device_icon(self, device_id: str, icon: str) -> int:
        """[可选能力] 修改设备图标。"""
        raise self._unsupported(ClientCapability.CHANGE_DEVICE_ICON)

    async def _async_set_device_eeprom(
        self, device_id: str, key: str, value: Any
    ) -> int:
        """[可选能力] 设置设备EEPROM。"""
        raise self._unsupported(ClientCapability.SET_DEVICE_EEPROM)

    async def _async_add_device_timer(
        self, device_id: str, cron_info: str, key: str
    ) -> int:
        """[可选能力] 为设备添加定时器。"""
        raise self._unsupported(ClientCapability.ADD_DEVICE_TIMER)

    async def _async_send_ir_code(
        self, device_id: str, ir_data: list | bytes | Mapping[str, Any] | str
    ) -> int:
        """[可选能力] 发送原始红外码。"""
        raise self._unsupported(ClientCapability.SEND_IR_CODE)

    async def _async_ir_raw_control(self, device_id: str, raw_data: str) -> int:
        """[可选能力] 发送原始红外控制数据。"""
        raise self._unsupported(ClientCapability.IR_RAW_CONTROL)

    async def _async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """[可选能力] 获取红外遥控器列表。"""
        raise self._unsupported(ClientCapability.IR_REMOTE_LIST)

    async def _async_set_scene_with_args(
        self,
        agt: str,
        scene_id: str,
        *,
        scene_type: int | None = None,
        rgbw: int | None = None,
    ) -> int:
        """[可选能力] 带可选 type/RGBW 参数激活场景。"""
        raise self._unsupported(ClientCapability.SCENE_SET_ARGS)

    async def _async_get_all_agts(self) -> list[dict[str, Any]]:
        """[可选能力] 获取账号下所有智慧中心列表。"""
        raise self._unsupported(ClientCapability.GET_ALL_AGTS)

    async def _async_get_agt_state(self, agt: str) -> dict[str, Any]:
        """[可选能力] 获取指定智慧中心状态。"""
        raise self._unsupported(ClientCapability.GET_AGT_STATE)

    async def _async_add_agt(self, sn: str, name: str) -> list[dict[str, Any]]:
        """[可选能力] 增加智慧中心。"""
        raise self._unsupported(ClientCapability.ADD_AGT)

    async def _async_add_device(
        self, agt: str, optarg: Mapping[str, Any] | str | None = None
    ) -> dict[str, Any]:
        """[可选能力] 向智慧中心添加设备。"""
        raise self._unsupported(ClientCapability.ADD_DEVICE)

    async def _async_remove_device(
        self,
        agt: str,
        me: str,
        optarg: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[可选能力] 从智慧中心删除设备。"""
        raise self._unsupported(ClientCapability.REMOVE_DEVICE)

    async def _async_search_smart(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """[可选能力] 搜索智慧中心附近智慧设备。"""
        raise self._unsupported(ClientCapability.SEARCH_SMART)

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
        """[可选能力] 添加搜索到的智慧设备。"""
        raise self._unsupported(ClientCapability.ADD_SMART)

    async def _async_search_idev(
        self, agt: str, mode: str = "notexist"
    ) -> list[dict[str, Any]]:
        """[可选能力] 搜索智慧中心附近 IP 网络设备。"""
        raise self._unsupported(ClientCapability.SEARCH_IDEV)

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
        """[可选能力] 添加搜索到的 IP 网络设备。"""
        raise self._unsupported(ClientCapability.ADD_IDEV)

    async def _async_ep_cmd(
        self,
        agt: str,
        me: str,
        cmd: str,
        cmdargs: Mapping[str, Any] | str | None = None,
        *,
        need_detailed: bool | int | None = None,
    ) -> int | Any:
        """[可选能力] 发送设备高级命令。"""
        raise self._unsupported(ClientCapability.EP_CMD)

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
        """[可选能力] 发送设备低级命令。(API: EpSetVar)"""
        raise self._unsupported(ClientCapability.EP_SET_VAR)

    async def _async_query_hub_config(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> Any:
        """[可选能力] 只读查询智慧中心配置。(API: EpConfigAgt)"""
        raise self._unsupported(ClientCapability.QUERY_HUB_CONFIG)

    async def _async_get_device_attrs(
        self,
        agt: str,
        me: str,
        attr_names: Sequence[str] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any]:
        """[可选能力] 获取设备扩展属性。"""
        raise self._unsupported(ClientCapability.GET_DEVICE_ATTRS)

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
        """[可选能力] 批量快速设置多个设备属性。"""
        raise self._unsupported(ClientCapability.BATCH_SET)

    async def _async_nature_ctl(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """[可选能力] 查询或设置 Nature 面板配置。"""
        raise self._unsupported(ClientCapability.NATURE_CTL)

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
        """[可选能力] 添加遥控器到超级碗。"""
        raise self._unsupported(ClientCapability.ADD_IR_REMOTE)

    async def _async_del_ir_remote(self, agt: str, remote_id: str) -> int:
        """[可选能力] 从超级碗删除遥控器。"""
        raise self._unsupported(ClientCapability.DEL_IR_REMOTE)

    async def _async_set_ir_remote_name(
        self,
        agt: str,
        remote_id: str,
        name: str | None = None,
        *,
        ext_loc: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[可选能力] 修改超级碗遥控器名称或扩展配置。"""
        raise self._unsupported(ClientCapability.SET_IR_REMOTE_NAME)

    async def _async_send_remotes_keys(
        self,
        agt: str,
        me: str,
        keys: Sequence[Mapping[str, Any]],
    ) -> int:
        """[可选能力] 一次下发多遥控器多按键指令。"""
        raise self._unsupported(ClientCapability.SEND_REMOTES_KEYS)

    async def _async_get_ir_remote(
        self, agt: str, ai: str, need_keys: int = 0
    ) -> dict[str, Any]:
        """[可选能力] 获取超级碗遥控器详细信息。"""
        raise self._unsupported(ClientCapability.GET_IR_REMOTE)

    async def _async_get_ac_remote_state(self, agt: str, ai: str) -> dict[str, Any]:
        """[可选能力] 获取空调遥控器当前设置。"""
        raise self._unsupported(ClientCapability.GET_AC_REMOTE_STATE)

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
        """[可选能力] 执行 ZigBee 门锁命令。"""
        raise self._unsupported(ClientCapability.ZIGBEE_DOOR_LOCK_COMMAND)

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
        """[可选能力] 下发 ZigBee ZCL 簇命令。"""
        raise self._unsupported(ClientCapability.ZIGBEE_SET_COMMAND)

    async def _async_zigbee_cancel_command(self, agt: str) -> int:
        """[可选能力] 取消正在执行的 ZigBee 命令。"""
        raise self._unsupported(ClientCapability.ZIGBEE_CANCEL_COMMAND)

    async def _async_zigbee_refresh_node_info(
        self,
        agt: str,
        *,
        me: str | None = None,
        idx: int | None = None,
    ) -> int:
        """[可选能力] 刷新 ZigBee 设备簇属性。"""
        raise self._unsupported(ClientCapability.ZIGBEE_REFRESH_NODE_INFO)

    @staticmethod
    def _build_zigbee_target_args(me: str | None, idx: int | None) -> dict[str, Any]:
        """构造 ZigBeeCtl actargs 的设备定位字段（me 或 idx 至少提供其一）。"""
        normalized_me = me if isinstance(me, str) and me.strip() else None
        if normalized_me is not None:
            return {lifesmart_const.DEVICE_ID_KEY: normalized_me}
        if idx is not None:
            if type(idx) is not int or not 0 <= idx <= 0xFFFF:
                raise ValueError("idx 必须为 0-65535 范围内的整数")
            return {"idx": idx}
        raise ValueError("me 和 idx 参数必须提供其中一个")

    @staticmethod
    def _validate_zigbee_uint(value: Any, name: str, max_value: int) -> int:
        """校验 ZigBee 无符号整数参数（拒绝布尔值与越界值）。"""
        if type(value) is not int or not 0 <= value <= max_value:
            raise ValueError(f"{name} 必须为 0-{max_value} 范围内的整数")
        return value

    @staticmethod
    def _validate_zigbee_byte_sequence(
        data: Sequence[int], *, allow_empty: bool
    ) -> list[int]:
        """校验 ZigBee 字节数组参数（0-255）；错误信息绝不回显原始值。"""
        if isinstance(data, (str, bytes, bytearray)) or not isinstance(data, Sequence):
            raise ValueError("command_data 必须为 0-255 字节整数列表")
        if not allow_empty and len(data) == 0:
            raise ValueError("command_data 不能为空")
        result: list[int] = []
        for item in data:
            if type(item) is not int or not 0 <= item <= 255:
                raise ValueError("command_data 必须为 0-255 字节整数列表")
            result.append(item)
        return result

    # --- Local Web Core / AI / Fav / Spot ---

    async def _async_get_device(self, agt: str, me: str) -> dict[str, Any]:
        """[可选能力] 获取指定子设备信息。"""
        raise self._unsupported(ClientCapability.GET_DEVICE)

    async def _async_get_device_dd(
        self, agt: str, me: str, idx: int | str | None = None
    ) -> list[dict[str, Any]]:
        """[可选能力] 从指定子设备自身直接获取 IO 状态。"""
        raise self._unsupported(ClientCapability.GET_DEVICE_DD)

    async def _async_get_all_ais(self, agt: str) -> list[dict[str, Any]]:
        """[可选能力] 获取智慧中心上所有 AI 配置列表。"""
        raise self._unsupported(ClientCapability.GET_ALL_AIS)

    async def _async_get_ai(
        self, agt: str, ai_id: str, *, lang: str | None = None
    ) -> dict[str, Any]:
        """[可选能力] 获取指定 AI 的详细配置。"""
        raise self._unsupported(ClientCapability.GET_AI)

    async def _async_create_ai(
        self, agt: str, ai: Mapping[str, Any] | str
    ) -> dict[str, Any]:
        """[可选能力] 创建 AI 实例。"""
        raise self._unsupported(ClientCapability.CREATE_AI)

    async def _async_modify_ai(
        self,
        agt: str,
        ai_id: str,
        *,
        name: str | None = None,
        ext_loc: Mapping[str, Any] | str | None = None,
        config: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[可选能力] 修改 AI 名称、扩展属性或配置。"""
        raise self._unsupported(ClientCapability.MODIFY_AI)

    async def _async_delete_ai(self, agt: str, ai_id: str) -> int:
        """[可选能力] 删除指定 AI 实例。"""
        raise self._unsupported(ClientCapability.DELETE_AI)

    async def _async_control_ai(
        self,
        agt: str,
        ai_id: str,
        control: Mapping[str, Any] | str,
        *,
        non_resp: bool = False,
    ) -> int:
        """[可选能力] 向指定 AI 发送控制指令。"""
        raise self._unsupported(ClientCapability.CONTROL_AI)

    async def _async_get_all_favorites(
        self, agt: str, degree: int = 2
    ) -> dict[str, Any]:
        """[可选能力] 获取所有 Favorite 区域组配置。"""
        raise self._unsupported(ClientCapability.GET_ALL_FAVORITES)

    async def _async_get_favorite(self, agt: str, fav_id: str) -> dict[str, Any]:
        """[可选能力] 获取单个 Favorite 区域组配置。"""
        raise self._unsupported(ClientCapability.GET_FAVORITE)

    async def _async_create_favorite(
        self,
        agt: str,
        name: str,
        *,
        loc: str | None = None,
        index: int | None = None,
        items: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> dict[str, Any]:
        """[可选能力] 创建 Favorite 区域组。"""
        raise self._unsupported(ClientCapability.CREATE_FAVORITE)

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
        """[可选能力] 修改 Favorite 区域组配置。"""
        raise self._unsupported(ClientCapability.MODIFY_FAVORITE)

    async def _async_delete_favorite(self, agt: str, fav_id: str) -> int:
        """[可选能力] 删除 Favorite 区域组。"""
        raise self._unsupported(ClientCapability.DELETE_FAVORITE)

    async def _async_get_custom_ir_keys(self, agt: str, ai: str) -> dict[str, str]:
        """[可选能力] 获取超级碗自定义遥控器按键列表。"""
        raise self._unsupported(ClientCapability.GET_CUSTOM_IR_KEYS)

    async def _async_get_ir_remote_feature(
        self, agt: str, category: str, ai: str
    ) -> dict[str, Any]:
        """[可选能力] 获取超级碗已创建遥控器特性。"""
        raise self._unsupported(ClientCapability.GET_IR_REMOTE_FEATURE)

    async def _async_learn_ir_code(self, agt: str, me: str) -> dict[str, Any]:
        """[可选能力] 通过超级碗学习红外键码。"""
        raise self._unsupported(ClientCapability.LEARN_IR_CODE)

    async def _async_add_custom_ir_remote(
        self,
        agt: str,
        me: str,
        name: str,
        keys: Mapping[str, Any] | str,
    ) -> str:
        """[可选能力] 在超级碗上创建自定义红外遥控器。"""
        raise self._unsupported(ClientCapability.ADD_CUSTOM_IR_REMOTE)

    async def _async_set_ir_remote_codes(
        self, agt: str, ai: str, codes: Mapping[str, Any] | str
    ) -> int:
        """[可选能力] 修改超级碗遥控器键红外码。"""
        raise self._unsupported(ClientCapability.SET_IR_REMOTE_CODES)

    # --- Local Web DEFED / Keypad / RF4CE / DoorLock ---

    async def _async_get_security_area(
        self,
        agt: str,
        area_type: str,
        area_id: str,
        *,
        detailed: int | None = None,
    ) -> dict[str, Any]:
        """[可选能力] 获取指定安防防区信息。"""
        raise self._unsupported(ClientCapability.GET_SECURITY_AREA)

    async def _async_create_security_sub_area(
        self,
        agt: str,
        area_id: str,
        name: str,
        devices: Sequence[Mapping[str, Any]] | str,
    ) -> int:
        """[可选能力] 创建安防子防区。"""
        raise self._unsupported(ClientCapability.CREATE_SECURITY_SUB_AREA)

    async def _async_modify_security_area(
        self,
        agt: str,
        area_type: str,
        area_id: str,
        *,
        name: str | None = None,
        devices: Sequence[Mapping[str, Any]] | str | None = None,
    ) -> int:
        """[可选能力] 修改安防防区。"""
        raise self._unsupported(ClientCapability.MODIFY_SECURITY_AREA)

    async def _async_delete_security_sub_area(self, agt: str, area_id: str) -> int:
        """[可选能力] 删除安防子防区。"""
        raise self._unsupported(ClientCapability.DELETE_SECURITY_SUB_AREA)

    async def _async_set_device_attrs(
        self,
        agt: str,
        me: str,
        attrs: Mapping[str, Any] | str,
        *,
        attr_metas: Mapping[str, Any] | str | None = None,
    ) -> int:
        """[可选能力] 设置设备 P 属性。"""
        raise self._unsupported(ClientCapability.SET_DEVICE_ATTRS)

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
        """[可选能力] 查询云防键盘用户集合。"""
        raise self._unsupported(ClientCapability.QUERY_KEYPAD_USERS)

    async def _async_operate_keypad_user(
        self,
        agt: str,
        act: str,
        actargs: Mapping[str, Any] | str,
    ) -> int | list[int]:
        """[可选能力] 新增、修改或删除云防键盘用户。"""
        raise self._unsupported(ClientCapability.OPERATE_KEYPAD_USER)

    async def _async_rf4ce_shutter_command(
        self, agt: str, me: str, command: str
    ) -> int:
        """[可选能力] 控制 RF4CE 卷帘门（开、关、停与常用位）。"""
        raise self._unsupported(ClientCapability.RF4CE_SHUTTER_COMMAND)

    async def _async_rf4ce_cancel_command(self, agt: str) -> int:
        """[可选能力] 取消正在执行的 RF4CE 命令。"""
        raise self._unsupported(ClientCapability.RF4CE_CANCEL_COMMAND)

    async def _async_get_door_lock_users(
        self, agt: str, me: str
    ) -> list[dict[str, Any]]:
        """[可选能力] 获取本地门锁用户列表。"""
        raise self._unsupported(ClientCapability.GET_DOOR_LOCK_USERS)

    async def _async_unlock_door(
        self, agt: str, me: str, *, tag: str | None = None
    ) -> int:
        """[可选能力] 远程打开本地门锁。"""
        raise self._unsupported(ClientCapability.UNLOCK_DOOR)

    async def _async_set_door_lock_temp_password(
        self, agt: str, me: str, args: Mapping[str, Any] | str
    ) -> str:
        """[可选能力] 设置本地门锁临时密码用户。"""
        raise self._unsupported(ClientCapability.SET_DOOR_LOCK_TEMP_PASSWORD)

    async def _async_control_door_lock_v3(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """[可选能力] 控制 LifeSmart V3 门锁。"""
        raise self._unsupported(ClientCapability.CONTROL_DOOR_LOCK_V3)

    async def _async_control_door_lock_swifte(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """[可选能力] 控制 SWIFTE 门锁模块。"""
        raise self._unsupported(ClientCapability.CONTROL_DOOR_LOCK_SWIFTE)
