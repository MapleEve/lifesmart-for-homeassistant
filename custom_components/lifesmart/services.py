"""LifeSmart 集成的服务。

服务在 `async_setup` 注册一次，与 config entry 是否加载无关。
send_ir_keys、send_ackeys、trigger_scene 由必填的 `config_entry_id` 指定目标 entry，
调用时解析为该 entry 的 hub 客户端；press_switch 是 switch 实体动作，由实体自身下发。
凭据错误（10005、10006）时对目标 entry 发起重新认证。
"""

from collections.abc import Callable

import voluptuous as vol

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv, service

from .core.command_dispatch import async_run_command
from .core.const import DEVICE_ID_KEY, DOMAIN, HUB_ID_KEY


def _require_non_empty(*keys: str) -> Callable[[dict], dict]:
    """校验 keys 中至少一个取值非空（空串视为未给）。"""

    def validate(data: dict) -> dict:
        if not any(data.get(key) for key in keys):
            raise vol.Invalid(f"one of {', '.join(keys)} must be non-empty")
        return data

    return validate


_TARGET_FIELDS = {
    vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required(HUB_ID_KEY): cv.string,
}
_IR_REMOTE_FIELDS = {
    **_TARGET_FIELDS,
    vol.Required(DEVICE_ID_KEY): cv.string,
    vol.Optional("ai"): cv.string,
    vol.Optional("idx"): cv.string,
    vol.Required("category"): cv.string,
    vol.Required("brand"): cv.string,
}

SEND_IR_KEYS_SCHEMA = vol.All(
    vol.Schema(
        {
            **_IR_REMOTE_FIELDS,
            vol.Required("keys"): vol.Any(cv.string, [cv.string]),
        }
    ),
    _require_non_empty("ai", "idx"),
)

SEND_ACKEYS_SCHEMA = vol.All(
    vol.Schema(
        {
            **_IR_REMOTE_FIELDS,
            vol.Exclusive("key", "key"): cv.string,
            vol.Exclusive("keys", "key"): cv.string,
            vol.Optional("keyDetail"): cv.string,
            vol.Required("power"): vol.Coerce(int),
            vol.Required("mode"): vol.Coerce(int),
            vol.Required("temp"): cv.match_all,
            vol.Required("wind"): vol.Coerce(int),
            vol.Required("swing"): vol.Coerce(int),
        }
    ),
    cv.has_at_least_one_key("key", "keys"),
    _require_non_empty("ai", "idx"),
)

TRIGGER_SCENE_SCHEMA = vol.All(
    vol.Schema(
        {
            **_TARGET_FIELDS,
            vol.Optional("name"): cv.string,
            vol.Optional("id"): cv.string,
        }
    ),
    _require_non_empty(HUB_ID_KEY),
    _require_non_empty("name", "id"),
)

# 点动命令的 val 是 32 位整数，单位 100ms（规格 PDF 第 13 页）。PDF 没有写是否带符号，
# 上限取两种理解都能表示的 0x7FFFFFFF。不足 100ms 的按 1 下发，与 main 相同。
_MAX_PRESS_DURATION_MS = 0x7FFFFFFF * 100

PRESS_SWITCH_SCHEMA = {
    vol.Optional("duration", default=1000): vol.All(
        vol.Coerce(int), vol.Range(min=0, max=_MAX_PRESS_DURATION_MS)
    ),
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """注册 LifeSmart 服务。"""
    hass.services.async_register(
        DOMAIN, "send_ir_keys", _async_send_ir_keys, schema=SEND_IR_KEYS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "send_ackeys", _async_send_ackeys, schema=SEND_ACKEYS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "trigger_scene", _async_trigger_scene, schema=TRIGGER_SCENE_SCHEMA
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        "press_switch",
        entity_domain=SWITCH_DOMAIN,
        schema=PRESS_SWITCH_SCHEMA,
        func="async_press",
    )


async def _async_send_ir_keys(call: ServiceCall) -> None:
    """发送红外按键。"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_send_ir_key(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["category"],
            data["brand"],
            data["keys"],
            data.get("ai", ""),
            data.get("idx", ""),
        ),
    )


async def _async_send_ackeys(call: ServiceCall) -> None:
    """发送空调按键。"""
    data = call.data
    ac_options = {
        "agt": data[HUB_ID_KEY],
        "me": data[DEVICE_ID_KEY],
        "category": data["category"],
        "brand": data["brand"],
        "key": data["key"] if "key" in data else data["keys"],
        "power": data["power"],
        "mode": data["mode"],
        "temp": data["temp"],
        "wind": data["wind"],
        "swing": data["swing"],
    }
    if data.get("ai"):
        ac_options["ai"] = data["ai"]
    if data.get("idx"):
        ac_options["idx"] = data["idx"]
    if "keyDetail" in data:
        ac_options["keyDetail"] = data["keyDetail"]

    entry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_ir_control(
            data[DEVICE_ID_KEY], ac_options
        ),
    )


async def _async_trigger_scene(call: ServiceCall) -> None:
    """触发场景：给出 id 时按 id（云端也接受名称），只给 name 时按名称。"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()

    async def _async_set_scene() -> int:
        agt = data[HUB_ID_KEY]
        if data.get("id"):
            scene_id = await client.async_resolve_scene_id(agt, data["id"])
        else:
            scene_id = await client.async_get_scene_id(agt, data["name"])
        return await client.async_set_scene(agt, scene_id)

    await async_run_command(call.hass, entry, _async_set_scene())
