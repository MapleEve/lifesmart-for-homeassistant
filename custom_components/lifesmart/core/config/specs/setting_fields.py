"""可写设置的 number/select 配置构造；一个 IO 的每个位段对应一个配置类实体。

``command`` 是命令配置：固定 type 时给 ``{"type": ...}``，规格写明「type 保持当前值」
时给 ``{"type_from_state": True}``，需要掉电保存时再加 ``non_volatile``。
"""

from typing import Any


def number_field(
    io: str,
    translation_key: str,
    command: dict[str, Any],
    *,
    shift: int,
    mask: int,
    min_value: float,
    max_value: float,
    step: float = 1,
    scale: float = 1,
    offset: float = 0,
    unit: str | None = None,
) -> dict[str, Any]:
    """位段数值：数值 = 位段码 * scale + offset。"""
    config: dict[str, Any] = {
        "description": translation_key,
        "data_type": "config_bitfield",
        "processor_type": "direct_value",
        "io": io,
        "bit_shift": shift,
        "bit_mask": mask,
        "scale": scale,
        "offset": offset,
        "min_value": min_value,
        "max_value": max_value,
        "step": step,
        "mode": "box",
        "entity_category": "config",
        "translation_key": translation_key,
        "commands": {"set_value": dict(command)},
    }
    if unit is not None:
        config["unit_of_measurement"] = unit
    return config


def select_field(
    io: str,
    translation_key: str,
    command: dict[str, Any],
    options: dict[int, str],
    *,
    shift: int = 0,
    mask: int = 0,
    value_ranges: tuple[tuple[int, int | None, str], ...] = (),
) -> dict[str, Any]:
    """位段选择；mask 为 0 时选项对应整个 val。"""
    return {
        "description": translation_key,
        "data_type": "config_bitfield",
        "processor_type": "direct_value",
        "io": io,
        "bit_shift": shift,
        "bit_mask": mask,
        "options": dict(options),
        "value_ranges": value_ranges,
        "entity_category": "config",
        "translation_key": translation_key,
        "commands": {"set_value": dict(command)},
    }
