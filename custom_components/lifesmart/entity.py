"""LifeSmart 平台共用的实体基类、描述与命令数据类。

- `LifeSmartEntity`：命名方式、entry、hub、客户端与统一命令入口。
- `LifeSmartDeviceEntity`：绑定网关子设备；一个描述可含一个或多个 IO，按 IO 订阅
  推送并响应全局刷新（两者只收所属 entry 的信号），设备缺失时不可用、IO 缺失时值为
  None 且保持可用。
- 本地连接断开期间全部实体不可用，由 hub 统一给出，重连并取到设备表后恢复。
- `lifesmart_device_info`：设备注册表信息，只在有网关设备 ID 时才写入上级网关。

HA 的 button 与 scene 在调用集成的动作之前就已写入时间戳状态：
button 见 components/button/__init__.py:126、:132、:133，
scene 见 components/scene/__init__.py:152、:157-159。
所以这两个平台的「命令失败」用例只断言抛出 command_failed，不断言「状态未写入」。
"""

from collections.abc import Awaitable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity, EntityDescription

from .core.command_dispatch import async_run_command
from .core.const import (
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_VERSION_KEY,
    DOMAIN,
    HUB_ID_KEY,
    MANUFACTURER,
)
from .core.data.processors import process_io_data
from .core.helpers import generate_unique_id, push_signal, refresh_signal
from .core.hub import LifeSmartConfigEntry


@dataclass(frozen=True, kw_only=True)
class LifeSmartCommand:
    """一条已解析的 IO 命令；val 为 None 表示须由调用方给出运行时值。

    type_from_state 为真时 cmd_type 为 None，下发时由调用方取该 IO 当前的 type；
    non_volatile 为真时下发要求设备掉电保存（EpSet 的 nonVolatile）。
    """

    idx: str
    cmd_type: int | None
    val: int | None
    type_from_state: bool = False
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
        self._attr_available = True
        self._update_from_push(io_key, io)
        self.async_write_ha_state()

    @callback
    def _handle_refresh(self) -> None:
        device = self._hub.get_device(self._agt, self._me)
        self._attr_available = device is not None
        if device is not None:
            self._update_from_device(device)
        self.async_write_ha_state()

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
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="command_not_supported",
                translation_placeholders={
                    "entity_id": self.entity_id or self._attr_unique_id or "",
                    "command": name,
                },
            )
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
