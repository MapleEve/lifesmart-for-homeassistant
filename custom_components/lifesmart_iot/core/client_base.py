"""LifeSmart 客户端抽象基类模块 (Abstract Base Class Module)。

本模块定义所有 LifeSmart 客户端实现（云端 OpenAPI、本地 Web、本地 TCP）的统一契约
``LifeSmartClientBase``，并与以下高内聚模块分层协作：
- ``client_capabilities.py``：``ClientCapability`` 枚举与 ``COMMAND_SENT`` 哨兵；
- ``client_optional_capabilities.py``：可选扩展能力声明式转发与默认未支持桩；
- ``client_device_commands.py``：窗帘与温控高层设备命令构造 Mixin。

核心设计原则：
1. 协议无关性：基类封装统一设备/场景/能力契约，具体传输由子类实现。
2. 必须实现的抽象方法保持最小集合（6 个核心 ``_async_*`` 方法）；其余能力按
   ``ClientCapability`` 按需覆盖并用 ``supports()`` 探测。
3. 由客户端维护推送连接的通道覆盖 ``async_connect`` / ``disconnect`` /
   ``push_connected``；取数状态与推送状态分开上报。
4. 新通道需自行给出不与其他通道相撞的网关标识（设备的 ``agt``），避免跨通道
   实体与设备标识冲突。

由 @MapleEve 设计和实现。
"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .client_capabilities import COMMAND_SENT, ClientCapability, _SentUnconfirmed
from .client_device_commands import DeviceCommandMixin
from .client_optional_capabilities import OptionalCapabilitiesMixin
from .const import DOMAIN, HTTP_TIMEOUT
from .platform.platform_detection import (
    get_device_effective_type,
    is_cover,
)
from .resolver import get_device_resolver

__all__ = [
    "COMMAND_SENT",
    "ClientCapability",
    "LifeSmartClientBase",
    "_SentUnconfirmed",
]


class LifeSmartClientBase(OptionalCapabilitiesMixin, DeviceCommandMixin, ABC):
    """LifeSmart 客户端抽象基类 - 智能家居系统的核心通信契约。

    子类必须实现以下 6 个核心抽象方法：
    - ``_async_get_all_devices``
    - ``_async_send_single_command``
    - ``_async_send_multi_command``
    - ``_async_set_scene``
    - ``_async_send_ir_key``
    - ``_async_ir_control``

    其余扩展能力见 ``ClientCapability``，按需覆盖 ``_async_<capability>`` 即可。
    """

    # ==========================================================================
    # 连接生命周期与能力查询
    #
    # 取数状态与推送状态分开给出：取数能否进行由推送回调里的 disconnected、refresh
    # 表达（hub 据此决定实体是否可用），推送连接是否建立看 push_connected。8888 两者
    # 是同一条连接。只是推送中断、仍能取数的通道不得发 disconnected。
    #
    # 凭据失效上报：取数时抛 LifeSmartAuthError；推送任务运行中被拒时回调
    # login_rejected。
    # ==========================================================================

    async def async_connect(
        self, callback: Callable[[dict[str, Any]], Awaitable[None]] | None
    ) -> None:
        """启动客户端自己维护的推送连接：长任务，持续到 disconnect() 或被取消。

        默认立即返回（云端的推送连接由 hub 的状态管理器维护）。

        回调收到的消息：
        - ``{"type": "io", "msg": …}``：一个 IO 的取值变化；
        - ``{"type": "refresh", "devices": […]}``：首次加载之后又取到设备表；
        - ``{"type": "disconnected"}``：已取到设备表的连接断开，不能再取数；
        - ``{"type": "resync"}``：推送中断后恢复，hub 随后补取一次全量；
        - ``{"type": "login_rejected"}``：运行中登录被拒，不再重连；
        - ``{"reload": True}``：网关上有设备增删，hub 随后调用 async_request_devices。
        """

    def disconnect(self) -> None:
        """停止 async_connect；可重复调用。"""

    async def async_request_devices(self) -> None:
        """重新取设备表，结果以 refresh 回调给出；发 reload 消息的客户端须覆盖。"""

    @property
    def push_connected(self) -> bool | None:
        """推送连接是否建立；客户端不掌握推送连接时为 None。

        云端返回 None：它的 WebSocket 由 hub 创建的 ``LifeSmartStateManager``
        （``core/client/cloud_ws.py``）维护，这里查不到推送状态。
        """
        return None

    def foreign_devices(self, gateway: str) -> dict[str, dict[str, Any]]:
        """设备表里属于其他网关、因此没有计入本机的设备：{设备号: 设备}。"""
        return {}

    _send_remotes_keys_requires_brand: bool = True
    supports_ir_ac_control: bool = False

    def supports(self, capability: ClientCapability) -> bool:
        """本通道是否实现了某项可选能力。"""
        name = f"_async_{capability}"
        return getattr(type(self), name) is not getattr(LifeSmartClientBase, name)

    @staticmethod
    def _unsupported(capability: ClientCapability) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="capability_unsupported",
            translation_placeholders={"capability": capability.value},
        )

    # ==========================================================================
    # 解析器与平台识别钩子（供 DeviceCommandMixin 调用并保持测试 patch 兼容）
    # ==========================================================================

    def _get_device_resolver(self) -> Any:
        """返回全局 Gen2 设备解析器（保持 client_base.get_device_resolver 可 patch）。"""
        return get_device_resolver()

    def _is_cover(self, device: dict[str, Any]) -> bool:
        """判断设备是否属于覆盖类平台（保持 client_base.is_cover 可 patch）。"""
        return is_cover(device)

    def _get_device_effective_type(self, device: dict[str, Any]) -> str:
        """获取设备有效类型（保持 client_base.get_device_effective_type 可 patch）。"""
        return get_device_effective_type(device)

    # ==========================================================================
    # 核心公共接口层 (Core Public API Layer)
    # ==========================================================================

    async def async_get_all_devices(self, timeout=HTTP_TIMEOUT) -> list[dict[str, Any]]:
        """获取所有设备信息的公共接口 - 设备发现的统一入口。

        Returns:
            list[dict[str, Any]]: 设备信息字典列表；空列表只表示账号或网关下确实无设备。

        Raises:
            LifeSmartAuthError: 凭据失败。
            LifeSmartAPIError: 传输失败，或应答里没有设备表。
        """
        return await self._async_get_all_devices()

    async def async_send_single_command(
        self,
        agt: str,
        me: str,
        idx: str,
        command_type: int,
        val: Any,
        *,
        non_volatile: bool = False,
    ) -> int:
        """发送单个 IO 口命令的公共接口 - 设备控制核心原子操作。

        Args:
            agt: 智慧中心 ID。
            me: 设备 ID。
            idx: IO 口标识符（如 P1、P2、L1 等）。
            command_type: 命令类型（``const.py`` 中定义的 ``CMD_TYPE_*`` 常量）。
            val: 命令参数值。
            non_volatile: 仅关键字参数，默认 False。为 True 时要求设备掉电保存该配置
                （EpSet 的 ``nonVolatile``）；不支持的通道须拒绝而不是静默忽略。

        Returns:
            int: 操作状态码（0 或 ``COMMAND_SENT`` 表示成功，非 0 表示错误）。
        """
        if non_volatile:
            return await self._async_send_single_command(
                agt, me, idx, command_type, val, non_volatile=True
            )
        return await self._async_send_single_command(agt, me, idx, command_type, val)

    async def async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """同时发送单个设备多个 IO 口命令的公共接口。"""
        return await self._async_send_multi_command(agt, me, io_list)

    async def async_set_scene(
        self,
        agt: str,
        scene_id: str,
        *,
        scene_type: int | None = None,
        rgbw: int | None = None,
    ) -> int:
        """激活场景的公共接口。

        Args:
            agt: 智慧中心 ID。
            scene_id: 场景 ID；只有名称时先用 ``async_get_scene_id`` 查出 ID。
            scene_type: 可选的场景控制 type（云平台 PDF p47-49）。
            rgbw: 可选的 4 字节 WRGB 颜色值（云平台 PDF p47-49）。
        """
        if scene_type is None and rgbw is None:
            return await self._async_set_scene(agt, scene_id)
        return await self._async_set_scene_with_args(
            agt, scene_id, scene_type=scene_type, rgbw=rgbw
        )

    async def async_get_scene_id(self, agt: str, scene_name: str) -> str:
        """按名称查出场景 ID；没有匹配或有多个同名场景时报错，不任选其一。"""
        return self._scene_id_by_name(await self._async_get_scene_list(agt), scene_name)

    async def async_resolve_scene_id(self, agt: str, scene: str) -> str:
        """把服务的 id 字段换成场景 ID：先按真实 ID 匹配，再按名称唯一匹配。

        main 把 id 字段当名称查找（origin/main core/openapi_client.py:530-559），
        老用户的自动化在 id 里填的是名称。
        """
        scenes = await self._async_get_scene_list(agt)
        if any(
            isinstance(item, Mapping) and item.get("id") and str(item["id"]) == scene
            for item in scenes
        ):
            return scene
        return self._scene_id_by_name(scenes, scene)

    @staticmethod
    def _scene_id_by_name(scenes: list[dict[str, Any]], scene_name: str) -> str:
        """在场景列表中按名称唯一匹配。"""
        scene_ids = {
            str(scene["id"])
            for scene in scenes
            if isinstance(scene, Mapping)
            and scene.get("name") == scene_name
            and scene.get("id")
        }
        if not scene_ids:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="scene_not_found",
                translation_placeholders={"name": scene_name},
            )
        if len(scene_ids) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="scene_name_ambiguous",
                translation_placeholders={
                    "name": scene_name,
                    "ids": ", ".join(sorted(scene_ids)),
                },
            )
        return scene_ids.pop()

    async def async_send_ir_key(
        self,
        agt: str,
        me: str,
        category: str,
        brand: str,
        keys: str | list[str],
        ai: str = "",
        idx: str = "",
    ) -> int:
        """发送红外按键命令的公共接口。"""
        return await self._async_send_ir_key(agt, me, category, brand, keys, ai, idx)

    async def async_ir_control(self, device_id: str, options: dict) -> int:
        """通过场景/空调参数控制红外设备的公共接口。"""
        return await self._async_ir_control(device_id, options)

    # ==========================================================================
    # 受保护的核心抽象方法 (Protected Abstract Methods)
    # ==========================================================================

    @abstractmethod
    async def _async_get_all_devices(
        self, timeout=HTTP_TIMEOUT
    ) -> list[dict[str, Any]]:
        """[抽象方法] 获取所有设备信息的底层实现。

        Returns:
            list[dict[str, Any]]: 设备信息字典列表；空列表只表示确实没有设备。

        Raises:
            LifeSmartAuthError: 凭据失败。
            LifeSmartAPIError: 传输失败，或应答里没有设备表。hub 保留上一次的设备表，
                不会把失败当成设备全部消失。
        """
        pass

    @abstractmethod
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
        """[抽象方法] 发送单个 IO 口命令的底层实现。

        Args:
            agt: 智慧中心 ID。
            me: 设备 ID。
            idx: IO 口标识。
            command_type: 命令类型（有效的 ``CMD_TYPE_*`` 常量）。
            val: 命令参数值。
            non_volatile: 仅关键字参数；基类仅在为 True 时才传入。为 True 时通道须
                掉电保存该配置，做不到则须拒绝。

        Returns:
            int: 0 或 ``COMMAND_SENT`` 表示成功，非 0 表示错误。
        """
        pass

    @abstractmethod
    async def _async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """[抽象方法] 同时发送多个 IO 口的命令，由具体客户端子类实现。"""
        pass

    @abstractmethod
    async def _async_set_scene(self, agt: str, scene_id: str) -> int:
        """[抽象方法] 按场景 ID 激活一个场景。"""
        pass

    @abstractmethod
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
        """[抽象方法] 发送红外按键命令。"""
        pass

    @abstractmethod
    async def _async_ir_control(self, device_id: str, options: dict) -> int:
        """[抽象方法] 通过场景/空调参数控制红外设备。"""
        pass
