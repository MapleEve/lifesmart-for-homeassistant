"""LifeSmart 遥控器实体平台。

此模块提供遥控器实体的实现，支持通过配置流程创建的遥控器。
替代了之前的服务调用方式，提供更符合 Home Assistant 设计理念的实体操作。

由 @MapleEve 创建。
"""

from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.components.remote import RemoteEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DOMAIN, MANUFACTURER
from .core.exceptions import LifeSmartAPIError
from .core.hub import LifeSmartConfigEntry
from .core.log_redaction import get_logger
from .entity import LifeSmartEntity

_LOGGER = get_logger(__name__)

PARALLEL_UPDATES = 0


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
            model=f"{self._brand} {self._category} Remote",
            **optional,
        )

        # 可用按键列表（将在实体添加到HA时获取）
        self._available_keys: list[str] = []
        self._ac_features: dict[str, Any] = {}

        # 默认为开启状态（遥控器实体通常是虚拟的，总是可用的）
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        """实体添加到 Home Assistant 时的初始化。"""
        await super().async_added_to_hass()

        fetch = getattr(self._client, "get_ir_remote_feature_async", None)
        if fetch is None:
            # 本地客户端没有红外码库接口：不声明任何按键
            self._available_keys = []
            return

        try:
            # 获取遥控器支持的按键列表
            features = await fetch(
                category=self._category,
                brand=self._brand,
                idx=self._idx,
            )
        except (LifeSmartAPIError, OSError, ValueError) as err:
            _LOGGER.warning(
                "无法获取遥控器 %s 的按键列表: %s",
                self._remote_name,
                err,
            )
            # 当红外码库或 features API 无法证明按键存在时，不创建默认按键。
            # 用户仍可显式发送命令，但实体属性不能把猜测按键广告成能力。
            self._available_keys = []
            return

        # 根据设备类别解析可用按键；解析器异常必须暴露，不能伪装成无按键。
        if self._category == "ac":
            # 空调设备有特殊的功能结构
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

        # 为空调设备添加详细的功能信息
        if self._category == "ac" and self._ac_features:
            ac_features = self._ac_features

            # 温度范围信息
            if "temp_range" in ac_features:
                temp_range = ac_features["temp_range"]
                attrs["temperature_range"] = {
                    "min": temp_range.get("min"),
                    "max": temp_range.get("max"),
                    "unit": "℃",
                }
                attrs["temperature_values"] = temp_range.get("values", [])

            # 支持的运行模式
            if "supported_modes" in ac_features:
                attrs["supported_modes"] = ac_features["supported_modes"]

            # 风速档位信息
            if "wind_levels" in ac_features:
                attrs["wind_levels"] = ac_features["wind_levels"]

            # 摆风模式
            if "swing_modes" in ac_features:
                attrs["swing_modes"] = ac_features["swing_modes"]

            # 电源选项
            if "power_values" in ac_features:
                attrs["power_options"] = ac_features["power_values"]

            # 原始按键列表(针对keys模式)
            if "available_keys" in ac_features:
                attrs["raw_keys"] = ac_features["available_keys"]

            # 功能完整性标识
            attrs["feature_completeness"] = {
                "has_temperature_range": "temp_range" in ac_features,
                "has_mode_list": "supported_modes" in ac_features,
                "has_wind_levels": "wind_levels" in ac_features,
                "has_swing_modes": "swing_modes" in ac_features,
                "parsing_method": (
                    "ability_array" if "temp_range" in ac_features else "keys_array"
                ),
            }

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
            **kwargs: 额外参数（用于空调等特殊设备）
        """
        commands = list(command)
        if not self._attr_is_on:
            _LOGGER.warning("遥控器 %s 处于关闭状态，无法发送命令", self._remote_name)
            return

        if not commands:
            _LOGGER.warning("遥控器 %s 收到空命令列表，未发送任何命令", self._remote_name)
            return

        if self._category == "ac":
            # 空调设备使用特殊的控制方法
            await self._send_ac_command(commands, **kwargs)
        else:
            # 普通设备发送红外按键
            await self._send_ir_keys(commands)

        _LOGGER.info("遥控器 %s 成功发送命令: %s", self._remote_name, commands)

    async def _send_ir_keys(self, commands: list[str]) -> None:
        """发送普通红外按键命令。"""
        # 虚拟遥控器使用 idx 参数；通用码库不传 idx
        optional: dict[str, Any] = {"idx": self._idx} if self._idx else {}
        await self._async_run(
            self._client.async_send_ir_key(
                agt=self._hub_id,
                me=self._device_id,
                category=self._category,
                brand=self._brand,
                keys=commands,
                ai="",
                **optional,
            )
        )

    async def _send_ac_command(self, commands: list[str], **kwargs: Any) -> None:
        """发送空调控制命令。"""
        # 从命令和参数中构建空调控制选项
        ac_options = {
            "agt": self._hub_id,
            "me": self._device_id,
            "category": self._category,
            "brand": self._brand,
            "key": commands[0],
            "power": kwargs.get("power", 1),
            "mode": kwargs.get("mode", 1),
            "temp": kwargs.get("temp", 25),
            "wind": kwargs.get("wind", 0),
            "swing": kwargs.get("swing", 0),
        }

        # 添加可选参数
        if "keyDetail" in kwargs:
            ac_options["keyDetail"] = kwargs["keyDetail"]

        await self._async_run(
            self._client.async_ir_control(self._device_id, ac_options)
        )

    def _parse_ac_features(self, features: dict[str, Any]) -> list[str]:
        """解析空调设备的功能特性。

        根据API返回的数据结构解析空调遥控器支持的功能：
        - code_mode="full": 解析ability数组，获取详细功能信息
        - code_mode="keys": 直接使用keys列表
        - 其他情况: 不声明可用按键
        """
        # API 响应边界：检查数据格式
        if not isinstance(features, dict):
            _LOGGER.warning(
                "遥控器 %s 收到非字典格式的features数据: %s",
                self._remote_name,
                type(features),
            )
            return []

        code_mode = features.get("code_mode", "unknown")

        if code_mode == "full":
            # 解析完整模式的ability数组
            return self._parse_full_mode_ac(features)
        elif code_mode == "keys":
            # 解析按键模式的keys数组
            return self._parse_keys_mode_ac(features)
        elif "keys" in features:
            # 无code_mode但有keys字段，按普通设备处理
            return self._parse_keys_mode_ac(features)
        elif "ability" in features:
            # 无code_mode但有ability字段，按完整模式处理
            return self._parse_full_mode_ac(features)
        else:
            _LOGGER.debug(
                "遥控器 %s 收到未知格式的features，不声明可用按键: %s",
                self._remote_name,
                features,
            )
            return []

    def _parse_full_mode_ac(self, features: dict[str, Any]) -> list[str]:
        """解析完整模式的空调功能 (code_mode="full")。

        解析ability数组中的详细功能信息，生成对应的按键列表。
        """
        available_keys = []
        abilities = features.get("ability", [])

        for ability_info in abilities:
            # API 响应边界：ability 项必须是字典
            if not isinstance(ability_info, dict):
                continue

            ability_name = ability_info.get("ability")
            ability_values = ability_info.get("values", [])

            if ability_name == "power":
                # 电源控制
                available_keys.append("power")
                self._ac_features["power_values"] = ability_values

            elif ability_name == "mode":
                # 模式控制
                available_keys.append("mode")
                self._ac_features["supported_modes"] = ability_values
                # 为支持的模式添加对应按键
                for mode in ability_values:
                    if mode in ["auto", "cool", "heat", "dry", "fan"]:
                        mode_key = f"mode_{mode}"
                        if mode_key not in available_keys:
                            available_keys.append(mode_key)

            elif ability_name == "temp":
                # 温度控制
                available_keys.extend(["temp_up", "temp_down"])
                # 计算温度范围
                try:
                    temp_values = [int(v) for v in ability_values if str(v).isdigit()]
                    if temp_values:
                        self._ac_features["temp_range"] = {
                            "min": min(temp_values),
                            "max": max(temp_values),
                            "values": sorted(temp_values),
                        }
                except (ValueError, TypeError) as e:
                    _LOGGER.debug(
                        "遥控器 %s 解析温度范围时出错: %s",
                        self._remote_name,
                        e,
                    )

            elif ability_name == "wind":
                # 风速控制
                available_keys.append("wind")
                self._ac_features["wind_levels"] = ability_values
                # 为不同风速添加具体按键
                for level in ability_values:
                    if str(level).lower() != "auto":  # auto已经包含在wind中
                        wind_key = f"wind_{level}"
                        if wind_key not in available_keys:
                            available_keys.append(wind_key)

            elif ability_name == "swing":
                # 摆风控制
                available_keys.append("swing")
                self._ac_features["swing_modes"] = ability_values

        # 如果没有解析到任何功能，不声明可用按键。
        if not available_keys:
            _LOGGER.debug(
                "遥控器 %s 未从完整模式中解析到功能，不声明可用按键",
                self._remote_name,
            )
            return []

        # 去重并排序
        return sorted(list(set(available_keys)))

    def _parse_keys_mode_ac(self, features: dict[str, Any]) -> list[str]:
        """解析按键模式的空调功能 (code_mode="keys")。

        对于code_mode为"keys"的空调，直接使用keys列表作为按键。
        """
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
