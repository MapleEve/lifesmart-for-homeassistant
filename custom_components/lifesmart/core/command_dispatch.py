"""命令元数据解析与统一下发入口。"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import const as lifesmart_const
from .const import DOMAIN
from .exceptions import LifeSmartAPIError
from .hub import is_credential_error

if TYPE_CHECKING:
    from .hub import LifeSmartConfigEntry


def resolve_command_type(command_type: Any) -> int:
    if isinstance(command_type, int):
        return command_type
    if isinstance(command_type, str) and command_type.startswith("CMD_TYPE_"):
        resolved = getattr(lifesmart_const, command_type, None)
        if isinstance(resolved, int):
            return resolved
    raise HomeAssistantError(f"Invalid Gen2 command type: {command_type!r}")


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
