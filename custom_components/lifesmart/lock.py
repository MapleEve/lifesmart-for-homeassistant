"""LifeSmart 门锁平台。

- 每个映射为 lock 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 状态依规格书 v2.32 第 50 页：type%2==1 表示打开、type%2==0 表示关闭，
  故 IO 值为真是已解锁，为假是已上锁。
- 设备数据里没有该 IO 时状态为未知，实体保持可用。
- 规格书没有为 lock 平台定义下发命令，所以实体只读，上锁与解锁服务一律不支持。
- 现行规格没有型号使用本平台：第 50 页写明 EVTLO 只读，门锁开关由二元实体表达。
  远程开门（UnlockDoor）的入口留待以后实现。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.lock import (
    LockEntity,
    LockEntityDescription,
    LockEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceNotSupported
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartLockEntityDescription(
    LockEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart lock 实体描述。"""


def build_lock_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartLockEntityDescription:
    """由 lock IO 配置构造实体描述；缺 processor_type 时抛 ValueError。"""
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in lock IO config for {io_key}")
    commands = {
        cmd_name: LifeSmartCommand(
            idx=cmd_meta.get("idx", io_key),
            cmd_type=resolve_command_type(cmd_meta["type"]),
            val=cmd_meta.get("val"),
        )
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    return LifeSmartLockEntityDescription(
        key=io_key,
        ios={
            io_key: LifeSmartIO(
                key=io_key,
                processor_type=processor_type,
                conversion=io_config.get("conversion"),
                commands=commands,
            )
        },
    )


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台已解析设备映射为 lock 的 IO 创建实体。"""
    locks: list[LifeSmartLock] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        lock_configs = config.platforms.get("lock")
        if not lock_configs:
            continue
        for io_key in get_device_platform_mapping(device).get("lock", []):
            locks.append(
                LifeSmartLock(
                    config_entry,
                    device,
                    config.model,
                    build_lock_description(io_key, lock_configs[io_key]),
                )
            )
    async_add_entities(locks)


class LifeSmartLock(LifeSmartDeviceEntity, LockEntity):
    """LifeSmart 门锁实体：一个实体对应一个 lock IO，只读。"""

    entity_description: LifeSmartLockEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartLockEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        self._attr_supported_features = LockEntityFeature(0)
        io = device.get(DEVICE_DATA_KEY, {}).get(description.key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        self._attr_name = (
            sub_name
            if sub_name and sub_name != description.key
            else description.key.upper()
        )

    def _apply_io(self, io_key: str, io: dict[str, Any] | None) -> None:
        raw = self._io_value(io_key, io)
        self._attr_is_locked = None if raw is None else (not bool(raw))

    def _update_from_device(self, device: dict[str, Any]) -> None:
        io_key = self.entity_description.key
        self._apply_io(io_key, device.get(DEVICE_DATA_KEY, {}).get(io_key))

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._apply_io(io_key, io)

    async def async_lock(self, **kwargs: Any) -> None:
        raise ServiceNotSupported(
            "lock", "lock", self.entity_id or self._attr_unique_id or ""
        )

    async def async_unlock(self, **kwargs: Any) -> None:
        raise ServiceNotSupported(
            "lock", "unlock", self.entity_id or self._attr_unique_id or ""
        )
