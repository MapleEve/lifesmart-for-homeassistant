"""LifeSmart 集成的服务。

服务在 `async_setup` 注册一次，与 config entry 是否加载无关。
配置项级服务由必填的 `config_entry_id` 指定目标 entry，调用时解析为该 entry
的 hub 客户端；press_switch 是 switch 实体动作，由实体自身下发。
查询与返回载荷的服务通过 `SupportsResponse` 与 `async_run_query` 返回 JSON
对象（dict）；凭据错误（10005、10006）时对目标 entry 发起重新认证。
"""

import voluptuous as vol

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.helpers import service

from ..core.const import DOMAIN
from .automation import SERVICES as AUTOMATION_SERVICES
from .device import SERVICES as DEVICE_SERVICES
from .ir import SERVICES as IR_SERVICES
from .security_lock import SERVICES as SECURITY_LOCK_SERVICES
from .validators import ServiceSpec, _coerce_int_or_hex
from .zigbee import SERVICES as ZIGBEE_SERVICES

# 点动命令的 val 是 32 位整数，单位 100ms（规格 PDF 第 13 页）。PDF 没有写是否带符号，
# 上限取两种理解都能表示的 0x7FFFFFFF。不足 100ms 的按 1 下发，与 main 相同。
_MAX_PRESS_DURATION_MS = 0x7FFFFFFF * 100

PRESS_SWITCH_SCHEMA = {
    vol.Optional("duration", default=1000): vol.All(
        vol.Coerce(int), vol.Range(min=0, max=_MAX_PRESS_DURATION_MS)
    ),
}

_ALL_SERVICES: tuple[ServiceSpec, ...] = (
    *DEVICE_SERVICES,
    *IR_SERVICES,
    *ZIGBEE_SERVICES,
    *AUTOMATION_SERVICES,
    *SECURITY_LOCK_SERVICES,
)

__all__ = [
    "ServiceSpec",
    "_coerce_int_or_hex",
    "async_setup_services",
]


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """注册 LifeSmart 服务。"""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        "press_switch",
        entity_domain=SWITCH_DOMAIN,
        schema=PRESS_SWITCH_SCHEMA,
        func="async_press",
    )
    for spec in _ALL_SERVICES:
        if spec.admin_only:
            service.async_register_admin_service(
                hass,
                DOMAIN,
                spec.name,
                spec.handler,
                schema=spec.schema,
                supports_response=spec.supports_response,
            )
        elif spec.supports_response is SupportsResponse.NONE:
            hass.services.async_register(
                DOMAIN,
                spec.name,
                spec.handler,
                schema=spec.schema,
            )
        else:
            hass.services.async_register(
                DOMAIN,
                spec.name,
                spec.handler,
                schema=spec.schema,
                supports_response=spec.supports_response,
            )
