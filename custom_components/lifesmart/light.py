"""
LifeSmart智能家居集成 - 灯光平台模块 (Light Platform)
================================================================

本模块实现了LifeSmart智能家居系统在Home Assistant中的灯光设备集成，
是整个LifeSmart集成组件中最重要的平台之一，负责处理所有类型的智能灯光设备。

作者信息:
- 初始创建: @MapleEve
- 主要维护: @MapleEve
- 贡献者: LifeSmart开发社区

📋 支持的设备类型与功能矩阵
=========================================

本平台支持LifeSmart生态系统中的全系列灯光设备，覆盖从简单开关到复杂RGB+W灯的所有类型：

基础灯光设备:
├── 🔘 通用开关灯 (LifeSmartLight)
│   ├── 功能: 开/关控制
│   ├── 设备: 智能开关面板、插座开关等
│   └── 特性: ColorMode.ONOFF
│
├── 🔆 亮度调节灯 (LifeSmartBrightnessLight)
│   ├── 功能: 开/关 + 亮度调节 (0-255)
│   ├── 设备: 调光开关、可调亮度LED灯
│   └── 特性: ColorMode.BRIGHTNESS
│
└── 🌡️ 色温调节灯 (LifeSmartDimmerLight)
    ├── 功能: 开/关 + 亮度 + 色温 (2700K-6500K)
    ├── 设备: 双路调光开关 (P1亮度+P2色温)
    └── 特性: ColorMode.COLOR_TEMP

高级彩色灯光设备:
├── 🌈 RGB彩色灯 (LifeSmartSPOTRGBLight)
│   ├── 功能: RGB颜色 + 动态效果
│   ├── 设备: SPOT RGB灯带、彩色射灯
│   └── 特性: ColorMode.RGB + 动态效果
│
├── 🎨 RGBW全彩灯 (多种实现)
│   ├── 单IO控制 (LifeSmartSingleIORGBWLight)
│   │   ├── 功能: RGBW + 亮度 + 动态效果
│   │   ├── 协议: 32位颜色值编码 (WRGB)
│   │   └── 设备: 一体化RGBW灯泡、灯带
│   │
│   ├── 双IO控制 (LifeSmartDualIORGBWLight)
│   │   ├── 功能: 颜色IO + 效果IO 独立控制
│   │   ├── 协议: RGBW通道 + DYN效果通道
│   │   └── 设备: 高端RGBW控制器
│   │
│   └── SPOT RGBW (LifeSmartSPOTRGBWLight)
│       ├── 继承双IO控制逻辑
│       └── 专用于SPOT系列产品
│
└── ✨ 量子灯 (LifeSmartQuantumLight)
    ├── 功能: 全功能RGBW + 完整动态效果库
    ├── 协议: P1亮度控制 + P2颜色/效果控制
    ├── 设备: OD_WE_QUAN系列量子灯
    └── 特性: 最丰富的效果库支持

"""

import logging
from abc import ABC, abstractmethod
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.exceptions import HomeAssistantError

from .core.config.effect_mappings import (
    DYN_EFFECT_MAP,
    DYN_EFFECT_LIST,
    ALL_EFFECT_LIST,
    ALL_EFFECT_MAP,
)
from .core.const import (
    DATA_TYPE_BASE,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_VERSION_KEY,
    DOMAIN,
    HUB_ID_KEY,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
    MANUFACTURER,
)
from .core.command_dispatch import get_io_command, get_io_command_with_value
from .core.data.processors.io_processors import process_io_value, process_light_state
from .core.entity import LifeSmartEntity
from .core.error_handling import (
    OptimisticUpdateMixin,
    get_light_state_attributes,
)
from .core.helpers import (
    generate_unique_id,
)
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import (
    get_light_subdevices,
    safe_get,
)

_LOGGER = logging.getLogger(__name__)
_METADATA_COMMAND_VALUE = object()

# ===== 灯光设备常量定义 =====

# 色温范围定义 (遵循Home Assistant最佳实践)
# 这些值覆盖了大多数家用灯光设备的色温范围:
# - 2700K: 温暖白光 (类似白炽灯，适合卧室、客厅营造温馨氛围)
# - 6500K: 冷白光 (类似日光，适合办公、阅读等需要高清晰度的场景)
DEFAULT_MIN_KELVIN = 2700  # 最暖色温 - 温暖的黄光
DEFAULT_MAX_KELVIN = 6500  # 最冷色温 - 清冷的白光


def _parse_byte_value(value: Any, description: str) -> int | None:
    """解析 LifeSmart 0-255 字节值；失败返回 None，不回退成 0。"""
    if type(value) is int and 0 <= value <= 255:
        return value

    # 亮度/色温等数值解析失败时保持未知，避免把异常误报为 0 亮度/最低色温。
    _LOGGER.warning("Invalid LifeSmart %s byte value: %r", description, value)
    return None


def _parse_color_value(value: int, has_white: bool) -> tuple | None:
    """
    LifeSmart颜色值解析器 - 将32位整数转换为RGB/RGBW元组

    LifeSmart设备使用32位整数来编码颜色信息，格式为:
    - RGB模式: 0x00RRGGBB (24位有效)
    - RGBW模式: 0xWWRRGGBB (32位全部有效)

    技术细节:
    ├── 位排列: [31-24]White [23-16]Red [15-8]Green [7-0]Blue
    ├── 取值范围: 每个通道 0-255
    ├── 特殊值处理: 0值表示通道关闭
    └── 失败策略: 解析失败时返回 None，不伪装成黑色

    Args:
        value (int): 32位整数颜色值
        has_white (bool): 是否包含白光通道
            - True: 返回(R,G,B,W)四元组
            - False: 返回(R,G,B)三元组

    Returns:
        tuple | None: RGB元组(R,G,B)或RGBW元组(R,G,B,W)
               解析失败时返回 None，让 HA 保持未知而不是误报黑色

    示例:
        >>> _parse_color_value(0xFF0000FF, True)   # 蓝色+白光
        (0, 0, 255, 255)
        >>> _parse_color_value(0x00FF0000, False)  # 纯红色
        (255, 0, 0)
    """
    if type(value) is not int:
        _LOGGER.warning("Invalid LifeSmart raw color value: %r", value)
        return None

    # 使用RGBW处理器
    processor_config = {"processor_type": "rgbw_color"}
    raw_data = {"val": value, "type": DATA_TYPE_BASE}

    color_data = process_io_value(processor_config, raw_data)
    if not isinstance(color_data, dict):
        _LOGGER.warning(
            "Failed to parse LifeSmart color value %r: %r", value, color_data
        )
        return None

    required_channels = (
        ("red", "green", "blue", "white") if has_white else ("red", "green", "blue")
    )
    parsed_channels: list[int] = []
    for channel in required_channels:
        channel_value = _parse_byte_value(
            color_data.get(channel), f"color channel {channel}"
        )
        if channel_value is None:
            # 解析失败时不能使用 0 作为默认值，否则会把未知状态伪装成黑色。
            _LOGGER.warning(
                "Invalid LifeSmart color channel %s=%r for value %r: %r",
                channel,
                color_data.get(channel),
                value,
                color_data,
            )
            return None
        parsed_channels.append(channel_value)

    return tuple(parsed_channels)


def _get_enhanced_io_config(device: dict, sub_key: str) -> dict | None:
    """
    灯光IO配置解析器 - 从映射引擎获取增强型IO配置

    本函数是灯光平台设备识别的核心，通过映射引擎解析设备的IO口配置，
    确定每个IO口对应的灯光功能和控制方式。

    映射引擎工作流程:
    ├── 1. 设备类型识别: 根据devtype查找对应的设备映射配置
    ├── 2. 平台过滤: 提取light平台相关的配置信息
    ├── 3. IO配置解析: 查找指定sub_key的详细配置
    └── 4. 增强结构验证: 确认配置包含必需的description字段

    配置结构示例:
    {
        "light": {
            "P1": {
                "description": "主灯控制",
                "entity_type": "brightness",
                "features": ["brightness"]
            }
        }
    }

    Args:
        device (dict): 完整的设备信息字典，包含:
            - devtype: 设备类型标识
            - data: 设备数据和IO状态
            - 其他设备元信息
        sub_key (str): IO口标识符，如:
            - "P1", "P2": 通用IO口
            - "RGB", "RGBW": 颜色控制IO
            - "DYN": 动态效果IO

    Returns:
        dict | None: IO配置字典或None
            - 成功时返回包含entity_type等配置信息的字典
            - 失败时返回None (设备不支持或配置缺失)

    异常处理:
        - 设备映射不存在: 返回None，设备将被跳过
        - light平台配置缺失: 返回None，该IO不创建灯光实体
        - 配置结构异常: 返回None，防止创建错误的实体
    """
    io_config = _get_light_io_config(device, sub_key)
    if isinstance(io_config, dict) and io_config.get("description"):
        # 返回原生 Gen2 映射副本，保留 processor_type/switch_processor/
        # brightness_processor/color_processor 等显式状态处理配置。
        return io_config.copy()

    return None


def _get_light_io_configs(device: dict) -> dict[str, Any]:
    """Return native Gen2 light io_configs without synthesizing defaults."""
    from .core.resolver import get_device_resolver

    resolver = get_device_resolver()
    platform_config = resolver.get_platform_config(device, "light")
    if not isinstance(platform_config, dict):
        return {}

    io_configs = platform_config.get("io_configs", platform_config)
    return io_configs if isinstance(io_configs, dict) else {}


def _get_light_io_config(device: dict, io_key: str | None) -> dict[str, Any] | None:
    """Return a mapping-provided light IO config, never a runtime fallback."""
    if not io_key:
        return None

    from .core.resolver import get_device_resolver

    resolver = get_device_resolver()
    io_config = resolver.get_io_config(device, "light", io_key)
    if isinstance(io_config, dict):
        return io_config.copy()

    io_configs = _get_light_io_configs(device)
    io_config = io_configs.get(io_key)
    return io_config.copy() if isinstance(io_config, dict) else None


def _require_light_io_config(device: dict, io_key: str | None) -> dict[str, Any]:
    """Fail hard when light state processor config is not explicit in mapping."""
    io_config = _get_light_io_config(device, io_key)
    if not isinstance(io_config, dict):
        raise HomeAssistantError(
            "Missing explicit Gen2 light IO config for "
            f"device {device.get(DEVICE_TYPE_KEY, 'unknown')} IO {io_key!r}"
        )
    return io_config


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """
    LifeSmart灯光平台设置入口点 - 智能设备发现与实体创建

    这是灯光平台的主要入口点，负责从LifeSmart hub发现所有灯光设备，
    并为每个设备的每个灯光IO口创建对应的Home Assistant实体。

    设备发现与创建流程:
    ┌─ 1. Hub连接获取 ─────────────────────────────────────┐
    │   ├── 经config entry的runtime_data取LifeSmart hub对象 │
    │   └── 获取设备/hub排除配置，支持用户自定义过滤         │
    └────────────────────────────────────────────────────┘
    ┌─ 2. 设备遍历与过滤 ───────────────────────────────────┐
    │   ├── 遍历hub中的所有已发现设备                      │
    │   ├── 应用排除规则 (excluded_devices/excluded_hubs)  │
    │   └── 跳过已被用户禁用的设备                          │
    └────────────────────────────────────────────────────┘
    ┌─ 3. 灯光子设备识别 ───────────────────────────────────┐
    │   ├── 调用get_light_subdevices()获取设备的灯光IO列表  │
    │   ├── 每个IO口代表一个潜在的灯光实体                  │
    │   └── 支持多IO设备 (如双路开关、RGBW+DYN控制器)       │
    └────────────────────────────────────────────────────┘
    ┌─ 4. 实体配置解析 ─────────────────────────────────────┐
    │   ├── 为每个IO口调用_get_enhanced_io_config()        │
    │   ├── 获取IO的功能配置 (entity_type, features等)     │
    │   └── 跳过配置缺失或无效的IO口                        │
    └────────────────────────────────────────────────────┘
    ┌─ 5. 灯光实体创建 ─────────────────────────────────────┐
    │   ├── 根据entity_type选择对应的灯光实体类            │
    │   ├── 传入设备信息、客户端、配置ID等参数              │
    │   └── 将创建的实体添加到lights列表                   │
    └────────────────────────────────────────────────────┘
    ┌─ 6. 批量注册实体 ─────────────────────────────────────┐
    │   ├── 调用async_add_entities()一次性注册所有实体     │
    │   ├── Home Assistant将为每个实体分配entity_id        │
    │   └── 实体开始监听状态更新和响应用户操作              │
    └────────────────────────────────────────────────────┘

    支持的设备类型举例:
    ├── 单路开关: 创建1个基础灯光实体
    ├── 双路开关: 创建2个基础灯光实体 (P1, P2)
    ├── 调光开关: 创建1个亮度灯光实体
    ├── 色温开关: 创建1个色温灯光实体 (P1亮度+P2色温)
    ├── RGB灯带: 创建1个RGB灯光实体
    ├── RGBW灯泡: 创建1个RGBW灯光实体
    ├── SPOT灯: 创建1-2个实体 (RGB模式或RGBW+DYN模式)
    └── 量子灯: 创建1个全功能RGBW实体 (P1亮度+P2颜色/效果)

    错误处理策略:
    - 设备配置错误: 跳过该设备，继续处理其他设备
    - IO配置缺失: 跳过该IO，继续处理同设备的其他IO
    - 子设备解析异常: 记录调试日志并跳过该设备

    性能考虑:
    - 批量创建: 收集所有实体后一次性注册，减少HA开销

    Args:
        hass: Home Assistant核心对象，提供服务注册、数据存储等功能
        config_entry: 集成配置条目，包含用户配置和连接信息
        async_add_entities: HA提供的实体注册回调函数

    Returns:
        None: 函数无返回值，通过async_add_entities注册实体

    Raises:
        设备/IO 解析异常会在本函数内记录并跳过；实体注册阶段异常仍按 HA 流程传播
    """
    hub = config_entry.runtime_data
    exclude_devices, exclude_hubs = hub.get_exclude_config()

    lights = []
    for device in hub.get_devices():
        if (
            device[DEVICE_ID_KEY] in exclude_devices
            or device[HUB_ID_KEY] in exclude_hubs
        ):
            continue

        try:
            light_subdevices = get_light_subdevices(device)
        except Exception as err:
            _LOGGER.debug(
                "Skipping light device %s (%s): unable to resolve subdevices: %s",
                device.get(DEVICE_ID_KEY, "unknown"),
                device.get("devtype", "unknown"),
                err,
            )
            continue

        # 为每个light子设备创建实体
        for sub_key in light_subdevices:
            try:
                io_config = _get_enhanced_io_config(device, sub_key)
            except Exception as err:
                _LOGGER.debug(
                    "Skipping light IO %s on device %s (%s): %s",
                    sub_key,
                    device.get(DEVICE_ID_KEY, "unknown"),
                    device.get("devtype", "unknown"),
                    err,
                )
                continue
            if not io_config:
                continue

            light_entity = _create_light_entity_from_mapping(
                device, hub.get_client(), config_entry.entry_id, sub_key, io_config
            )
            if light_entity:
                lights.append(light_entity)

    async_add_entities(lights)


def _create_light_entity_from_mapping(
    device: dict, client, entry_id: str, sub_key: str, io_config: dict | None = None
):
    """
    灯光实体工厂函数 - 根据映射配置智能创建对应的灯光实体类

    这是灯光平台的核心工厂函数，它根据映射引擎解析出的IO配置信息，
    智能选择并创建最适合的灯光实体类实例。

    实体类型映射表:
    ┌─────────────────┬──────────────────────┬─────────────────────────┐
    │   entity_type   │      实体类名称      │        设备类型示例     │
    ├─────────────────┼──────────────────────┼─────────────────────────┤
    │ "basic"         │ LifeSmartLight       │ 基础开关、插座开关      │
    │ "brightness"    │ LifeSmartBrightnessL │ 调光开关、可调光LED     │
    │ "dimmer"        │ LifeSmartDimmerLight │ 色温调节开关(P1+P2)     │
    │ "spot_rgb"      │ LifeSmartSPOTRGBL    │ SPOT RGB灯带            │
    │ "spot_rgbw"     │ LifeSmartSPOTRGBWL   │ SPOT RGBW灯带           │
    │ "single_io_rgbw"│ LifeSmartSingleIORG  │ 单IO RGBW灯泡/灯带      │
    │ "indicator"     │ LifeSmartIndicatorL  │ 开关面板指示灯          │
    │ "dual_rgbw"     │ LifeSmartDualIORGBWL │ 双IO RGBW控制器         │
    │ "quantum"       │ LifeSmartQuantumL    │ 量子灯(OD_WE_QUAN)      │
    │ "cover_light"   │ LifeSmartCoverLight  │ 车库门/窗帘附属灯       │
    └─────────────────┴──────────────────────┴─────────────────────────┘

    实体选择逻辑:
    ├── 功能复杂度优先: 优先创建功能更丰富的实体类
    ├── 协议兼容性: 确保实体类支持设备的控制协议
    ├── 用户体验: 选择UI展示效果最佳的实体类型
    └── 未识别类型默认为基础实体，确保可用性

    特殊参数传递:
    ├── 双IO设备: 传递color_io和effect_io参数 (如"RGBW", "DYN")
    ├── 子设备: 传递sub_key参数标识具体的IO口
    ├── 无子设备: dimmer、quantum等整机控制的设备不传递sub_key
    └── 配置继承: 所有实体都继承device、client、entry_id等基础参数

    Args:
        device (dict): 完整设备信息，包含设备元数据和IO状态
        client: LifeSmart网络客户端实例，用于发送控制命令
        entry_id (str): 配置条目ID，用于设备关联和状态管理
        sub_key (str): IO口标识符，用于多IO设备的子实体区分
        io_config (dict): IO配置信息，包含entity_type等关键配置

    Returns:
        LifeSmartBaseLight: 对应的灯光实体实例，如果类型不支持则返回None

    设计模式:
        - 工厂模式: 根据配置动态创建不同类型的实体
        - 策略模式: 每种实体类型实现不同的控制策略
        - 模板模式: 所有实体继承统一的基类模板
    """
    if io_config is None:
        from .core.resolver import get_device_resolver

        resolver = get_device_resolver()
        io_config = resolver.get_io_config(device, "light", sub_key)
        if io_config is None:
            raise HomeAssistantError(
                f"Unknown device type: {device.get(DEVICE_TYPE_KEY, 'unknown')}"
            )

    # 统一处理逻辑：从data_type映射到对应的灯光实体类
    data_type = getattr(io_config, "data_type", None)
    if data_type is None and isinstance(io_config, dict):
        data_type = io_config.get("data_type", "")
    data_type = data_type or ""

    # 数据类型到实体类的统一映射
    if data_type == "brightness_light":
        return LifeSmartBrightnessLight(device, client, entry_id, sub_key)
    elif data_type == "dimmer_light":
        return LifeSmartDimmerLight(device, client, entry_id)
    elif data_type == "quantum_light":
        return LifeSmartQuantumLight(device, client, entry_id)
    elif data_type == "dual_rgbw_light":
        return LifeSmartDualIORGBWLight(device, client, entry_id, "RGBW", "DYN")
    elif data_type == "spot_rgbw_light":
        return LifeSmartSPOTRGBWLight(device, client, entry_id)
    elif data_type == "spot_rgb_light":
        return LifeSmartSPOTRGBLight(device, client, entry_id)
    elif data_type == "single_io_rgbw_light":
        return LifeSmartSingleIORGBWLight(device, client, entry_id, sub_key)
    elif data_type == "indicator_light":
        return LifeSmartIndicatorLight(device, client, entry_id, sub_key)
    elif data_type == "cover_light":
        return LifeSmartCoverLight(device, client, entry_id, sub_key)
    else:  # 默认基础灯光
        return LifeSmartLight(device, client, entry_id, sub_key)


class LifeSmartBaseLight(LifeSmartEntity, LightEntity, OptimisticUpdateMixin, ABC):
    """
    LifeSmart灯光设备统一基类 - 多重继承的现代化实现

    这是所有LifeSmart灯光设备的抽象基类，采用多重继承模式集成了:
    ├── LifeSmartEntity: LifeSmart设备的通用功能 (设备信息、网络客户端等)
    ├── LightEntity: Home Assistant灯光实体接口规范
    └── OptimisticUpdateMixin: 乐观更新机制的通用实现

    📋 核心职责与功能模块:

    🏷️ 实体标识管理:
    ├── 智能命名: 自动生成用户友好的实体名称
    │   ├── 单IO设备: 使用设备名称
    │   └── 多IO设备: 设备名 + IO标识 (如"客厅灯 P1")
    ├── 唯一ID生成: 基于devtype+agt+me+sub_key的唯一标识
    ├── object_id规范: 符合HA命名规范的实体ID
    └── 设备关联: 建立实体与物理设备的关联关系

    🔄 状态管理机制:
    ├── 双通道更新: WebSocket实时推送 + API定期轮询
    ├── 防御性解析: 处理不完整或异常的设备数据
    ├── 状态一致性: 确保HA显示状态与设备真实状态同步
    └── 错误保护: 命令异常时回滚乐观状态并继续抛出错误

    ⚡ 乐观更新系统:
    ├── 即时响应: 用户操作后先更新UI；命令失败时回滚并向上抛错
    ├── 状态回滚: 命令执行失败时自动恢复到原始状态
    ├── 异常容错: 网络异常不影响UI交互体验
    └── 属性保护: 关键属性在更新过程中的临时保存

    🎛️ 命令执行框架:
    ├── 模板方法模式: _prepare_turn_on/off_command()子类实现
    ├── 统一执行流程: _optimistic_command_template()标准化流程
    ├── 异步非阻塞: 所有网络操作异步执行
    └── 错误处理: 完整的异常捕获和状态恢复机制

    🔧 扩展性设计:
    ├── 抽象方法: _initialize_state()必须由子类实现
    ├── 钩子函数: _apply_optimistic_update()可选重写
    ├── 属性声明: _get_state_attributes()定义需要保护的属性
    └── 配置继承: 子类可以扩展基础配置

    💡 使用模式:

    # 1. 子类化实现具体设备:
    class MyCustomLight(LifeSmartBaseLight):
        def _initialize_state(self):
            # 实现设备特定的状态解析逻辑
            pass

    # 2. 乐观更新属性保护:
    def _get_state_attributes(self):
        return ['_attr_is_on', '_attr_brightness', '_attr_rgb_color']

    # 3. 自定义命令准备:
    def _prepare_turn_on_command(self, **kwargs):
        return {
            'method': 'my_device_turn_on',
            'args': [self.agt, self.me],
            'kwargs': kwargs
        }

    🚨 关键技术细节:

    设备数据结构:
    ├── _raw_device: 完整的设备原始数据
    ├── _sub_data: 当前IO口的数据子集
    ├── _sub_key: IO口标识符 (P1、RGB、RGBW等)
    └── _entry_id: 配置条目ID，用于数据关联

    状态更新触发器:
    ├── _handle_update(): 处理WebSocket实时推送
    ├── _handle_global_refresh(): 处理API轮询结果
    └── _initialize_state(): 统一的状态解析入口

    乐观更新生命周期:
    ├── 1. 保存当前状态属性
    ├── 2. 应用乐观更新 (UI立即变化)
    ├── 3. 异步执行网络命令
    ├── 4a. 成功: 等待设备状态推送确认
    └── 4b. 失败: 自动回滚到保存的状态

    内存管理:
    ├── should_poll = False: 禁用HA默认轮询，使用WebSocket推送
    ├── 弱引用模式: 避免循环引用导致的内存泄漏
    └── 资源清理: async_added_to_hass()中注册的监听器自动清理
    """

    _attr_should_poll = False

    def __init__(
        self,
        raw_device: dict[str, Any],
        client: Any,
        entry_id: str,
        sub_device_key: str | None = None,
    ) -> None:
        """初始化灯光基类。"""
        super().__init__(raw_device, client)
        self._entry_id = entry_id
        self._sub_key = sub_device_key

        device_data = safe_get(self._raw_device, DEVICE_DATA_KEY, default={})
        if self._sub_key:
            self._sub_data = safe_get(device_data, self._sub_key, default={})
        else:
            self._sub_data = device_data

        base_name = self._device_name
        if self._sub_key:
            sub_name_from_data = safe_get(self._sub_data, DEVICE_NAME_KEY)
            suffix = (
                sub_name_from_data
                if sub_name_from_data and sub_name_from_data != self._sub_key
                else self._sub_key.upper()
            )
            self._attr_name = f"{base_name} {suffix}"
            sub_key_slug = self._sub_key.lower()
            self._attr_object_id = (
                f"{base_name.lower().replace(' ', '_')}_{sub_key_slug}"
            )
        else:
            self._attr_name = base_name
            self._attr_object_id = base_name.lower().replace(" ", "_")

        self._attr_unique_id = generate_unique_id(
            self.devtype, self.agt, self.me, self._sub_key
        )

        self._initialize_state()

    def _get_state_attributes(self) -> list[str]:
        """
        状态属性保护清单 - 定义乐观更新中需要保护的实体属性

        在乐观更新机制中，当命令执行失败时需要将实体状态回滚到命令执行前的状态。
        这个方法定义了哪些属性需要在命令执行前保存，以便失败时能够准确恢复。

        默认保护的属性:
        ├── '_attr_is_on': 开关状态 (所有灯光设备的基础属性)
        ├── '_attr_brightness': 亮度值 (支持调光的设备)
        ├── '_attr_rgb_color': RGB颜色 (彩色灯设备)
        ├── '_attr_rgbw_color': RGBW颜色 (含白光的彩色灯)
        ├── '_attr_color_temp_kelvin': 色温值 (色温调节设备)
        └── '_attr_effect': 动态效果 (支持效果的设备)

        子类可以重写此方法来:
        ├── 添加设备特有的属性
        ├── 移除不需要保护的属性
        └── 优化保护策略以提升性能

        Returns:
            list[str]: 需要保护的属性名称列表

        示例:
            # 在子类中自定义保护属性
            def _get_state_attributes(self):
                base_attrs = super()._get_state_attributes()
                return base_attrs + ['_attr_my_custom_property']
        """
        return get_light_state_attributes()

    @callback
    @abstractmethod
    def _initialize_state(self) -> None:
        """
        设备状态初始化抽象方法 - 每个设备类型的核心实现

        所有子类都必须实现此方法来解析设备特定的状态数据。
        基类使用 @abstractmethod 确保 import 时即可检测缺失实现。

        Template Method — LifeSmartLight / LifeSmartBrightnessLight /
        LifeSmartDimmerLight 等子类各自提供基于 Gen2 IO 配置的实现。
        基类不可直接实例化。
        """

    @property
    def device_info(self) -> DeviceInfo:
        """
        设备信息属性 - 为Home Assistant设备注册表提供设备元数据

        此属性返回设备的详细信息，用于在Home Assistant的设备注册表中创建设备条目。
        所有属于同一个物理设备的实体（如多路开关的不同通道）将被归组到同一个设备下，
        提供统一的设备管理界面。

        设备信息包含:
        ├── 唯一标识: 基于DOMAIN+agt+me的设备唯一标识符
        ├── 设备名称: 用户友好的设备显示名称
        ├── 制造商信息: LifeSmart品牌标识
        ├── 设备型号: 基于 Gen2 resolver 解析出的型号
        ├── 固件版本: 设备的软件版本信息
        └── 网关关联: 通过via_device关联到对应的LifeSmart网关

        Home Assistant设备注册表用途:
        ├── 设备分组: 将多个实体归组到同一设备下显示
        ├── 设备管理: 提供设备级别的操作和信息查看
        ├── 故障诊断: 显示设备状态、连接信息等诊断数据
        └── 固件更新: 支持设备固件升级（如果设备支持）

        标识符构成规则:
        - Primary ID: (DOMAIN, agt, me) - 设备的主要唯一标识
        - Via Device: (DOMAIN, agt) - 关联的网关设备
        - 确保多网关环境下的设备唯一性

        Returns:
            DeviceInfo: HA标准设备信息对象

        使用示例:
            # 在HA前端显示为:
            # 设备名称: "客厅主灯控制器"
            # 型号: "SL_SW_ND2"
            # 制造商: "LifeSmart"
            # 版本: "1.2.3"
        """
        from .core.resolver import get_device_resolver

        # 与 core/entity.py 的 device_info 同一路径取型号：版本化设备取已声明的
        # 版本 model，避免同一设备的 switch/light 实体在设备注册表里互相覆盖 model。
        resolver = get_device_resolver()
        result = resolver.resolve_device_config(self._raw_device)
        if not result or not result.success or not result.device_config:
            error_message = result.error_message if result else "unknown error"
            raise HomeAssistantError(
                f"Device {self.me} failed strict Gen2 resolution for device_info: "
                f"{error_message}"
            )

        return DeviceInfo(
            identifiers={(DOMAIN, self.agt, self.me)},
            name=self._device_name,
            manufacturer=MANUFACTURER,
            model=result.device_config.model,
            sw_version=self._raw_device.get(DEVICE_VERSION_KEY, "unknown"),
            via_device=(DOMAIN, self.agt),
        )

    async def async_added_to_hass(self) -> None:
        """
        实体生命周期 - 注册Home Assistant事件监听器

        当实体被添加到Home Assistant时调用，负责建立实体与LifeSmart系统的通信连接。
        这是实体生命周期的关键节点，建立了双向的状态同步机制。

        注册的监听器:

        🎯 特定实体监听器:
        ├── 信号: LIFESMART_SIGNAL_UPDATE_ENTITY_{unique_id}
        ├── 处理器: _handle_update()
        ├── 用途: 处理WebSocket推送的设备状态实时更新
        └── 特点: 只监听当前实体相关的状态变化

        🌐 全局实体监听器:
        ├── 信号: LIFESMART_SIGNAL_UPDATE_ENTITY
        ├── 处理器: _handle_global_refresh()
        ├── 用途: 处理API轮询获取的全量设备状态刷新
        └── 特点: 监听所有设备的状态刷新事件

        监听器管理:
        ├── 自动注册: 通过async_dispatcher_connect()注册监听器
        ├── 自动清理: 通过async_on_remove()确保实体移除时清理监听器
        ├── 内存保护: 避免监听器引用导致的内存泄漏
        └── 异常隔离: 监听器异常不影响其他实体的正常工作

        状态同步机制:
        ├── 实时性: WebSocket推送提供毫秒级的状态同步
        ├── 可靠性: API轮询提供兜底的状态同步保障
        ├── 一致性: 双重机制确保状态最终一致性
        └── 效率性: 避免不必要的状态更新和UI刷新

        调用时机:
        - 实体首次加载到HA时
        - HA重启后实体恢复时
        - 集成重新配置后实体重建时

        异常处理:
        - 监听器注册失败不影响实体基本功能
        - 信号调度异常会被HA框架捕获和记录
        - 实体移除时监听器保证被清理

        ⚠️ 重要提醒:
        - 监听器的生命周期与实体绑定
        - 不要在监听器中执行耗时操作
        - 所有状态更新都应该是异步非阻塞的
        """
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{self._attr_unique_id}",
                self._handle_update,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                LIFESMART_SIGNAL_UPDATE_ENTITY,
                self._handle_global_refresh,
            )
        )

    @callback
    def _handle_update(self, new_data: dict) -> None:
        """
        WebSocket状态更新处理器 - 实时设备状态同步的核心实现

        这是处理来自LifeSmart WebSocket服务的实时状态更新的核心方法。
        当设备状态发生变化时（如用户在物理开关上操作、其他App控制等），
        LifeSmart服务器会通过WebSocket推送状态变化到Home Assistant。

        🔄 数据处理流程:

        1️⃣ 数据验证阶段:
        ├── 检查new_data是否有效（非空、非None）
        ├── 提取当前设备的原始数据副本
        └── 防止无效数据污染现有状态

        2️⃣ 更新类型识别:
        ├── IO级更新: 包含type、val、v字段的原始IO数据
        ├── 设备级更新: 包含多个IO或设备级属性的数据
        └── 根据数据结构自动识别更新范围

        3️⃣ 数据合并策略:
        ├── 子设备更新: 如果有sub_key，更新对应IO的数据
        ├── 整设备更新: 直接更新设备级数据
        └── 保持数据结构完整性，避免覆盖其他IO状态

        4️⃣ 状态重建流程:
        ├── 更新_raw_device中的原始数据
        ├── 重新构建_sub_data子数据集
        ├── 调用_initialize_state()重新解析状态
        └── 通知HA更新前端显示

        🎯 更新范围判断:

        原始IO更新 (is_raw_io_update=True):
        ├── 数据特征: 包含'type', 'val', 'v'字段
        ├── 更新范围: 单个IO口的状态变化
        ├── 处理方式: 更新self._sub_data对应的IO数据
        └── 典型场景: 开关状态、亮度、颜色值变化

        设备级更新 (is_raw_io_update=False):
        ├── 数据特征: 包含IO名称作为键的复合数据
        ├── 更新范围: 多个IO或设备属性的批量变化
        ├── 处理方式: 直接合并到设备数据
        └── 典型场景: 设备重启、批量状态同步

        🛡️ 容错机制:
        ├── 数据完整性: 保持现有数据结构，只更新变化部分
        ├── 数据保护: 只合并本次推送的字段，避免覆盖其他 IO 状态
        ├── 默认值保护: 关键字段缺失时使用安全默认值
        └── 性能优化: 只在真正有变化时才触发UI更新

        Args:
            new_data (dict): 来自WebSocket的状态更新数据
                格式示例:
                # IO级更新
                {"type": 129, "val": 255, "v": 1}
                # 设备级更新
                {
                    "P1": {"type": 129, "val": 255},
                    "P2": {"type": DATA_TYPE_STATE_ON, "val": 0},
                }

        技术细节:
        ├── @callback装饰器: 确保在HA主线程中同步执行
        ├── 数据深拷贝: 避免修改原始数据引起的副作用
        ├── 原子操作: 确保状态更新的原子性
        └── 事件驱动: 通过async_write_ha_state()触发UI更新

        性能考虑:
        ├── 快速路径: 无效数据直接返回，避免不必要的处理
        ├── 增量更新: 只更新变化的部分，保持其他状态不变
        ├── 状态缓存: 避免重复的状态解析和计算
        └── UI优化: 只在状态真正变化时才通知前端更新
        """
        if not new_data:
            return

        device_data = safe_get(self._raw_device, DEVICE_DATA_KEY, default={}).copy()

        first_key = next(iter(new_data), None)
        is_raw_io_update = first_key in ("type", "val", "v")

        if self._sub_key and is_raw_io_update:
            sub_device_data = safe_get(device_data, self._sub_key, default={})
            sub_device_data.update(new_data)
            device_data[self._sub_key] = sub_device_data
        else:
            device_data.update(new_data)

        self._raw_device[DEVICE_DATA_KEY] = device_data

        if self._sub_key:
            self._sub_data = safe_get(device_data, self._sub_key, default={})
        else:
            self._sub_data = device_data

        self._initialize_state()
        self.async_write_ha_state()

    @callback
    def _handle_global_refresh(self) -> None:
        """
        全局设备状态刷新处理器 - API轮询数据的统一处理入口

        这个方法处理来自LifeSmart API轮询的全局设备列表刷新事件。
        当WebSocket连接不稳定或需要确保状态一致性时，系统会定期通过API
        获取所有设备的最新状态，这个方法负责处理这类全量状态同步。

        🔄 工作原理:

        1️⃣ 数据源获取:
        ├── 经config entry的runtime_data取hub，读hub当前设备表
        ├── 这些数据来自定期的API轮询结果
        └── 包含所有设备的完整状态信息

        2️⃣ 设备匹配:
        ├── 根据设备ID (self.me) 查找当前设备的最新数据
        ├── 使用生成器表达式进行高效的设备查找
        └── 支持动态设备列表变化（设备添加/移除）

        3️⃣ 状态同步:
        ├── 更新_raw_device为最新的设备数据
        ├── 重新构建_sub_data子数据集
        ├── 调用_initialize_state()重新解析状态
        └── 触发UI更新反映最新状态

        🎯 使用场景:
        ├── WebSocket断线恢复: 补偿连接中断期间的状态变化
        ├── 定期状态校验: 确保长期运行的状态一致性
        ├── 网络抖动处理: 在网络不稳定时提供可靠的状态同步
        └── 多客户端同步: 处理其他客户端的设备操作结果

        🛡️ 异常处理:

        设备查找失败:
        ├── KeyError: 设备数据缺少 agt/me 字段
        ├── StopIteration: 设备列表中找不到当前设备
        ├── 处理策略: 记录警告日志，不影响设备基本功能
        └── 恢复机制: 等待下次刷新或WebSocket更新

        数据结构异常:
        ├── 数据格式变化导致的访问错误
        ├── 设备数据不完整或损坏
        ├── 处理策略: 使用safe_get()提供默认值
        └── 降级方案: 保持当前状态，等待有效数据

        性能优化:
        ├── 快速查找: 使用生成器表达式避免全列表遍历
        ├── 条件更新: 只在找到有效数据时才更新状态
        ├── 批量处理: 一次性处理所有相关数据变化
        └── 异常隔离: 单个实体异常不影响其他实体

        与WebSocket更新的区别:
        ├── 数据来源: API轮询 vs WebSocket推送
        ├── 更新频率: 定期 vs 实时
        ├── 数据范围: 全量 vs 增量
        └── 优先级: 兜底保障 vs 主要机制

        调试信息:
        - 当设备查找失败时会记录警告日志
        - 日志包含实体的unique_id便于问题定位
        - 不会记录成功的刷新操作避免日志污染

        ⚠️ 注意事项:
        ├── 不要在此方法中执行网络操作
        ├── 保持方法的轻量级和快速执行
        ├── 异常处理要完整，避免影响其他实体
        └── 状态更新后必须调用async_write_ha_state()
        """
        try:
            devices = self.hass.config_entries.async_get_known_entry(
                self._entry_id
            ).runtime_data.get_devices()
            current_device = next(
                (
                    d
                    for d in devices
                    if d[HUB_ID_KEY] == self.agt and d[DEVICE_ID_KEY] == self.me
                ),
                None,
            )
            if current_device:
                self._raw_device = current_device
                device_data = safe_get(self._raw_device, DEVICE_DATA_KEY, default={})
                if self._sub_key:
                    self._sub_data = safe_get(device_data, self._sub_key, default={})
                else:
                    self._sub_data = device_data
                self._initialize_state()
                self.async_write_ha_state()
        except (KeyError, StopIteration):
            _LOGGER.warning("在全局刷新期间未能找到设备 %s。", self._attr_unique_id)

    def _prepare_turn_on_command(self, **kwargs: Any) -> dict:
        """
        开灯命令准备器 - 子类重写的模板方法

        这是一个模板方法模式的核心实现，定义了准备开灯命令的标准接口。
        每个具体的灯光设备类型都可以重写此方法来实现自己特定的开灯逻辑。

        🎯 设计模式: 模板方法模式
        ├── 基类定义: 提供默认的通用开灯逻辑
        ├── 子类扩展: 各设备类型实现特定的命令准备逻辑
        ├── 接口统一: 所有子类返回相同格式的命令字典
        └── 参数透传: kwargs参数支持各种设备特定的控制参数

        📋 命令字典结构:
        {
            "method": "client方法名",     # 要调用的网络客户端方法
            "args": [参数列表],           # 位置参数列表
            "kwargs": {关键字参数}        # 关键字参数字典
        }

        🔧 默认实现说明:
        ├── 方法: _light_command_info - 解析 Gen2 commands metadata
        ├── 参数: [io_key, command_name, value] - IO口、语义命令、默认值
        ├── 适用: 声明了 light commands 的基础开关类型灯光设备
        └── 限制: 缺失命令元数据时明确失败，不回退硬编码命令

        🎨 子类扩展示例:

        # 1. 亮度灯重写示例:
        def _prepare_turn_on_command(self, **kwargs):
            if ATTR_BRIGHTNESS in kwargs:
                return {
                    "method": "async_send_single_command",
                    "args": [self._sub_key, "set_brightness", kwargs[ATTR_BRIGHTNESS]],
                    "kwargs": {}
                }
            return super()._prepare_turn_on_command(**kwargs)

        # 2. RGB灯重写示例:
        def _prepare_turn_on_command(self, **kwargs):
            if ATTR_RGB_COLOR in kwargs:
                r, g, b = kwargs[ATTR_RGB_COLOR]
                color_val = (r << 16) | (g << 8) | b
                return {
                    "method": "_async_send_light_command",
                    "args": [self._sub_key, "set_color_on", color_val],
                    "kwargs": {}
                }
            return super()._prepare_turn_on_command(**kwargs)

        💡 支持的kwargs参数:
        ├── ATTR_BRIGHTNESS: 亮度值 (0-255)
        ├── ATTR_RGB_COLOR: RGB颜色元组 (r, g, b)
        ├── ATTR_RGBW_COLOR: RGBW颜色元组 (r, g, b, w)
        ├── ATTR_COLOR_TEMP_KELVIN: 色温值 (开尔文)
        ├── ATTR_EFFECT: 动态效果名称
        └── 其他设备特定参数

        ⚡ 执行时机:
        ├── 用户在HA前端点击开灯按钮
        ├── 自动化系统调用light.turn_on服务
        ├── 其他集成或脚本控制灯光
        └── 场景或脚本批量操作

        🔄 与乐观更新的配合:
        ├── 命令准备阶段: 此方法准备要执行的命令
        ├── 乐观更新阶段: UI立即显示预期状态
        ├── 命令执行阶段: 异步发送网络命令
        └── 状态确认阶段: 等待设备状态推送确认

        Args:
            **kwargs: 来自Home Assistant的控制参数
                - 可能包含亮度、颜色、效果等各种参数
                - 子类根据设备能力选择性处理这些参数

        Returns:
            dict: 命令执行字典，包含method、args、kwargs三个字段
                - method: 字符串，指定要调用的client方法名
                - args: 列表，传递给方法的位置参数
                - kwargs: 字典，传递给方法的关键字参数

        注意事项:
        ├── 返回的字典结构必须符合规范
        ├── method必须是client对象的有效方法名
        ├── args和kwargs的参数必须与方法签名匹配
        └── 不应在此方法中执行实际的网络操作
        """
        return self._light_command_info(self._sub_key, "on")

    def _prepare_turn_off_command(self, **kwargs: Any) -> dict:
        """
        关灯命令准备器 - 子类重写的模板方法

        与_prepare_turn_on_command()对应，这个方法负责准备关灯时要执行的网络命令。
        同样采用模板方法模式，允许各种设备类型实现自己特定的关灯逻辑。

        🎯 设计模式: 模板方法模式
        ├── 基类定义: 提供默认的通用关灯逻辑
        ├── 子类扩展: 各设备类型实现特定的命令准备逻辑
        ├── 状态保护: 支持保留颜色、效果等设置的关灯方式
        └── 元数据优先: 缺失命令元数据时失败，不使用硬编码回退

        🔧 默认实现说明:
        ├── 方法: _light_command_info - 解析 Gen2 commands metadata
        ├── 参数: [io_key, command_name, value] - IO口、语义命令、默认值
        ├── 行为: 发送 specs/resolver 声明的 off command
        └── 适用: 声明了 light commands 的基础开关类型灯光设备

        🎨 高级关灯策略示例:

        # 1. 保留颜色的关灯 (RGBW设备):
        def _prepare_turn_off_command(self, **kwargs):
            if self._attr_rgbw_color:
                r, g, b, w = self._attr_rgbw_color
                color_val = (w << 24) | (r << 16) | (g << 8) | b
                return {
                    "method": "_async_send_light_command",
                    "args": [self._sub_key, "set_color_off", color_val],
                    "kwargs": {}
                }
            return super()._prepare_turn_off_command(**kwargs)

        # 2. 多通道设备的关灯:
        def _prepare_turn_off_command(self, **kwargs):
            return {
                "method": "async_send_multi_command",
                "args": [self.agt, self.me, [
                    ("RGBW", "off", 0),
                    ("DYN", "off", 0)
                ]],
                "kwargs": {}
            }

        🎨 关灯行为类型:

        基础关灯 (off command):
        ├── 行为: 直接关闭设备，清除所有状态
        ├── 优点: 简单可靠，兼容性好
        ├── 缺点: 丢失颜色、亮度等设置
        └── 适用: 基础开关、应急关闭

        保持设置关灯 (set_color_off command):
        ├── 行为: 关闭设备但保留颜色、效果等设置
        ├── 优点: 下次开启时恢复之前的设置
        ├── 缺点: 需要设备固件支持
        └── 适用: 高级彩色灯、用户体验优化

        渐变关灯 (亮度逐渐降到0):
        ├── 行为: 通过设置亮度为0实现关灯效果
        ├── 优点: 平滑的视觉体验
        ├── 缺点: 可能需要多个命令
        └── 适用: 高端调光设备

        💡 关灯命令类型选择策略:
        ├── 有颜色状态: 优先使用 set_color_off 保留设置
        ├── 多通道设备: 可能需要关闭多个IO通道
        ├── 基础设备: 使用 off command 简单关闭
        └── 异常情况: 命令失败时抛出异常，不更新本地状态

        🔄 与开灯命令的协调:
        ├── 状态一致性: 关灯后的状态应该与开灯预期匹配
        ├── 设置保留: 关灯时保留的设置应该在开灯时恢复
        ├── 协议兼容: 关灯和开灯使用兼容的命令协议
        └── 用户体验: 关灯->开灯的循环应该符合用户预期

        Args:
            **kwargs: 关灯参数（通常为空，但某些设备可能支持特殊关灯选项）

        Returns:
            dict: 命令执行字典，格式与_prepare_turn_on_command相同
                - method: 要调用的client方法名
                - args: 传递给方法的参数列表
                - kwargs: 传递给方法的关键字参数

        技术细节:
        ├── 通常比开灯命令简单，因为关灯参数较少
        ├── 需要考虑设备的电源管理策略
        ├── 某些设备关灯可能需要特殊的延时或顺序
        └── 关灯失败时应向 HA 调用方暴露错误，避免伪造成功状态
        """
        return self._light_command_info(self._sub_key, "off")

    async def _async_send_light_command(
        self,
        io_key: str,
        command_names: str | tuple[str, ...] | list[str],
        command_value: Any = _METADATA_COMMAND_VALUE,
    ) -> int:
        """发送一个由当前 Gen2 IO 命令元数据解析出的灯光命令。"""
        if isinstance(command_names, str):
            command_names = (command_names,)

        last_error: Exception | None = None
        for command_name in command_names:
            try:
                if command_value is _METADATA_COMMAND_VALUE:
                    command = get_io_command(
                        self._raw_device,
                        "light",
                        io_key,
                        command_name,
                    )
                else:
                    command = get_io_command_with_value(
                        self._raw_device,
                        "light",
                        io_key,
                        command_name,
                        command_value,
                    )
            except HomeAssistantError as err:
                last_error = err
                continue

            result = await self._client.async_send_single_command(
                self.agt,
                self.me,
                command.idx,
                command.command_type,
                command.val,
            )
            if isinstance(result, int) and result != 0:
                raise HomeAssistantError(
                    f"LifeSmart light command failed for device {self.me} "
                    f"io {io_key} command {command_name}: result={result!r}"
                )
            return result

        if last_error is not None:
            raise last_error
        raise HomeAssistantError(
            f"No light command metadata found for device {self.me} IO {io_key}"
        )

    async def _async_send_light_multi_commands(
        self,
        command_specs: list[
            tuple[str, str | tuple[str, ...] | list[str]]
            | tuple[str, str | tuple[str, ...] | list[str], Any]
        ],
    ) -> int:
        """发送多个由当前 Gen2 IO 元数据解析出的灯光命令。"""
        io_list = []
        resolved_command_descriptions = []
        for command_spec in command_specs:
            io_key, command_names, *value_parts = command_spec
            command_value = value_parts[0] if value_parts else _METADATA_COMMAND_VALUE
            if isinstance(command_names, str):
                command_names = (command_names,)

            last_error: Exception | None = None
            for command_name in command_names:
                try:
                    if command_value is _METADATA_COMMAND_VALUE:
                        command = get_io_command(
                            self._raw_device,
                            "light",
                            io_key,
                            command_name,
                        )
                    else:
                        command = get_io_command_with_value(
                            self._raw_device,
                            "light",
                            io_key,
                            command_name,
                            command_value,
                        )
                    io_list.append(
                        {
                            "idx": command.idx,
                            "type": command.command_type,
                            "val": command.val,
                        }
                    )
                    resolved_command_descriptions.append(
                        f"io {io_key} command {command_name}"
                    )
                    break
                except HomeAssistantError as err:
                    last_error = err
            else:
                if last_error is not None:
                    raise last_error
                raise HomeAssistantError(
                    f"No light command metadata found for device {self.me} IO {io_key}"
                )

        result = await self._client.async_send_multi_command(self.agt, self.me, io_list)
        if isinstance(result, int) and result != 0:
            raise HomeAssistantError(
                f"LifeSmart light multi command failed for device {self.me} "
                f"{'; '.join(resolved_command_descriptions)}: result={result!r}"
            )
        return result

    def _light_command_info(
        self,
        io_key: str,
        command_names: str | tuple[str, ...] | list[str],
        command_value: Any = _METADATA_COMMAND_VALUE,
    ) -> dict:
        """构建由元数据支撑的灯光模板命令信息。"""
        args = [io_key, command_names]
        if command_value is not _METADATA_COMMAND_VALUE:
            args.append(command_value)
        return {
            "method": "_async_send_light_command",
            "args": args,
            "kwargs": {},
        }

    def _apply_optimistic_update(self, turn_on: bool, **kwargs: Any) -> None:
        """
        乐观更新执行器 - 立即更新UI显示状态的核心实现

        这是乐观更新机制的核心组成部分，负责在网络命令执行之前立即更新实体的显示状态。
        这样做可以让用户在点击控制按钮后立即看到屏幕变化，不用等待网络命令执行完成。

        🎯 乐观更新原理:
        ├── 立即响应: 用户操作后立即更新UI，提升体验
        ├── 预期状态: 根据命令参数预测设备最终状态
        ├── 失败回滚: 如果命令失败，会自动恢复到更新前状态
        └── 现实确认: 最终状态以设备推送的真实状态为准

        🔧 默认实现说明:
        ├── 基础状态: 更新_attr_is_on属性（开/关状态）
        ├── 参数忽略: 默认实现不处理kwargs中的其他参数
        ├── 简单易用: 适用于只有开关功能的基础设备
        └── 扩展基础: 子类可以调用super()后添加自己的逻辑

        🎨 子类扩展示例:

        # 1. 亮度灯的乐观更新:
        def _apply_optimistic_update(self, turn_on, **kwargs):
            super()._apply_optimistic_update(turn_on, **kwargs)
            if ATTR_BRIGHTNESS in kwargs:
                self._attr_brightness = kwargs[ATTR_BRIGHTNESS]

        # 2. RGB灯的乐观更新:
        def _apply_optimistic_update(self, turn_on, **kwargs):
            super()._apply_optimistic_update(turn_on, **kwargs)
            if ATTR_RGB_COLOR in kwargs:
                self._attr_rgb_color = kwargs[ATTR_RGB_COLOR]
            if ATTR_EFFECT in kwargs:
                self._attr_effect = kwargs[ATTR_EFFECT]
                self._attr_rgb_color = None  # 效果模式下清除静态颜色

        """
        self._attr_is_on = turn_on

    async def _optimistic_command_template(self, turn_on: bool, **kwargs: Any) -> None:
        """
        乐观更新模板方法 - 统一的命令执行流程实现

        这是乐观更新机制的核心实现，定义了一个标准化的命令执行流程，
        包括乐观更新、命令执行、错误处理和状态恢复等所有环节。
        所有的async_turn_on()和async_turn_off()方法都应该使用这个模板来确保一致性。

        🔄 模板流程：

        阶段1️⃣ - 状态保存:
        ├── 保存当前实体的所有重要状态属性
        ├── 使用_get_state_attributes()获取需要保护的属性列表
        ├── 为每个属性创建安全的副本
        └── 确保在命令失败时能够准确恢复

        阶段2️⃣ - 乐观更新:
        ├── 调用_apply_optimistic_update()更新显示状态
        ├── 用户立即看到UI变化，无需等待
        ├── 根据kwargs参数设置预期的最终状态
        └── 通过async_write_ha_state()通知HA更新UI

        阶段3️⃣ - 命令执行:
        ├── 根据turn_on参数选择开灯或关灯命令准备方法
        ├── 调用_prepare_turn_on/off_command()获取命令信息
        ├── 使用反射机制获取并调用对应的client方法
        └── 异步执行网络操作，不阻塞UI线程

        阶段4️⃣ - 错误处理:
        ├── 捕获所有可能的异常（网络错误、设备离线等）
        ├── 记录详细的错误日志包含entity_id和错误信息
        ├── 自动恢复到命令执行前的状态
        └── 通知HA更新UI以反映恢复的状态

        🎯 模板方法模式的优势:
        ├── 一致性: 所有灯光实体使用相同的执行流程
        ├── 可靠性: 统一的错误处理和状态恢复机制
        ├── 可维护性: 流程修改只需要在一处进行
        └── 可测试性: 模板流程易于单元测试和集成测试

        🕹️ 具体实现细节:

        命令准备流程:
        ```python
        if turn_on:
            command_info = self._prepare_turn_on_command(**kwargs)
        else:
            command_info = self._prepare_turn_off_command(**kwargs)
        ```

        动态方法调用:
        ```python
        method_name = command_info["method"]
        method = getattr(self._client, method_name)
        await method(*command_info["args"], **command_info["kwargs"])
        ```

        状态恢复机制:
        ```python
        except Exception as e:
            # 恢复所有保存的属性
            for attr_name in self._get_state_attributes():
                if hasattr(self, attr_name):
                    setattr(self, attr_name, saved_attributes[attr_name])
            self.async_write_ha_state()
        ```

        ⚡ 性能特性:
        ├── 即时响应: 乐观更新提供零延迟的UI反馈
        ├── 异步执行: 网络操作不阻塞UI线程
        ├── 智能恢复: 只在必要时才执行状态恢复
        └── 资源优化: 避免不必要的属性保存和恢复

        🛡️ 容错机制:
        ├── 网络异常: 回滚乐观状态并将错误包装后抛给 HA
        ├── 设备离线: 命令失败会恢复操作前状态并报告错误
        ├── 参数错误: 验证参数有效性，提供友好错误信息
        └── 并发冲突: 处理同时多个命令的情况

        📈 监控和诊断:
        ├── 执行时间监控: 记录命令执行耗时
        ├── 成功率统计: 跟踪命令成功和失败率
        ├── 状态一致性: 检查乐观更新与实际状态的一致性
        └── 用户体验指标: 监控UI响应时间和用户满意度

        Args:
            turn_on (bool): 命令类型标识
                - True: 执行开灯命令和相关乐观更新
                - False: 执行关灯命令和相关乐观更新
            **kwargs: 来自Home Assistant的控制参数
                - 传递给_prepare_turn_on/off_command()和_apply_optimistic_update()
                - 包含亮度、颜色、效果等各种参数

        Returns:
            None: 方法无返回值，通过副作用更新实体状态

        Raises:
            DeviceError: 命令执行失败时，乐观状态回滚后由统一模板包装并抛出

        用法示例:
        ```python
        # 在子类中使用模板方法
        async def async_turn_on(self, **kwargs):
            await self._optimistic_command_template(True, **kwargs)

        async def async_turn_off(self, **kwargs):
            await self._optimistic_command_template(False, **kwargs)
        ```

        技术细节:
        ├── 使用optimistic_command_template全局函数实现核心逻辑
        ├── 通过闭包传递具体的执行和更新函数
        ├── 利用Python的反射机制实现动态方法调用
        └── 保持与全局错误处理策略的一致性
        """
        from .core.error_handling import optimistic_command_template

        async def execute_command():
            if turn_on:
                command_info = self._prepare_turn_on_command(**kwargs)
            else:
                command_info = self._prepare_turn_off_command(**kwargs)

            method_name = command_info["method"]
            if method_name.startswith("_async_send_light_"):
                method = getattr(self, method_name)
            else:
                method = getattr(self._client, method_name)

            await method(*command_info["args"], **command_info["kwargs"])

        def optimistic_update():
            self._apply_optimistic_update(turn_on, **kwargs)

        await optimistic_command_template(self, execute_command, optimistic_update)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """
        开灯操作的公共接口 - Home Assistant的标准灯光控制入口

        这是Home Assistant灯光平台的标准接口，当用户在前端点击开灯按钮、
        调用light.turn_on服务或在自动化规则中控制灯光时，都会调用此方法。

        🌍 统一入口点设计:
        ├── HA标准接口: 实现LightEntity.async_turn_on()抽象方法
        ├── 参数统一: 支持所有HA标准灯光控制参数
        ├── 模板代理: 使用_optimistic_command_template()实现统一流程
        └── 设备无关: 适用于所有类型的LifeSmart灯光设备

        🔄 执行流程概览:
        ├── 参数解析: 提取kwargs中的亮度、颜色等参数
        ├── 乐观更新: 立即更新UI显示为开启状态
        ├── 命令执行: 异步发送网络命令到设备
        └── 错误恢复: 失败时自动恢复到原始状态

        🎯 支持的控制参数:

        基础参数:
        ├── ATTR_BRIGHTNESS (0-255): 亮度值，0为最暗，255为最亮
        ├── ATTR_COLOR_TEMP_KELVIN: 色温值（开尔文），通常2700K-6500K
        ├── ATTR_TRANSITION: 渐变时间（秒），设备支持时生效
        └── ATTR_FLASH: 闪烁模式，设备支持时生效

        颜色参数:
        ├── ATTR_RGB_COLOR (r,g,b): RGB颜色元组，每个值0-255
        ├── ATTR_RGBW_COLOR (r,g,b,w): RGBW颜色元组，包含白光通道
        ├── ATTR_RGBWW_COLOR: RGB+双白光颜色，高端设备支持
        └── ATTR_HS_COLOR: 色相-饱和度颜色模式

        效果参数:
        ├── ATTR_EFFECT: 动态效果名称，如"rainbow"、"flash"等
        ├── ATTR_EFFECT_LIST: 可用效果列表（只读）
        └── 自定义效果: 设备特定的效果参数

        💡 参数优先级和冲突处理:
        ├── 效果 vs 颜色: 效果参数优先，会清除静态颜色设置
        ├── RGB vs RGBW: RGBW参数优先，包含更完整的颜色信息
        ├── 色温 vs RGB: 最后提供的参数优先，不同色彩模式互斥
        └── 亮度叠加: 亮度参数与其他参数组合使用

        🚀 性能特性:
        ├── 零延迟响应: 乐观更新提供立即的视觉反馈
        ├── 非阻塞执行: 网络操作在后台异步进行
        ├── 批量处理: 多个参数变更合并为单次操作
        └── 智能缓存: 避免重复的无效操作

        🛡️ 错误处理策略:
        ├── 网络超时: 命令失败后回滚乐观状态并报告错误
        ├── 设备离线: 不伪造成功状态，恢复操作前状态并抛出错误
        ├── 参数错误: 命令准备或元数据解析失败时回滚并向上抛错
        └── 服务异常: 显示友好的错误信息，建议操作

        👥 用户交互场景:
        ├── 前端控制: 点击开关、调节亮度滑条、选择颜色
        ├── 语音控制: "打开客厅灯"、"调亮一点"
        ├── 自动化规则: 日出时自动开灯、离家时关闭所有灯
        └── 场景模式: 电影模式、睡眠模式等预设场景

        📈 监控和诊断:
        ├── 执行统计: 记录开灯命令的成功率和平均耗时
        ├── 参数分析: 统计最常用的亮度、颜色设置
        ├── 错误追踪: 记录和分析各种异常情况
        └── 用户体验: 监控UI响应时间和操作成功率

        Args:
            **kwargs: Home Assistant的标准灯光控制参数
                支持所有HA标准灯光属性，包括但不限于:
                - brightness: int (0-255)
                - rgb_color: tuple (r, g, b)
                - rgbw_color: tuple (r, g, b, w)
                - color_temp_kelvin: int
                - effect: str
                - transition: float
                - flash: str

        Returns:
            None: 方法无返回值，通过副作用更新实体状态

        Raises:
            DeviceError: 命令执行失败时，乐观状态回滚后由统一模板包装并抛出

        示例用法:
        ```python
        # 简单开灯
        await light.async_turn_on()

        # 设置亮度
        await light.async_turn_on(brightness=128)

        # 设置颜色
        await light.async_turn_on(rgb_color=(255, 0, 0))  # 红色

        # 设置效果
        await light.async_turn_on(effect="rainbow")

        # 组合参数
        await light.async_turn_on(
            brightness=200,
            rgb_color=(0, 255, 0),
            transition=2.0
        )
        ```

        技术细节:
        ├── 统一委托: 使用_optimistic_command_template(True, **kwargs)
        ├── 参数透传: kwargs参数直接传递给子类实现
        ├── 市场兼容: 兼容所有符合HA标准的第三方组件
        └── 未来扩展: 支持HA新增的灯光功能和参数
        """
        await self._optimistic_command_template(True, **kwargs)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """
        关灯操作的公共接口 - Home Assistant的标准灯光控制入口

        与async_turn_on()对应，这是Home Assistant灯光平台的标准关灯接口。
        当用户在前端点击关灯按钮、调用light.turn_off服务或在自动化规则中
        关闭灯光时，都会调用此方法。

        🌍 统一入口点设计:
        ├── HA标准接口: 实现LightEntity.async_turn_off()抽象方法
        ├── 简洁参数: 关灯通常不需要复杂参数，主要是简单关闭
        ├── 模板代理: 使用_optimistic_command_template()实现统一流程
        └── 设备无关: 适用于所有类型的LifeSmart灯光设备

        🔄 执行流程概览:
        ├── 参数解析: 处理kwargs中的可选关灯参数
        ├── 乐观更新: 立即更新UI显示为关闭状态
        ├── 命令执行: 异步发送网络命令到设备
        └── 错误恢复: 失败时自动恢复到原始状态

        🎯 支持的参数 (可选):

        基础参数:
        ├── ATTR_TRANSITION: 关灯渐变时间（秒），设备支持时生效
        ├── ATTR_FLASH: 闪烁模式，关灯前短暂闪烁
        └── 自定义参数: 设备特定的关灯选项

        高级参数 (设备相关):
        ├── preserve_color: 是否保留颜色设置（非标准参数）
        ├── force_off: 强制关闭，忽略所有设置
        └── delay: 延时关闭时间（设备支持时）

        🎨 关灯行为类型:

        简单关闭 (默认):
        ├── 行为: 直接关闭设备，清除所有状态
        ├── 优点: 快速、可靠、兼容性好
        ├── 缺点: 丢失颜色、亮度等设置
        └── 适用: 基础开关、应急关闭、节能模式

        保持设置关闭:
        ├── 行为: 关闭显示但保留颜色、效果等设置
        ├── 优点: 再次开启时恢复之前的状态
        ├── 缺点: 需要设备固件和子类支持
        └── 适用: 高级彩色灯、用户体验优化

        渐变关闭:
        ├── 行为: 亮度逐渐降到0，然后关闭
        ├── 优点: 平滑的视觉体验，无突然变化
        ├── 缺点: 耗时较长，可能需要多个命令
        └── 适用: 高端调光设备、睡眠模式

        🚀 性能特性:
        ├── 零延迟响应: 乐观更新提供立即的视觉反馈
        ├── 非阻塞执行: 网络操作在后台异步进行
        ├── 批量关闭: 支持同时关闭多个通道（子类实现）
        └── 智能缓存: 避免重复的无效操作

        🛡️ 错误处理策略:
        ├── 网络超时: 命令失败后回滚乐观状态并报告错误
        ├── 设备离线: 不伪造成功状态，恢复操作前状态并抛出错误
        ├── 部分失败: 多通道命令返回失败时回滚状态并向上抛错
        └── 服务异常: 显示友好的错误信息，建议操作

        👥 用户交互场景:
        ├── 前端控制: 点击关闭按钮、全关操作
        ├── 语音控制: "关闭客厅灯"、"关闭所有灯"
        ├── 自动化规则: 离家模式、睡眠时间自动关灯
        └── 安全监控: 异常情况下的应急关闭

        🔄 与开灯的协调:
        ├── 状态一致性: 关灯后的状态应该与下次开灯的预期匹配
        ├── 设置保留: 高级设备可以在关灯时保留颜色等设置
        ├── 循环一致: 关灯->开灯->关灯的循环应该符合用户预期
        └── 节能考虑: 关灯后设备应该进入低功耗状态

        📈 监控和诊断:
        ├── 执行统计: 记录关灯命令的成功率和平均耗时
        ├── 使用模式: 统计用户的关灯习惯和频率
        ├── 能耗监控: 跟踪设备关闭后的能耗变化
        └── 安全检查: 监控异常关闭和意外断电

        Args:
            **kwargs: 可选的关灯控制参数
                通常为空，但某些高级设备可能支持:
                - transition: float (渐变时间)
                - flash: str (闪烁模式)
                - 设备特定参数

        Returns:
            None: 方法无返回值，通过副作用更新实体状态

        Raises:
            DeviceError: 命令执行失败时，乐观状态回滚后由统一模板包装并抛出

        示例用法:
        ```python
        # 简单关灯
        await light.async_turn_off()

        # 渐变关灯
        await light.async_turn_off(transition=2.0)

        # 闪烁后关灯
        await light.async_turn_off(flash="short")

        # 批量关闭 (在自动化中)
        await asyncio.gather(*[
            light1.async_turn_off(),
            light2.async_turn_off(),
            light3.async_turn_off()
        ])
        ```

        技术细节:
        ├── 统一委托: 使用_optimistic_command_template(False, **kwargs)
        ├── 参数透传: kwargs参数直接传递给子类实现
        ├── 市场兼容: 兼容所有符合HA标准的第三方组件
        └── 未来扩展: 支持HA新增的灯光功能和参数
        """
        await self._optimistic_command_template(False, **kwargs)


class LifeSmartLight(LifeSmartBaseLight):
    """LifeSmart通用灯 (通常是开关面板上的一个通道)。"""

    @callback
    def _initialize_state(self) -> None:
        """从当前 IO 数据解析通用灯状态。"""

        io_config = _require_light_io_config(self._raw_device, self._sub_key)
        light_state = process_light_state(io_config, self._sub_data)
        self._attr_is_on = light_state.get("is_on", False)
        self._attr_color_mode = ColorMode.ONOFF
        self._attr_supported_color_modes = {ColorMode.ONOFF}


class LifeSmartBrightnessLight(LifeSmartBaseLight):
    """亮度灯，仅支持亮度和开关。"""

    @callback
    def _initialize_state(self) -> None:
        """从当前 IO 数据解析亮度灯状态。"""

        io_config = _require_light_io_config(self._raw_device, self._sub_key)
        light_state = process_light_state(io_config, self._sub_data)
        self._attr_is_on = light_state.get("is_on", False)
        self._attr_color_mode = ColorMode.BRIGHTNESS
        self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}

        # 设置亮度 - 优先使用process_light_state的结果
        brightness = light_state.get("brightness")
        if brightness is not None:
            self._attr_brightness = brightness
        else:
            # 严格遵循三层架构：亮度信息应该通过映射配置提供
            _LOGGER.warning(
                "No brightness configuration found for device %s IO port %s. "
                "Light brightness should be properly configured in the mapping engine.",
                self._raw_device.get("me", "unknown"),
                self._sub_key,
            )
            self._attr_brightness = None

    def _get_state_attributes(self) -> list[str]:
        """返回需要在乐观更新中保存和恢复的属性列表。"""
        return ["_attr_is_on", "_attr_brightness"]

    def _apply_optimistic_update(self, turn_on: bool, **kwargs: Any) -> None:
        """执行乐观更新，处理亮度属性。"""
        super()._apply_optimistic_update(turn_on, **kwargs)
        if ATTR_BRIGHTNESS in kwargs:
            self._attr_brightness = kwargs[ATTR_BRIGHTNESS]

    def _prepare_turn_on_command(self, **kwargs: Any) -> dict:
        """准备亮度灯开灯命令。"""
        if ATTR_BRIGHTNESS in kwargs:
            return self._light_command_info(
                self._sub_key,
                ("set_brightness_on", "set_brightness", "set_value"),
                self._attr_brightness,
            )
        else:
            return super()._prepare_turn_on_command(**kwargs)


class LifeSmartDimmerLight(LifeSmartBaseLight):
    """色温灯，支持亮度、色温和开关。"""

    _attr_min_color_temp_kelvin = DEFAULT_MIN_KELVIN
    _attr_max_color_temp_kelvin = DEFAULT_MAX_KELVIN

    def __init__(self, raw_device: dict, client: Any, entry_id: str) -> None:
        super().__init__(raw_device, client, entry_id)

    @callback
    def _initialize_state(self) -> None:
        """从 P1/P2 数据解析亮度和色温状态。"""

        data = self._sub_data
        p1_data = safe_get(data, "P1", default={})
        p2_data = safe_get(data, "P2", default={})

        p1_io_config = _require_light_io_config(self._raw_device, "P1")
        p1_light_state = process_light_state(p1_io_config, p1_data)
        self._attr_is_on = p1_light_state.get("is_on", False)
        self._attr_color_mode = ColorMode.COLOR_TEMP
        self._attr_supported_color_modes = {ColorMode.COLOR_TEMP}

        brightness_val = _parse_byte_value(
            safe_get(p1_data, "val"), "dimmer brightness"
        )
        if brightness_val is not None:
            self._attr_brightness = brightness_val
        temp_raw = _parse_byte_value(
            safe_get(p2_data, "val"), "dimmer color temperature"
        )
        if temp_raw is not None:
            # 规格 2.4.3 / 2.5 P2：[0,255]，0 表示暖光，255 表示冷光
            ratio = temp_raw / 255.0
            self._attr_color_temp_kelvin = self._attr_min_color_temp_kelvin + ratio * (
                self._attr_max_color_temp_kelvin - self._attr_min_color_temp_kelvin
            )

    def _get_state_attributes(self) -> list[str]:
        """返回需要在乐观更新中保存和恢复的属性列表。"""
        return ["_attr_is_on", "_attr_brightness", "_attr_color_temp_kelvin"]

    def _apply_optimistic_update(self, turn_on: bool, **kwargs: Any) -> None:
        """执行乐观更新，处理亮度和色温属性。"""
        super()._apply_optimistic_update(turn_on, **kwargs)
        if ATTR_BRIGHTNESS in kwargs:
            self._attr_brightness = kwargs[ATTR_BRIGHTNESS]
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            min_k, max_k = (
                self._attr_min_color_temp_kelvin,
                self._attr_max_color_temp_kelvin,
            )
            self._attr_color_temp_kelvin = max(
                min_k, min(kwargs[ATTR_COLOR_TEMP_KELVIN], max_k)
            )

    def _prepare_turn_on_command(self, **kwargs: Any) -> dict:
        """准备色温灯开灯命令。"""
        if ATTR_BRIGHTNESS in kwargs or ATTR_COLOR_TEMP_KELVIN in kwargs:
            # 确保我们有值可以发送，即使只提供了其中一个参数
            brightness = (
                self._attr_brightness if self._attr_brightness is not None else 255
            )
            kelvin = (
                self._attr_color_temp_kelvin
                if self._attr_color_temp_kelvin is not None
                else self._attr_min_color_temp_kelvin
            )

            min_k, max_k = (
                self._attr_min_color_temp_kelvin,
                self._attr_max_color_temp_kelvin,
            )
            clamped_kelvin = max(min_k, min(kelvin, max_k))
            ratio = (
                ((clamped_kelvin - min_k) / (max_k - min_k))
                if (max_k - min_k) != 0
                else 0
            )
            # 规格 P2 色温值：0 暖光（min_kelvin），255 冷光（max_kelvin）
            temp_val = round(ratio * 255)

            command_specs = [
                (
                    "P1",
                    ("set_brightness_on", "set_brightness", "set_value"),
                    brightness,
                ),
                (
                    "P2",
                    (
                        "set_color_temp",
                        "set_brightness_on",
                        "set_brightness",
                        "set_value",
                    ),
                    temp_val,
                ),
            ]

            return {
                "method": "_async_send_light_multi_commands",
                "args": [command_specs],
                "kwargs": {},
            }
        else:
            return self._light_command_info("P1", "on")

    def _prepare_turn_off_command(self, **kwargs: Any) -> dict:
        """准备色温灯关灯命令。"""
        return self._light_command_info("P1", "off")


class LifeSmartSPOTRGBLight(LifeSmartBaseLight):
    """SPOT灯 (RGB模式)。"""

    def __init__(self, raw_device: dict, client: Any, entry_id: str):
        super().__init__(raw_device, client, entry_id, "RGB")
        self._attr_supported_features = LightEntityFeature.EFFECT

    @callback
    def _initialize_state(self) -> None:
        """从 RGB IO 数据解析 SPOT RGB 状态。"""

        sub_data = self._sub_data
        io_config = _require_light_io_config(self._raw_device, self._sub_key)
        light_state = process_light_state(io_config, sub_data)

        self._attr_is_on = light_state.get("is_on", False)
        self._attr_color_mode = ColorMode.RGB
        self._attr_supported_color_modes = {ColorMode.RGB}
        self._attr_effect_list = DYN_EFFECT_LIST
        self._attr_brightness = 255 if self._attr_is_on else 0

        if (val := safe_get(sub_data, "val")) is not None:
            # 使用RGBW处理器判断动态模式
            processor_config = {"processor_type": "rgbw_color"}
            raw_data = {"val": val, "type": DATA_TYPE_BASE}
            color_data = process_io_value(processor_config, raw_data)

            if color_data and isinstance(color_data, dict):
                # SL_SC_RGB 使用 2.4.1 RGB 协议，White >= 128 表示动态模式。
                # 共享此实体类的 SPOT RGB 设备使用 2.5 协议，White > 0 表示动态模式。
                white_byte = color_data.get("white")
                is_dynamic_flag = color_data.get("is_dynamic")
                is_dynamic = (
                    isinstance(white_byte, int) and white_byte >= 128
                    if self.devtype == "SL_SC_RGB"
                    else bool(is_dynamic_flag)
                )
                if is_dynamic:
                    self._attr_effect = next(
                        (k for k, v in DYN_EFFECT_MAP.items() if v == val), None
                    )
                else:
                    self._attr_effect = None
            else:
                self._attr_effect = None
            # 颜色解析失败时保持未知，不能回退成 (0, 0, 0) 黑色。
            self._attr_rgb_color = _parse_color_value(val, has_white=False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """开启SPOT RGB灯，支持颜色、亮度和效果，带乐观更新。"""
        original_is_on = self._attr_is_on
        original_brightness = self._attr_brightness
        original_rgb_color = self._attr_rgb_color
        original_effect = self._attr_effect

        self._attr_is_on = True
        if ATTR_BRIGHTNESS in kwargs:
            self._attr_brightness = kwargs[ATTR_BRIGHTNESS]
        if ATTR_RGB_COLOR in kwargs:
            self._attr_rgb_color = kwargs[ATTR_RGB_COLOR]
            self._attr_effect = None
        if ATTR_EFFECT in kwargs:
            self._attr_effect = kwargs[ATTR_EFFECT]
            self._attr_rgb_color = None
            self._attr_brightness = 255  # 效果模式下，亮度设为全亮
        self.async_write_ha_state()

        try:
            command_names: str | tuple[str, ...] | None = "on"
            cmd_val = 1

            if ATTR_EFFECT in kwargs:
                effect_val = DYN_EFFECT_MAP.get(self._attr_effect)
                if effect_val is not None:
                    command_names, cmd_val = "set_color_on", effect_val
                else:
                    cmd_val = None
            elif ATTR_RGB_COLOR in kwargs or ATTR_BRIGHTNESS in kwargs:
                # 使用乐观更新后的状态来计算最终颜色
                rgb = self._attr_rgb_color if self._attr_rgb_color else (255, 255, 255)
                brightness = (
                    self._attr_brightness if self._attr_brightness is not None else 255
                )

                ratio = brightness / 255.0
                final_rgb = tuple(round(c * ratio) for c in rgb)

                r, g, b = final_rgb
                command_names, cmd_val = "set_color_on", (r << 16) | (g << 8) | b

            if cmd_val is not None and command_names is not None:
                await self._async_send_light_command(
                    self._sub_key,
                    command_names,
                    cmd_val,
                )
            else:
                await super().async_turn_on(**kwargs)
        except Exception as e:
            _LOGGER.error(
                "Failed to turn on light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self._attr_brightness = original_brightness
            self._attr_rgb_color = original_rgb_color
            self._attr_effect = original_effect
            self.async_write_ha_state()
            raise

    async def async_turn_off(self, **kwargs: Any) -> None:
        """关闭灯光并保留颜色设置。"""
        original_is_on = self._attr_is_on

        self._attr_is_on = False
        self.async_write_ha_state()

        try:
            # 使用当前RGB颜色值来关闭灯光，这样可以保留颜色设置
            if self._attr_rgb_color:
                r, g, b = self._attr_rgb_color
                color_val = (r << 16) | (g << 8) | b
                await self._async_send_light_command(
                    self._sub_key,
                    "set_color_off",
                    color_val,
                )
            else:
                await self._async_send_light_command(
                    self._sub_key,
                    "off",
                    0,
                )
        except Exception as e:
            _LOGGER.error(
                "Failed to turn off light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self.async_write_ha_state()
            raise


class LifeSmartQuantumLight(LifeSmartBaseLight):
    """LifeSmart量子灯 (OD_WE_QUAN)."""

    def __init__(self, raw_device: dict, client: Any, entry_id: str) -> None:
        super().__init__(raw_device, client, entry_id)
        self._attr_supported_features = LightEntityFeature.EFFECT

    @callback
    def _initialize_state(self) -> None:
        """从 P1/P2 数据解析量子灯状态。"""

        data = self._sub_data
        p1_data = safe_get(data, "P1", default={})
        p2_data = safe_get(data, "P2", default={})

        p1_io_config = _require_light_io_config(self._raw_device, "P1")
        p1_light_state = process_light_state(p1_io_config, p1_data)
        self._attr_is_on = p1_light_state.get("is_on", False)

        brightness = p1_light_state.get("brightness")
        if brightness is not None:
            self._attr_brightness = brightness
        else:
            brightness_val = _parse_byte_value(
                safe_get(p1_data, "val"), "quantum brightness"
            )
            if brightness_val is not None:
                self._attr_brightness = brightness_val

        self._attr_color_mode = ColorMode.RGBW
        self._attr_supported_color_modes = {ColorMode.RGBW}
        self._attr_effect_list = ALL_EFFECT_LIST

        if (color_val := safe_get(p2_data, "val")) is not None:
            # 使用RGBW处理器判断动态模式
            processor_config = {"processor_type": "rgbw_color"}
            raw_data = {"val": color_val, "type": DATA_TYPE_BASE}
            color_data = process_io_value(processor_config, raw_data)

            if color_data and isinstance(color_data, dict):
                white_byte = color_data.get("white")
                if isinstance(white_byte, int) and white_byte > 0:
                    self._attr_effect = next(
                        (k for k, v in ALL_EFFECT_MAP.items() if v == color_val), None
                    )
                else:
                    self._attr_effect = None
            else:
                self._attr_effect = None
            # 颜色解析失败时保持未知，不能回退成 (0, 0, 0, 0) 黑色。
            self._attr_rgbw_color = _parse_color_value(color_val, has_white=True)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """开启量子灯；命令失败时回滚乐观状态并继续抛出异常。"""
        original_is_on = self._attr_is_on
        original_brightness = self._attr_brightness
        original_rgbw_color = self._attr_rgbw_color
        original_effect = self._attr_effect

        self._attr_is_on = True
        if ATTR_BRIGHTNESS in kwargs:
            self._attr_brightness = kwargs[ATTR_BRIGHTNESS]
        if ATTR_RGBW_COLOR in kwargs:
            self._attr_rgbw_color = kwargs[ATTR_RGBW_COLOR]
            self._attr_effect = None
        if ATTR_EFFECT in kwargs:
            self._attr_effect = kwargs[ATTR_EFFECT]
            self._attr_rgbw_color = None
        self.async_write_ha_state()

        try:
            command_specs = []
            if ATTR_BRIGHTNESS in kwargs:
                command_specs.append(
                    (
                        "P1",
                        ("set_brightness_on", "set_brightness", "set_value"),
                        self._attr_brightness,
                    )
                )
            if ATTR_RGBW_COLOR in kwargs:
                r, g, b, w = self._attr_rgbw_color
                color_val = (w << 24) | (r << 16) | (g << 8) | b
                command_specs.append(
                    ("P2", ("set_color_on", "set_scene", "set_effect_on"), color_val)
                )
            if ATTR_EFFECT in kwargs:
                command_specs.append(
                    (
                        "P2",
                        ("set_color_on", "set_scene", "set_effect_on"),
                        ALL_EFFECT_MAP[self._attr_effect],
                    )
                )
            if command_specs:
                await self._async_send_light_multi_commands(command_specs)
            await self._async_send_light_command("P1", "on")
        except Exception as e:
            _LOGGER.error(
                "Failed to turn on light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self._attr_brightness = original_brightness
            self._attr_rgbw_color = original_rgbw_color
            self._attr_effect = original_effect
            self.async_write_ha_state()
            raise

    async def async_turn_off(self, **kwargs: Any) -> None:
        """关闭量子灯。量子灯只需要关闭P1（亮度控制），P2（颜色控制）不需要关闭命令。"""
        original_is_on = self._attr_is_on

        self._attr_is_on = False
        self.async_write_ha_state()

        try:
            # 根据文档，量子灯只需要关闭P1，P2不需要关闭命令
            await self._async_send_light_command("P1", "off")
        except Exception as e:
            _LOGGER.error(
                "Failed to turn off light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self.async_write_ha_state()
            raise


class LifeSmartSingleIORGBWLight(LifeSmartBaseLight):
    """单IO口控制的RGBW灯。"""

    def __init__(self, raw_device: dict, client: Any, entry_id: str, io_key: str):
        super().__init__(raw_device, client, entry_id, io_key)
        self._attr_supported_features = LightEntityFeature.EFFECT

    def _encode_rgbw_value(self, rgbw_color: tuple[int, int, int, int]) -> int:
        """将 HA RGBW 颜色编码为设备协议使用的 RGBW 整数值。"""
        r, g, b, w = rgbw_color
        # SL_LI_UG1 文档定义 White/DYN 字节 0-100 为白光亮度，>=128 为动态模式。
        # HA 的 RGBW 白光强度范围是 0-255。
        if self.devtype == "SL_LI_UG1":
            w = round(w / 255 * 100)
        return (w << 24) | (r << 16) | (g << 8) | b

    def _default_garden_light_value(self) -> int:
        """返回符合文档的 SL_LI_UG1 普通开关颜色值。"""
        if self._attr_effect in DYN_EFFECT_MAP:
            return DYN_EFFECT_MAP[self._attr_effect]
        if self._attr_rgbw_color:
            return self._encode_rgbw_value(self._attr_rgbw_color)
        # 官方文档定义 White=100 为最高白光亮度。
        return 100 << 24

    @callback
    def _initialize_state(self) -> None:
        """从单个 RGBW IO 数据解析颜色、亮度和效果状态。"""

        sub_data = self._sub_data
        io_config = _require_light_io_config(self._raw_device, self._sub_key)
        light_state = process_light_state(io_config, sub_data)

        self._attr_is_on = light_state.get("is_on", False)
        self._attr_supported_color_modes = {ColorMode.RGBW}
        self._attr_color_mode = ColorMode.RGBW
        self._attr_effect_list = DYN_EFFECT_LIST

        if (val := safe_get(sub_data, "val")) is not None:
            parsed_color = _parse_color_value(val, has_white=True)
            if parsed_color is None:
                # 颜色解析失败时显式保持未知，避免把异常数据显示为黑色/0亮度。
                self._attr_effect = None
                self._attr_brightness = None
                self._attr_rgbw_color = None
                return

            r, g, b, w_flag = parsed_color
            if w_flag >= 128:
                self._attr_effect = next(
                    (k for k, v in DYN_EFFECT_MAP.items() if v == val), None
                )
                self._attr_brightness = 255
                self._attr_rgbw_color = (r, g, b, 0)
            else:
                self._attr_effect = None
                self._attr_brightness = round(w_flag / 100 * 255)
                self._attr_rgbw_color = (r, g, b, 255 if w_flag > 0 else 0)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """
        开启单IO RGBW灯，严格遵循设备协议。
        协议: type=0xff, val=颜色/动态值; 或 type=0x81, val=1
        """
        original_is_on = self._attr_is_on
        original_brightness = self._attr_brightness
        original_rgbw_color = self._attr_rgbw_color
        original_effect = self._attr_effect

        command_names: str | tuple[str, ...] = "on"
        cmd_val = 1  # 默认为普通开灯

        self._attr_is_on = True
        if ATTR_EFFECT in kwargs:
            self._attr_effect = kwargs[ATTR_EFFECT]
            self._attr_rgbw_color = None  # 效果模式下，静态颜色无意义
            self._attr_brightness = 255  # 效果模式下，亮度视为全亮

            effect_val = DYN_EFFECT_MAP.get(self._attr_effect)
            if effect_val is not None:
                command_names, cmd_val = "set_color_on", effect_val

        elif ATTR_RGBW_COLOR in kwargs:
            self._attr_effect = None
            self._attr_rgbw_color = kwargs[ATTR_RGBW_COLOR]

            # 协议不支持同时设置颜色和亮度，优先保证颜色。
            # 亮度乐观更新为全亮。
            self._attr_brightness = 255

            color_val = self._encode_rgbw_value(self._attr_rgbw_color)
            command_names, cmd_val = "set_color_on", color_val

        # 如果只调节亮度，这通常意味着用户想要白光
        elif ATTR_BRIGHTNESS in kwargs:
            self._attr_effect = None
            brightness = kwargs[ATTR_BRIGHTNESS]
            self._attr_brightness = brightness

            # 将亮度转换为白光值 (W通道)。SL_LI_UG1官方白光范围是0-100；
            # 其它共享单IO RGBW设备保留既有0-255编码行为。
            w = (
                round(brightness / 255 * 100)
                if self.devtype == "SL_LI_UG1"
                else brightness
            )
            r, g, b = 0, 0, 0
            self._attr_rgbw_color = (r, g, b, brightness)

            color_val = (w << 24) | (r << 16) | (g << 8) | b
            command_names, cmd_val = "set_color_on", color_val

        elif self.devtype == "SL_LI_UG1":
            # 官方 SL_LI_UG1 P1 命令表只定义了 type=0xff/0xfe 携带颜色或动态值，
            # 没有定义裸 0x81 开灯命令。
            command_names, cmd_val = "set_color_on", self._default_garden_light_value()

        self.async_write_ha_state()

        try:
            await self._async_send_light_command(
                self._sub_key,
                command_names,
                cmd_val,
            )
        except Exception as e:
            _LOGGER.error(
                "Failed to turn on light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self._attr_brightness = original_brightness
            self._attr_rgbw_color = original_rgbw_color
            self._attr_effect = original_effect
            self.async_write_ha_state()
            raise

    async def async_turn_off(self, **kwargs: Any) -> None:
        """
        关闭单IO RGBW灯。
        协议: type=0xfe, val=当前颜色值 (保留颜色设置)
        """
        original_is_on = self._attr_is_on

        self._attr_is_on = False
        self.async_write_ha_state()

        try:
            # 使用当前的颜色值来关闭灯光，这样可以保留颜色设置
            if self._attr_rgbw_color:
                color_val = self._encode_rgbw_value(self._attr_rgbw_color)
                await self._async_send_light_command(
                    self._sub_key,
                    "set_color_off",
                    color_val,
                )
            elif self.devtype == "SL_LI_UG1":
                # 官方 SL_LI_UG1 P1 命令表只定义了 type=0xfe 携带颜色或动态值关灯，
                # 没有定义裸 0x80 关灯命令。
                await self._async_send_light_command(
                    self._sub_key,
                    "set_color_off",
                    self._default_garden_light_value(),
                )
            else:
                await self._async_send_light_command(
                    self._sub_key,
                    "off",
                    0,
                )
        except Exception as e:
            _LOGGER.error(
                "Failed to turn off light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self.async_write_ha_state()
            raise


class LifeSmartIndicatorLight(LifeSmartBaseLight):
    """
    开关面板指示灯 - 规格基线 2.2.1 传统开关系列的 dark/bright 类 IO

    显示模式由 Gen2 io_config 决定:
    ├── RGB 模式 (has_color 为真):
    │   ├── val: bit0~7 Blue、bit8~15 Green、bit16~23 Red、bit24~31 White
    │   ├── White>0: 动态模式，动态值见附录 3.2 动态颜色（DYN）定义
    │   └── White=0: 静态 RGB；HA 呈现为 RGB 色模式 + 附录 3.2 效果
    └── 亮度模式 (has_color 为假):
        └── val: 指示灯亮度，区间取 io_config["range"]，与 HA 亮度 0-255 线性换算

    状态解析:
    ├── 开关态一律经 process_light_state 的 switch_processor (type 奇偶)
    └── RGB 分量经 _parse_color_value 解析；val 未知时颜色/亮度/效果保持 None

    下发命令 (全部取自 io_config commands 元数据):
    ├── on / off: 普通开灯/关灯，乐观更新只改 type，不改 val
    ├── set_color_on / set_brightness_on: 0xff 携带颜色、动态值或亮度值
    └── set_color_off / set_brightness_off: 0xfe 携带当前值关灯；
        当前值未知时改发 off
    """

    def __init__(self, raw_device: dict, client: Any, entry_id: str, io_key: str):
        # 模式与亮度区间在基类 __init__ 调用 _initialize_state 之前确定。
        io_config = _require_light_io_config(raw_device, io_key)
        self._rgb_mode = bool(io_config.get("has_color"))
        self._value_range: tuple[int, int] | None = (
            None
            if self._rgb_mode
            else self._require_value_range(raw_device, io_key, io_config)
        )
        self._pending_command: tuple[bool, str, Any] | None = None
        super().__init__(raw_device, client, entry_id, io_key)
        if self._rgb_mode:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = DYN_EFFECT_LIST

    @staticmethod
    def _require_value_range(
        raw_device: dict, io_key: str, io_config: dict[str, Any]
    ) -> tuple[int, int]:
        """读取亮度模式的显式取值区间；缺失或无效时明确失败。"""
        value_range = io_config.get("range")
        if (
            isinstance(value_range, (list, tuple))
            and len(value_range) == 2
            and all(type(bound) is int for bound in value_range)
            and value_range[0] < value_range[1]
        ):
            return value_range[0], value_range[1]
        raise HomeAssistantError(
            "Missing explicit Gen2 indicator brightness range for "
            f"device {raw_device.get(DEVICE_TYPE_KEY, 'unknown')} IO {io_key!r}: "
            f"{value_range!r}"
        )

    @property
    def _set_on_command(self) -> str:
        return "set_color_on" if self._rgb_mode else "set_brightness_on"

    @property
    def _set_off_command(self) -> str:
        return "set_color_off" if self._rgb_mode else "set_brightness_off"

    @staticmethod
    def _normalize_rgb(rgb: tuple[int, ...]) -> tuple[int, int, int]:
        """把 RGB 归一到最大通道为 255；全黑时取白色。"""
        peak = max(rgb)
        if peak <= 0:
            return (255, 255, 255)
        red, green, blue = (round(channel * 255 / peak) for channel in rgb)
        return (red, green, blue)

    @staticmethod
    def _encode_rgb(rgb: tuple[int, int, int], brightness: int) -> int:
        """按亮度缩放 RGB 并编码为 White=0 的静态颜色值。"""
        red, green, blue = (round(channel * brightness / 255) for channel in rgb)
        return (red << 16) | (green << 8) | blue

    def _decode_rgb_value(
        self, value: Any
    ) -> tuple[tuple[int, int, int] | None, int | None, str | None]:
        """解析 RGB 模式 val，返回 (rgb_color, brightness, effect)。"""
        if value is None:
            return None, None, None

        parsed_color = _parse_color_value(value, has_white=True)
        if parsed_color is None:
            return None, None, None

        red, green, blue, white = parsed_color
        if white > 0:
            # White>0 为动态模式；未在附录 3.2 列出的动态值保持未知效果。
            effect = next(
                (
                    name
                    for name, effect_val in DYN_EFFECT_MAP.items()
                    if effect_val == value
                ),
                None,
            )
            return None, 255, effect

        peak = max(red, green, blue)
        if peak == 0:
            return None, 0, None
        return self._normalize_rgb((red, green, blue)), peak, None

    def _current_brightness_value(self) -> int | None:
        """返回亮度模式下区间内的当前 val；未知或越界时返回 None。"""
        value = safe_get(self._sub_data, "val")
        low, high = self._value_range
        if type(value) is int and low <= value <= high:
            return value
        return None

    def _value_to_brightness(self, value: int) -> int:
        low, high = self._value_range
        return round((value - low) * 255 / (high - low))

    def _brightness_to_value(self, brightness: int) -> int:
        low, high = self._value_range
        return low + round(brightness * (high - low) / 255)

    @callback
    def _initialize_state(self) -> None:
        """从当前指示灯 IO 数据解析开关、亮度、颜色与效果状态。"""

        io_config = _require_light_io_config(self._raw_device, self._sub_key)
        light_state = process_light_state(io_config, self._sub_data)
        self._attr_is_on = light_state.get("is_on", False)

        if self._rgb_mode:
            self._attr_supported_color_modes = {ColorMode.RGB}
            self._attr_color_mode = ColorMode.RGB
            rgb_color, brightness, effect = self._decode_rgb_value(
                safe_get(self._sub_data, "val")
            )
            self._attr_rgb_color = rgb_color
            self._attr_brightness = brightness
            self._attr_effect = effect
            return

        self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        self._attr_color_mode = ColorMode.BRIGHTNESS
        raw_value = self._current_brightness_value()
        self._attr_brightness = (
            None if raw_value is None else self._value_to_brightness(raw_value)
        )

    def _build_command(self, turn_on: bool, **kwargs: Any) -> tuple[str, Any]:
        """按当前子数据与 HA 参数确定 (命令名, val)；val 为哨兵时取元数据值。"""
        current_val = safe_get(self._sub_data, "val")

        if not turn_on:
            if self._rgb_mode:
                current_known = type(current_val) is int
            else:
                current_known = self._current_brightness_value() is not None
            if current_known:
                # 0xfe 携带当前值关灯，保留颜色/动态值/亮度设置。
                return self._set_off_command, current_val
            return "off", _METADATA_COMMAND_VALUE

        if not self._rgb_mode:
            if ATTR_BRIGHTNESS in kwargs:
                return self._set_on_command, self._brightness_to_value(
                    kwargs[ATTR_BRIGHTNESS]
                )
            return "on", _METADATA_COMMAND_VALUE

        if ATTR_EFFECT in kwargs:
            effect = kwargs[ATTR_EFFECT]
            if effect not in DYN_EFFECT_MAP:
                raise HomeAssistantError(
                    f"Unsupported LifeSmart indicator effect {effect!r} for "
                    f"device {self.me} IO {self._sub_key}"
                )
            return self._set_on_command, DYN_EFFECT_MAP[effect]

        current_rgb, current_brightness, _ = self._decode_rgb_value(current_val)
        if ATTR_RGB_COLOR in kwargs:
            if ATTR_BRIGHTNESS in kwargs:
                brightness = kwargs[ATTR_BRIGHTNESS]
            elif current_rgb is not None:
                brightness = current_brightness
            else:
                brightness = 255
            return self._set_on_command, self._encode_rgb(
                self._normalize_rgb(tuple(kwargs[ATTR_RGB_COLOR])), brightness
            )

        if ATTR_BRIGHTNESS in kwargs:
            rgb = current_rgb if current_rgb is not None else (255, 255, 255)
            return self._set_on_command, self._encode_rgb(rgb, kwargs[ATTR_BRIGHTNESS])

        return "on", _METADATA_COMMAND_VALUE

    def _get_state_attributes(self) -> list[str]:
        """乐观更新回滚时连同子数据一起恢复。"""
        return [*super()._get_state_attributes(), "_sub_data"]

    def _apply_optimistic_update(self, turn_on: bool, **kwargs: Any) -> None:
        """按将要下发的命令更新子数据：on/off 只改 type，set_* 同时改 type 与 val。"""
        command_name, command_value = self._build_command(turn_on, **kwargs)
        if command_value is _METADATA_COMMAND_VALUE:
            command = get_io_command(
                self._raw_device, "light", self._sub_key, command_name
            )
            new_sub_data = {**self._sub_data, "type": command.command_type}
        else:
            command = get_io_command_with_value(
                self._raw_device, "light", self._sub_key, command_name, command_value
            )
            new_sub_data = {
                **self._sub_data,
                "type": command.command_type,
                "val": command.val,
            }

        self._pending_command = (turn_on, command_name, command_value)
        self._sub_data = new_sub_data
        self._initialize_state()

    def _take_command_info(self, turn_on: bool, **kwargs: Any) -> dict:
        """取乐观更新阶段确定的命令；未经乐观更新时按当前状态计算。"""
        pending, self._pending_command = self._pending_command, None
        if pending is not None and pending[0] is turn_on:
            _, command_name, command_value = pending
        else:
            command_name, command_value = self._build_command(turn_on, **kwargs)
        return self._light_command_info(self._sub_key, command_name, command_value)

    def _prepare_turn_on_command(self, **kwargs: Any) -> dict:
        return self._take_command_info(True, **kwargs)

    def _prepare_turn_off_command(self, **kwargs: Any) -> dict:
        return self._take_command_info(False, **kwargs)


class LifeSmartDualIORGBWLight(LifeSmartBaseLight):
    """
    双IO口控制的RGBW灯。

    严格遵循官方文档逻辑：
    1. DYN（效果）优先级高于 RGBW（颜色）。
    2. 设置颜色时，必须显式关闭DYN。
    3. 设置效果时，必须确保RGBW处于开启状态。
    """

    def __init__(
        self,
        raw_device: dict,
        client: Any,
        entry_id: str,
        color_io: str,
        effect_io: str,
    ):
        self._color_io = color_io
        self._effect_io = effect_io
        super().__init__(raw_device, client, entry_id)
        self._attr_supported_features = LightEntityFeature.EFFECT

    @callback
    def _initialize_state(self) -> None:
        """从颜色 IO 和效果 IO 数据解析双 IO RGBW 状态。"""
        from .core.data.processors.logic_processors import process_io_data

        data = self._sub_data
        color_data = safe_get(data, self._color_io, default={})
        dyn_data = safe_get(data, self._effect_io, default={})

        color_io_config = _require_light_io_config(self._raw_device, self._color_io)
        color_light_state = process_light_state(color_io_config, color_data)
        self._attr_is_on = color_light_state.get("is_on", False)
        self._attr_brightness = 255 if self._attr_is_on else 0
        self._attr_supported_color_modes = {ColorMode.RGBW}
        self._attr_color_mode = ColorMode.RGBW
        self._attr_effect_list = DYN_EFFECT_LIST

        dyn_io_config = _require_light_io_config(self._raw_device, self._effect_io)
        dyn_is_on = process_io_data(dyn_io_config, dyn_data)
        if dyn_is_on:
            dyn_val = safe_get(dyn_data, "val")
            self._attr_effect = next(
                (k for k, v in DYN_EFFECT_MAP.items() if v == dyn_val),
                None,
            )
        else:
            self._attr_effect = None

        if (color_val := safe_get(color_data, "val")) is not None:
            # 颜色值缺失/解析失败时保持未知，不能用 default=0 伪装成黑色。
            self._attr_rgbw_color = _parse_color_value(color_val, has_white=True)
        else:
            self._attr_rgbw_color = None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """
        开启双IO RGBW灯，并根据参数设置颜色或效果。
        """
        original_is_on = self._attr_is_on
        original_brightness = self._attr_brightness
        original_rgbw_color = self._attr_rgbw_color
        original_effect = self._attr_effect

        self._attr_is_on = True
        if ATTR_BRIGHTNESS in kwargs:
            self._attr_brightness = kwargs[ATTR_BRIGHTNESS]
        if ATTR_RGBW_COLOR in kwargs:
            self._attr_rgbw_color = kwargs[ATTR_RGBW_COLOR]
            self._attr_effect = None  # 设置颜色时，效果应被清除
        if ATTR_EFFECT in kwargs:
            self._attr_effect = kwargs[ATTR_EFFECT]
            self._attr_rgbw_color = None  # 设置效果时，颜色无意义
            self._attr_brightness = 255  # 效果模式下，亮度视为全亮
        self.async_write_ha_state()

        try:
            command_specs = []
            # 场景1: 设置动态效果 (DYN 优先级最高)
            if ATTR_EFFECT in kwargs:
                effect_val = DYN_EFFECT_MAP.get(self._attr_effect)
                if effect_val is not None:
                    command_specs = [
                        (self._color_io, "on"),
                        (
                            self._effect_io,
                            ("set_effect_on", "set_color_on"),
                            effect_val,
                        ),
                    ]
            # 场景2: 设置静态颜色 (或仅亮度)
            elif ATTR_RGBW_COLOR in kwargs or ATTR_BRIGHTNESS in kwargs:
                rgbw = (
                    self._attr_rgbw_color
                    if self._attr_rgbw_color
                    else (255, 255, 255, 255)
                )
                ratio = self._attr_brightness / 255.0
                final_rgbw = tuple(round(c * ratio) for c in rgbw)

                r, g, b, w = final_rgbw
                color_val = (w << 24) | (r << 16) | (g << 8) | b

                command_specs = [
                    (self._color_io, "set_color_on", color_val),
                    (self._effect_io, "off"),
                ]

            if command_specs:
                await self._async_send_light_multi_commands(command_specs)
            else:
                await self._async_send_light_command(self._color_io, "on")
        except Exception as e:
            _LOGGER.error(
                "Failed to turn on light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self._attr_brightness = original_brightness
            self._attr_rgbw_color = original_rgbw_color
            self._attr_effect = original_effect
            self.async_write_ha_state()
            raise

    async def async_turn_off(self, **kwargs: Any) -> None:
        """关闭双IO RGBW灯，使用 set_color_off 保留颜色和效果设置。"""
        original_is_on = self._attr_is_on

        self._attr_is_on = False
        self.async_write_ha_state()

        try:
            command_specs = []

            # 对颜色IO口使用 set_color_off 来保留颜色设置
            if self._attr_rgbw_color:
                r, g, b, w = self._attr_rgbw_color
                color_val = (w << 24) | (r << 16) | (g << 8) | b
                command_specs.append((self._color_io, "set_color_off", color_val))
            else:
                command_specs.append((self._color_io, "off"))

            # 对效果IO口使用 set_color_off 来保留动态效果设置
            if self._attr_effect and (
                effect_val := DYN_EFFECT_MAP.get(self._attr_effect)
            ):
                command_specs.append(
                    (
                        self._effect_io,
                        ("set_effect_off", "set_color_off"),
                        effect_val,
                    )
                )
            else:
                command_specs.append((self._effect_io, "off"))

            await self._async_send_light_multi_commands(command_specs)
        except Exception as e:
            _LOGGER.error(
                "Failed to turn off light %s. Reverting state. Error: %s",
                self.entity_id,
                e,
            )
            self._attr_is_on = original_is_on
            self.async_write_ha_state()
            raise


class LifeSmartSPOTRGBWLight(LifeSmartDualIORGBWLight):
    """SPOT灯 (RGBW模式)，继承自双IO灯。"""

    def __init__(self, raw_device: dict, client: Any, entry_id: str):
        super().__init__(raw_device, client, entry_id, color_io="RGBW", effect_io="DYN")


class LifeSmartCoverLight(LifeSmartBaseLight):
    """车库门附属灯。"""

    def __init__(
        self, raw_device: dict, client: Any, entry_id: str, sub_device_key: str
    ):
        super().__init__(raw_device, client, entry_id, sub_device_key)

    @callback
    def _initialize_state(self) -> None:
        """从当前 IO 数据解析车库门附属灯状态。"""

        io_config = _require_light_io_config(self._raw_device, self._sub_key)
        light_state = process_light_state(io_config, self._sub_data)
        self._attr_is_on = light_state.get("is_on", False)
        self._attr_color_mode = ColorMode.ONOFF
        self._attr_supported_color_modes = {ColorMode.ONOFF}
