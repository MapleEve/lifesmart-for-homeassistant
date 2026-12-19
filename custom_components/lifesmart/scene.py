"""LifeSmart 场景平台。

- 仅云端 entry 创建场景实体：对每个未排除的网关调用 SceneGet 取场景列表，
  只保留 cls 为 scene 的项；本地 entry 不创建场景实体。
- 激活场景调用 SceneSet，按场景名称触发。
- 场景实体挂在所属网关设备下。

作者: @MapleEve
"""

from collections.abc import Mapping
from typing import Any

from homeassistant.components.scene import Scene
from homeassistant.config_entries import CONN_CLASS_CLOUD_PUSH
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import PlatformNotReady
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DOMAIN, HUB_ID_KEY
from .core.exceptions import LifeSmartAPIError
from .core.hub import LifeSmartConfigEntry
from .entity import LifeSmartEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为云端 entry 的每个未排除网关创建其场景实体。"""
    hub = config_entry.runtime_data
    if hub.connection_type != CONN_CLASS_CLOUD_PUSH:
        return
    _, exclude_hubs = hub.get_exclude_config()
    hub_ids = sorted(
        {
            device[HUB_ID_KEY]
            for device in hub.get_devices()
            if HUB_ID_KEY in device and device[HUB_ID_KEY] not in exclude_hubs
        }
    )
    scenes: list[LifeSmartScene] = []
    for agt in hub_ids:
        try:
            raw_scenes = await hub.get_client().async_get_scene_list(agt)
        except (LifeSmartAPIError, OSError) as err:
            raise PlatformNotReady(
                f"Failed to load scenes for hub {agt}: {err}"
            ) from err
        for item in raw_scenes:
            # 云端响应校验边界：只接受 cls 为 scene 且带 id 与 name 的项
            if (
                isinstance(item, Mapping)
                and item.get("cls") == "scene"
                and item.get("id")
                and item.get("name")
            ):
                scenes.append(
                    LifeSmartScene(
                        config_entry, agt, str(item["id"]), str(item["name"])
                    )
                )
    async_add_entities(scenes)


class LifeSmartScene(LifeSmartEntity, Scene):
    """LifeSmart 场景实体：激活时按场景名称调用 SceneSet。"""

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        agt: str,
        scene_id: str,
        scene_name: str,
    ) -> None:
        super().__init__(entry)
        self._agt = agt
        self._scene_id = scene_id
        self._scene_name = scene_name
        self._attr_unique_id = f"{agt}_scene_{scene_id}"
        self._attr_name = scene_name
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, agt)})

    async def async_activate(self, **kwargs: Any) -> None:
        await self._async_run(self._client.async_set_scene(self._agt, self._scene_name))
