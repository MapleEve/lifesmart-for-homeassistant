"""
LifeSmart 客户端抽象基类模块 (Abstract Base Class Module)

=================================================================================
模块概述 (Module Overview)
=================================================================================

此模块定义了 LifeSmart 智能家居系统中所有客户端的抽象基类 LifeSmartClientBase，
是整个系统的核心架构基石之一。该模块实现了以下关键设计理念：

🏗️ 架构设计理念 (Architectural Design Philosophy)
------------------------------------------------------------
1. **协议无关性 (Protocol Agnosticism)**：
   - 将设备控制的业务逻辑与具体的通信协议分离
   - 上层平台代码无需关心底层是通过云端API还是本地TCP连接实现

2. **命令抽象化 (Command Abstraction)**：
   - 统一所有设备操作为标准化的命令接口
   - 例如"打开窗帘"被抽象为向特定IO端口发送特定值的标准命令

3. **职责分离 (Separation of Concerns)**：
   - 基类负责"做什么"（业务逻辑）
   - 子类负责"怎么做"（通信实现）

4. **DRY原则 (Don't Repeat Yourself)**：
   - 所有客户端共享的设备控制逻辑集中在基类中
   - 避免在不同客户端中重复实现相同的业务逻辑

🔧 技术架构 (Technical Architecture)
------------------------------------------------------------
```
                    上层平台层 (Platform Layer)
                  ┌─────────────────────────────┐
                  │ light.py │ cover.py │ ... │
                  └─────────────────────────────┘
                             │
                  ┌─────────────────────────────┐
                  │    LifeSmartClientBase     │  ← 本模块
                  │      (抽象基类)              │
                  └─────────────────────────────┘
                             │
              ┌─────────────────────────────────────┐
              │                                     │
    ┌─────────────────┐                  ┌─────────────────┐
    │  OpenAPIClient  │                  │ LocalTCPClient  │
    │   (云端实现)      │                  │   (本地实现)      │
    └─────────────────┘                  └─────────────────┘
```

🎯 设计模式应用 (Design Patterns Applied)
------------------------------------------------------------
1. **抽象基类模式 (Abstract Base Class Pattern)**：
   - 使用 ABC 和 @abstractmethod 确保子类实现必需的方法
   - 提供模板方法模式的基础结构

2. **模板方法模式 (Template Method Pattern)**：
   - 基类定义操作的骨架，子类实现具体步骤
   - 例如：cover/climate helper 定义各自平台的标准流程

3. **策略模式 (Strategy Pattern)**：
   - 不同的客户端实现代表不同的通信策略
   - 运行时可以选择使用云端或本地客户端

📡 网络通信架构 (Network Communication Architecture)
------------------------------------------------------------
本基类定义了统一的网络通信接口，支持多种通信方式：

1. **云端通信 (Cloud Communication)**：
   - 通过 HTTPS API 与 LifeSmart 云服务器通信
   - 适用于远程控制和云端场景管理

2. **本地通信 (Local Communication)**：
   - 通过 TCP Socket 与本地智慧中心直接通信
   - 提供更快的响应速度和更好的可靠性

3. **多通道通信 (Multi-Channel Communication)**：
   - 可以根据网络状况和设备可达性选择通信方式
   - 支持本地通信与云端通信两类客户端实现

🔒 错误处理规范 (Error Handling Standards)
------------------------------------------------------------
本基类建立了统一的错误处理规范：

1. **返回值约定**：
   - 所有操作方法返回 int 类型的状态码
   - 0 表示成功，非0值表示不同类型的错误

2. **异常处理**：
   - 取设备表失败时抛异常，见 `_async_get_all_devices`
   - 命令的网络异常由子类捕获并转换为状态码
   - 业务逻辑错误在基类中统一处理

3. **日志记录**：
   - 使用结构化日志记录关键操作和错误信息
   - 便于问题诊断和系统监控

🔄 并发安全保证 (Concurrency Safety Guarantees)
------------------------------------------------------------
本基类的设计考虑了高并发环境下的安全性：

1. **异步接口**：
   - 所有网络操作都是异步的，避免阻塞主线程
   - 使用 async/await 模式确保高性能

2. **无状态设计**：
   - 基类本身不维护可变状态
   - 每个操作都是独立的，避免并发冲突

3. **线程安全**：
   - 基类方法可以安全地在多线程环境中调用
   - 具体的线程安全实现由子类负责

📚 扩展指南 (Extension Guidelines)
------------------------------------------------------------
如需实现新的客户端类型，请遵循以下规范：

1. **继承要求**：
   - 必须继承 LifeSmartClientBase
   - 必须实现所有 @abstractmethod 标记的方法
   - 可选能力见 ClientCapability：支持哪项就覆盖对应的 `_async_<值>`，不支持的
     不用写
   - 由客户端自己维护推送连接的通道覆盖 async_connect、disconnect、
     push_connected，推送消息的种类见 async_connect
   - 新通道要自己给出不与其他通道相撞的网关标识（设备的 agt）：它进入实体唯一标识
     与设备标识。同一网关允许经不同通道重复添加，得到两套实体；8888 的标识带 `/me`
     后缀、云端不带，两者保持原样，去掉后缀的写法只用于比较

2. **命名约定**：
   - 类名以 "Client" 结尾
   - 方法名遵循 async_xxx 或 _async_xxx 模式

3. **错误处理**：
   - 命令的网络错误转换为相应的状态码
   - 取设备表失败时抛异常，不能返回空列表

4. **性能考虑**：
   - 实现连接池以提高性能
   - 合理处理超时和重试逻辑

由 @MapleEve 设计和实现。

核心设计思想:
- 将与协议无关的设备控制业务逻辑（例如，"打开窗帘"意味着向特定IO口发送特定值）
  集中到这个基类中，以遵循 DRY (Don't Repeat Yourself) 原则。
- 定义一组底层的、必须由具体客户端（如云端、本地）实现的抽象方法
  （如 `_async_send_single_command`），从而将"做什么"与"怎么做"分离。
- 为所有客户端提供一个统一、稳定的接口，便于上层平台（light, cover, climate等）调用。
"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from enum import StrEnum
import inspect
from typing import Any

from homeassistant.components.climate import HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import const as lifesmart_const
from .const import DOMAIN, HTTP_TIMEOUT
from .config.device_specs import (
    REVERSE_F_HVAC_MODE_MAP,
    REVERSE_LIFESMART_CP_AIR_HVAC_MODE_MAP,
    REVERSE_LIFESMART_HVAC_MODE_MAP,
)
from .log_redaction import get_logger
from .platform.platform_detection import (
    is_cover,
    get_device_effective_type,
)
from .resolver import get_device_resolver

_LOGGER = get_logger(__name__)

# 常量定义
COVER_PLATFORM_NOT_SUPPORTED = "设备不支持cover平台操作"


def _ha_mode_key(hvac_mode: Any) -> str:
    """返回用于数据层映射表查询的 HVAC 模式字符串。"""
    return hvac_mode.value if isinstance(hvac_mode, HVACMode) else str(hvac_mode)


def _reverse_hvac_lookup(mapping: dict[str, int], hvac_mode: Any) -> int | None:
    """从字符串键映射表查找 LifeSmart 模式值。"""
    return mapping.get(_ha_mode_key(hvac_mode))


def _iter_typed_platform_ios(platform_config: Any):
    """遍历原生 Gen2 平台 IO 条目。"""
    if platform_config is None:
        return iter(())
    if isinstance(platform_config, dict):
        return platform_config.items()
    return iter(())


def _typed_io_commands(io_config: Any) -> dict[str, Any]:
    """Return commands from a native Gen2 IO config."""
    if isinstance(io_config, dict):
        return io_config.get("commands", {})
    return {}


def _resolve_command_type(command_type: Any) -> int:
    """Resolve Gen2 command type constants from strict typed configs."""
    if isinstance(command_type, int):
        return command_type
    if isinstance(command_type, str) and command_type.startswith("CMD_TYPE_"):
        resolved = getattr(lifesmart_const, command_type, None)
        if isinstance(resolved, int):
            return resolved
    raise ValueError(f"Invalid Gen2 command type: {command_type!r}")


def _resolve_io_command_type(
    command: dict[str, Any], device: dict[str, Any], io_port: str
) -> int:
    """命令本次下发的 type；type_from_state 命令取设备数据里该 IO 的当前 type。

    当前 type 未知时用规格书写明的 fallback_type，两者都没有则抛 HomeAssistantError。
    """
    if command.get("type_from_state") is not True:
        return _resolve_command_type(command.get("type"))
    reported = device.get("data", {}).get(io_port, {}).get("type")
    # type 来自设备数据，这里是外部数据边界
    if type(reported) is int:
        return reported
    if "fallback_type" in command:
        return _resolve_command_type(command["fallback_type"])
    raise HomeAssistantError(
        f"IO {io_port} has no reported type; command cannot be sent"
    )


def _require_command_value(
    command: dict[str, Any], command_name: str, io_port: str
) -> Any:
    """Return an explicitly modeled Gen2 command value; never synthesize one."""
    if "val" not in command:
        raise ValueError(
            f"Gen2 command {command_name!r} on IO {io_port!r} is missing required val"
        )
    return command["val"]


class ClientCapability(StrEnum):
    """不是每个通道都有的能力；值是实现它的 `_async_<值>` 方法名。"""

    ADD_SCENE = "add_scene"
    DELETE_SCENE = "delete_scene"
    SCENE_LIST = "get_scene_list"
    SCENE_SET_ARGS = "set_scene_with_args"
    ROOM_LIST = "get_room_list"
    HUB_LIST = "get_hub_list"
    GET_ALL_AGTS = "get_all_agts"
    GET_AGT_STATE = "get_agt_state"
    ADD_AGT = "add_agt"
    ADD_DEVICE = "add_device"
    REMOVE_DEVICE = "remove_device"
    SEARCH_SMART = "search_smart"
    ADD_SMART = "add_smart"
    SEARCH_IDEV = "search_idev"
    ADD_IDEV = "add_idev"
    EP_CMD = "ep_cmd"
    GET_DEVICE_ATTRS = "get_device_attrs"
    BATCH_SET = "batch_set"
    NATURE_CTL = "nature_ctl"
    CHANGE_DEVICE_ICON = "change_device_icon"
    SET_DEVICE_EEPROM = "set_device_eeprom"
    ADD_DEVICE_TIMER = "add_device_timer"
    IR_RAW_CONTROL = "ir_raw_control"
    SEND_IR_CODE = "send_ir_code"
    IR_REMOTE_LIST = "get_ir_remote_list"
    AREA_LIST = "get_area_list"
    SWITCH_AREA_MODE = "switch_area_mode"
    ADD_IR_REMOTE = "add_ir_remote"
    DEL_IR_REMOTE = "del_ir_remote"
    SET_IR_REMOTE_NAME = "set_ir_remote_name"
    SEND_REMOTES_KEYS = "send_remotes_keys"
    GET_IR_REMOTE = "get_ir_remote"
    GET_AC_REMOTE_STATE = "get_ac_remote_state"
    ZIGBEE_DOOR_LOCK_COMMAND = "zigbee_door_lock_command"
    ZIGBEE_SET_COMMAND = "zigbee_set_command"
    ZIGBEE_CANCEL_COMMAND = "zigbee_cancel_command"
    ZIGBEE_REFRESH_NODE_INFO = "zigbee_refresh_node_info"
    # --- Local Web Core / AI / Fav / Spot ---
    GET_DEVICE = "get_device"
    GET_DEVICE_DD = "get_device_dd"
    GET_ALL_AIS = "get_all_ais"
    GET_AI = "get_ai"
    CREATE_AI = "create_ai"
    MODIFY_AI = "modify_ai"
    DELETE_AI = "delete_ai"
    CONTROL_AI = "control_ai"
    GET_ALL_FAVORITES = "get_all_favorites"
    GET_FAVORITE = "get_favorite"
    CREATE_FAVORITE = "create_favorite"
    MODIFY_FAVORITE = "modify_favorite"
    DELETE_FAVORITE = "delete_favorite"
    GET_CUSTOM_IR_KEYS = "get_custom_ir_keys"
    GET_IR_REMOTE_FEATURE = "get_ir_remote_feature"
    LEARN_IR_CODE = "learn_ir_code"
    ADD_CUSTOM_IR_REMOTE = "add_custom_ir_remote"
    SET_IR_REMOTE_CODES = "set_ir_remote_codes"
    # --- Local Web DEFED / Keypad / RF4CE / DoorLock ---
    GET_SECURITY_AREA = "get_security_area"
    CREATE_SECURITY_SUB_AREA = "create_security_sub_area"
    MODIFY_SECURITY_AREA = "modify_security_area"
    DELETE_SECURITY_SUB_AREA = "delete_security_sub_area"
    SET_DEVICE_ATTRS = "set_device_attrs"
    QUERY_KEYPAD_USERS = "query_keypad_users"
    OPERATE_KEYPAD_USER = "operate_keypad_user"
    RF4CE_SHUTTER_COMMAND = "rf4ce_shutter_command"
    RF4CE_CANCEL_COMMAND = "rf4ce_cancel_command"
    GET_DOOR_LOCK_USERS = "get_door_lock_users"
    UNLOCK_DOOR = "unlock_door"
    SET_DOOR_LOCK_TEMP_PASSWORD = "set_door_lock_temp_password"
    CONTROL_DOOR_LOCK_V3 = "control_door_lock_v3"
    CONTROL_DOOR_LOCK_SWIFTE = "control_door_lock_swifte"


class _SentUnconfirmed(int):
    """数值同成功的 0。"""


# 命令已发出、对端没有确认时的返回值；调用方按成功处理，需要区分时用 `is` 判断
COMMAND_SENT = _SentUnconfirmed(0)


class LifeSmartClientBase(ABC):
    """
    LifeSmart 客户端抽象基类 - 智能家居系统的核心通信接口

    =============================================================================
    类设计概述 (Class Design Overview)
    =============================================================================

    本类是所有 LifeSmart 客户端实现的抽象基类，采用经典的抽象基类 (ABC) 设计模式。
    它定义了一套完整的智能家居设备控制接口，确保所有具体实现都遵循统一的规范。

    🎯 设计目标 (Design Goals)
    -----------------------------------------------------------------------------
    1. **接口统一性**: 为所有客户端提供一致的 API 接口
    2. **业务逻辑复用**: 将通用的设备控制逻辑集中在基类中
    3. **实现灵活性**: 允许子类选择不同的通信方式（云端/本地）
    4. **类型安全**: 通过抽象方法确保子类正确实现必需功能

    🏗️ 架构层次 (Architectural Layers)
    -----------------------------------------------------------------------------
    ```
    ┌─────────────────────────────────────────────────────────────┐
    │                   公共接口层 (Public API Layer)                │
    │  async_get_all_devices(), async_send_single_command(), ...   │
    └─────────────────────────────────────────────────────────────┘
                                     │
    ┌─────────────────────────────────────────────────────────────┐
    │                  抽象方法层 (Abstract Methods Layer)          │
    │  _async_get_all_devices(), _async_send_single_command(), ... │
    └─────────────────────────────────────────────────────────────┘
                                     │
    ┌─────────────────────────────────────────────────────────────┐
    │                  设备控制层 (Device Control Layer)            │
    │  open_cover_async(), async_set_climate_hvac_mode(), ...      │
    └─────────────────────────────────────────────────────────────┘
    ```

    🔧 核心职责 (Core Responsibilities)
    -----------------------------------------------------------------------------
    1. **命令接口定义**: 定义所有设备操作的标准接口
    2. **业务逻辑实现**: 实现通用的设备控制业务逻辑
    3. **协议抽象**: 将具体的通信协议实现委托给子类
    4. **错误处理规范**: 建立统一的错误处理和状态码规范

    📡 支持的操作类型 (Supported Operation Types)
    -----------------------------------------------------------------------------
    - **设备管理**: 获取设备列表、修改设备属性
    - **基础控制**: 开关、调节、设置数值
    - **窗帘控制**: 开启、关闭、停止、位置设置
    - **温控设备**: HVAC模式、温度设置、风扇控制
    - **红外控制**: 红外按键、原始红外码发送
    - **场景管理**: 场景激活、创建、删除
    - **高级功能**: 定时器、EEPROM设置、图标修改

    🔒 线程安全保证 (Thread Safety Guarantees)
    -----------------------------------------------------------------------------
    本类设计为线程安全的，但具体的线程安全实现依赖于子类：
    - 基类方法本身是无状态的，可以安全地并发调用
    - 子类必须确保其实现的抽象方法是线程安全的
    - 建议子类使用连接池和异步锁来保证并发安全

    📋 子类实现要求 (Subclass Implementation Requirements)
    -----------------------------------------------------------------------------
    子类必须实现以下抽象方法：
    1. **核心通信方法**: _async_send_single_command, _async_send_multi_command
    2. **设备管理方法**: _async_get_all_devices
    3. **场景与红外**: _async_set_scene, _async_send_ir_key, _async_ir_control

    其余能力是可选的，见 ClientCapability；用 supports() 查询。

    ⚠️ 实现注意事项 (Implementation Notes)
    -----------------------------------------------------------------------------
    1. **错误处理**: 所有方法都应返回适当的状态码，0表示成功
    2. **超时控制**: 网络操作应实现合理的超时机制
    3. **重试逻辑**: 对于网络失败，应实现适当的重试策略
    4. **日志记录**: 关键操作应记录详细的日志信息

    示例用法 (Example Usage)
    -----------------------------------------------------------------------------
    ```python
    # 通过具体客户端实例使用
    client = SomeConcreteClient()

    # 获取所有设备
    devices = await client.async_get_all_devices()

    # 直接发送底层命令（平台实体通常应优先使用 resolver command metadata）
    result = await client.async_send_single_command("hub_id", "device_id", "P1", 129, 1)

    # 控制窗帘
    result = await client.open_cover_async("hub_id", "device_id", device_data)
    ```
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

        云端目前返回 None：它的 WebSocket 仍由 hub 的状态管理器维护，这里查不到
        推送状态。把它收进本接口留给 E1。
        """
        return None

    def foreign_devices(self, gateway: str) -> dict[str, dict[str, Any]]:
        """设备表里属于其他网关、因此没有计入本机的设备：{设备号: 设备}。"""
        return {}

    _send_remotes_keys_requires_brand: bool = True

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
    # 公共接口层 (Public API Layer)
    # ==========================================================================
    #
    # 以下方法构成了客户端的公共 API，为上层代码提供稳定、统一的接口。
    # 这些方法通过稳定的公共入口委托给具体客户端实现，保持上层调用简洁。
    # ==========================================================================

    async def async_get_all_devices(self, timeout=HTTP_TIMEOUT) -> list[dict[str, Any]]:
        """
        获取所有设备信息的公共接口 - 设备发现的统一入口

        这是整个系统中设备发现功能的核心入口点，为上层平台代码提供统一的
        设备信息获取接口。该方法通过统一的抽象入口调用具体客户端实现。

        🔍 功能说明 (Functionality)
        -------------------------------------------------------------------
        - 从 LifeSmart 系统（云端或本地）获取用户账户下的所有设备信息
        - 返回的设备信息包含设备类型、状态、配置等完整数据
        - 支持超时控制，防止网络请求无限等待

        📊 返回数据结构 (Return Data Structure)
        -------------------------------------------------------------------
        返回的每个设备字典通常包含以下字段：
        - me: 设备唯一标识符
        - agt: 所属智慧中心ID
        - devtype: 设备类型代码
        - name: 设备名称
        - data: 设备当前状态数据（包含各IO口的值）
        - idx: 设备在中心中的索引

        🚀 性能考虑 (Performance Considerations)
        -------------------------------------------------------------------
        - 此操作可能涉及网络请求，建议在后台线程中调用
        - 返回的设备列表可能很大，建议进行适当的缓存
        - 超时设置应根据网络环境和设备数量合理调整

        Args:
            timeout (int, optional): 请求超时时间（秒）。
                                    默认值来自 HTTP_TIMEOUT 常量。
                                    建议根据网络环境调整此值。

        Returns:
            list[dict[str, Any]]: 设备信息字典列表。每个字典包含一个设备的
                                完整信息。空列表只表示账号或网关下确实没有设备。

        Raises:
            LifeSmartAuthError: 凭据失败
            LifeSmartAPIError: 传输失败，或应答里没有设备表

        Example:
            >>> client = SomeConcreteClient()
            >>> devices = await client.async_get_all_devices(timeout=30)
            >>> for device in devices:
            ...     print(f"设备: {device['name']}, 类型: {device['devtype']}")

        Note:
            此方法为公共接口，实际实现委托给子类的 _async_get_all_devices 方法。
            这种设计允许不同的客户端实现不同的获取策略（云端API vs 本地TCP）。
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
        """
        发送单个IO口命令的公共接口 - 设备控制的核心方法

        这是整个系统中最重要的方法之一，实现了对单个设备IO口的精确控制。
        几乎所有的设备操作最终都会通过此方法来执行，它是设备控制的原子操作。

        🎯 设计理念 (Design Philosophy)
        -------------------------------------------------------------------
        LifeSmart 设备采用 IO 口模型，每个设备有多个 IO 口（如 P1, P2, P3 等），
        每个 IO 口控制设备的一个特定功能。这种设计提供了极大的灵活性：
        - P1 可能控制设备的主开关
        - P2 可能控制亮度或速度
        - P3 可能控制颜色或模式

        📡 命令类型说明 (Command Types)
        -------------------------------------------------------------------
        command_type 参数定义了操作的类型：
        - CMD_TYPE_ON (1): 打开/激活操作
        - CMD_TYPE_OFF (0): 关闭/停用操作
        - CMD_TYPE_SET_VAL: 设置数值（如亮度、温度）
        - CMD_TYPE_SET_CONFIG: 设置配置（如模式、选项）
        - CMD_TYPE_PRESS: 点动操作（按下后自动弹起）
        - CMD_TYPE_SET_TEMP_DECIMAL: 设置温度（十进制）

        🔄 执行流程 (Execution Flow)
        -------------------------------------------------------------------
        1. 验证参数的有效性（由子类实现）
        2. 构造符合协议格式的命令
        3. 通过相应的通信通道发送命令
        4. 等待设备响应
        5. 解析响应并返回状态码

        ⚡ 性能特点 (Performance Characteristics)
        -------------------------------------------------------------------
        - 异步执行，不阻塞调用线程
        - 支持并发调用，可同时控制多个设备
        - 响应时间通常在几十毫秒到几秒之间
        - 本地TCP连接比云端API响应更快

        Args:
            agt (str): 智慧中心ID (Agent ID)。标识设备所属的智慧中心。
                      例如: "12345678" 或 "hub_001"

            me (str): 设备ID (Device ID)。设备的唯一标识符。
                     例如: "87654321" 或 "light_001"

            idx (str): IO口标识符。指定要控制的设备IO口。
                      常见值: "P1", "P2", "P3", "V1", "O1" 等

            command_type (int): 命令类型。定义了要执行的操作类型。
                               取值应为 const.py 中定义的 CMD_TYPE_* 常量之一。

            val (Any): 命令参数值。具体类型和取值范围取决于 command_type：
                      - 开关操作: 0 (关闭) 或 1 (打开)
                      - 数值设置: 0-100 (百分比) 或其他范围
                      - 模式设置: 特定的模式代码

            non_volatile (bool): 仅关键字参数，默认 False。为 True 时要求设备
                      掉电保存该配置（EpSet 的 nonVolatile）；不支持的通道
                      会拒绝而不是静默忽略。

        Returns:
            int: 操作状态码。遵循以下约定：
                - 0: 操作成功
                - -1: 一般错误
                - -2: 网络错误
                - -3: 认证错误
                - -4: 设备不存在或不可达
                - 其他负值: 特定错误类型

        Raises:
            具体异常类型由子类实现决定，但通常不应该抛出异常，
            而是通过返回值指示错误状态。

        Example:
            >>> # 打开灯光设备的主开关
            >>> result = await client.async_send_single_command(
            ...     agt="12345678",
            ...     me="87654321",
            ...     idx="P1",
            ...     command_type=CMD_TYPE_ON,
            ...     val=1
            ... )
            >>> if result == 0:
            ...     print("灯光已成功打开")

            >>> # 设置灯光亮度为 80%
            >>> result = await client.async_send_single_command(
            ...     agt="12345678",
            ...     me="87654321",
            ...     idx="P2",
            ...     command_type=CMD_TYPE_SET_VAL,
            ...     val=80
            ... )

        Warning:
            - 并发调用时注意避免对同一设备的冲突操作
            - 某些设备可能对命令频率有限制
            - 命令参数的有效性由设备固件决定，无效参数可能被忽略

        Note:
            此方法是所有单 IO 设备控制操作的基础；平台实体在解析 Gen2
            command metadata 后最终调用此方法。具体的通信实现由子类的
            _async_send_single_command 方法完成。
        """
        if non_volatile:
            return await self._async_send_single_command(
                agt, me, idx, command_type, val, non_volatile=True
            )
        return await self._async_send_single_command(agt, me, idx, command_type, val)

    async def async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """
        同时发送多个IO口命令的公共接口 - 批量设备控制

        该方法实现了对单个设备多个IO口的批量控制，相比多次调用单个命令
        具有更好的性能和原子性保证。适用于需要同时调整设备多个参数的场景。

        🚀 性能优势 (Performance Advantages)
        -------------------------------------------------------------------
        - 减少网络往返次数，提高控制效率
        - 保证命令的原子性执行
        - 降低网络延迟对控制精度的影响
        - 减少设备端的处理开销

        📋 典型应用场景 (Typical Use Cases)
        -------------------------------------------------------------------
        - 同时设置灯光的开关状态、亮度和颜色
        - 批量配置空调的模式、温度和风速
        - 一次性设置窗帘的位置和倾斜角度
        - 同时调整音响的音量、低音和高音

        Args:
            agt (str): 智慧中心ID，所有命令将发送到此中心
            me (str): 目标设备ID，所有IO口都属于此设备
            io_list (list[dict]): IO口命令列表，每个字典包含：
                                 - "idx": IO口标识符
                                 - "type": 命令类型
                                 - "val": 命令值

        Returns:
            int: 批量操作状态码，0表示所有命令都成功执行

        Example:
            >>> # 同时设置灯光的开关、亮度和颜色
            >>> commands = [
            ...     {"idx": "P1", "type": CMD_TYPE_ON, "val": 1},
            ...     {"idx": "P2", "type": CMD_TYPE_SET_VAL, "val": 80},
            ...     {"idx": "P3", "type": CMD_TYPE_SET_VAL, "val": 255}
            ... ]
            >>> await client.async_send_multi_command("hub001", "light001", commands)
        """
        return await self._async_send_multi_command(agt, me, io_list)

    async def async_set_scene(
        self,
        agt: str,
        scene_id: str,
        *,
        scene_type: int | None = None,
        rgbw: int | None = None,
    ) -> int:
        """
        激活场景的公共接口 - 智能场景控制

        场景是 LifeSmart 系统的高级功能，可以通过单一命令同时控制
        多个设备，实现复杂的自动化场景。

        Args:
            agt (str): 智慧中心ID，场景所属的中心
            scene_id (str): 场景 ID；只有名称时先用 async_get_scene_id 查出 ID
            scene_type (int | None): 可选的场景控制 type（云平台 PDF p47-49）
            rgbw (int | None): 可选的 4 字节 WRGB 颜色值（云平台 PDF p47-49）

        Returns:
            int: 场景激活状态码，0表示场景成功触发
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
        """
        发送红外按键命令的公共接口 - 红外设备控制

        该方法实现了对红外设备的精确控制，支持空调、电视、机顶盒等
        各类红外设备的操作。

        Args:
            agt (str): 智慧中心ID
            me (str): 红外发射器设备ID
            category (str): 设备类别（如 "air_conditioner", "tv"）
            brand (str): 设备品牌
            keys (str | list[str]): 按键列表，或按键列表的 JSON 字符串；
                线上格式由各客户端自己转换
            ai (str, optional): 虚拟遥控器ID（与idx二选一）
            idx (str, optional): 通用码库索引（与ai二选一）

        Returns:
            int: 红外命令发送状态码，0表示成功
        """
        return await self._async_send_ir_key(agt, me, category, brand, keys, ai, idx)

    async def async_add_scene(self, agt: str, scene_name: str, actions: str) -> int:
        """
        创建新场景的公共接口

        Args:
            agt (str): 智慧中心ID
            scene_name (str): 新场景的名称
            actions (str): 场景动作的JSON配置

        Returns:
            int: 场景创建状态码
        """
        return await self._async_add_scene(agt, scene_name, actions)

    async def async_delete_scene(self, agt: str, scene_name: str) -> int:
        """删除场景的公共接口"""
        return await self._async_delete_scene(agt, scene_name)

    async def async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """获取场景列表的公共接口"""
        return await self._async_get_scene_list(agt)

    async def async_get_room_list(self, agt: str) -> list[dict[str, Any]]:
        """获取房间列表的公共接口"""
        return await self._async_get_room_list(agt)

    async def async_get_hub_list(self) -> list[dict[str, Any]]:
        """获取智慧中心列表的公共接口"""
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
        """修改设备图标的公共接口"""
        return await self._async_change_device_icon(device_id, icon)

    async def async_set_device_eeprom(
        self, device_id: str, key: str, value: Any
    ) -> int:
        """设置设备EEPROM的公共接口"""
        return await self._async_set_device_eeprom(device_id, key, value)

    async def async_add_device_timer(
        self, device_id: str, cron_info: str, key: str
    ) -> int:
        """为设备添加定时器的公共接口"""
        return await self._async_add_device_timer(device_id, cron_info, key)

    async def async_ir_control(self, device_id: str, options: dict) -> int:
        """通过场景控制红外设备的公共接口"""
        return await self._async_ir_control(device_id, options)

    async def async_send_ir_code(
        self, device_id: str, ir_data: list | bytes | Mapping[str, Any] | str
    ) -> int:
        """发送原始红外码的公共接口"""
        if isinstance(ir_data, Mapping) and not self.supports(
            ClientCapability.IR_REMOTE_LIST
        ):
            raise self._unsupported(ClientCapability.SEND_IR_CODE)
        return await self._async_send_ir_code(device_id, ir_data)

    async def async_ir_raw_control(self, device_id: str, raw_data: str) -> int:
        """发送原始红外控制数据的公共接口"""
        return await self._async_ir_raw_control(device_id, raw_data)

    async def async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """获取红外遥控器列表的公共接口"""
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
        effective_pwd = (
            pwd if (has_pwd or (has_user and pwd is not None)) else None
        )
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
    ) -> int:
        """向设备发送复合高级命令。(API: EpCmd)"""
        return await self._async_ep_cmd(agt, me, cmd, cmdargs)

    async def async_get_device_attrs(
        self, agt: str, me: str, attr_names: Sequence[str] | str
    ) -> dict[str, Any]:
        """获取设备的扩展属性。(API: EpGetAttrs)"""
        return await self._async_get_device_attrs(agt, me, attr_names)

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

    async def async_get_ac_remote_state(
        self, agt: str, ai: str
    ) -> dict[str, Any]:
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
        return await self._async_control_ai(
            agt, ai_id, control, non_resp=non_resp
        )

    async def async_get_all_favorites(
        self, agt: str, degree: int = 2
    ) -> dict[str, Any]:
        """获取所有 Favorite 区域组配置。(API: FavGetAll)"""
        return await self._async_get_all_favorites(agt, degree)

    async def async_get_favorite(
        self, agt: str, fav_id: str
    ) -> dict[str, Any]:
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

    async def async_get_custom_ir_keys(
        self, agt: str, ai: str
    ) -> dict[str, str]:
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
        return await self._async_create_security_sub_area(
            agt, area_id, name, devices
        )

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

    async def async_delete_security_sub_area(
        self, agt: str, area_id: str
    ) -> int:
        """删除指定的安防子防区。(API: DfDeleteSubArea)"""
        return await self._async_delete_security_sub_area(agt, area_id)

    async def async_set_device_attrs(
        self, agt: str, me: str, attrs: Mapping[str, Any] | str
    ) -> int:
        """设置或删除设备的 P 扩展属性。(API: EpSetAttrs)"""
        return await self._async_set_device_attrs(agt, me, attrs)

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
        return await self._async_control_door_lock_v3(
            agt, me, act, actargs=actargs
        )

    async def async_control_door_lock_swifte(
        self,
        agt: str,
        me: str,
        act: str,
        actargs: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any] | str:
        """查询、设置或控制 SWIFTE 门锁模块（不含固件升级）。(API: CtlDoorLockSwifte)"""
        return await self._async_control_door_lock_swifte(
            agt, me, act, actargs=actargs
        )

    # ==========================================================================
    # 受保护的抽象方法 (Protected Abstract Methods)
    # ==========================================================================
    #
    # 以下方法必须由所有具体的客户端子类实现。这些方法定义了与 LifeSmart
    # 系统通信的核心接口，不同的子类可以选择不同的通信方式：
    #
    # 1. OpenAPIClient: 通过 HTTPS API 与云端服务器通信
    # 2. LocalTCPClient: 通过 TCP Socket 与本地智慧中心通信
    # 3. 未来可能的其他实现: WebSocket, MQTT 等
    #
    # 🔒 访问控制说明:
    # - 使用下划线前缀表示这些是受保护的内部方法
    # - 只应由子类实现，不应由外部代码直接调用
    # - 公共接口通过上面的 async_xxx 方法提供
    #
    # 📋 实现要求:
    # - 所有方法必须是异步的 (async def)
    # - 必须返回约定的类型
    # - 错误情况应返回适当的状态码或空值，而不是抛出异常
    # - 应实现合理的超时和重试机制
    # ==========================================================================

    @abstractmethod
    async def _async_get_all_devices(
        self, timeout=HTTP_TIMEOUT
    ) -> list[dict[str, Any]]:
        """
        [抽象方法] 获取所有设备信息的底层实现

        这是所有客户端子类必须实现的核心方法之一。不同的客户端实现将使用
        不同的通信方式来获取设备信息：

        🌐 实现方式对比 (Implementation Approaches)
        -------------------------------------------------------------------

        **云端客户端 (OpenAPIClient)**:
        - 通过 HTTPS API 调用 LifeSmart 云端服务
        - 需要用户认证和授权
        - 数据经过云端同步，可能存在轻微延迟
        - 适合远程控制和跨网络访问

        **本地客户端 (LocalTCPClient)**:
        - 通过 TCP Socket 直接连接本地智慧中心
        - 响应速度更快，实时性更好
        - 需要在同一局域网内
        - 适合本地控制和高频操作

        📊 返回数据规范 (Return Data Specification)
        -------------------------------------------------------------------
        返回的设备列表中，每个设备字典必须包含以下标准字段：

        必需字段:
        - "me" (str): 设备唯一ID
        - "agt" (str): 所属智慧中心ID
        - "devtype" (str): 设备类型代码
        - "name" (str): 设备显示名称
        - "data" (dict): 设备状态数据，包含各IO口当前值

        可选字段:
        - "idx" (str): 设备索引
        - "room" (str): 所属房间
        - "online" (bool): 在线状态
        - "battery" (int): 电池电量（如适用）

        🚀 性能要求 (Performance Requirements)
        -------------------------------------------------------------------
        - 方法应在合理时间内完成（通常 < 30秒）
        - 支持适当的超时控制
        - 对于大量设备，考虑分页或流式处理
        - 网络错误时应优雅降级

        Args:
            timeout (int): 请求超时时间（秒）。子类应遵循此超时设置，
                          防止网络请求无限等待。

        Returns:
            list[dict[str, Any]]: 设备信息字典列表；空列表只表示确实没有设备。

        Raises:
            LifeSmartAuthError: 凭据失败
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
        """
        [抽象方法] 发送单个IO口命令的底层实现

        这是整个 LifeSmart 系统中最核心的抽象方法，所有设备控制操作的最终
        执行都依赖于此方法的具体实现。不同的客户端实现将采用不同的通信
        协议和数据格式。

        🎯 协议实现差异 (Protocol Implementation Differences)
        -------------------------------------------------------------------

        **云端客户端实现特点**:
        - 构造符合 LifeSmart Cloud API 规范的 HTTP 请求
        - 处理 OAuth 认证和令牌刷新
        - 实现请求签名和加密
        - 处理云端限流和重试逻辑

        **本地客户端实现特点**:
        - 构造符合本地TCP协议的二进制数据包
        - 实现本地认证和会话管理
        - 处理TCP连接池和重连逻辑
        - 优化低延迟和高并发性能

        📦 数据包格式要求 (Packet Format Requirements)
        -------------------------------------------------------------------
        无论采用何种协议，数据包都必须包含以下信息：
        - 目标智慧中心标识 (agt)
        - 目标设备标识 (me)
        - 目标IO口标识 (idx)
        - 操作类型 (command_type)
        - 操作参数 (val)
        - 时间戳和校验信息

        🔄 执行流程规范 (Execution Flow Specification)
        -------------------------------------------------------------------
        标准的实现流程应包括：

        1. **参数验证**:
           - 验证 agt 和 me 的格式有效性
           - 检查 idx 是否为有效的IO口标识
           - 验证 command_type 是否为支持的类型
           - 验证 val 的类型和取值范围

        2. **连接管理**:
           - 检查或建立与目标的连接
           - 处理认证和授权
           - 选择合适的通信通道

        3. **命令构造**:
           - 按照协议规范构造命令数据包
           - 添加必要的头信息和校验码
           - 处理数据编码和加密

        4. **命令发送**:
           - 通过网络发送命令
           - 等待设备响应
           - 处理超时和重试

        5. **响应处理**:
           - 解析响应数据
           - 验证操作结果
           - 转换为标准状态码

        🎨 状态码规范 (Status Code Specification)
        -------------------------------------------------------------------
        实现必须返回以下标准状态码：

        成功状态:
        - 0: 对端确认命令执行成功
        - COMMAND_SENT: 数值同为 0，命令已发出但对端没有确认

        客户端错误 (负数):
        - -1: 一般错误或未知错误
        - -2: 网络连接错误
        - -3: 认证或授权失败
        - -4: 目标设备不存在或不可达
        - -5: 无效的命令参数
        - -6: 命令超时
        - -7: 设备繁忙或资源不足

        设备端错误 (正数):
        - 1-99: 设备特定的错误代码
        - 100+: 协议层错误代码

        🚀 性能优化建议 (Performance Optimization Guidelines)
        -------------------------------------------------------------------
        - 实现连接池以减少连接开销
        - 使用异步IO避免阻塞
        - 对频繁访问的设备实现本地缓存
        - 合理设置超时时间（建议3-10秒）
        - 实现指数退避的重试策略

        Args:
            agt (str): 智慧中心ID，用于标识命令的目标中心
            me (str): 设备ID，用于标识命令的目标设备
            idx (str): IO口标识，用于标识设备的具体控制端口
            command_type (int): 命令类型，必须是有效的 CMD_TYPE_* 常量
            val (Any): 命令参数，类型和范围取决于具体的命令类型
            non_volatile (bool): 仅关键字参数；基类仅在为 True 时才传入。
                为 True 时通道须掉电保存该配置，做不到则须拒绝。

        Returns:
            int: 操作状态码，0表示成功，非零值表示各种错误情况

        Implementation Example:
            >>> async def _async_send_single_command(
            ...     self, agt, me, idx, command_type, val
            ... ):
            ...     # 参数验证
            ...     if not all([agt, me, idx]):
            ...         return -5  # 无效参数
            ...
            ...     try:
            ...         # 构造命令
            ...         command = self._build_command(agt, me, idx, command_type, val)
            ...
            ...         # 发送命令
            ...         response = await self._send_command(command, timeout=10)
            ...
            ...         # 解析响应
            ...         return self._parse_response(response)
            ...
            ...     except TimeoutError:
            ...         return -6  # 超时
            ...     except ConnectionError:
            ...         return -2  # 网络错误
            ...     except Exception:
            ...         return -1  # 一般错误

        Critical Notes:
            - 此方法的实现质量直接影响整个系统的可靠性
            - 必须处理所有可能的异常情况，不允许抛出未捕获的异常
            - 性能要求高，通常需要在100ms内完成
            - 必须是线程安全的，支持高并发调用
        """
        pass

    @abstractmethod
    async def _async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """
        [抽象方法] 同时发送多个IO口的命令
        必须由具体的客户端子类（云端/本地）实现。
        """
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

    @abstractmethod
    async def _async_ir_control(self, device_id: str, options: dict) -> int:
        """[抽象方法] 通过场景控制红外设备。"""
        pass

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
    ) -> int:
        """[可选能力] 发送设备高级命令。"""
        raise self._unsupported(ClientCapability.EP_CMD)

    async def _async_get_device_attrs(
        self, agt: str, me: str, attr_names: Sequence[str] | str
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

    async def _async_get_ac_remote_state(
        self, agt: str, ai: str
    ) -> dict[str, Any]:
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
    def _build_zigbee_target_args(
        me: str | None, idx: int | None
    ) -> dict[str, Any]:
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
        if isinstance(data, (str, bytes, bytearray)) or not isinstance(
            data, Sequence
        ):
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

    async def _async_get_favorite(
        self, agt: str, fav_id: str
    ) -> dict[str, Any]:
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

    async def _async_get_custom_ir_keys(
        self, agt: str, ai: str
    ) -> dict[str, str]:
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

    async def _async_delete_security_sub_area(
        self, agt: str, area_id: str
    ) -> int:
        """[可选能力] 删除安防子防区。"""
        raise self._unsupported(ClientCapability.DELETE_SECURITY_SUB_AREA)

    async def _async_set_device_attrs(
        self, agt: str, me: str, attrs: Mapping[str, Any] | str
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

    # ==========================================================================
    # 设备控制业务逻辑层 (Device Control Business Logic Layer)
    # ==========================================================================
    #
    # 以下方法实现了具体的设备控制业务逻辑，它们是在抽象方法基础上构建的
    # 高级接口。这些方法体现了 LifeSmart 系统的设备控制模式和最佳实践。
    #
    # 🎯 设计原则:
    # - 每个方法专注于一个特定的设备操作
    # - 隐藏底层IO口操作的复杂性
    # - 提供类型安全和参数验证
    # - 统一的错误处理和状态返回
    #
    # 🏗️ 架构层次:
    # 这些方法位于架构的中间层，连接上层平台代码和底层通信接口：
    # Platform Layer (light.py, cover.py) → Business Logic Layer → Communication Layer
    # ==========================================================================

    # --------------------------------------------------------------------------
    # 窗帘/覆盖物控制 (Cover/Curtain Control)
    # --------------------------------------------------------------------------
    #
    # 以下方法实现了对窗帘、百叶窗、车库门等覆盖类设备的控制。这类设备
    # 的特点是具有位置概念，支持开启、关闭、停止和位置设置等操作。
    #
    # 🏗️ 窗帘控制架构特点:
    # - 支持有位置反馈和无位置反馈两种类型的设备
    # - 统一的命令接口适配不同的硬件实现
    # - 智能映射系统自动识别设备能力和配置
    # - 优雅降级处理不支持的操作
    # --------------------------------------------------------------------------

    async def open_cover_async(self, agt: str, me: str, device: dict) -> int:
        """
        开启窗帘或车库门 - 覆盖类设备的开启操作

        这是覆盖类设备控制的核心方法之一，实现了对各种覆盖设备的统一开启
        操作。该方法采用智能映射机制，能够自动适配不同类型的覆盖设备。

        🎯 设备类型支持 (Supported Device Types)
        -------------------------------------------------------------------

        **窗帘设备**:
        - 电动窗帘 (SL_CURTAIN)
        - 电动百叶窗 (SL_BLIND)
        - 卷帘门 (SL_ROLLERSHUTTER)
        - 天窗控制器 (SL_SKYLIGHT)

        **门控设备**:
        - 车库门控制器 (SL_GARAGE)
        - 电动大门 (SL_GATE)
        - 自动门控制器 (SL_AUTODOOR)

        **其他覆盖设备**:
        - 遮阳篷 (SL_AWNING)
        - 投影幕布 (SL_PROJECTOR_SCREEN)

        🔧 智能映射机制 (Intelligent Mapping Mechanism)
        -------------------------------------------------------------------
        该方法使用解析器返回的显式 Generation 2 cover 命令配置：

        **1. 映射系统 (映射引擎)**:
        - 从 mapping_engine 获取设备特定的配置
        - 支持复杂的命令配置和参数映射
        - 优先使用 commands.open 配置

        **2. 非定位窗帘配置**:
        - 非定位窗帘必须在 Gen2 设备规格中声明 commands.open/close/stop
        - 缺少明确命令配置时操作返回不支持，不再按设备类型推断

        🎛️ 操作模式详解 (Operation Modes)
        -------------------------------------------------------------------

        **位置控制模式**:
        - 命令类型: CMD_TYPE_SET_VAL
        - 参数值: 100 (表示完全开启)
        - 适用于支持位置反馈的智能窗帘

        **开关控制模式**:
        - 命令类型: CMD_TYPE_ON
        - 参数值: 1 (表示开启动作)
        - 适用于传统的继电器控制设备

        🔄 执行流程 (Execution Flow)
        -------------------------------------------------------------------
        1. **设备类型验证**: 确认设备支持 cover 平台操作
        2. **映射配置解析**: 获取设备的具体控制配置
        3. **IO口遍历**: 查找适合的控制端口
        4. **命令构造**: 根据配置构造合适的控制命令
        5. **命令发送**: 执行底层的设备控制操作
        6. **状态返回**: 返回操作结果状态码

        Args:
            agt (str): 智慧中心ID。设备所属的智慧中心标识符。

            me (str): 设备ID。目标覆盖设备的唯一标识符。

            device (dict): 设备完整信息字典。必须包含以下字段：
                          - "devtype": 设备类型代码
                          - "data": 设备状态数据
                          - 其他设备属性信息

        Returns:
            int: 操作状态码
                - 0: 开启成功，设备开始执行开启动作
                - -1: 操作失败，可能的原因：
                     * 设备不支持 cover 平台
                     * 设备类型不支持开启操作
                     * 网络通信失败

        Example:
            >>> # 开启客厅窗帘
            >>> device_info = {
            ...     "me": "87654321",
            ...     "devtype": "SL_CURTAIN",
            ...     "data": {"P1": 0, "P2": 50},
            ...     "name": "客厅窗帘"
            ... }
            >>> result = await client.open_cover_async(
            ...     agt="12345678",
            ...     me="87654321",
            ...     device=device_info
            ... )
            >>> if result == 0:
            ...     print("窗帘开始开启...")

        Performance Notes:
            - 机械设备的执行时间通常较长（几秒到几十秒）
            - 开启过程中设备可能不响应其他位置命令
            - 建议在连续操作前检查设备的忙碌状态

        Safety Considerations:
            - 开启操作会使设备移动到完全开启位置
            - 确保设备路径上没有障碍物
            - 某些设备支持防夹保护，遇阻时会自动停止
            - 可以随时发送停止命令中断开启过程

        Gen2 Notes:
            该方法仅执行解析器提供的明确 commands 配置，不从旧格式或设备类型
            生成隐式控制命令。
        """
        if not is_cover(device):
            device_type = get_device_effective_type(device)
            _LOGGER.warning("设备类型 %s 不支持cover平台操作", device_type)
            return -1

        device_type = get_device_effective_type(device)

        # 通过 DeviceResolver 统一接口读取设备映射。
        resolver = get_device_resolver()
        platform_config = resolver.get_platform_config(device, "cover")

        if not platform_config:
            _LOGGER.warning("设备不支持cover平台: %s", device)
            return -1

        cover_config = platform_config

        # 查找合适的IO口进行操作
        for io_port, io_config in cover_config.items():
            commands = _typed_io_commands(io_config)
            if "open" in commands:
                open_cmd = commands["open"]
                return await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_command_type(open_cmd.get("type")),
                    _require_command_value(open_cmd, "open", io_port),
                )

        _LOGGER.warning("设备类型 %s 的 'open_cover' 操作未被支持。", device_type)
        return -1

    async def close_cover_async(self, agt: str, me: str, device: dict) -> int:
        """关闭窗帘或车库门。"""
        if not is_cover(device):
            _LOGGER.warning(COVER_PLATFORM_NOT_SUPPORTED)
            return -1

        device_type = get_device_effective_type(device)

        # 获取设备映射配置
        resolver = get_device_resolver()
        cover_config = resolver.get_platform_config(device, "cover")
        if not cover_config:
            _LOGGER.warning("设备不支持cover平台: %s", device)
            return -1

        # 查找合适的IO口进行操作
        for io_port, io_config in _iter_typed_platform_ios(cover_config):
            commands = _typed_io_commands(io_config)
            if "close" in commands:
                close_cmd = commands["close"]
                return await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_command_type(close_cmd.get("type")),
                    _require_command_value(close_cmd, "close", io_port),
                )

        _LOGGER.warning("设备类型 %s 的 'close_cover' 操作未被支持。", device_type)
        return -1

    async def stop_cover_async(self, agt: str, me: str, device: dict) -> int:
        """停止窗帘或车库门。"""
        if not is_cover(device):
            _LOGGER.warning(COVER_PLATFORM_NOT_SUPPORTED)
            return -1

        device_type = get_device_effective_type(device)

        # 获取设备映射配置
        resolver = get_device_resolver()
        cover_config = resolver.get_platform_config(device, "cover")
        if not cover_config:
            _LOGGER.warning("设备不支持cover平台: %s", device)
            return -1

        # 查找合适的IO口进行操作
        for io_port, io_config in _iter_typed_platform_ios(cover_config):
            commands = _typed_io_commands(io_config)
            if "stop" in commands:
                stop_cmd = commands["stop"]
                return await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_command_type(stop_cmd.get("type")),
                    _require_command_value(stop_cmd, "stop", io_port),
                )

        _LOGGER.warning("设备类型 %s 的 'stop_cover' 操作未被支持。", device_type)
        return -1

    async def set_cover_position_async(
        self, agt: str, me: str, position: int, device: dict
    ) -> int:
        """设置窗帘或车库门到指定位置。"""
        if not is_cover(device):
            _LOGGER.warning(COVER_PLATFORM_NOT_SUPPORTED)
            return -1

        device_type = get_device_effective_type(device)

        # 获取设备映射配置
        resolver = get_device_resolver()
        cover_config = resolver.get_platform_config(device, "cover")
        if not cover_config:
            _LOGGER.warning("设备不支持cover平台: %s", device)
            return -1

        # 查找位置控制IO口
        for io_port, io_config in _iter_typed_platform_ios(cover_config):
            commands = _typed_io_commands(io_config)
            if "set_position" in commands:
                set_pos_cmd = commands["set_position"]
                return await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_command_type(set_pos_cmd.get("type")),
                    position,
                )

        _LOGGER.warning("设备类型 %s 不支持设置位置。", device_type)
        return -1

    # --------------------------------------------------------------------------
    # 温控设备控制 (Climate Device Control)
    # --------------------------------------------------------------------------
    #
    # 以下方法实现了对温控设备的控制，包括空调、地暖、热水器等。温控设备
    # 通常具有复杂的状态和多种操作模式，需要精确的参数控制和状态管理。
    #
    # 🌡️ 温控系统特点:
    # - 支持多种HVAC模式 (制冷、制热、除湿、送风等)
    # - 精确的温度控制 (通常精度为0.1°C)
    # - 复杂的风扇速度和模式管理
    # - 设备特定的参数映射和限制
    # --------------------------------------------------------------------------

    async def async_set_climate_hvac_mode(
        self,
        agt: str,
        me: str,
        device: dict,
        hvac_mode: HVACMode,
        current_val: int = 0,
    ) -> int:
        """
        设置温控设备的HVAC模式 - 温控系统的核心功能

        HVAC（Heating, Ventilation, and Air Conditioning）模式控制是温控设备
        的核心功能，决定了设备的工作方式和输出效果。该方法实现了对各种
        温控设备的统一模式控制。

        🌡️ HVAC模式详解 (HVAC Mode Explanation)
        -------------------------------------------------------------------

        **HomeAssistant标准模式**:
        - OFF: 设备关闭，停止所有温控功能
        - HEAT: 制热模式，设备加热到目标温度
        - COOL: 制冷模式，设备制冷到目标温度
        - AUTO: 自动模式，根据温差自动选择制热/制冷
        - DRY: 除湿模式，主要去除空气中的湿度
        - FAN_ONLY: 仅送风，不进行温度调节

        **设备特定模式** (取决于具体设备类型):
        - HEAT_COOL: 冷暖双向自动调节
        - ECO: 节能模式
        - SLEEP: 睡眠模式

        🔧 模式映射机制 (Mode Mapping Mechanism)
        -------------------------------------------------------------------

        由于不同厂商的设备使用不同的模式代码，系统采用分层映射策略：

        **1. 设备特定映射** (最高优先级):
        ```
        commands: {
            "set_mode": {
                "hvac_modes": {
                    "cool": 1,
                    "heat": 2,
                    "auto": 3
                }
            }
        }
        ```

        **2. 设备类型映射** (中等优先级):
        - SL_CP_AIR: 使用 REVERSE_LIFESMART_CP_AIR_HVAC_MODE_MAP
        - V_AIR_P*: 使用 REVERSE_F_HVAC_MODE_MAP
        - SL_TR_ACIPM: 使用 REVERSE_F_HVAC_MODE_MAP
        - 其他: 使用 REVERSE_LIFESMART_HVAC_MODE_MAP

        **3. 默认映射** (最低优先级):
        - 所有未匹配的模式默认映射为 1

        🔄 执行流程 (Execution Flow)
        -------------------------------------------------------------------

        **关闭模式处理**:
        1. 检测到 HVACMode.OFF
        2. 查找设备的 off 命令配置
        3. 发送关闭命令到相应IO口
        4. 缺少特定 Gen2 command metadata 时返回不支持，不生成隐式 P1/off 命令

        **其他模式处理**:
        1. 首先开启设备（如果需要）
        2. 查找模式控制IO口配置
        3. 根据映射规则确定模式值
        4. 发送 CMD_TYPE_SET_CONFIG 命令
        5. 返回操作结果

        🎛️ IO口分工 (IO Port Assignment)
        -------------------------------------------------------------------
        典型的温控设备IO口分工：
        - P1: 设备主开关 (ON/OFF)
        - P2: HVAC模式选择 (COOL/HEAT/AUTO等)
        - P3: 目标温度设置
        - P4: 风扇速度控制
        - P5: 特殊功能 (定时、节能等)

        Args:
            agt (str): 智慧中心ID。温控设备所属的中心标识符。

            me (str): 设备ID。目标温控设备的唯一标识符。

            device (dict): 设备完整信息。包含设备类型、当前状态等信息，
                          用于确定正确的模式映射规则。

            hvac_mode (HVACMode): 目标HVAC模式。必须是HomeAssistant
                                 定义的标准HVACMode枚举值之一。

            current_val (int, optional): 当前值参考。某些设备在模式
                                       切换时需要参考当前状态。默认为0。

        Returns:
            int: 操作状态码
                - 0: 模式设置成功，设备开始按新模式工作
                - -1: 设置失败，可能的原因：
                     * 设备不支持目标HVAC模式
                     * 设备当前状态不允许模式切换
                     * 网络通信失败

        Example:
            >>> # 设置空调为制冷模式
            >>> from homeassistant.components.climate import HVACMode
            >>> result = await client.async_set_climate_hvac_mode(
            ...     agt="12345678",
            ...     me="87654321",
            ...     device=device_info,
            ...     hvac_mode=HVACMode.COOL
            ... )
            >>> if result == 0:
            ...     print("空调已切换到制冷模式")

            >>> # 关闭温控设备
            >>> await client.async_set_climate_hvac_mode(
            ...     agt="12345678", me="87654321",
            ...     device=device_info, hvac_mode=HVACMode.OFF
            ... )

        Performance Notes:
            - 模式切换通常需要几秒钟完成
            - 某些设备在模式切换时会短暂停止工作
            - 频繁的模式切换可能影响设备寿命

        Device support:
            - 支持所有符合LifeSmart协议的温控设备
            - 自动适配不同厂商的模式代码差异
            - 支持已明确建模的设备固件能力

        Warning:
            某些模式切换可能会重置其他参数（如目标温度、风扇速度），
            建议在模式切换后重新设置相关参数。
        """
        device_type = get_device_effective_type(device)

        # 获取设备映射配置；strict Gen2 不为未知/不支持设备生成隐式命令。
        resolver = get_device_resolver()
        climate_config = resolver.get_platform_config(device, "climate")
        if not climate_config:
            raise HomeAssistantError(
                f"Device type {device_type} does not support climate platform"
            )

        if hvac_mode == HVACMode.OFF:
            # 查找开关IO口
            for io_port, io_config in _iter_typed_platform_ios(climate_config):
                commands = _typed_io_commands(io_config)
                if "off" in commands:
                    off_cmd = commands["off"]
                    return await self._async_send_single_command(
                        agt,
                        me,
                        io_port,
                        _resolve_command_type(off_cmd.get("type")),
                        _require_command_value(off_cmd, "off", io_port),
                    )
            raise HomeAssistantError(
                f"Device type {device_type} has no Gen2 off command"
            )

        # 先打开设备
        for io_port, io_config in _iter_typed_platform_ios(climate_config):
            commands = _typed_io_commands(io_config)
            if "on" in commands:
                on_cmd = commands["on"]
                await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_command_type(on_cmd.get("type")),
                    _require_command_value(on_cmd, "on", io_port),
                )
                break
        else:
            raise HomeAssistantError(
                f"Device type {device_type} has no Gen2 on command"
            )

        # 查找HVAC模式控制IO口
        for io_port, io_config in _iter_typed_platform_ios(climate_config):
            commands = _typed_io_commands(io_config)

            # 优先使用commands配置
            if "set_mode" in commands or "set_config" in commands:
                # 优先使用set_mode，如果没有则使用set_config
                mode_cmd = commands.get("set_mode") or commands.get("set_config")

                # 优先从命令配置中获取HVAC模式映射
                mode_val = None
                if "hvac_modes" in mode_cmd:
                    # 使用设备特定的HVAC模式映射
                    hvac_modes_mapping = mode_cmd["hvac_modes"]
                    mode_val = hvac_modes_mapping.get(
                        _ha_mode_key(hvac_mode), hvac_modes_mapping.get(hvac_mode)
                    )

                # 如果没有设备特定映射，从设备类型推断使用相应的全局映射
                if mode_val is None:
                    # 根据设备类型选择合适的HVAC映射
                    if device_type == "SL_CP_AIR":
                        mode_val = _reverse_hvac_lookup(
                            REVERSE_LIFESMART_CP_AIR_HVAC_MODE_MAP,
                            hvac_mode,
                        )
                    elif device_type.startswith(("V_AIR_P", "SL_TR_ACIPM")):
                        mode_val = _reverse_hvac_lookup(
                            REVERSE_F_HVAC_MODE_MAP,
                            hvac_mode,
                        )
                    else:
                        # 默认使用扩展HVAC映射
                        mode_val = _reverse_hvac_lookup(
                            REVERSE_LIFESMART_HVAC_MODE_MAP,
                            hvac_mode,
                        )

                if mode_val is None:
                    raise HomeAssistantError(
                        f"Device type {device_type} does not support HVAC mode "
                        f"{hvac_mode}"
                    )

                return await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_io_command_type(mode_cmd, device, io_port),
                    mode_val,
                )

        _LOGGER.warning("设备类型 %s 不支持HVAC模式设置", device_type)
        raise HomeAssistantError(
            f"Device type {device_type} has no Gen2 HVAC mode command"
        )

    async def async_set_climate_temperature(
        self, agt: str, me: str, device: dict, temp: float
    ) -> int:
        """
        设置温控设备的目标温度 - 精确温度控制

        该方法实现了对温控设备目标温度的精确设置，支持0.1°C的温度精度。
        适用于空调、地暖、热水器等各类温控设备。

        🌡️ 温度处理机制 (Temperature Processing Mechanism)
        -------------------------------------------------------------------

        **温度精度转换**:
        - 输入: 摄氏度 (float)，如 23.5°C
        - 转换: 乘以10取整 (temp_val = int(temp * 10))
        - 协议值: 235 (表示23.5°C)
        - 精度: 0.1°C

        **温度范围限制**:
        不同设备类型有不同的温度范围：
        - 空调: 通常 16-30°C
        - 地暖: 通常 5-35°C
        - 热水器: 通常 30-70°C
        - 恒温器: 通常 10-40°C

        Args:
            agt (str): 智慧中心ID
            me (str): 温控设备ID
            device (dict): 设备信息，用于确定温度控制配置
            temp (float): 目标温度（摄氏度），支持一位小数精度

        Returns:
            int: 温度设置状态码
                - 0: 温度设置成功
                - -1: 设备不支持温度设置或参数无效

        Example:
            >>> # 设置空调温度为 24.5°C
            >>> result = await client.async_set_climate_temperature(
            ...     agt="12345678",
            ...     me="87654321",
            ...     device=device_info,
            ...     temp=24.5
            ... )
            >>> if result == 0:
            ...     print("温度已设置为 24.5°C")
        """
        temp_val = int(temp * 10)
        device_type = get_device_effective_type(device)

        # 获取设备映射配置；strict Gen2 不为未知/不支持设备生成隐式命令。
        resolver = get_device_resolver()
        climate_config = resolver.get_platform_config(device, "climate")
        if not climate_config:
            raise HomeAssistantError(
                f"Device type {device_type} does not support climate platform"
            )

        # 查找温度设置IO口
        for io_port, io_config in _iter_typed_platform_ios(climate_config):
            commands = _typed_io_commands(io_config)

            # 优先使用commands配置
            if "set_temperature" in commands:
                temp_cmd = commands["set_temperature"]
                return await self._async_send_single_command(
                    agt,
                    me,
                    io_port,
                    _resolve_io_command_type(temp_cmd, device, io_port),
                    temp_val,
                )

        _LOGGER.warning("设备类型 %s 不支持温度设置", device_type)
        raise HomeAssistantError(
            f"Device type {device_type} has no Gen2 temperature command"
        )

    async def async_set_climate_fan_mode(
        self, agt: str, me: str, device: dict, fan_mode: str, current_val: int = 0
    ) -> int:
        """
        设置温控设备的风扇模式 - 风扇控制优化

        该方法实现了对温控设备风扇模式的精确控制，包括风速等级和运行模式。
        支持自动风速、手动风速以及特殊风扇模式。

        🌪️ 风扇模式类型 (Fan Mode Types)
        -------------------------------------------------------------------

        **标准风速等级**:
        - auto: 自动风速，根据温差自动调节
        - low: 低风速，安静运行
        - medium: 中风速，平衡性能
        - high: 高风速，快速制冷/制热

        **扩展风扇模式**:
        - sleep: 睡眠风速，超静音运行
        - turbo: 超强风速，最大制冷/制热效果
        - eco: 节能风速，优化能耗
        - swing: 摆风模式，改善空气循环

        Args:
            agt (str): 智慧中心ID
            me (str): 温控设备ID
            device (dict): 设备信息，用于获取风扇控制配置
            fan_mode (str): 目标风扇模式
            current_val (int): 当前值参考，某些设备需要

        Returns:
            int: 风扇模式设置状态码
                - 0: 风扇模式设置成功
                - -1: 设备不支持该风扇模式或设置失败

        Example:
            >>> # 设置空调为自动风速
            >>> await client.async_set_climate_fan_mode(
            ...     agt="12345678", me="87654321",
            ...     device=device_info, fan_mode="auto"
            ... )
        """
        device_type = get_device_effective_type(device)

        # 获取设备映射配置；strict Gen2 不为未知/不支持设备生成隐式命令。
        resolver = get_device_resolver()
        climate_config = resolver.get_platform_config(device, "climate")
        if not climate_config:
            raise HomeAssistantError(
                f"Device type {device_type} does not support climate platform"
            )

        unsupported_fan_mode = False

        # 查找风扇模式控制IO口
        for io_port, io_config in _iter_typed_platform_ios(climate_config):
            # 检查IO口是否在实际设备数据中存在
            if io_port not in device.get("data", {}):
                continue

            commands = _typed_io_commands(io_config)

            # Prefer explicit fan-speed commands, then use set_config commands.
            if "set_fan_speed" in commands:
                fan_cmd = commands["set_fan_speed"]
                # 从 fan_modes 中获取值
                fan_modes = fan_cmd.get("fan_modes", {})
                fan_val = fan_modes.get(fan_mode)

                if fan_val is None:
                    _LOGGER.warning(
                        "设备类型 %s 不支持风扇模式 %s", device_type, fan_mode
                    )
                    unsupported_fan_mode = True
                    continue
            elif "set_config" in commands:
                # 未定义 fan_speed 命令时使用 set_config 命令。
                fan_cmd = commands["set_config"]
                # 从映射配置中获取风扇模式的值
                fan_mappings = fan_cmd.get("fan_modes", {})
                fan_val = fan_mappings.get(fan_mode)

                if fan_val is None:
                    _LOGGER.warning(
                        "设备类型 %s 不支持风扇模式 %s", device_type, fan_mode
                    )
                    unsupported_fan_mode = True
                    continue
            else:
                continue

            return await self._async_send_single_command(
                agt,
                me,
                io_port,
                _resolve_io_command_type(fan_cmd, device, io_port),
                fan_val,
            )

        _LOGGER.warning("设备类型 %s 不支持风扇模式设置", device_type)
        if unsupported_fan_mode:
            raise HomeAssistantError(
                f"Device type {device_type} does not support fan mode {fan_mode}"
            )
        raise HomeAssistantError(
            f"Device type {device_type} has no Gen2 fan mode command"
        )
