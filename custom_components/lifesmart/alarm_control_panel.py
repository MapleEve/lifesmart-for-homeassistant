"""LifeSmart 安防防区（DEFED）警报面板平台，只在本地 Web 条目装载。

- 每个防区一个实体，挂在网关设备下。
- 防区模式（DEFED 分册 p18-19、p24）只有 arm、disarm、home、alarm，依次对应外出布防、
  撤防、在家布防、已触发；没有夜间模式与延时中状态。文档不要求密码。
- 状态一律以整表 DfGetAreas 为准：加载时、安防事件（主文档 p68、p70-72）到达时、
  hub 全量刷新成功时（每 10 分钟，推送恢复后也会执行一次）和命令成功后各取一次。
  事件只用来触发重取，不从事件推算模式。
- 取数失败时保留上次的状态；首次就失败时不建实体，之后取到再建。
"""

import asyncio
from typing import Any

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .core.const import DEVICE_ID_KEY, DOMAIN, HUB_ID_KEY
from .core.exceptions import LifeSmartAPIError
from .core.helpers import area_event_signal, refresh_signal
from .core.hub import LifeSmartConfigEntry
from .core.log_redaction import get_logger
from .entity import LifeSmartEntity

_LOGGER = get_logger(__name__)

PARALLEL_UPDATES = 0

_STATES = {
    "arm": AlarmControlPanelState.ARMED_AWAY,
    "home": AlarmControlPanelState.ARMED_HOME,
    "disarm": AlarmControlPanelState.DISARMED,
    "alarm": AlarmControlPanelState.TRIGGERED,
}
# 网关不支持 DEFED 时的错误码：Method 非法、设备不支持该操作（主文档 p7）
_UNSUPPORTED_CODES = frozenset({10010, 10016})


def _event_area_id(lc: Any) -> str | None:
    """事件 lc 指向的防区 Id（主文档 p68）；不是防区时为 None。"""
    if not isinstance(lc, str):
        return None
    if lc.endswith("/me/lc"):
        return "main"
    _, found, area_id = lc.partition("/me/lc/sub/")
    return area_id if found and area_id else None


class LifeSmartAreas:
    """一个条目的防区表与实体。"""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: LifeSmartConfigEntry,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.hub = entry.runtime_data
        # 键为（对外网关标识, 防区 Id）
        self.areas: dict[tuple[str, str], dict[str, Any]] = {}
        # 触发告警的（设备号, IO），撤防后清除
        self.alarm_sources: dict[tuple[str, str], tuple[str, Any]] = {}
        self._entities: dict[tuple[str, str], LifeSmartAreaPanel] = {}
        self._async_add_entities = async_add_entities
        self._lock = asyncio.Lock()
        self._requested = 0
        self._fetched = 0
        self._failing = False

    async def async_refresh(self) -> None:
        """重取防区表；排队期间别的调用已在本次请求之后取过时不再取。"""
        self._requested += 1
        wanted = self._requested
        async with self._lock:
            if wanted <= self._fetched:
                return
            covered = self._requested
            try:
                areas = await self.hub.get_client().async_get_area_list()
            except (LifeSmartAPIError, OSError) as err:
                unsupported = getattr(err, "code", None) in _UNSUPPORTED_CODES
                quiet = unsupported or self._failing
                log = _LOGGER.debug if quiet else _LOGGER.warning
                self._failing = True
                log("取安防防区失败: %s", err)
                return
            self._failing = False
            self._fetched = covered
            self._apply(areas)

    @callback
    def _apply(self, areas: list[dict[str, Any]]) -> None:
        excluded_hubs = self.hub.get_exclude_config()[1]
        table = {
            (area[HUB_ID_KEY], str(area["id"])): area
            for area in areas
            if area[HUB_ID_KEY] not in excluded_hubs
            and self.hub.gateway_device_id(area[HUB_ID_KEY]) is not None
        }
        self.areas = table
        for key, area in table.items():
            if area.get("mode") == "disarm":
                self.alarm_sources.pop(key, None)
        added = [
            LifeSmartAreaPanel(self, key) for key in table if key not in self._entities
        ]
        self._write_states()
        if added:
            self._entities.update({panel.key: panel for panel in added})
            self._async_add_entities(added)

    @callback
    def _write_states(self) -> None:
        for panel in self._entities.values():
            if panel.hass is not None:
                panel.async_write_ha_state()

    @callback
    def _schedule_refresh(self) -> None:
        self.entry.async_create_background_task(
            self.hass,
            self.async_refresh(),
            name=f"lifesmart_areas_{self.entry.entry_id}",
        )

    @callback
    def handle_refresh(self, reread: bool = True) -> None:
        """reread 为假时只是可用性变了。"""
        self._write_states()
        if reread:
            self._schedule_refresh()

    @callback
    def handle_event(self, data: dict[str, Any]) -> None:
        """与防区有关的安防事件：记下告警来源并重取防区表。"""
        elog = data.get("elog")
        if not isinstance(elog, dict):
            return
        area_id = _event_area_id(elog.get("lc"))
        if area_id is None:
            return
        _, found, me = str(elog.get("obj", "")).partition("/me/ep/")
        if elog.get("cgy") == "alm" and found:
            key = (str(data.get(HUB_ID_KEY)), area_id)
            self.alarm_sources[key] = (me, elog.get("cls"))
        self._schedule_refresh()


class LifeSmartAreaPanel(LifeSmartEntity, AlarmControlPanelEntity):
    """一个安防防区。"""

    _attr_code_arm_required = False
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.TRIGGER
    )

    def __init__(self, areas: LifeSmartAreas, key: tuple[str, str]) -> None:
        super().__init__(areas.entry)
        self._areas = areas
        self.key = key
        agt, area_id = key
        self._attr_unique_id = f"defed_area_{agt}_{area_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, agt)})

    @property
    def _area(self) -> dict[str, Any]:
        return self._areas.areas.get(self.key, {})

    @property
    def available(self) -> bool:
        return self._hub.gateway_available(self.key[0]) and bool(self._area)

    @property
    def name(self) -> str:
        return str(self._area.get("name") or self.key[1])

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        return _STATES.get(str(self._area.get("mode")))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        area = self._area
        members = area.get("list")
        attributes: dict[str, Any] = {
            "area_id": self.key[1],
            "area_type": area.get("ty"),
            "mode": area.get("mode"),
            # 没有成员时网关给空对象而不是空数组
            "devices": [
                "/".join(
                    str(member[field])
                    for field in (DEVICE_ID_KEY, "idx")
                    if member.get(field)
                )
                for member in (members if isinstance(members, list) else [])
                if isinstance(member, dict)
            ],
        }
        if type(changed := area.get("sts")) is int:
            attributes["status_changed_at"] = dt_util.utc_from_timestamp(changed)
        if area.get("runlog"):
            attributes["run_log"] = area["runlog"]
        if source := self._areas.alarm_sources.get(self.key):
            attributes["alarm_device"], attributes["alarm_io"] = source
        return attributes

    async def _async_switch(self, mode: str) -> None:
        agt, area_id = self.key
        await self._async_run(
            self._client.async_switch_area_mode(
                agt, self._area.get("ty"), area_id, mode
            )
        )
        await self._areas.async_refresh()

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self._async_switch("disarm")

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self._async_switch("arm")

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self._async_switch("home")

    async def async_alarm_trigger(self, code: str | None = None) -> None:
        await self._async_switch("alarm")


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """订阅刷新与安防事件后取一次防区表。"""
    areas = LifeSmartAreas(hass, config_entry, async_add_entities)
    entry_id = config_entry.entry_id
    for signal, handler in (
        (refresh_signal(entry_id), areas.handle_refresh),
        (area_event_signal(entry_id), areas.handle_event),
    ):
        config_entry.async_on_unload(async_dispatcher_connect(hass, signal, handler))
    await areas.async_refresh()
