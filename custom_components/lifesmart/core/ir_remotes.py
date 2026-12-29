"""LifeSmart 红外遥控器自动发现与空调能力解析纯 Python 辅助模块。

本模块仅依赖标准库与纯核心模块（不导入 ``homeassistant``、``core.hub``、
``core.client`` 或 ``core.client_base``），提供：
- 红外发射器设备类型判定（含版本后缀兼容）；
- 状态型红外空调 ``GetRemoteFeature`` 能力解析（超级碗 PDF p42-46）；
- 遥控器归属发射器 ``me`` 的三级解析；
- 云端与本地 Web 统一的 ``GetRemoteFeature`` 调度；
- 按中枢自动发现 App 已建红外遥控器的 ``async_discover_hub_ir_remotes``。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .client_capabilities import ClientCapability
from .const import CONN_TYPE_LOCAL_WEB, DEVICE_ID_KEY, DEVICE_TYPE_KEY, HUB_ID_KEY
from .exceptions import LifeSmartAPIError
from .log_redaction import get_logger

_LOGGER = get_logger(__name__)
_DISCOVERY_CONCURRENCY = 4

# 能发红外的超级碗/红外模块型号（规格基线 v2.32 §2.5）
IR_TRANSMITTER_TYPES: frozenset[str] = frozenset(
    {"MSL_IRCTL", "OD_WE_IRCTL", "SL_SPOT", "SL_P_IR", "SL_LI_IR"}
)

# 状态型红外空调编码模式（超级碗 PDF p44-45）
IR_AC_STATE_CODE_MODES: frozenset[str] = frozenset(
    {"full", "power_independent", "power_flip"}
)

# SendACKeys 数值映射（云平台超级碗 PDF p24）
IR_AC_MODE_MAP: dict[int, str] = {
    0: "auto",
    1: "cool",
    2: "dry",
    3: "fan_only",
    4: "heat",
}
IR_AC_WIND_MAP: dict[int, str] = {
    0: "auto",
    1: "low",
    2: "medium",
    3: "high",
}
IR_AC_SWING_MAP: dict[int, str] = {
    0: "auto",
    1: "position_1",
    2: "position_2",
    3: "position_3",
    4: "position_4",
}

_DEVTYPE_VERSION_RE = re.compile(r"_V\d+$")
_AI_IR_ME_RE = re.compile(r"^AI_IR_([^_]+)_\d+$")


@dataclass(frozen=True, kw_only=True)
class IRACModeAbility:
    """单个空调运行模式支持的参数集合。"""

    mode: int
    temps: tuple[int, ...] = ()
    winds: tuple[int, ...] = ()
    swings: tuple[int, ...] = ()


@dataclass(frozen=True, kw_only=True)
class IRACAbility:
    """状态型红外空调解析后的完整能力表。"""

    code_mode: str
    modes: Mapping[int, IRACModeAbility]
    all_temps: tuple[int, ...]
    all_winds: tuple[int, ...]
    all_swings: tuple[int, ...]


def is_ir_transmitter(device: Mapping[str, Any]) -> bool:
    """判断设备是否为红外发射器（自动剥离 ``_V1`` 等版本后缀）。"""
    raw_type = device.get(DEVICE_TYPE_KEY)
    if not isinstance(raw_type, str) or not raw_type:
        return False
    base_type = _DEVTYPE_VERSION_RE.sub("", raw_type)
    return base_type in IR_TRANSMITTER_TYPES


def _parse_int_values(raw_value: Any) -> set[int]:
    """解析逗号分隔整数串、整数或整数序列（忽略 bool 与非法项）。"""
    values: set[int] = set()
    if raw_value is None or isinstance(raw_value, bool):
        return values
    if isinstance(raw_value, int):
        values.add(raw_value)
        return values
    if isinstance(raw_value, str):
        tokens = raw_value.split(",")
    elif isinstance(raw_value, Sequence):
        tokens = list(raw_value)
    else:
        return values

    for token in tokens:
        if isinstance(token, bool):
            continue
        if isinstance(token, int):
            values.add(token)
        elif isinstance(token, str):
            stripped = token.strip()
            if stripped.isdigit():
                values.add(int(stripped))
    return values


def _is_keys_mode_ac(features: Any) -> bool:
    """判断空调能力数据是否为按键型（``code_mode == "keys"`` 或仅含 ``keys``）。"""
    if not isinstance(features, Mapping):
        return False
    code_mode = features.get("code_mode")
    return code_mode == "keys" or (
        code_mode is None and "keys" in features and "ability" not in features
    )


def parse_ir_ac_ability(features: Any) -> IRACAbility | None:
    """解析状态型空调能力数据，按键型或无有效模式时返回 ``None``。"""
    if not isinstance(features, Mapping) or _is_keys_mode_ac(features):
        return None

    code_mode = features.get("code_mode")
    raw_ability = features.get("ability")
    if code_mode is None:
        if not isinstance(raw_ability, list):
            return None
        normalized_code_mode = "full"
    elif isinstance(code_mode, str) and code_mode in IR_AC_STATE_CODE_MODES:
        normalized_code_mode = code_mode
    else:
        return None

    if not isinstance(raw_ability, list):
        return None

    mode_temps: dict[int, set[int]] = {}
    mode_winds: dict[int, set[int]] = {}
    mode_swings: dict[int, set[int]] = {}

    for item in raw_ability:
        if not isinstance(item, Mapping):
            continue
        mode = item.get("mode")
        if type(mode) is not int or mode not in IR_AC_MODE_MAP:
            continue
        temps = {v for v in _parse_int_values(item.get("temperature")) if v > 0}
        winds = {v for v in _parse_int_values(item.get("wind")) if v in IR_AC_WIND_MAP}
        swings = {
            v for v in _parse_int_values(item.get("swing")) if v in IR_AC_SWING_MAP
        }
        mode_temps.setdefault(mode, set()).update(temps)
        mode_winds.setdefault(mode, set()).update(winds)
        mode_swings.setdefault(mode, set()).update(swings)

    if not mode_temps:
        return None

    modes: dict[int, IRACModeAbility] = {}
    all_temps: set[int] = set()
    all_winds: set[int] = set()
    all_swings: set[int] = set()

    for mode in sorted(mode_temps):
        temps_sorted = tuple(sorted(mode_temps[mode]))
        winds_sorted = tuple(sorted(mode_winds[mode]))
        swings_sorted = tuple(sorted(mode_swings[mode]))
        modes[mode] = IRACModeAbility(
            mode=mode,
            temps=temps_sorted,
            winds=winds_sorted,
            swings=swings_sorted,
        )
        all_temps.update(temps_sorted)
        all_winds.update(winds_sorted)
        all_swings.update(swings_sorted)

    return IRACAbility(
        code_mode=normalized_code_mode,
        modes=modes,
        all_temps=tuple(sorted(all_temps)),
        all_winds=tuple(sorted(all_winds)),
        all_swings=tuple(sorted(all_swings)),
    )


def resolve_remote_transmitter_me(
    ai: str,
    info: Mapping[str, Any],
    hub_transmitters: Sequence[str],
) -> str | None:
    """解析遥控器归属的红外发射器 ``me``。

    优先级：
    1. ``info["me"]`` 显式给出的非空字符串（须属于 ``hub_transmitters``，否则返回
       ``None``，避免误绑到其他发射器或已删除发射器）；
    2. ``AI_IR_<me>_<ts>`` 中提取的发射器 ID（先精确匹配，再忽略大小写返回规范值）；
    3. 该中枢仅有一个红外发射器时直接归属给它；
    4. 其余多发射器且无法唯一确定归属时返回 ``None``。
    """
    raw_me = info.get("me")
    if isinstance(raw_me, str) and raw_me.strip():
        explicit = raw_me.strip()
        if explicit in hub_transmitters:
            return explicit
        explicit_lower = explicit.lower()
        for tx in hub_transmitters:
            if tx.lower() == explicit_lower:
                return tx
        _LOGGER.debug(
            "遥控器 %s 指定的发射器 me=%s 不在当前中枢发射器列表 %s 中，已跳过",
            ai,
            explicit,
            list(hub_transmitters),
        )
        return None

    match = _AI_IR_ME_RE.match(ai)
    if match:
        candidate = match.group(1)
        if candidate in hub_transmitters:
            return candidate
        candidate_lower = candidate.lower()
        for tx in hub_transmitters:
            if tx.lower() == candidate_lower:
                return tx

    if len(hub_transmitters) == 1:
        return hub_transmitters[0]
    return None


async def fetch_ir_remote_feature(
    client: Any,
    *,
    category: str | None,
    brand: str | None = None,
    idx: str | None = None,
    agt: str | None = None,
    ai: str | None = None,
) -> Any:
    """统一调用云端或本地 Web 的 ``GetRemoteFeature``。

    无 ``ai`` 时保持 ``get_ir_remote_feature_async(category=..., brand=..., idx=...)``
    的原有签名与参数，避免破坏既有码库遥控器与测试契约。
    """
    cloud_fetch = getattr(client, "get_ir_remote_feature_async", None)
    if ai and agt:
        if cloud_fetch is not None:
            return await cloud_fetch(
                category=category,
                brand=brand or "",
                agt=agt,
                ai=ai,
            )
        supports = getattr(client, "supports", None)
        if callable(supports) and supports(ClientCapability.GET_IR_REMOTE_FEATURE):
            return await client.async_get_ir_remote_feature(agt, category, ai)
        return None

    if cloud_fetch is not None:
        return await cloud_fetch(category=category, brand=brand, idx=idx)
    return None


async def _fetch_custom_ir_keys(
    client: Any,
    *,
    agt: str,
    ai: str,
    category: str,
    brand: str,
) -> dict[str, Any] | None:
    """当 ``custom`` 遥控器特性缺少 ``keys`` 时回退调用 ``GetCustomKeys``。"""
    cloud_custom = getattr(client, "get_ir_custom_keys_async", None)
    if cloud_custom is not None:
        custom_map = await cloud_custom(agt, ai, category, brand or "custom")
    else:
        supports = getattr(client, "supports", None)
        if not callable(supports) or not supports(ClientCapability.GET_CUSTOM_IR_KEYS):
            return None
        custom_map = await client.async_get_custom_ir_keys(agt, ai)

    if isinstance(custom_map, Mapping) and custom_map:
        return {"keys": list(custom_map.values())}
    return None


def _collect_hub_transmitters(
    devices: Sequence[Mapping[str, Any]],
    excluded_hubs: set[str],
) -> dict[str, list[str]]:
    """按未排除中枢收集所有红外发射器 ``me``（保留顺序并去重）。"""
    by_hub: dict[str, list[str]] = {}
    for device in devices:
        agt = device.get(HUB_ID_KEY)
        me = device.get(DEVICE_ID_KEY)
        if (
            not isinstance(agt, str)
            or not agt
            or agt in excluded_hubs
            or not is_ir_transmitter(device)
            or not isinstance(me, str)
            or not me
        ):
            continue
        txs = by_hub.setdefault(agt, [])
        if me not in txs:
            txs.append(me)
    return by_hub


def _clean_optional_str(value: Any) -> str:
    """把外部响应中的可选字符串字段归一为去首尾空白的字符串。"""
    return value.strip() if isinstance(value, str) else ""


async def async_discover_hub_ir_remotes(
    hub: Any,
    *,
    log_failures: bool = True,
) -> tuple[tuple[dict[str, Any], ...], bool]:
    """发现 hub 下所有未排除红外中枢上已在 App 创建的遥控器。

    返回 ``(discovered_remotes, discovery_complete)``。单中枢或单遥控器拉取失败
    时优雅降级不阻断集成加载（后台重试传 ``log_failures=False`` 降为 debug 避免
    刷屏）；任一中枢列表或特性获取失败时将 ``discovery_complete`` 置为 ``False``。
    """
    log_fail = _LOGGER.warning if log_failures else _LOGGER.debug
    client = hub.get_client()
    supports = getattr(client, "supports", None)
    if (
        client is None
        or not callable(supports)
        or not supports(ClientCapability.IR_REMOTE_LIST)
    ):
        return (), True

    excluded_devices, excluded_hubs = hub.get_exclude_config()
    all_hub_transmitters = _collect_hub_transmitters(hub.get_devices(), excluded_hubs)
    eligible_hubs = [
        agt
        for agt in sorted(all_hub_transmitters)
        if any(tx not in excluded_devices for tx in all_hub_transmitters[agt])
    ]
    if not eligible_hubs:
        return (), True

    discovered: list[dict[str, Any]] = []
    discovery_complete = True
    supports_ac_control = bool(getattr(client, "supports_ir_ac_control", False))
    is_local_web = getattr(hub, "connection_type", None) == CONN_TYPE_LOCAL_WEB
    semaphore = asyncio.Semaphore(_DISCOVERY_CONCURRENCY)

    async def _inspect_remote(
        agt: str,
        raw_ai: Any,
        info: Any,
        hub_transmitters: Sequence[str],
    ) -> tuple[dict[str, Any] | None, bool]:
        if not isinstance(raw_ai, str) or not raw_ai.strip():
            return None, True
        ai = raw_ai.strip()
        if not isinstance(info, Mapping):
            return None, True
        category = _clean_optional_str(info.get("category"))
        if not category:
            return None, True

        me = resolve_remote_transmitter_me(ai, info, hub_transmitters)
        if me is None or me in excluded_devices or ai in excluded_devices:
            return None, True

        brand = _clean_optional_str(info.get("brand"))
        idx = _clean_optional_str(info.get("idx")) or None
        name = _clean_optional_str(info.get("name")) or ai
        is_ac = category.lower() == "ac"
        normalized_category = "ac" if is_ac else category
        remote_id = ai if is_local_web else f"{agt}_{ai}"
        remote_complete = True

        async with semaphore:
            features: Any = None
            try:
                features = await fetch_ir_remote_feature(
                    client,
                    category=normalized_category,
                    brand=brand,
                    agt=agt,
                    ai=ai,
                )
            except (LifeSmartAPIError, OSError, ValueError) as err:
                log_fail("获取遥控器 %s (%s) 特性失败: %s", name, ai, err)
                remote_complete = False

            has_keys = isinstance(features, Mapping) and bool(features.get("keys"))
            if category.lower() == "custom" and not has_keys:
                try:
                    fallback = await _fetch_custom_ir_keys(
                        client,
                        agt=agt,
                        ai=ai,
                        category=category,
                        brand=brand,
                    )
                    if fallback is not None:
                        features = fallback
                except (LifeSmartAPIError, OSError, ValueError) as err:
                    log_fail(
                        "获取自定义遥控器 %s (%s) 按键失败: %s", name, ai, err
                    )

            base_item: dict[str, Any] = {
                "remote_id": remote_id,
                "hub_id": agt,
                "device_id": me,
                "category": normalized_category,
                "brand": brand,
                "idx": idx,
                "ai": ai,
                "name": name,
            }

            if is_ac:
                ability = parse_ir_ac_ability(features)
                if ability is not None:
                    if not supports_ac_control or not brand:
                        _LOGGER.debug(
                            "跳过不可直接控制的状态型空调遥控器 %s (%s): "
                            "supports_ac_control=%s, has_brand=%s",
                            name,
                            ai,
                            supports_ac_control,
                            bool(brand),
                        )
                        return None, remote_complete
                    item: dict[str, Any] = {
                        **base_item,
                        "entity_platform": "climate",
                        "_features": dict(features),
                        "_ability": ability,
                    }
                    if supports(ClientCapability.GET_AC_REMOTE_STATE):
                        try:
                            raw_state = await client.async_get_ac_remote_state(agt, ai)
                            if isinstance(raw_state, Mapping):
                                item["_ac_state"] = dict(raw_state)
                        except (LifeSmartAPIError, OSError, ValueError) as err:
                            log_fail(
                                "获取空调遥控器 %s (%s) 当前状态失败: %s",
                                name,
                                ai,
                                err,
                            )
                    return item, remote_complete

                if _is_keys_mode_ac(features):
                    return (
                        {
                            **base_item,
                            "entity_platform": "remote",
                            "_features": dict(features),
                        },
                        remote_complete,
                    )

                _LOGGER.debug(
                    "跳过未知特性格式的空调遥控器 %s (%s): %s",
                    name,
                    ai,
                    type(features).__name__,
                )
                return None, remote_complete

            return (
                {
                    **base_item,
                    "entity_platform": "remote",
                    "_features": (
                        dict(features) if isinstance(features, Mapping) else None
                    ),
                },
                remote_complete,
            )

    for agt in eligible_hubs:
        try:
            listed = await client.async_get_ir_remote_list(agt)
        except (LifeSmartAPIError, OSError, ValueError) as err:
            log_fail("获取中枢 %s 的红外遥控器列表失败: %s", agt, err)
            discovery_complete = False
            continue

        if not isinstance(listed, Mapping):
            log_fail(
                "中枢 %s 的红外遥控器列表返回非映射类型: %s",
                agt,
                type(listed).__name__,
            )
            discovery_complete = False
            continue

        sorted_items = sorted(listed.items(), key=lambda pair: str(pair[0]))
        results = await asyncio.gather(
            *(
                _inspect_remote(agt, raw_ai, info, all_hub_transmitters[agt])
                for raw_ai, info in sorted_items
            )
        )
        for item, remote_complete in results:
            if not remote_complete:
                discovery_complete = False
            if item is not None:
                discovered.append(item)

    return tuple(discovered), discovery_complete
