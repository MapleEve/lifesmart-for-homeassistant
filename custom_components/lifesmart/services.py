"""LifeSmart 集成的服务管理。

此模块负责注册和处理 LifeSmart 集成提供的所有服务调用，
包括红外命令发送、场景触发和点动开关等功能。

由 @MapleEve 创建，作为集成架构重构的一部分。
"""

import logging

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import PlatformNotReady, HomeAssistantError

from .core.client_base import LifeSmartClientBase
from .core.command_dispatch import async_send_io_command_with_value
from .core.const import (
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
    SUBDEVICE_INDEX_KEY,
    DOMAIN,
)
from .core.error_handling import DeviceError

_LOGGER = logging.getLogger(__name__)


class LifeSmartServiceManager:
    """LifeSmart 服务管理器。

    负责注册和处理 LifeSmart 集成提供的所有服务。
    """

    def __init__(self, hass: HomeAssistant, client: LifeSmartClientBase) -> None:
        """初始化服务管理器。

        Args:
            hass: Home Assistant 核心实例
            client: LifeSmart 客户端实例
        """
        self.hass = hass
        self.client = client

    def register_services(self) -> None:
        """注册所有 LifeSmart 服务。"""
        # 只在服务不存在时注册，避免多个配置条目时的冲突
        if not self.hass.services.has_service(DOMAIN, "send_ir_keys"):
            self.hass.services.async_register(
                DOMAIN, "send_ir_keys", self._send_ir_keys
            )
        if not self.hass.services.has_service(DOMAIN, "send_ackeys"):
            self.hass.services.async_register(DOMAIN, "send_ackeys", self._send_ackeys)
        if not self.hass.services.has_service(DOMAIN, "trigger_scene"):
            self.hass.services.async_register(
                DOMAIN, "trigger_scene", self._trigger_scene
            )
        if not self.hass.services.has_service(DOMAIN, "press_switch"):
            self.hass.services.async_register(
                DOMAIN, "press_switch", self._press_switch
            )
        _LOGGER.info("LifeSmart 服务已注册完成。")

    async def _send_ir_keys(self, call: ServiceCall) -> None:
        """处理发送红外按键的服务调用。

        Args:
            call: 服务调用对象，包含必要的参数
        """
        try:
            ai = call.data.get("ai")
            idx = call.data.get("idx")

            if not ai and not idx:
                raise HomeAssistantError(
                    "发送红外按键失败：'ai' 和 'idx' 参数必须提供其中一个"
                )
            await self.client.async_send_ir_key(
                call.data[HUB_ID_KEY],
                call.data[DEVICE_ID_KEY],
                call.data["category"],
                call.data["brand"],
                call.data["keys"],
                ai or "",
                idx or "",
            )
            _LOGGER.info("红外命令发送成功: %s", call.data)
        except PlatformNotReady as e:
            _LOGGER.warning("红外命令发送功能暂时不可用: %s", e)
            raise
        except (HomeAssistantError, RuntimeError, DeviceError) as e:
            _LOGGER.error("发送红外命令失败: %s", e)
            raise
        except Exception as e:
            _LOGGER.error("发送红外命令失败: %s", e)
            raise HomeAssistantError(f"发送红外命令失败: {e}") from e

    async def _send_ackeys(self, call: ServiceCall) -> None:
        """处理发送空调按键的服务调用。

        fail-hard 合同：ai/idx 是 LifeSmart 空调红外控制定位目标的必需参数。
        服务层不得为了历史兼容填默认值、猜测目标或 silent return；参数缺失必须
        抛出 HomeAssistantError，让 HA 服务调用方立即感知配置/调用错误。

        Args:
            call: 服务调用对象，包含空调相关参数
        """
        try:
            ai = call.data.get("ai")
            idx = call.data.get("idx")

            if not ai and not idx:
                raise HomeAssistantError(
                    "发送空调按键失败：'ai' 和 'idx' 参数必须提供其中一个"
                )
            ac_options = {
                "agt": call.data[HUB_ID_KEY],
                "me": call.data[DEVICE_ID_KEY],
                "category": call.data["category"],
                "brand": call.data["brand"],
                "key": call.data.get("key")
                or call.data.get("keys"),
                "power": int(call.data["power"]),
                "mode": int(call.data["mode"]),
                "temp": call.data["temp"],
                "wind": int(call.data["wind"]),
                "swing": int(call.data["swing"]),
            }

            if ai:
                ac_options["ai"] = ai
            if idx:
                ac_options["idx"] = idx

            if "keyDetail" in call.data:
                ac_options["keyDetail"] = call.data["keyDetail"]

            await self.client.async_ir_control(call.data[DEVICE_ID_KEY], ac_options)
            _LOGGER.info("空调红外命令发送成功: %s", call.data)
        except PlatformNotReady as e:
            _LOGGER.warning("空调红外控制功能暂时不可用: %s", e)
            raise
        except (HomeAssistantError, RuntimeError, DeviceError) as e:
            _LOGGER.error("发送空调红外命令失败: %s", e)
            raise
        except Exception as e:
            _LOGGER.error("发送空调红外命令失败: %s", e)
            raise HomeAssistantError(f"发送空调红外命令失败: {e}") from e

    async def _trigger_scene(self, call: ServiceCall) -> None:
        """处理触发场景的服务调用。

        Args:
            call: 服务调用对象，包含场景相关参数
        """
        agt = call.data.get(HUB_ID_KEY)
        scene_name = call.data.get("name")
        scene_id = call.data.get("id")

        if not agt:
            raise HomeAssistantError("触发场景失败：'agt' 参数不能为空。")

        if not scene_name and not scene_id:
            raise HomeAssistantError(
                "触发场景失败：'name' 和 'id' 参数必须提供其中一个。"
            )

        try:
            if scene_id:
                _LOGGER.info(
                    "正在通过服务调用触发场景: Hub=%s, SceneID=%s", agt, scene_id
                )
                await self.client.async_set_scene(agt, scene_id)
            else:
                _LOGGER.info(
                    "正在通过服务调用触发场景: Hub=%s, SceneName=%s", agt, scene_name
                )
                await self.client.async_set_scene(agt, scene_name)

            _LOGGER.info("场景触发成功。")
        except PlatformNotReady as e:
            _LOGGER.warning("场景触发功能暂时不可用: %s", e)
            raise
        except (HomeAssistantError, RuntimeError, DeviceError) as e:
            _LOGGER.error("触发场景失败: %s", e)
            raise
        except Exception as e:
            _LOGGER.error("触发场景失败: %s", e)
            raise HomeAssistantError(f"触发场景失败: {e}") from e

    async def _press_switch(self, call: ServiceCall) -> None:
        """处理点动开关的服务调用。

        fail-hard 合同：press_switch 只能基于 HA 实体携带的 Gen2 解析元数据发送命令。
        entity_id、实体对象以及 agt/me/idx/devtype 任一缺失都代表调用方或实体元数据
        不满足服务契约；服务层不得使用 fallback/default/hardcode 猜测设备信息，也不得
        silent return 掩盖错误，必须抛出 HomeAssistantError 使服务调用失败可观测。

        Args:
            call: 服务调用对象，包含实体和持续时间参数
        """
        entity_id = call.data.get("entity_id")
        duration = call.data.get("duration", 1000)

        if not entity_id:
            raise HomeAssistantError("点动开关失败：'entity_id' 参数不能为空。")

        entity = self.hass.states.get(entity_id)
        if not entity:
            raise HomeAssistantError(f"点动开关失败：未找到实体 {entity_id}。")

        # 从实体属性中获取设备信息。press_switch 是面向实体的便捷服务，
        # 实际协议命令必须通过 Gen2 metadata 解析，不能在 service 层硬编码
        # CMD_TYPE_PRESS 或默认 idx/val。
        agt = entity.attributes.get(HUB_ID_KEY)
        me = entity.attributes.get(DEVICE_ID_KEY)
        idx = entity.attributes.get(SUBDEVICE_INDEX_KEY)
        devtype = entity.attributes.get(DEVICE_TYPE_KEY)

        missing_attrs = [
            attr_name
            for attr_name, attr_value in (
                (HUB_ID_KEY, agt),
                (DEVICE_ID_KEY, me),
                (SUBDEVICE_INDEX_KEY, idx),
                (DEVICE_TYPE_KEY, devtype),
            )
            if not attr_value
        ]
        if missing_attrs:
            raise HomeAssistantError(
                f"点动开关失败：实体 {entity_id} 缺少必要属性 "
                f"{', '.join(missing_attrs)}；不能使用默认值或硬编码命令参数。"
            )

        try:
            press_value = max(1, round(duration / 100))
            await async_send_io_command_with_value(
                self.client,
                {
                    HUB_ID_KEY: agt,
                    DEVICE_ID_KEY: me,
                    DEVICE_TYPE_KEY: devtype,
                    "data": {},
                },
                "switch",
                idx,
                "press",
                press_value,
            )
            _LOGGER.info("点动开关成功: %s (持续时间: %dms)", entity_id, duration)
        except PlatformNotReady as e:
            _LOGGER.warning("点动开关功能暂时不可用: %s", e)
            raise
        except (HomeAssistantError, RuntimeError, DeviceError) as e:
            _LOGGER.error("点动开关失败: %s", e)
            raise
        except Exception as e:
            _LOGGER.error("点动开关失败: %s", e)
            raise HomeAssistantError(f"点动开关失败: {e}") from e
