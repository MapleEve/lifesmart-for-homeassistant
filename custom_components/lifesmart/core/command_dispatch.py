"""命令元数据解析与统一下发入口。"""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import const as lifesmart_const
from .const import DOMAIN
from .exceptions import LifeSmartAPIError
from .hub import is_credential_error
from .resolver import get_device_resolver

if TYPE_CHECKING:
    from .hub import LifeSmartConfigEntry


@dataclass(frozen=True)
class ResolvedIOCommand:
    """从第二代设备输入输出口配置解析出的命令元数据。"""

    idx: str
    command_type: int
    val: Any


def resolve_command_type(command_type: Any) -> int:
    if isinstance(command_type, int):
        return command_type
    if isinstance(command_type, str) and command_type.startswith("CMD_TYPE_"):
        resolved = getattr(lifesmart_const, command_type, None)
        if isinstance(resolved, int):
            return resolved
    raise HomeAssistantError(f"Invalid Gen2 command type: {command_type!r}")


def _get_command_metadata(
    device: dict[str, Any],
    platform: str,
    io_key: str,
    command_name: str,
) -> dict[str, Any]:
    """返回指定 Gen2 IO 命令的原始元数据。"""
    resolver = get_device_resolver()
    io_config = resolver.get_io_config(device, platform, io_key)
    if not isinstance(io_config, dict):
        raise HomeAssistantError(
            f"No {platform} IO config found for device "
            f"{device.get('me', 'unknown')} IO {io_key}"
        )

    commands = io_config.get("commands")
    if not isinstance(commands, dict) or command_name not in commands:
        raise HomeAssistantError(
            f"No {platform}.{io_key}.{command_name} command metadata found "
            f"for device {device.get('me', 'unknown')}"
        )

    command = commands[command_name]
    if not isinstance(command, dict):
        raise HomeAssistantError(
            f"Invalid {platform}.{io_key}.{command_name} command metadata "
            f"for device {device.get('me', 'unknown')}"
        )
    return command


def _resolve_io_command(
    device: dict[str, Any],
    platform: str,
    io_key: str,
    command_name: str,
    value: Any,
) -> ResolvedIOCommand:
    """使用显式命令值解析命令类型/IO 口。"""
    command = _get_command_metadata(device, platform, io_key, command_name)
    return ResolvedIOCommand(
        idx=str(command.get("idx", io_key)),
        command_type=resolve_command_type(command.get("type")),
        val=value,
    )


def get_io_command(
    device: dict[str, Any],
    platform: str,
    io_key: str,
    command_name: str,
) -> ResolvedIOCommand:
    """返回已解析的平台输入输出口命令元数据。

    固定写入命令必须在 device_specs.py 的 commands 元数据中显式声明 val；
    运行时不得用调用方默认值补齐缺失元数据。
    """
    command = _get_command_metadata(device, platform, io_key, command_name)
    if "val" not in command:
        raise HomeAssistantError(
            f"Gen2 command {platform}.{io_key}.{command_name} for device "
            f"{device.get('me', 'unknown')} is missing required val"
        )
    return _resolve_io_command(device, platform, io_key, command_name, command["val"])


def get_io_command_with_value(
    device: dict[str, Any],
    platform: str,
    io_key: str,
    command_name: str,
    value: Any,
) -> ResolvedIOCommand:
    """解析动态 HA service 写入命令，使用调用方提供的显式运行时值。"""
    return _resolve_io_command(device, platform, io_key, command_name, value)


async def async_send_io_command_with_value(
    client: Any,
    device: dict[str, Any],
    platform: str,
    io_key: str,
    command_name: str,
    value: Any,
) -> int:
    """使用显式运行时值解析并下发动态 HA service 命令。"""
    command = get_io_command_with_value(device, platform, io_key, command_name, value)
    result = await client.async_send_single_command(
        device["agt"],
        device["me"],
        command.idx,
        command.command_type,
        command.val,
    )
    if result != 0:
        raise HomeAssistantError(
            f"LifeSmart command failed for device {device.get('me', 'unknown')} "
            f"{platform}.{io_key}.{command_name}: result={result!r}"
        )
    return result


async def async_send_io_command(
    client: Any,
    device: dict[str, Any],
    platform: str,
    io_key: str,
    command_name: str,
) -> int:
    """解析并下发命令，强制执行 LifeSmart 返回码契约。

    LifeSmart 客户端成功时返回 0。任何非 0 返回码都表示命令失败，必须以
    HomeAssistantError 暴露给调用方，确保所有写入路径遵守同一契约：
    写入失败后不得继续更新本地状态。
    """
    command = get_io_command(device, platform, io_key, command_name)
    result = await client.async_send_single_command(
        device["agt"],
        device["me"],
        command.idx,
        command.command_type,
        command.val,
    )
    if result != 0:
        raise HomeAssistantError(
            f"LifeSmart command failed for device {device.get('me', 'unknown')} "
            f"{platform}.{io_key}.{command_name}: result={result!r}"
        )
    return result


async def _raise_for_command(
    hass: HomeAssistant, entry: LifeSmartConfigEntry, command: Awaitable[int]
) -> int:
    """等待客户端命令并映射错误；正常返回时返回码为 0（int）。"""
    try:
        result = await command
    except LifeSmartAPIError as err:
        if is_credential_error(err):
            entry.async_start_reauth(hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="auth_error",
                translation_placeholders={"error": str(err)},
            ) from err
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="api_error",
            translation_placeholders={"error": str(err)},
        ) from err
    except OSError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="communication_error",
            translation_placeholders={"error": str(err)},
        ) from err
    if result != 0:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"code": str(result)},
        )
    return result


async def async_run_command(
    hass: HomeAssistant, entry: LifeSmartConfigEntry, command: Awaitable[int]
) -> None:
    """服务与实体命令共用的下发入口。"""
    await _raise_for_command(hass, entry, command)
