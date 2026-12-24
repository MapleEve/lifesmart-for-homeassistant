"""2.10.1 通用控制器（General Controller）

仓库规格 md「#### 2.10.1 通用控制器（General Controller）」一节的设备规格。

PDF v2.32 第 62-63 页 P1（32 位）：bit31 为 1 时可由软件设置工作模式（只读位）；
bit25-27 工作模式（(val>>24)&0xE 取 0、2、4、6、8、10，12、14 没有定义）；bit24 点动
或保持；bit16-18 三路开关打开后延迟关闭使能；bit0-15 延迟秒数。修改时保留其他位。
p62-65 没有写 P1 的下发 type，这里取当前上报值，待真机确认。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
)


def _status_io() -> dict[str, Any]:
    """P5/P6/P7 状态触发 IO；每次调用返回全新的 dict。"""
    return {
        "description": "status",
        "data_type": "status_input",
        "processor_type": "type_bit_0_switch",
    }


def _curtain_io(description: str, action: str) -> dict[str, Any]:
    """窗帘模式下的 P2/P3/P4 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {action: {"type": CMD_TYPE_ON, "val": 1}},
    }


def _switch_io() -> dict[str, Any]:
    """自由模式与三路开关模式下的 P2/P3/P4 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _config_io(translation_key: str, **extra: Any) -> dict[str, Any]:
    """P1 位段实体的公共部分；每次调用返回全新的 dict。"""
    return {
        "description": translation_key,
        "data_type": "control_config",
        "processor_type": "direct_value",
        "io": "P1",
        "entity_category": "config",
        "translation_key": translation_key,
        **extra,
    }


def _config_command() -> dict[str, Any]:
    """P1 写入命令：type 取当前上报值（p62-65 未写，待真机确认）。"""
    return {"type_from_state": True}


def _work_mode_select(write_enable_bit: int | None) -> dict[str, Any]:
    """工作模式 bit25-27；write_enable_bit 为 0 时设备只认拨码，不下发。"""
    extra: dict[str, Any] = {
        "bit_shift": 25,
        "bit_mask": 0x7,
        "options": {
            0: "free",
            1: "two_wire_curtain",
            2: "three_wire_curtain",
            3: "dc_motor",
            4: "three_switch",
            5: "three_switch_momentary",
        },
        "commands": {"set_config": _config_command()},
    }
    if write_enable_bit is not None:
        extra["write_enable_bit"] = write_enable_bit
    return _config_io("controller_work_mode", **extra)


def _auto_off_switch(channel: int) -> dict[str, Any]:
    """第 channel 路开关的延迟关闭使能，bit16-18。"""
    return _config_io(
        f"controller_auto_off_{channel}",
        bit=15 + channel,
        commands={"on": _config_command(), "off": _config_command()},
    )


def config_platforms(
    write_enable_bit: int | None,
) -> dict[str, dict[str, dict[str, Any]]]:
    """P1 拆出的配置实体，按平台分组；每个工作模式下都存在。"""
    return {
        "select": {
            "P1_work_mode": _work_mode_select(write_enable_bit),
            "P1_switch_action": _config_io(
                "controller_switch_action",
                bit_shift=24,
                bit_mask=0x1,
                options={0: "latching", 1: "momentary"},
                commands={"set_config": _config_command()},
            ),
        },
        "switch": {
            f"P1_auto_off_{channel}": _auto_off_switch(channel) for channel in (1, 2, 3)
        },
        "number": {
            "P1_auto_off_delay": _config_io(
                "controller_auto_off_delay",
                bit_shift=0,
                bit_mask=0xFFFF,
                min_value=0,
                max_value=0xFFFF,
                step=1,
                mode="box",
                device_class="duration",
                unit_of_measurement="s",
                commands={"set_config": _config_command()},
            ),
        },
    }


def mode_platforms(
    write_enable_bit: int | None, **platforms: dict[str, Any]
) -> dict[str, Any]:
    """一个工作模式的平台集合：模式自身的 IO 加 P1 配置实体。"""
    merged = config_platforms(write_enable_bit)
    for platform, ios in platforms.items():
        merged[platform] = {**ios, **merged.get(platform, {})}
    return merged


def root_platforms(
    write_enable_bit: int | None, **platforms: dict[str, Any]
) -> dict[str, Any]:
    """根级 platforms：全部 IO 的元数据。"""
    return {
        platform: {"io_configs": ios}
        for platform, ios in mode_platforms(write_enable_bit, **platforms).items()
    }


# PDF p.62：SL_P 的 bit31 为 0 时工作模式只由拨码决定
_WRITE_ENABLE_BIT: Final = 31

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_P": {
        "name": "通用控制器",
        "category": "cover",
        "dynamic": True,
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P2", "close": "P3", "stop": "P4"},
            "control_modes": {
                "free_mode": {
                    "condition": "(P1>>24)&0xe == 0",
                    # PDF 未定义 P1 缺失；按自由模式解析，保住老用户已有的 P5~P7
                    "default_when_missing": True,
                    **mode_platforms(
                        _WRITE_ENABLE_BIT,
                        binary_sensor={
                            "P5": _status_io(),
                            "P6": _status_io(),
                            "P7": _status_io(),
                        },
                        # PDF p.62：P2~P4 为 Ctrl1~Ctrl3，RW，没有工作模式限制
                        switch={
                            "P2": _switch_io(),
                            "P3": _switch_io(),
                            "P4": _switch_io(),
                        },
                    ),
                },
                "cover_mode": {
                    "condition": "(P1>>24)&0xe in [2,4,6]",
                    **mode_platforms(
                        _WRITE_ENABLE_BIT,
                        cover={
                            "P2": _curtain_io("open_curtain", "open"),
                            "P3": _curtain_io("close_curtain", "close"),
                            "P4": _curtain_io("curtain", "stop"),
                        },
                    ),
                },
                "switch_mode": {
                    "condition": "(P1>>24)&0xe in [8,10]",
                    **mode_platforms(
                        _WRITE_ENABLE_BIT,
                        switch={
                            "P2": _switch_io(),
                            "P3": _switch_io(),
                            "P4": _switch_io(),
                        },
                    ),
                },
                # PDF 没有定义 12、14：只保留配置实体，工作模式显示未知
                "reserved_mode": {
                    "condition": "(P1>>24)&0xe in [12,14]",
                    **mode_platforms(_WRITE_ENABLE_BIT),
                },
            },
        },
        "platforms": root_platforms(
            _WRITE_ENABLE_BIT,
            cover={
                "P2": _curtain_io("open_curtain", "open"),
                "P3": _curtain_io("close_curtain", "close"),
                "P4": _curtain_io("curtain", "stop"),
            },
            switch={
                "P2": _switch_io(),
                "P3": _switch_io(),
                "P4": _switch_io(),
            },
            binary_sensor={
                "P5": _status_io(),
                "P6": _status_io(),
                "P7": _status_io(),
            },
        ),
    },
}
