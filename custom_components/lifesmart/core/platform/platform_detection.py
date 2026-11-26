"""
LifeSmart 平台检测工具模块。

此模块专门负责设备平台检测和映射功能。
按照HA规范，将工具函数从业务逻辑中分离出来。

现在使用新的mapping引擎，消除了硬编码的业务逻辑。
由 @MapleEve 初始创建和维护

主要功能:
- 设备平台检测和映射
- 动态分类设备处理
- 多平台设备支持
- 子设备检测和过滤
- Bitmask多设备生成支持
"""

from typing import Any

from ..resolver import get_device_resolver


def safe_get(data: dict | list, *path, default: Any = None) -> Any:
    """
    安全地从嵌套字典/列表中获取值。

    从helpers.py迁移，用于安全地访问嵌套数据结构。

    Args:
        data: 要访问的数据结构
        *path: 访问路径，可以是多个键/索引
        default: 找不到时返回的默认值

    Returns:
        找到的值或默认值

    Example:
        safe_get({"a": {"b": 1}}, "a", "b") -> 1
        safe_get({"a": {"b": 1}}, "a", "c", default=0) -> 0
    """
    try:
        current = data
        for key in path:
            if isinstance(current, dict) and key in current:
                current = current[key]
            elif (
                isinstance(current, list)
                and isinstance(key, int)
                and -len(current) <= key < len(current)
            ):
                current = current[key]
            else:
                return default
        return current
    except (KeyError, IndexError, TypeError):
        return default


def get_device_platform_mapping(device: dict) -> dict[str, list[str]]:
    """
    根据设备的IO特征获取它支持的平台映射。

    这个函数现在使用新的mapping引擎，支持动态分类设备和复杂业务逻辑。
    单个物理设备可以使用不同IO口支持多个平台。

    严格依赖 Gen2 resolver 输出；未知设备或未匹配动态模式返回空映射。

    Args:
        device: 设备字典，包含设备的基本信息和数据。

    Returns:
        返回平台名称到IO口列表的映射，例如:
        {
            "switch": ["P1"],
            "sensor": ["P2"]
        }
    """
    # 处理 int 类型的 devtype
    device_type = device.get("devtype", "")
    if isinstance(device_type, int):
        device_type = str(device_type)
        device = {**device, "devtype": device_type}

    # 使用新的mapping引擎解析设备映射
    resolver = get_device_resolver()
    resolution_result = resolver.resolve_device_config(device)

    # 从ResolutionResult中提取DeviceConfig
    device_config = resolution_result.device_config if resolution_result else None
    mapping_result = device_config.platforms if device_config else {}

    # 处理映射结果，合并 switch 和 switch_extra 到 switch 平台
    if mapping_result:
        final_platforms = {}

        for platform_name, ios in mapping_result.items():
            if platform_name in ["name", "_device_mode", "_error"]:
                continue

            if isinstance(ios, dict):
                final_platforms[platform_name] = list(ios.keys())
            elif isinstance(ios, list):
                final_platforms[platform_name] = ios

        # 特殊处理: 合并 switch_extra 到 switch
        if "switch_extra" in final_platforms:
            if "switch" not in final_platforms:
                final_platforms["switch"] = []
            final_platforms["switch"].extend(final_platforms["switch_extra"])
            del final_platforms["switch_extra"]

        # Root dynamic sensor P1 is preserved in resolver output as mode metadata,
        # but SL_P/SL_JEMA should not be classified as HA sensor entities in
        # switch/cover/free modes.
        if device_type in {"SL_P", "SL_JEMA"} and final_platforms.get("sensor") == [
            "P1"
        ]:
            del final_platforms["sensor"]

        # 如果有结果，返回
        if final_platforms:
            return final_platforms

    # 完全依赖映射引擎；未匹配时返回空映射。
    return {}


def is_binary_sensor(device: dict) -> bool:
    """检查设备是否支持binary_sensor平台。"""
    platforms = get_device_platform_mapping(device)
    return "binary_sensor" in platforms


def is_climate(device: dict) -> bool:
    """检查设备是否支持climate平台。"""
    platforms = get_device_platform_mapping(device)
    return "climate" in platforms


def is_cover(device: dict) -> bool:
    """检查设备是否支持cover平台。"""
    platforms = get_device_platform_mapping(device)
    return "cover" in platforms


def is_light(device: dict) -> bool:
    """检查设备是否支持light平台。"""
    platforms = get_device_platform_mapping(device)
    return "light" in platforms


def is_sensor(device: dict) -> bool:
    """检查设备是否支持sensor平台。"""
    platforms = get_device_platform_mapping(device)
    return "sensor" in platforms


def is_switch(device: dict) -> bool:
    """检查设备是否支持switch平台。"""
    platforms = get_device_platform_mapping(device)
    return "switch" in platforms


def get_binary_sensor_subdevices(device: dict) -> list[str]:
    """
    获取设备的binary_sensor子设备列表。

    增强版本：支持bitmask多设备生成。
    """
    # 获取基础平台映射
    platforms = get_device_platform_mapping(device)
    basic_subdevices = platforms.get("binary_sensor", [])

    # 获取bitmask扩展的子设备
    expanded_mapping = expand_bitmask_subdevices(device, "binary_sensor")
    expanded_subdevices = expanded_mapping.get("binary_sensor", [])

    # 合并并去重既有基础子设备（优先使用扩展版本）
    return expanded_subdevices if expanded_subdevices else basic_subdevices


def get_climate_subdevices(device: dict) -> list[str]:
    """获取设备的climate子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("climate", [])


def _get_cover_control_mapping(device: dict) -> dict[str, str]:
    """从当前设备配置解析 cover 控制映射。"""
    resolver = get_device_resolver()
    resolution_result = resolver.resolve_device_config(device)
    device_config = resolution_result.device_config if resolution_result else None
    raw_mapping = device_config.source_mapping if device_config else None
    if not isinstance(raw_mapping, dict):
        return {}

    cover_features = raw_mapping.get("cover_features", {})
    control_mapping = cover_features.get("control_mapping", {})
    if isinstance(control_mapping, dict):
        return {
            action: io_key
            for action, io_key in control_mapping.items()
            if isinstance(action, str) and isinstance(io_key, str)
        }

    return {}


def get_cover_subdevices(device: dict) -> list[str]:
    """获取设备的cover子设备列表。

    对于无位置反馈的窗帘设备，只返回主控制实体对应的开启控制口。
    """
    platforms = get_device_platform_mapping(device)
    cover_subdevices = platforms.get("cover", [])

    control_mapping = _get_cover_control_mapping(device)
    if control_mapping:
        open_io = control_mapping.get("open")
        if open_io and open_io in cover_subdevices:
            return [open_io]
        return []

    return cover_subdevices


def get_light_subdevices(device: dict) -> list[str]:
    """获取设备的light子设备列表。

    统一处理所有灯光设备，从平台映射中获取子设备列表。
    对于由多个IO共同组成单个灯实体的设备，仅返回主实体IO，
    同时保留不属于辅助控制口的独立灯光IO。
    """
    platforms = get_device_platform_mapping(device)
    light_subdevices = platforms.get("light", [])

    if not light_subdevices:
        return []

    resolver = get_device_resolver()
    platform_config = resolver.get_platform_config(device, "light")
    if not isinstance(platform_config, dict) or not platform_config:
        return light_subdevices

    composite_data_types = {
        "dual_rgbw_light",
        "spot_rgbw_light",
        "spot_rgb_light",
        "quantum_light",
        "dimmer_light",
    }
    helper_only_data_types = {
        "dynamic_effect",
        "generic",
        "color_temperature",
    }

    composite_keys = [
        io_key
        for io_key, io_config in platform_config.items()
        if isinstance(io_config, dict)
        and io_config.get("data_type") in composite_data_types
        and io_key in light_subdevices
    ]
    if not composite_keys:
        return light_subdevices

    filtered_keys = [
        io_key
        for io_key, io_config in platform_config.items()
        if io_key in light_subdevices
        and isinstance(io_config, dict)
        and io_config.get("data_type") not in helper_only_data_types
    ]
    return filtered_keys or composite_keys


def get_sensor_subdevices(device: dict) -> list[str]:
    """获取设备的sensor子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("sensor", [])


def get_switch_subdevices(device: dict) -> list[str]:
    """获取设备的switch子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("switch", [])


def get_camera_subdevices(device: dict) -> list[str]:
    """获取设备的camera子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("camera", [])


def get_air_quality_subdevices(device: dict) -> list[str]:
    """获取设备的air_quality子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("air_quality", [])


def get_siren_subdevices(device: dict) -> list[str]:
    """获取设备的siren子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("siren", [])


def get_scene_subdevices(device: dict) -> list[str]:
    """获取设备的scene子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("scene", [])


def get_valve_subdevices(device: dict) -> list[str]:
    """获取设备的valve子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("valve", [])


def get_button_subdevices(device: dict) -> list[str]:
    """获取设备的button子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("button", [])


def get_fan_subdevices(device: dict) -> list[str]:
    """获取设备的fan子设备列表。"""
    platforms = get_device_platform_mapping(device)
    return platforms.get("fan", [])


def is_camera(device: dict) -> bool:
    """检查设备是否支持camera平台。"""
    platforms = get_device_platform_mapping(device)
    return "camera" in platforms


def is_air_quality(device: dict) -> bool:
    """检查设备是否支持air_quality平台。"""
    platforms = get_device_platform_mapping(device)
    return "air_quality" in platforms


def is_siren(device: dict) -> bool:
    """检查设备是否支持siren平台。"""
    platforms = get_device_platform_mapping(device)
    return "siren" in platforms


def is_scene(device: dict) -> bool:
    """检查设备是否支持scene平台。"""
    platforms = get_device_platform_mapping(device)
    return "scene" in platforms


def is_valve(device: dict) -> bool:
    """检查设备是否支持valve平台。"""
    platforms = get_device_platform_mapping(device)
    return "valve" in platforms


def is_button(device: dict) -> bool:
    """检查设备是否支持button平台。"""
    platforms = get_device_platform_mapping(device)
    return "button" in platforms


def is_fan(device: dict) -> bool:
    """检查设备是否支持fan平台。"""
    platforms = get_device_platform_mapping(device)
    return "fan" in platforms


def expand_wildcard_ios(io_pattern: str, device_data: dict) -> list[str]:
    """
    展开IO通配符模式。

    从helpers.py迁移，用于处理IO口通配符扩展。

    Args:
        io_pattern: IO模式，如"P*"或"L*"
        device_data: 设备数据字典

    Returns:
        匹配的IO口列表

    Example:
        expand_wildcard_ios("P*", {"P1": {}, "P2": {}, "L1": {}}) -> ["P1", "P2"]
    """
    if "*" not in io_pattern:
        return [io_pattern] if io_pattern in device_data else []

    # 简单的通配符匹配
    prefix = io_pattern.rstrip("*")
    matching_ios = []

    for io_key in device_data.keys():
        if io_key.startswith(prefix):
            matching_ios.append(io_key)

    return sorted(matching_ios)


def get_device_effective_type(device: dict) -> str:
    """
    获取设备的有效类型。

    从helpers.py迁移，用于处理版本化设备类型。

    Args:
        device: 设备字典

    Returns:
        有效的设备类型字符串
    """
    device_type = device.get("devtype", "")

    # 检查是否是版本化设备
    if device_type and "_V" in device_type.upper():
        return device_type

    # 检查fullCls字段以确定版本
    full_cls = device.get("fullCls", "")
    normalized_full_cls = str(full_cls).upper()
    if full_cls and device_type:
        if f"{device_type}_V1".upper() in normalized_full_cls:
            return f"{device_type}_V1"
        elif f"{device_type}_V2".upper() in normalized_full_cls:
            return f"{device_type}_V2"

    return device_type


def is_momentary_button_device(
    device_type: str, sub_key: str, device_data: dict | None = None
) -> bool:
    """
    判断是否为瞬时按钮设备。

    从binary_sensor.py的_is_momentary_button_device方法迁移而来，
    现在使用mapping驱动判断设备是否为瞬时按钮类型。

    Args:
        device_type: 设备类型
        sub_key: 子设备键名

    Returns:
        是否为瞬时按钮设备
    """
    # 使用mapping引擎获取设备配置
    resolver = get_device_resolver()
    binary_sensor_config = resolver.get_platform_config(
        {"devtype": device_type, "data": device_data or {}}, "binary_sensor"
    )

    # 根据IO配置判断是否为瞬时按钮
    if not binary_sensor_config:
        return False

    io_config = binary_sensor_config.get(sub_key)
    if not isinstance(io_config, dict):
        return False

    return bool(io_config.get("momentary", False))


def get_binary_sensor_io_config(device: dict, sub_key: str) -> dict:
    """
    获取binary_sensor IO口的配置信息。

    增强版本：支持bitmask虚拟子设备配置获取。

    从 Gen2 设备规格中提取指定IO口的binary_sensor配置。

    Args:
        device: 设备字典
        sub_key: IO口键名，可能是虚拟子设备键

    Returns:
        IO口的配置字典，包含device_class等信息
    """
    # 检查是否为bitmask虚拟子设备
    if is_bitmask_virtual_subdevice(sub_key):
        return get_bitmask_virtual_subdevice_config(device, sub_key)

    # 原始逻辑：从映射引擎获取配置
    device_type = get_device_effective_type(device)
    resolver = get_device_resolver()
    binary_sensor_config = resolver.get_platform_config(
        {"devtype": device_type, "data": device.get("data", {})}, "binary_sensor"
    )

    # 获取binary_sensor平台的原生Gen2 IO配置。
    if not binary_sensor_config:
        return {}

    io_config = binary_sensor_config.get(sub_key)
    if not isinstance(io_config, dict) or not io_config.get("description"):
        return {}

    return {
        "description": io_config.get("description"),
        "data_type": io_config.get("data_type"),
        "cmd_type": io_config.get("cmd_type"),
        "idx": io_config.get("idx"),
        "device_class": io_config.get("device_class"),
        "friendly_name": io_config.get("friendly_name"),
        "state_class": io_config.get("state_class"),
        "unit_of_measurement": io_config.get("unit_of_measurement"),
        "conversion": io_config.get("conversion"),
        "processor_type": io_config.get("processor_type"),
        "attribute_generator": io_config.get("attribute_generator"),
        "attribute_config": io_config.get("attribute_config"),
        "icon": io_config.get("icon"),
        "entity_category": io_config.get("entity_category"),
        "value_template": io_config.get("value_template"),
        "state_mapping": io_config.get("state_mapping"),
    }


def expand_bitmask_subdevices(
    device: dict, platform: str = "binary_sensor"
) -> dict[str, list[str]]:
    """
    扩展ALM类型的IO口为多个虚拟子设备。

    使用新的ALM数据处理器架构，基于配置驱动的原则。
    例如：ALM字段生成ALM_bit0, ALM_bit1, ALM_bit2等子设备。

    Args:
        device: 设备字典，包含设备信息和数据
        platform: 目标平台名称

    Returns:
        扩展后的平台映射，格式: {"平台名": ["io1", "虚拟io1", "虚拟io2", ...]}
    """
    from ..data.processors.data_processors import is_alm_io_port, get_alm_subdevices
    from ..resolver import get_device_resolver

    device_data = device.get("data", {})

    # 获取 Gen2 resolver 产出的原生平台 IO 配置。不要读取旧 top-level
    # device_specs[platform] shape；当前生产规格在 platforms.<platform>.io_configs
    # 下声明 IO，并由 resolver 规范化为平台 -> IO 字典。
    platform_config = get_device_resolver().get_platform_config(device, platform)

    if not platform_config:
        return {}

    expanded_mapping = {platform: []}

    # 检查每个IO口是否为ALM类型
    for io_port, io_config in platform_config.items():
        if not isinstance(io_config, dict):
            continue

        # 检查是否存在实际数据
        if io_port not in device_data:
            continue

        # 添加原始IO口
        expanded_mapping[platform].append(io_port)

        # 检查是否为ALM IO口
        if is_alm_io_port(io_port):
            # 获取ALM虚拟子设备
            virtual_subdevices = get_alm_subdevices()

            # 添加虚拟子设备到映射中
            for virtual_key in virtual_subdevices.keys():
                expanded_mapping[platform].append(virtual_key)

    return expanded_mapping


def get_bitmask_virtual_subdevice_config(device: dict, virtual_key: str) -> dict:
    """
    获取ALM虚拟子设备的配置。

    使用新的ALM数据处理器架构，基于配置驱动的原则。

    Args:
        device: 设备字典
        virtual_key: 虚拟子设备键，如"ALM_bit0"

    Returns:
        虚拟子设备的配置字典
    """
    from ..data.processors.data_processors import is_alm_io_port, get_alm_subdevices

    # 解析虚拟键格式: {IO口}_bit{位号}
    if "_bit" not in virtual_key:
        return {}

    source_io_port = virtual_key.split("_bit")[0]

    # 检查是否为ALM IO口
    if not is_alm_io_port(source_io_port):
        return {}

    # 获取ALM虚拟子设备配置
    virtual_subdevices = get_alm_subdevices()

    return virtual_subdevices.get(virtual_key, {})


def is_switch_subdevice(device_type: str, sub_key: str) -> bool:
    """检查是否为开关子设备。

    Args:
        device_type: 设备类型
        sub_key: 子设备键名

    Returns:
        是否为开关子设备
    """
    # 处理大小写转换
    normalized_sub_key = sub_key.upper() if sub_key.lower() == "o" else sub_key

    mock_device = {"devtype": device_type, "data": {normalized_sub_key: {"val": 1}}}
    subdevices = get_switch_subdevices(mock_device)

    return normalized_sub_key in subdevices


def is_binary_sensor_subdevice(device_type: str, sub_key: str) -> bool:
    """检查是否为二进制传感器子设备。

    Args:
        device_type: 设备类型
        sub_key: 子设备键名

    Returns:
        是否为二进制传感器子设备
    """
    # 处理大小写转换
    normalized_sub_key = sub_key.upper() if sub_key.lower() == "o" else sub_key

    mock_device = {"devtype": device_type, "data": {normalized_sub_key: {"val": 1}}}
    subdevices = get_binary_sensor_subdevices(mock_device)

    return normalized_sub_key in subdevices


def is_cover_subdevice(device_type: str, sub_key: str) -> bool:
    """检查是否为窗帘子设备。

    Args:
        device_type: 设备类型
        sub_key: 子设备键名

    Returns:
        是否为窗帘子设备
    """
    # 处理大小写转换
    normalized_sub_key = sub_key.upper() if sub_key.lower() == "o" else sub_key

    control_mapping = _get_cover_control_mapping({"devtype": device_type, "data": {}})
    if normalized_sub_key in control_mapping.values():
        return True

    mock_device = {"devtype": device_type, "data": {normalized_sub_key: {"val": 1}}}
    subdevices = get_cover_subdevices(mock_device)

    return normalized_sub_key in subdevices


def is_light_subdevice(device_type: str, sub_key: str) -> bool:
    """检查是否为灯光子设备。

    Args:
        device_type: 设备类型
        sub_key: 子设备键名

    Returns:
        是否为灯光子设备
    """
    # 处理大小写转换
    normalized_sub_key = sub_key.upper() if sub_key.lower() == "o" else sub_key

    mock_device = {"devtype": device_type, "data": {normalized_sub_key: {"val": 1}}}
    subdevices = get_light_subdevices(mock_device)

    return normalized_sub_key in subdevices


def is_sensor_subdevice(device_type: str, sub_key: str) -> bool:
    """检查是否为传感器子设备。

    Args:
        device_type: 设备类型
        sub_key: 子设备键名

    Returns:
        是否为传感器子设备
    """
    # 处理大小写转换
    normalized_sub_key = sub_key.upper() if sub_key.lower() == "o" else sub_key

    mock_device = {"devtype": device_type, "data": {normalized_sub_key: {"val": 1}}}
    subdevices = get_sensor_subdevices(mock_device)

    return normalized_sub_key in subdevices


def is_bitmask_virtual_subdevice(sub_key: str) -> bool:
    """
    判断是否为bitmask虚拟子设备。

    Args:
        sub_key: 子设备键名

    Returns:
        是否为虚拟子设备
    """
    return "_bit" in sub_key and sub_key.split("_bit")[-1].isdigit()
