"""命令元数据解析与统一下发入口。"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any, TypeVar

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import const as lifesmart_const
from .const import DOMAIN
from .error_mapping import is_credential_error
from .exceptions import LifeSmartAPIError

if TYPE_CHECKING:
    from .hub import LifeSmartConfigEntry

_T = TypeVar("_T")


def resolve_command_type(command_type: Any) -> int:
    if isinstance(command_type, int):
        return command_type
    if isinstance(command_type, str) and command_type.startswith("CMD_TYPE_"):
        resolved = getattr(lifesmart_const, command_type, None)
        if isinstance(resolved, int):
            return resolved
    raise HomeAssistantError(f"Invalid command type: {command_type!r}")


async def async_run_query(
    hass: HomeAssistant, entry: LifeSmartConfigEntry, query: Awaitable[_T]
) -> _T:
    """执行返回结构化载荷的客户端调用，共享与命令下发一致的异常映射。

    凭据错误（10005、10006）触发目标 entry 的 reauth 并转为 auth_error；
    10004 与其余 LifeSmartAPIError 转为 api_error（不触发 reauth）；
    OSError 转为 communication_error；其余异常（含 HomeAssistantError）原样上抛。
    """
    try:
        return await query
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


async def _raise_for_command(
    hass: HomeAssistant, entry: LifeSmartConfigEntry, command: Awaitable[int]
) -> int:
    """等待客户端命令并映射错误；正常返回时返回码为 0（int）。"""
    result = await async_run_query(hass, entry, command)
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
