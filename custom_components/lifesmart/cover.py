"""LifeSmart 窗帘与车库门平台。

- 一台设备的状态口、控制口合为一个实体，配置取自 hub 已解析的设备配置；描述里带有
  该设备全部 cover IO，实体按 IO 订阅推送并响应全局刷新。
- 有位置反馈（cover_features.position_feedback）的设备，位置与移动方向来自状态 IO
  经处理器的结果；规格书 v2.32 第 27、69 页，位置大于 100 视为未知。
- 无位置反馈的设备由开、关、停 IO 的 type%2==1 推断（规格书第 25-27 页）：三者以最后
  发生的为准，运行中为 opening 或 closing，停止后按最后一次运行方向判断是否关闭，
  没有任何 IO 数据时状态未知。规格书没有写三个 IO 是否互相清零，所以不能只看某个 IO
  当前为奇数。
- 命令按 IO 配置里声明的 open、close、stop、set_position 下发，成功之后才更新状态。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from homeassistant.components.cover import (
    ATTR_POSITION,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityDescription,
    CoverEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY, DOMAIN
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_cover_subdevices
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0

_POSITION_PROCESSOR = "dooya_cover_position"
_STATUS_DESCRIPTIONS = ("status", "curtain_status")


@dataclass(frozen=True, kw_only=True)
class LifeSmartCoverEntityDescription(
    CoverEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart cover 实体描述；各 *_io 为对应动作所用的 IO 键，缺失为 None。"""

    position_feedback: bool = False
    optimistic_mode: bool = False
    status_io: str | None = None
    open_io: str | None = None
    close_io: str | None = None
    stop_io: str | None = None
    set_position_io: str | None = None


def build_cover_description(
    sub_key: str,
    platform_ios: Mapping[str, Mapping[str, Any]],
    cover_features: Mapping[str, Any] | None = None,
) -> LifeSmartCoverEntityDescription:
    """由设备全部 cover IO 配置构造实体描述；配置不合法时抛 ValueError。"""
    if not platform_ios:
        raise ValueError("Missing cover IO configs")
    if sub_key not in platform_ios:
        raise ValueError(f"Cover IO {sub_key} is not in the cover IO configs")

    features = cover_features or {}
    scoped_ios = (
        {sub_key: platform_ios[sub_key]}
        if features.get("per_io_entities")
        else platform_ios
    )

    ios: dict[str, LifeSmartIO] = {}
    for io_key, io_config in scoped_ios.items():
        processor_type = io_config.get("processor_type")
        if not processor_type:
            raise ValueError(f"Missing processor_type in cover IO config for {io_key}")
        ios[io_key] = LifeSmartIO(
            key=io_key,
            processor_type=processor_type,
            conversion=io_config.get("conversion"),
            commands={
                cmd_name: LifeSmartCommand(
                    idx=cmd_meta.get("idx", io_key),
                    cmd_type=resolve_command_type(cmd_meta["type"]),
                    val=cmd_meta.get("val"),
                )
                for cmd_name, cmd_meta in io_config.get("commands", {}).items()
            },
        )

    raw_class = scoped_ios[sub_key].get("device_class")
    device_class = (
        CoverDeviceClass.CURTAIN if raw_class is None else CoverDeviceClass(raw_class)
    )

    position_feedback = bool(features.get("position_feedback", False))
    optimistic_mode = bool(features.get("optimistic_mode", False))
    control_mapping = features.get("control_mapping") or {}

    def find_command_io(action: str) -> str | None:
        mapped = control_mapping.get(action)
        if mapped in ios and action in ios[mapped].commands:
            return mapped
        return next((key for key, io in ios.items() if action in io.commands), None)

    status_io = features.get("status_io")
    if status_io is not None and status_io not in ios:
        raise ValueError(f"Cover status IO {status_io} is not in the cover IO configs")
    if position_feedback and status_io is None:
        status_io = next(
            (
                key
                for key, config in scoped_ios.items()
                if config.get("processor_type") == _POSITION_PROCESSOR
                or config.get("description") in _STATUS_DESCRIPTIONS
            ),
            sub_key,
        )

    return LifeSmartCoverEntityDescription(
        key=sub_key,
        device_class=device_class,
        ios=MappingProxyType(ios),
        position_feedback=position_feedback,
        optimistic_mode=optimistic_mode,
        status_io=status_io,
        open_io=find_command_io("open"),
        close_io=find_command_io("close"),
        stop_io=find_command_io("stop"),
        set_position_io=find_command_io("set_position"),
    )


def _valid_position(value: Any) -> int | None:
    """处理器结果里的位置只认 0..100 的数；其余（含规格书里的大于 100）为未知。"""
    # process_io_data 的返回类型是 Any，这里是外部载荷边界
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0 or value > 100:
        return None
    return int(value)


def _valts(raw: Mapping[str, Any]) -> int | None:
    """IO 数据里的 valts；没有或不是整数时为 None。"""
    value = raw.get("valts")
    return value if type(value) is int else None


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台已解析设备的每个 cover 子设备创建实体。"""
    covers: list[LifeSmartCover] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        platform_ios = config.platforms.get("cover", {})
        cover_features = (config.source_mapping or {}).get("cover_features")
        for sub_key in get_cover_subdevices(device):
            covers.append(
                LifeSmartCover(
                    config_entry,
                    device,
                    config.model,
                    build_cover_description(sub_key, platform_ios, cover_features),
                )
            )
    async_add_entities(covers)


class LifeSmartCover(LifeSmartDeviceEntity, CoverEntity):
    """LifeSmart 窗帘实体：描述内的全部 cover IO 共同决定状态。"""

    entity_description: LifeSmartCoverEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartCoverEntityDescription,
    ) -> None:
        self._io_data: dict[str, dict[str, Any]] = {}
        # 无位置反馈设备正在运行的开或关 IO，停止时为 None
        self._running_io: str | None = None
        self._last_known_is_opening: bool | None = None
        super().__init__(entry, device, model, description)
        self._attr_name = self._entity_name(device)
        self._attr_assumed_state = description.optimistic_mode
        features = CoverEntityFeature(0)
        if description.open_io:
            features |= CoverEntityFeature.OPEN
        if description.close_io:
            features |= CoverEntityFeature.CLOSE
        if description.stop_io:
            features |= CoverEntityFeature.STOP
        if description.position_feedback and description.set_position_io:
            features |= CoverEntityFeature.SET_POSITION
        self._attr_supported_features = features

    def _entity_name(self, device: dict[str, Any]) -> str:
        """IO 有自己的名称就用它，否则用 IO 键的大写。"""
        key = self.entity_description.key
        io = device.get(DEVICE_DATA_KEY, {}).get(key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        return sub_name if sub_name and sub_name != key else key.upper()

    def _update_from_device(self, device: dict[str, Any]) -> None:
        data = device.get(DEVICE_DATA_KEY, {})
        previous = self._io_data
        self._io_data = {
            io_key: dict(data[io_key])
            for io_key in self.entity_description.ios
            if io_key in data
        }
        if not self.entity_description.position_feedback:
            self._track_snapshot(previous)
        self._recompute_state()

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._io_data[io_key] = dict(io)
        if not self.entity_description.position_feedback:
            if self._is_active(io_key, io):
                self._set_running(io_key)
            elif io_key == self._running_io:
                self._running_io = None
        self._recompute_state()

    def _is_active(self, io_key: str, raw: dict[str, Any] | None) -> bool:
        """开、关、停 IO 是否为 type%2==1；没有该 IO 的数据时为 False。"""
        return bool(self._io_value(io_key, raw))

    def _set_running(self, io_key: str | None) -> None:
        """io_key 是最后发生的动作：开、关为正在运行，停为已停止。"""
        desc = self.entity_description
        if io_key in (desc.open_io, desc.close_io):
            self._running_io = io_key
            self._last_known_is_opening = io_key == desc.open_io
        elif io_key == desc.stop_io:
            self._running_io = None

    def _track_snapshot(self, previous: dict[str, dict[str, Any]]) -> None:
        """按整表数据更新运行状态，补上断线期间漏掉的推送。

        整表没有先后，只看比 previous 新变为奇数，或一直是奇数但 valts（取值的时间）更新
        的 IO。同时有几个时按 valts 排先后；缺少 valts 时无法判断先后，开优先于关、关优先
        于停。
        """
        desc = self.entity_description
        started = []
        for io_key in (desc.stop_io, desc.close_io, desc.open_io):
            raw = self._io_data.get(io_key)
            if not self._is_active(io_key, raw):
                continue
            before = previous.get(io_key)
            if not self._is_active(io_key, before) or (
                _valts(before) is not None
                and _valts(raw) is not None
                and _valts(raw) > _valts(before)
            ):
                started.append(io_key)
        if all(_valts(self._io_data[io_key]) is not None for io_key in started):
            started.sort(key=lambda io_key: _valts(self._io_data[io_key]))
        for io_key in started:
            self._set_running(io_key)
        if self._running_io is not None and not self._is_active(
            self._running_io, self._io_data.get(self._running_io)
        ):
            self._running_io = None

    def _recompute_state(self) -> None:
        if self.entity_description.position_feedback:
            self._recompute_positional()
        else:
            self._recompute_non_positional()

    def _recompute_positional(self) -> None:
        status_io = self.entity_description.status_io
        raw = self._io_data.get(status_io)
        if raw is None:
            self._attr_current_cover_position = None
            self._attr_is_opening = False
            self._attr_is_closing = False
            self._attr_is_closed = None
            return
        result = self._io_value(status_io, raw)
        # 位置处理器返回含 position、is_opening、is_closing 的映射，其余处理器返回标量
        if isinstance(result, Mapping):
            position = _valid_position(result.get("position"))
            self._attr_is_opening = bool(result.get("is_opening"))
            self._attr_is_closing = bool(result.get("is_closing"))
        else:
            position = _valid_position(result)
            self._attr_is_opening = False
            self._attr_is_closing = False
        self._attr_current_cover_position = position
        self._attr_is_closed = None if position is None else position == 0

    def _recompute_non_positional(self) -> None:
        desc = self.entity_description
        is_moving = self._running_io is not None
        self._attr_current_cover_position = None
        self._attr_is_opening = is_moving and self._running_io == desc.open_io
        self._attr_is_closing = is_moving and self._running_io == desc.close_io
        self._attr_is_closed = (
            self._idle_is_closed(is_moving) if self._io_data else None
        )

    def _idle_is_closed(self, is_moving: bool) -> bool | None:
        """运行中为未关闭；停止后按最后一次运行方向，从未运行过则未知。"""
        if is_moving:
            return False
        if self._last_known_is_opening is None:
            return None
        return not self._last_known_is_opening

    async def _async_send_action(
        self, io_key: str | None, name: str, value: int | None = None
    ) -> None:
        """下发动作命令；该动作没有对应 IO 时抛 ServiceValidationError。"""
        if io_key is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="command_not_supported",
                translation_placeholders={
                    "entity_id": self.entity_id or self._attr_unique_id or "",
                    "command": name,
                },
            )
        await self._async_send(io_key, name, value)

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._async_send_action(self.entity_description.open_io, "open")
        if not self.entity_description.position_feedback:
            self._set_running(self.entity_description.open_io)
        self._attr_is_opening = True
        self._attr_is_closing = False
        self._attr_is_closed = False
        self.async_write_ha_state()

    async def async_close_cover(self, **kwargs: Any) -> None:
        await self._async_send_action(self.entity_description.close_io, "close")
        if not self.entity_description.position_feedback:
            self._set_running(self.entity_description.close_io)
        self._attr_is_closing = True
        self._attr_is_opening = False
        self._attr_is_closed = False
        self.async_write_ha_state()

    async def async_stop_cover(self, **kwargs: Any) -> None:
        await self._async_send_action(self.entity_description.stop_io, "stop")
        self._attr_is_opening = False
        self._attr_is_closing = False
        if not self.entity_description.position_feedback:
            self._set_running(self.entity_description.stop_io)
            self._attr_is_closed = self._idle_is_closed(False)
        self.async_write_ha_state()

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        position = int(kwargs[ATTR_POSITION])
        await self._async_send_action(
            self.entity_description.set_position_io, "set_position", position
        )
        current = self.current_cover_position
        self._attr_is_opening = False
        self._attr_is_closing = False
        if current is not None:
            self._attr_is_opening = position > current
            self._attr_is_closing = position < current
            if self._attr_is_opening or self._attr_is_closing:
                self._attr_is_closed = False
        self.async_write_ha_state()
