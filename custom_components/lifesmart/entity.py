"""LifeSmart 平台共用的实体基类、描述与命令数据类。

- `LifeSmartEntity`：命名方式、entry、hub、客户端与统一命令入口。
- `LifeSmartDeviceEntity`：绑定网关子设备；一个描述可含一个或多个 IO，按 IO 订阅
  推送并响应全局刷新（两者只收所属 entry 的信号），IO 缺失时值为 None 且保持可用。
- 子设备实体是否可用只由 hub.device_available 给出；不可用期间收到的推送照常更新
  实体的值。
- `build_command`：各平台共用的命令构造与校验。
- 配置写入：`type_from_state` 命令的 type 取该 IO 当前上报值，位段写入以当前 val 为
  底，只改目标位段；两者未知时抛 ServiceValidationError，不下发。同一 IO 被多个实体
  共用时，写入按 IO 串行，成功后用推送信号把新值发给同一 IO 的其他实体。
- `lifesmart_device_info`：设备注册表信息，只在有网关设备 ID 时才写入上级网关。

HA 的 button 与 scene 在调用集成的动作之前就已写入时间戳状态：
button 见 components/button/__init__.py:126、:132、:133，
scene 见 components/scene/__init__.py:152、:157-159。
所以这两个平台的「命令失败」用例只断言抛出 command_failed，不断言「状态未写入」。
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from weakref import WeakValueDictionary

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity import Entity, EntityDescription

from .core.command_dispatch import async_run_command, resolve_command_type
from .core.const import (
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_VERSION_KEY,
    DOMAIN,
    HUB_ID_KEY,
    MANUFACTURER,
)
from .core.data.conversion import is_invalid_io_type, normalize_io_type
from .core.data.processors import process_io_data
from .core.helpers import generate_unique_id, push_signal, refresh_signal
from .core.hub import LifeSmartConfigEntry

_WORD_MASK = 0xFFFFFFFF
# 同一 IO 的写入锁。hub 与客户端的测试替身有的不可哈希，所以键用 id(hub)；锁由
# 实体强引用，实体又强引用 hub，锁存活期间 id 不会被复用。
_IO_LOCKS: WeakValueDictionary[tuple[int, str, str, str], asyncio.Lock] = (
    WeakValueDictionary()
)


@dataclass(frozen=True, kw_only=True)
class LifeSmartCommand:
    """一条已解析的 IO 命令；val 为 None 表示须由调用方给出运行时值。

    type_from_state 为真时 cmd_type 为 None，下发时由调用方取该 IO 当前的 type；
    fallback_type 是规格书写明的 type 数值，只在当前 type 未知时使用；
    non_volatile 为真时下发要求设备掉电保存（EpSet 的 nonVolatile）。
    """

    idx: str
    cmd_type: int | None
    val: int | None
    type_from_state: bool = False
    fallback_type: int | None = None
    non_volatile: bool = False


@dataclass(frozen=True, kw_only=True)
class LifeSmartIO:
    """描述中的一个 IO：处理器、转换配置与该 IO 的命令集合。"""

    key: str
    processor_type: str
    conversion: Any = None
    commands: Mapping[str, LifeSmartCommand] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class LifeSmartEntityDescription(EntityDescription):
    """实体描述；ios 为 IO 键到 IO 的映射，单 IO 实体恰一项。"""

    ios: Mapping[str, LifeSmartIO]


def build_command(
    io_key: str, cmd_name: str, cmd_meta: Mapping[str, Any]
) -> LifeSmartCommand:
    """由命令配置构造命令。

    type_from_state 命令不得同时声明 type；fallback_type 只能与 type_from_state
    同时出现。不合法时抛 ValueError。
    """
    type_from_state = cmd_meta.get("type_from_state", False)
    if type(type_from_state) is not bool:
        raise ValueError(
            f"Command {cmd_name} for {io_key} has non-bool type_from_state: "
            f"{type_from_state!r}"
        )
    non_volatile = cmd_meta.get("non_volatile", False)
    if type(non_volatile) is not bool:
        raise ValueError(
            f"Command {cmd_name} for {io_key} has non-bool non_volatile: "
            f"{non_volatile!r}"
        )
    cmd_type: int | None = None
    fallback_type: int | None = None
    if type_from_state:
        if "type" in cmd_meta:
            raise ValueError(
                f"Command {cmd_name} for {io_key} declares both type and "
                "type_from_state"
            )
        if "fallback_type" in cmd_meta:
            fallback_type = resolve_command_type(cmd_meta["fallback_type"])
    else:
        if "fallback_type" in cmd_meta:
            raise ValueError(
                f"Command {cmd_name} for {io_key} declares fallback_type without "
                "type_from_state"
            )
        cmd_type = resolve_command_type(cmd_meta["type"])
    return LifeSmartCommand(
        idx=cmd_meta.get("idx", io_key),
        cmd_type=cmd_type,
        val=cmd_meta.get("val"),
        type_from_state=type_from_state,
        fallback_type=fallback_type,
        non_volatile=non_volatile,
    )


def io_int(raw: Mapping[str, Any] | None, field_name: str) -> int | None:
    """IO 数据里的整数字段；缺失或不是整数（含 bool）时为 None。"""
    value = None if raw is None else raw.get(field_name)
    # 值来自设备推送，这里是外部数据边界
    return value if type(value) is int else None


def io_type_of(raw: Mapping[str, Any] | None) -> int | None:
    """IO 数据里归一后的 type（接受 "0x81" 这样的字符串）；缺失或无法解析时为 None。"""
    return None if raw is None else normalize_io_type(raw.get("type"))


def valid_io_val(raw: Mapping[str, Any] | None) -> int | None:
    """IO 的整数 val；type 是无效数据（第 86 页，VAL 长度为 0）时为 None。"""
    io_type = io_type_of(raw)
    if io_type is not None and is_invalid_io_type(io_type):
        return None
    return io_int(raw, "val")


def read_bits(val: int, shift: int, mask: int) -> int:
    """取 val 从 shift 起、掩码为 mask 的位段；mask 为 0 表示整个 val。"""
    return val if mask == 0 else (val >> shift) & mask


def write_bits(current: int, shift: int, mask: int, code: int) -> int:
    """把 code 写入 current 的位段，其余位保留；current 按 32 位无符号数处理。"""
    current &= _WORD_MASK
    return (current & ~(mask << shift)) | ((code & mask) << shift)


def bit_field(io_key: str, io_config: Mapping[str, Any]) -> tuple[int, int]:
    """校验并返回 IO 配置的 (bit_shift, bit_mask)；未声明时为 (0, 0)。"""
    shift, mask = io_config.get("bit_shift", 0), io_config.get("bit_mask", 0)
    if type(shift) is not int or shift < 0:
        raise ValueError(f"bit_shift for {io_key} must be int >= 0")
    if type(mask) is not int or mask < 0:
        raise ValueError(f"bit_mask for {io_key} must be int >= 0")
    return shift, mask


def parse_value_ranges(
    io_key: str, raw_ranges: Any
) -> tuple[tuple[int, int | None, str], ...]:
    """校验 value_ranges：每项为 (下限, 上限, 名称)，含下限不含上限，上限 None 为不限。"""
    # 配置来自设备规格数据，这里是外部数据边界
    if isinstance(raw_ranges, str) or not isinstance(raw_ranges, Sequence):
        raise ValueError(f"value_ranges for {io_key} must be a list")
    ranges: list[tuple[int, int | None, str]] = []
    for item in raw_ranges:
        if not isinstance(item, Sequence) or len(item) != 3:
            raise ValueError(f"value_ranges for {io_key} has invalid item {item!r}")
        low, high, name = item
        if (
            type(low) is not int
            or (high is not None and (type(high) is not int or high <= low))
            or not isinstance(name, str)
            or not name
        ):
            raise ValueError(f"value_ranges for {io_key} has invalid item {item!r}")
        ranges.append((low, high, name))
    return tuple(ranges)


def match_value_range(
    ranges: Sequence[tuple[int, int | None, str]], value: int
) -> str | None:
    """value 所在区间的名称；不在任何区间时为 None。"""
    for low, high, name in ranges:
        if low <= value and (high is None or value < high):
            return name
    return None


def lifesmart_device_info(
    device: dict[str, Any], model: str, via_device_id: str | None
) -> DeviceInfo:
    """构造设备注册表信息；via_device_id 为 None 时不写该字段。"""
    optional: dict[str, str] = (
        {} if via_device_id is None else {"via_device_id": via_device_id}
    )
    ver = device.get(DEVICE_VERSION_KEY)
    sw_version = str(ver) if ver not in (None, "") else None
    return DeviceInfo(
        identifiers={(DOMAIN, device[HUB_ID_KEY], device[DEVICE_ID_KEY])},
        name=device.get(DEVICE_NAME_KEY) or f"Unnamed {device[DEVICE_TYPE_KEY]}",
        manufacturer=MANUFACTURER,
        model=model,
        sw_version=sw_version,
        **optional,
    )


class LifeSmartEntity(Entity):
    """全部平台共用：命名方式、entry/hub/客户端、命令入口。"""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: LifeSmartConfigEntry) -> None:
        super().__init__()
        self._entry = entry
        self._hub = entry.runtime_data
        self._client = self._hub.get_client()

    @property
    def available(self) -> bool:
        """hub 取不到数据时不可用，否则按实体自身的状态。"""
        return self._hub.available and super().available

    async def _async_run(self, command: Awaitable[int]) -> None:
        await async_run_command(self.hass, self._entry, command)


class LifeSmartDeviceEntity(LifeSmartEntity):
    """绑定网关子设备的实体；一个描述可含一个或多个 IO。"""

    entity_description: LifeSmartEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartEntityDescription,
    ) -> None:
        super().__init__(entry)
        self._agt = device[HUB_ID_KEY]
        self._me = device[DEVICE_ID_KEY]
        self._devtype = device[DEVICE_TYPE_KEY]
        self.entity_description = description
        self._attr_unique_id = generate_unique_id(
            self._devtype, self._agt, self._me, description.key
        )
        self._attr_device_info = lifesmart_device_info(
            device, model, self._hub.gateway_device_id(self._agt)
        )
        self._io_locks = {
            io_key: _IO_LOCKS.setdefault(
                (id(self._hub), self._agt, self._me, io_key), asyncio.Lock()
            )
            for io_key in description.ios
        }
        self._update_from_device(device)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for io_key in self.entity_description.ios:
            unique_id = generate_unique_id(self._devtype, self._agt, self._me, io_key)
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    push_signal(self._entry.entry_id, unique_id),
                    partial(self._handle_push, io_key),
                )
            )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                refresh_signal(self._entry.entry_id),
                self._handle_refresh,
            )
        )

    @callback
    def _handle_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._update_from_push(io_key, io)
        self.async_write_ha_state()

    @callback
    def _handle_refresh(self, reread: bool = True) -> None:
        """reread 为假时只是可用性变了，实体的值保持不动。"""
        if reread and (device := self._hub.get_device(self._agt, self._me)):
            self._update_from_device(device)
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._hub.device_available(self._agt, self._me)

    def _io_value(self, io_key: str, raw: dict[str, Any] | None) -> Any:
        """raw 为 None（数据中没有该 IO）时返回 None；否则经 process_io_data。"""
        if raw is None:
            return None
        io = self.entity_description.ios[io_key]
        io_config: dict[str, Any] = {"processor_type": io.processor_type}
        if io.conversion is not None:
            io_config["conversion"] = io.conversion
        return process_io_data(io_config, raw)

    def _update_from_device(self, device: dict[str, Any]) -> None:
        raise NotImplementedError

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        raise NotImplementedError

    def _supports(self, io_key: str, name: str) -> bool:
        return name in self.entity_description.ios[io_key].commands

    @asynccontextmanager
    async def _io_lock(self, *io_keys: str) -> AsyncIterator[None]:
        """串行化同一 IO 的「读当前值、下发、更新」；多个 IO 按固定顺序加锁。"""
        async with AsyncExitStack() as stack:
            for io_key in sorted(set(io_keys)):
                await stack.enter_async_context(self._io_locks[io_key])
            yield

    def _entity_name(self, device: dict[str, Any]) -> str:
        """IO 有自己的名称就用它，否则用 IO 键的大写。"""
        key = self.entity_description.key
        io = device.get(DEVICE_DATA_KEY, {}).get(key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        return sub_name if sub_name and sub_name != key else key.upper()

    def _not_supported(self, command: str) -> ServiceValidationError:
        """该 IO 没有这条命令，或命令缺值、缺类型。"""
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="command_not_supported",
            translation_placeholders={
                "entity_id": self.entity_id or self._attr_unique_id or "",
                "command": command,
            },
        )

    def _io_state_unknown(self, io_key: str) -> ServiceValidationError:
        """该 IO 的当前 type 或 val 未知，不能下发配置。"""
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="io_state_unknown",
            translation_placeholders={
                "entity_id": self.entity_id or self._attr_unique_id or "",
                "io": io_key,
            },
        )

    def _runtime_type(
        self, io_key: str, name: str, raw: Mapping[str, Any] | None
    ) -> int | None:
        """type_from_state 命令本次下发的 type；其余命令返回 None，用命令自带的 type。

        取设备当前上报的 type；未知或是无效数据时用规格书写明的 fallback_type，两者
        都没有则抛 ServiceValidationError。
        """
        command = self.entity_description.ios[io_key].commands.get(name)
        if command is None or not command.type_from_state:
            return None
        reported = io_type_of(raw)
        if reported is not None and not is_invalid_io_type(reported):
            return reported
        if command.fallback_type is None:
            raise self._io_state_unknown(io_key)
        return command.fallback_type

    def _merged_val(
        self,
        io_key: str,
        raw: Mapping[str, Any] | None,
        shift: int,
        mask: int,
        code: int,
    ) -> int:
        """下发值：mask 为 0 时就是 code，否则在当前 val 上只改目标位段。"""
        if mask == 0:
            return code
        # 无效数据的 VAL 长度为 0，不能作为位段写入的底数
        current = valid_io_val(raw)
        if current is None:
            raise self._io_state_unknown(io_key)
        return write_bits(current, shift, mask, code)

    @callback
    def _publish_io(self, io_key: str, io: Mapping[str, Any]) -> None:
        """命令成功后把该 IO 的新值发给同一 IO 的全部实体（含自身）。"""
        if self.hass is None:
            return
        unique_id = generate_unique_id(self._devtype, self._agt, self._me, io_key)
        async_dispatcher_send(
            self.hass, push_signal(self._entry.entry_id, unique_id), dict(io)
        )

    @callback
    def _publish_switched_type(
        self, io_key: str, io: Mapping[str, Any] | None, is_on: bool
    ) -> None:
        """开、关成功后把新的开关位发给同一 IO 的实体。

        否则在推送到达前，同一 IO 上 type_from_state 的设置会带着旧 type 下发，
        把刚停掉的播放又打开。type 未知或无效时不改。
        """
        io_type = io_type_of(io)
        if io_type is None or is_invalid_io_type(io_type):
            return
        self._publish_io(io_key, {**io, "type": (io_type & ~1) | int(is_on)})

    async def _async_send(
        self,
        io_key: str,
        name: str,
        value: int | None = None,
        *,
        cmd_type: int | None = None,
    ) -> None:
        """下发 IO 的命名命令；缺命令、缺运行时值或缺命令类型时抛
        ServiceValidationError。

        cmd_type 由调用方给出时覆盖命令的 cmd_type（type_from_state 命令的
        运行时类型）。
        """
        command = self.entity_description.ios[io_key].commands.get(name)
        val = None if command is None else (command.val if value is None else value)
        resolved_type = (
            cmd_type
            if cmd_type is not None
            else (None if command is None else command.cmd_type)
        )
        if command is None or val is None or resolved_type is None:
            raise self._not_supported(name)
        if command.non_volatile:
            send = self._client.async_send_single_command(
                self._agt,
                self._me,
                command.idx,
                resolved_type,
                val,
                non_volatile=True,
            )
        else:
            send = self._client.async_send_single_command(
                self._agt, self._me, command.idx, resolved_type, val
            )
        await self._async_run(send)
