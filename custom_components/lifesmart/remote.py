"""LifeSmart 遥控器实体平台。

此模块提供遥控器实体的实现，支持通过配置流程创建的遥控器。
替代了之前的服务调用方式，提供更符合 Home Assistant 设计理念的实体操作。

由 @MapleEve 创建。
"""

from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.components.remote import RemoteEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DOMAIN, MANUFACTURER
from .core.exceptions import LifeSmartAPIError
from .core.hub import LifeSmartConfigEntry
from .core.ir_remotes import fetch_ir_remote_feature
from .core.log_redaction import get_logger
from .entity import LifeSmartEntity

_LOGGER = get_logger(__name__)

PARALLEL_UPDATES = 0

# 能力数据的两类空调：状态型用 SendACKeys，按键型用 SendKeys（超级碗 PDF p45-46）
_AC_STATE = "state"
_AC_KEYS = "keys"
_AC_STATE_CODE_MODES = ("full", "power_independent", "power_flip")
# 通用命令名在按键型空调上对应的键名（超级碗 PDF p45 范例），按顺序取第一个有的
_AC_KEY_ALIASES = {
    "power": ("POWER",),
    "mode": ("MODE",),
    "temp_up": ("TEMPUP",),
    "temp_down": ("TEMPDOWN",),
    "wind": ("WIND_SPEED",),
    "swing": ("UD_WIND_MODE_SWING", "LR SWING"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """设置遥控器实体。"""
    remotes_config = config_entry.options.get("remotes", {})
    entities = [
        LifeSmartRemoteEntity(config_entry, remote_id, remote_config)
        for remote_id, remote_config in remotes_config.items()
    ]
    configured_ids = set(remotes_config.keys())
    configured_hub_ais = {
        (cfg.get("hub_id"), cfg.get("ai"))
        for cfg in remotes_config.values()
        if isinstance(cfg, Mapping) and cfg.get("ai")
    }
    for item in config_entry.runtime_data.discovered_ir_remotes:
        if item.get("entity_platform") != "remote":
            continue
        remote_id = item.get("remote_id")
        if (
            not remote_id
            or remote_id in configured_ids
            or (item.get("hub_id"), item.get("ai")) in configured_hub_ais
        ):
            continue
        entities.append(LifeSmartRemoteEntity(config_entry, remote_id, item))
    if entities:
        async_add_entities(entities)
        _LOGGER.info("已添加 %d 个遥控器实体", len(entities))


class LifeSmartRemoteEntity(LifeSmartEntity, RemoteEntity):
    """LifeSmart 遥控器实体。

    代表一个配置的遥控器，可以发送红外命令到指定的设备。
    """

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        remote_id: str,
        remote_config: Mapping[str, Any],
    ) -> None:
        """初始化遥控器实体。

        Args:
            entry: 所属配置条目
            remote_id: 遥控器唯一标识
            remote_config: 遥控器配置信息
        """
        super().__init__(entry)
        self._remote_id = remote_id
        self._hub_id = remote_config.get("hub_id")
        self._device_id = remote_config.get("device_id")
        self._category = remote_config.get("category")
        self._brand = remote_config.get("brand")
        self._idx = remote_config.get("idx")
        # 本地 Web 的遥控器按网关上的 ai 发码；云端码库遥控器没有这一项
        self._ai = remote_config.get("ai", "")

        remote_name = remote_config.get("name") or f"遥控器 {remote_id}"
        self._remote_name = remote_name
        # 与 has_entity_name 搭配：实体名为空时 friendly_name 即设备名
        self._attr_name = None
        self._attr_unique_id = f"{entry.entry_id}_remote_{remote_id}"

        via_device_id = (
            self._hub.gateway_device_id(self._hub_id) if self._hub_id else None
        )
        optional: dict[str, str] = (
            {} if via_device_id is None else {"via_device_id": via_device_id}
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=remote_name,
            manufacturer=MANUFACTURER,
            model=(
                f"{self._brand} {self._category} Remote"
                if self._brand
                else f"{self._category} Remote"
            ),
            **optional,
        )

        # 可用按键列表（将在实体添加到HA时获取）
        prefetched = remote_config.get("_features")
        self._prefetched_features: dict[str, Any] | None = (
            prefetched if isinstance(prefetched, dict) else None
        )
        self._available_keys: list[str] = []
        self._ac_features: dict[str, Any] = {}
        # 空调类型；None 表示还没有从能力数据得知
        self._ac_type: str | None = None

        # 默认为开启状态（遥控器实体通常是虚拟的，总是可用的）
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        """实体添加到 Home Assistant 时的初始化。"""
        await super().async_added_to_hass()

        try:
            await self._load_features()
        except (LifeSmartAPIError, OSError, ValueError) as err:
            _LOGGER.warning(
                "无法获取遥控器 %s 的按键列表: %s",
                self._remote_name,
                err,
            )
            # 当红外码库或 features API 无法证明按键存在时，不创建默认按键。
            # 用户仍可显式发送命令，但实体属性不能把猜测按键广告成能力。
            self._available_keys = []

    async def _load_features(self) -> None:
        """读取遥控器能力数据，得出可用按键与空调类型。"""
        if self._prefetched_features is not None:
            features: Any = self._prefetched_features
            self._prefetched_features = None
        else:
            features = await fetch_ir_remote_feature(
                self._client,
                category=self._category,
                brand=self._brand,
                idx=self._idx,
                agt=self._hub_id,
                ai=self._ai,
            )
            if features is None:
                # 当前客户端没有红外能力接口：不声明任何按键
                return

        # 根据设备类别解析可用按键；解析器异常必须暴露，不能伪装成无按键。
        if isinstance(self._category, str) and self._category.lower() == "ac":
            self._available_keys = self._parse_ac_features(features)
        else:
            # 普通设备的按键列表
            self._available_keys = self._parse_normal_features(features)

        _LOGGER.debug(
            "遥控器 %s 获取到 %d 个可用按键: %s",
            self._remote_name,
            len(self._available_keys),
            self._available_keys,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """返回实体的额外状态属性。"""
        attrs = {
            "category": self._category,
            "brand": self._brand,
            "model_index": self._idx,
            "hub_id": self._hub_id,
            "device_id": self._device_id,
            "available_keys": self._available_keys,
            "remote_id": self._remote_id,
        }
        if self._ai:
            attrs["ai"] = self._ai

        # 为空调设备添加详细的功能信息
        if (
            isinstance(self._category, str)
            and self._category.lower() == "ac"
            and self._ac_features
        ):
            ac_features = self._ac_features

            # 温度范围信息
            if "temperatures" in ac_features:
                temperatures = ac_features["temperatures"]
                attrs["temperature_range"] = {
                    "min": temperatures[0],
                    "max": temperatures[-1],
                    "unit": "℃",
                }
                attrs["temperature_values"] = temperatures

            # 支持的运行模式（PDF 的取值 0-4）
            if "supported_modes" in ac_features:
                attrs["supported_modes"] = ac_features["supported_modes"]

            # 风速档位信息
            if "wind_levels" in ac_features:
                attrs["wind_levels"] = ac_features["wind_levels"]

            # 原始按键列表(针对按键型)
            if "available_keys" in ac_features:
                attrs["raw_keys"] = ac_features["available_keys"]

        return attrs

    async def async_turn_on(self, **kwargs: Any) -> None:
        """打开遥控器（虚拟操作）。"""
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """关闭遥控器（虚拟操作）。"""
        self._attr_is_on = False
        self.async_write_ha_state()

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        """发送遥控器命令。

        Args:
            command: 要发送的命令列表
            **kwargs: HA 服务附带的重复、延时等参数，不使用
        """
        commands = list(command)
        if not self._attr_is_on:
            _LOGGER.warning("遥控器 %s 处于关闭状态，无法发送命令", self._remote_name)
            return

        if not commands:
            _LOGGER.warning("遥控器 %s 收到空命令列表，未发送任何命令", self._remote_name)
            return

        if isinstance(self._category, str) and self._category.lower() == "ac":
            # 空调设备使用特殊的控制方法（含 ai 按键型与状态型拒绝）
            await self._send_ac_command(commands)
        else:
            # 普通设备发送红外按键
            await self._send_ir_keys(commands)

        _LOGGER.info("遥控器 %s 成功发送命令: %s", self._remote_name, commands)

    async def _send_ir_keys(self, commands: list[str]) -> None:
        """发送普通红外按键命令。"""
        # ai 与 idx 互斥：已建遥控器传 ai，码库遥控器传 idx
        optional: dict[str, Any] = (
            {"idx": self._idx} if (self._idx and not self._ai) else {}
        )
        await self._async_run(
            self._client.async_send_ir_key(
                agt=self._hub_id,
                me=self._device_id,
                category=self._category,
                brand=self._brand,
                keys=commands,
                ai=self._ai,
                **optional,
            )
        )

    async def _send_ac_command(self, commands: list[str]) -> None:
        """发送空调控制命令。"""
        await self._async_run(self._async_send_ac(commands))

    async def _async_send_ac(self, commands: list[str]) -> int:
        """只下发按键型空调；取能力数据的错误与下发错误走同一套映射。"""
        # 启动时没取到能力数据的，下发前再取一次
        if self._ac_type is None and (self._idx or (self._ai and self._hub_id)):
            await self._load_features()
            if self._ac_type is not None:
                self.async_write_ha_state()

        if self._ac_type == _AC_KEYS:
            optional: dict[str, Any] = (
                {"idx": self._idx} if (self._idx and not self._ai) else {}
            )
            return await self._client.async_send_ir_key(
                agt=self._hub_id,
                me=self._device_id,
                category=self._category,
                brand=self._brand,
                keys=[self._resolve_ac_key(command) for command in commands],
                ai=self._ai,
                **optional,
            )

        # 状态型空调要整套状态才能下发，remote.send_command 传不进来
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="ac_state_unknown",
            translation_placeholders={"name": self._remote_name},
        )

    def _resolve_ac_key(self, command: str) -> str:
        """按键型空调：遥控器自带的键名原样用，通用命令名换成对应键名。"""
        if command in self._available_keys:
            return command
        return next(
            (
                key
                for key in _AC_KEY_ALIASES.get(command, ())
                if key in self._available_keys
            ),
            command,
        )

    def _parse_ac_features(self, features: dict[str, Any]) -> list[str]:
        """解析空调能力数据（超级碗 PDF p44-46）。

        code_mode 为 keys 的是按键型，带 keys 列表；full、power_independent、
        power_flip 是状态型，带 ability 列表。只有按键型声明可用按键。
        """
        # API 响应边界：检查数据格式
        if not isinstance(features, dict):
            _LOGGER.warning(
                "遥控器 %s 收到非字典格式的features数据: %s",
                self._remote_name,
                type(features),
            )
            return []

        code_mode = features.get("code_mode")

        if code_mode == "keys" or (code_mode is None and "keys" in features):
            self._ac_type = _AC_KEYS
            return self._parse_keys_mode_ac(features)
        if code_mode in _AC_STATE_CODE_MODES or (
            code_mode is None and "ability" in features
        ):
            self._ac_type = _AC_STATE
            self._parse_ac_ability(features)
            return []

        _LOGGER.debug(
            "遥控器 %s 收到未知格式的features，不声明可用按键: %s",
            self._remote_name,
            features,
        )
        return []

    def _parse_ac_ability(self, features: dict[str, Any]) -> None:
        """汇总状态型空调各模式支持的温度与风量。

        ability 每项是一个模式：mode 为整数，temperature、wind 为逗号分隔的字符串。
        """
        abilities = features.get("ability")
        if not isinstance(abilities, list):
            return

        modes: set[int] = set()
        temperatures: set[int] = set()
        winds: set[int] = set()
        for item in abilities:
            # API 响应边界：ability 项必须是字典
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("mode"), int):
                modes.add(item["mode"])
            for values, field in ((temperatures, "temperature"), (winds, "wind")):
                values.update(
                    int(value)
                    for value in str(item.get(field, "")).split(",")
                    if value.strip().isdigit()
                )

        for name, values in (
            ("supported_modes", modes),
            ("temperatures", temperatures),
            ("wind_levels", winds),
        ):
            if values:
                self._ac_features[name] = sorted(values)

    def _parse_keys_mode_ac(self, features: dict[str, Any]) -> list[str]:
        """解析按键型空调的 keys 列表。"""
        keys = features.get("keys", [])

        # API 响应边界：keys 必须是列表
        if not isinstance(keys, list):
            _LOGGER.debug(
                "遥控器 %s 的keys不是列表格式: %s",
                self._remote_name,
                type(keys),
            )
            return []

        # 过滤并清理keys
        processed_keys = []
        for key in keys:
            # API 响应边界：只接受标量按键
            if isinstance(key, (str, int, float)):
                key_str = str(key).strip()
                if key_str:
                    processed_keys.append(key_str)

        if not processed_keys:
            _LOGGER.debug(
                "遥控器 %s 的keys列表为空或无效",
                self._remote_name,
            )
            return []

        # 存储keys信息供状态属性使用
        self._ac_features["available_keys"] = processed_keys

        _LOGGER.debug(
            "遥控器 %s 从按键模式解析到 %d 个功能: %s",
            self._remote_name,
            len(processed_keys),
            processed_keys[:10],  # 显示前10个避免日志过长
        )

        return processed_keys

    def _parse_normal_features(self, features: dict[str, Any]) -> list[str]:
        """解析普通设备的功能特性。"""
        # API 响应边界：features 必须是字典
        if isinstance(features, dict):
            keys = features.get("keys", [])
            # 处理 keys 为字符串（如逗号分隔）或列表的情况
            # API 响应边界：keys 可能是列表、字符串或数字
            if isinstance(keys, list):
                # 确保所有元素为字符串
                return [
                    str(k).strip() for k in keys if isinstance(k, (str, int, float))
                ]
            elif isinstance(keys, str):
                # 逗号分隔字符串转为列表
                return [k.strip() for k in keys.split(",") if k.strip()]
            elif isinstance(keys, (int, float)):
                # 单个数字转为字符串列表
                return [str(keys)]

        # 无法解析时不声明可用按键
        return []
