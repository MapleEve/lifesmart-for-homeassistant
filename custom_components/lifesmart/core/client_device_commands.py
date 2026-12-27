"""LifeSmart 客户端高层设备命令构造 Mixin（窗帘与温控）。

本模块承接 ``LifeSmartClientBase`` 中依赖 Gen2 解析器元数据的 7 个高层设备控制方法
（窗帘开/关/停/设位置与温控模式/温度/风速）及其辅助解析函数。
解析器与平台识别通过基类钩子 ``_get_device_resolver`` / ``_is_cover`` /
``_get_device_effective_type`` 获取，保持既有 ``client_base`` 测试 patch 路径兼容。
"""

from typing import Any

from homeassistant.components.climate import HVACMode
from homeassistant.exceptions import HomeAssistantError

from . import const as lifesmart_const
from .config.device_specs import (
    REVERSE_F_HVAC_MODE_MAP,
    REVERSE_LIFESMART_CP_AIR_HVAC_MODE_MAP,
    REVERSE_LIFESMART_HVAC_MODE_MAP,
)
from .log_redaction import get_logger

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


class DeviceCommandMixin:
    """窗帘与温控设备高层控制命令构造 Mixin。"""

    # --------------------------------------------------------------------------
    # 窗帘/覆盖物控制 (Cover/Curtain Control)
    # --------------------------------------------------------------------------

    async def open_cover_async(self, agt: str, me: str, device: dict) -> int:
        """开启窗帘或车库门 - 覆盖类设备的开启操作。

        仅执行解析器返回的显式 Generation 2 cover 命令配置，不从旧格式或设备类型
        生成隐式控制命令。
        """
        if not self._is_cover(device):
            device_type = self._get_device_effective_type(device)
            _LOGGER.warning("设备类型 %s 不支持cover平台操作", device_type)
            return -1

        device_type = self._get_device_effective_type(device)

        # 通过 DeviceResolver 统一接口读取设备映射。
        resolver = self._get_device_resolver()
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
        if not self._is_cover(device):
            _LOGGER.warning(COVER_PLATFORM_NOT_SUPPORTED)
            return -1

        device_type = self._get_device_effective_type(device)

        # 获取设备映射配置
        resolver = self._get_device_resolver()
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
        if not self._is_cover(device):
            _LOGGER.warning(COVER_PLATFORM_NOT_SUPPORTED)
            return -1

        device_type = self._get_device_effective_type(device)

        # 获取设备映射配置
        resolver = self._get_device_resolver()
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
        if not self._is_cover(device):
            _LOGGER.warning(COVER_PLATFORM_NOT_SUPPORTED)
            return -1

        device_type = self._get_device_effective_type(device)

        # 获取设备映射配置
        resolver = self._get_device_resolver()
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

    async def async_set_climate_hvac_mode(
        self,
        agt: str,
        me: str,
        device: dict,
        hvac_mode: HVACMode,
        current_val: int = 0,
    ) -> int:
        """设置温控设备的 HVAC 模式。"""
        device_type = self._get_device_effective_type(device)

        # 获取设备映射配置；strict Gen2 不为未知/不支持设备生成隐式命令。
        resolver = self._get_device_resolver()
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
        """设置温控设备的目标温度（0.1°C 精度，下发值 ``int(temp * 10)``）。"""
        temp_val = int(temp * 10)
        device_type = self._get_device_effective_type(device)

        # 获取设备映射配置；strict Gen2 不为未知/不支持设备生成隐式命令。
        resolver = self._get_device_resolver()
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
        """设置温控设备的风扇模式。"""
        device_type = self._get_device_effective_type(device)

        # 获取设备映射配置；strict Gen2 不为未知/不支持设备生成隐式命令。
        resolver = self._get_device_resolver()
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
