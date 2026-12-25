"""LifeSmart 安防防区（DEFED）警报面板平台，只在本地 Web 条目装载。

- 每个防区一个实体，挂在网关设备下。
- 防区模式（DEFED 分册 p18-19、p24）只有 arm、disarm、home、alarm，依次对应外出布防、
  撤防、在家布防、已触发；没有夜间模式与延时中状态。文档不要求密码。
- 状态一律以整表 DfGetAreas 为准：加载时、安防事件（主文档 p68、p70-72）到达时、
  hub 全量刷新成功时（每 10 分钟，推送恢复后也会执行一次）、命令后（含失败或超时）
  以及每 60 秒各取一次。定时重取不依赖 EpGetAll 成功。事件不用来推算模式。
- 命令后或外部有效布撤防事件后的重取首次失败，或平时连续 2 次重取失败时，状态显示
  未知（实体仍可下发命令），成功一次即恢复。首次就失败时不建实体，之后取到再建。
- 告警事件（cgy=alm）把防区锁存为已触发，即使取到的 mode 仍是 arm、home 或
  disarm：防区 mode 在传感器告警后是否变成 alarm 待真机确认。仅靠轮询读到的
  mode=alarm 在断网期间同样保持已触发。解除锁存：该防区的有效撤防、布防事件
  （info 不为 1）；在 HA 里撤防或布防成功（请求期间新到的告警不清除）；告警时处于
  布防而之后取到 disarm。
"""

import asyncio
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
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
_POLL_INTERVAL = timedelta(seconds=60)
# 平时连续这么多次取数失败后显示未知
_STALE_AFTER = 2
_ARMED_MODES = frozenset({"arm", "home"})
# 解除告警锁存的系统事件（cgy=sys 的 cls）
_RESET_EVENTS = frozenset({"disarm", "arm", "home"})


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
        # 告警锁存：值为（告警时是否处于布防, 当时已发起的取数序号, 告警事件序号）
        self.latched: dict[tuple[str, str], tuple[bool, int, int]] = {}
        # 触发告警的（设备号, IO），随锁存一起清除
        self.alarm_sources: dict[tuple[str, str], tuple[str, Any]] = {}
        # 仅靠轮询读到的 mode=alarm 保持，断网期间仍显示已触发
        self.alarm_hold: set[tuple[str, str]] = set()
        # 最近一次取到的不是 alarm 的模式，或刚确认的布撤防模式
        self._quiet_modes: dict[tuple[str, str], Any] = {}
        # 取不到当前状态
        self.stale = False
        self._entities: dict[tuple[str, str], LifeSmartAreaPanel] = {}
        self._async_add_entities = async_add_entities
        self._lock = asyncio.Lock()
        self._requested = 0
        self._fetched = 0
        self._urgent_refresh = False
        self._failures = 0
        self._alarm_counter = 0
        # 取数按发起顺序编号：已采用的最新结果，以及命令或模式切换前发起、须丢弃的
        self._started = 0
        self._applied = 0
        self._outdated = 0
        self._polling = False

    async def async_refresh(self, *, urgent: bool = False) -> None:
        """重取防区表；排队期间别的调用已在本次请求之后取过（不论成败）时不再取。"""
        if urgent:
            self._urgent_refresh = True
        self._requested += 1
        wanted = self._requested
        async with self._lock:
            if wanted <= self._fetched:
                return
            self._fetched = self._requested
            urgent_fetch = self._urgent_refresh
            self._urgent_refresh = False
            await self._async_fetch(immediate_stale=urgent_fetch)

    async def async_refresh_after_command(self) -> None:
        """命令后立即重取，不排队；此前发起的取数结果作废。"""
        self._outdated = self._started
        await self._async_fetch(immediate_stale=True)
        self._write_states()

    async def _async_fetch(self, immediate_stale: bool = False) -> None:
        self._started += 1
        number = self._started
        try:
            areas = await self.hub.get_client().async_get_area_list()
        except (LifeSmartAPIError, OSError) as err:
            if number <= max(self._applied, self._outdated):
                return
            if not self._failures:
                unsupported = getattr(err, "code", None) in _UNSUPPORTED_CODES
                log = _LOGGER.debug if unsupported else _LOGGER.warning
                log("取安防防区失败: %s", err)
            self._failures += 1
            if immediate_stale or self._failures >= _STALE_AFTER:
                self.stale = True
                self._write_states()
            return
        if number <= max(self._applied, self._outdated):
            return
        self._applied = number
        self._failures = 0
        self.stale = False
        self._apply(areas, number)

    @callback
    def unlatch(self, key: tuple[str, str]) -> None:
        self.latched.pop(key, None)
        self.alarm_sources.pop(key, None)
        self.alarm_hold.discard(key)

    @callback
    def _apply(self, areas: list[dict[str, Any]], number: int) -> None:
        excluded_hubs = self.hub.get_exclude_config()[1]
        table = {
            (area[HUB_ID_KEY], str(area["id"])): area
            for area in areas
            if area[HUB_ID_KEY] not in excluded_hubs
            and self.hub.gateway_device_id(area[HUB_ID_KEY]) is not None
        }
        self.areas = table
        self.alarm_hold.intersection_update(table)
        for key in self._quiet_modes.keys() - table:
            del self._quiet_modes[key]
        for key in self.latched.keys() - table:
            if number > self.latched[key][1]:
                self.unlatch(key)
        for key, area in table.items():
            mode = area.get("mode")
            if mode == "alarm":
                self.alarm_hold.add(key)
            else:
                self.alarm_hold.discard(key)
                self._quiet_modes[key] = mode
            armed, since, _ = self.latched.get(key, (False, 0, 0))
            if armed and mode == "disarm" and number > since:
                self.unlatch(key)
        added = [
            LifeSmartAreaPanel(self, key) for key in table if key not in self._entities
        ]
        self._write_states()
        if added:
            self._entities.update({panel.key: panel for panel in added})
            self._async_add_entities(added)
        if table and not self._polling:
            self._polling = True
            self.entry.async_on_unload(
                async_track_time_interval(self.hass, self._poll, _POLL_INTERVAL)
            )

    @callback
    def _poll(self, now: datetime) -> None:
        self._schedule_refresh()

    @callback
    def _write_states(self) -> None:
        for panel in self._entities.values():
            if panel.hass is not None:
                panel.async_write_ha_state()

    @callback
    def _schedule_refresh(self, *, urgent: bool = False) -> None:
        self.entry.async_create_background_task(
            self.hass,
            self.async_refresh(urgent=urgent),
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
        """与防区有关的安防事件：锁存或解除告警，并重取防区表。"""
        elog = data.get("elog")
        if not isinstance(elog, dict):
            return
        area_id = _event_area_id(elog.get("lc"))
        if area_id is None:
            return
        key = (str(data.get(HUB_ID_KEY)), area_id)
        urgent = False
        if elog.get("cgy") == "alm":
            self._alarm_counter += 1
            armed = not self.stale and self._quiet_modes.get(key) in _ARMED_MODES
            if key in self.latched:
                armed = armed and self.latched[key][0]
            self.latched[key] = (armed, self._started, self._alarm_counter)
            _, found, me = str(elog.get("obj", "")).partition("/me/ep/")
            if found:
                self.alarm_sources[key] = (me, elog.get("cls"))
            self._write_states()
        elif (
            elog.get("cgy") == "sys"
            and (cls := elog.get("cls")) in _RESET_EVENTS
            and str(elog.get("info", "")) != "1"
        ):
            self.unlatch(key)
            self._quiet_modes[key] = cls
            self._outdated = self._started
            urgent = True
        self._schedule_refresh(urgent=urgent)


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
        if self.key in self._areas.latched or self.key in self._areas.alarm_hold:
            return AlarmControlPanelState.TRIGGERED
        if self._areas.stale:
            return None
        return _STATES.get(str(self._area.get("mode")))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        area = self._area
        members = area.get("list")
        attributes: dict[str, Any] = {
            "area_id": self.key[1],
            "area_type": area.get("ty"),
            "mode": None if self._areas.stale else area.get("mode"),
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
        area_type = self._area.get("ty")
        before_alarm = self._areas._alarm_counter
        try:
            await self._async_run(
                self._client.async_switch_area_mode(agt, area_type, area_id, mode)
            )
        except HomeAssistantError:
            await self._areas.async_refresh_after_command()
            raise
        if mode in _RESET_EVENTS:
            # 主防区的命令级联到同一网关的子防区
            cascade = area_type == "main"
            for key in set(self._areas.latched) | self._areas.alarm_hold:
                if key == self.key or (cascade and key[0] == agt):
                    latch = self._areas.latched.get(key)
                    if latch is None or latch[2] <= before_alarm:
                        self._areas.unlatch(key)
            known = (
                {self.key}
                | set(self._areas.areas)
                | set(self._areas._quiet_modes)
                | set(self._areas._entities)
            )
            for key in known:
                if key == self.key or (cascade and key[0] == agt):
                    self._areas._quiet_modes[key] = mode
        await self._areas.async_refresh_after_command()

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
