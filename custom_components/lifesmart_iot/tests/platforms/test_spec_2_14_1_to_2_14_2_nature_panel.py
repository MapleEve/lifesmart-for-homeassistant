"""
规格基线 2.14.1、2.14.2 逐 IO 测试（SL_NATURE 超级面板PRO 的温控模式与开关模式）。

依据：规格基线 PDF v2.32 p72（2.14.1 表）、p73（P7、P9 选项说明与风速区间）、
p74（2.14.2 与 2.14.3 说明、P5 取值）、附录 3.5.1（p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B12 命名工厂（经 setup_integration_nature_panels_2_14 装载 4 台，本文件取
  其中 3 台 SL_NATURE，共 16 个实体：P5 为 3 与 P5 低字节为 6 各 1 个 climate 加 2 个
  binary_sensor 加 2 个 sensor 加 1 个 select，P5 低字节为 1 有 3 个 switch 加 1 个
  sensor）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 目标温度越界由 HA 服务层拦截，夹取直调实体的 async_set_temperature；下发断言
  mock_client 的 async_send_single_command。

模式与映射：
- 〔基线〕p72 P5 的 val&0xFF 为 1 是开关面板、2 是 PoE 面板、3 或 6 是温控面板，p74
  写明不存在 P5 属性时缺省是开关面板；panels.DEVICES["SL_NATURE"] 的两个 condition 按此选
  switch_mode 与 climate_mode，default_when_missing 声明 switch_mode 在缺 P5 时缺省；静态解析器
  static_device_resolver.py:332-359 按位与掩码比较，高字节不影响，:303-310 只在 P5 键
  不存在时取缺省模式（P5 为空字典或 PoE 的 2 都不缺省）；
- 〔基线〕p72 P7 为 1 Auto、2 Fan、3 Cool、4 Heat、7 DN、8 DN_Heat；〔配置〕映射为
  auto、fan_only、cool、heat、heat、heat_cool，4 与 7 用预设 heating、floor_heating
  区分，8 与 main 一致；选 heat 时当前码已是 4 或 7 且可选就保持该码，否则下发当前 P6
  下第一个制热码（P6 为 5 时是 7）；
- 〔基线〕p73 P9、P10 的 val：0 Stop（off）、0<val<30 Low、30<=val<65 Medium、
  65<=val<100 High、101 Auto，100 与大于 101 没有定义；P9 是目标风速（RW），决定
  climate 的 fan_mode，P10 是当前风速（R），为独立的枚举传感器；
- 〔基线〕p72 P1、p73 P8、P9 的下发：P1 打开 (0x81, 1)、关闭 (0x80, 0)；P7 与 P9
  的 type 为 0xCE，P8 的 type 为 0x88，val 为原始温度值（目标温度乘 10），P9 的 Stop
  下发 0；
- 〔基线〕p72 P6 的 (val>>6)&0x7 为设备类型，p73-p74 的 P7、P9 选项说明按它限定可选项；
  cfg_mode_gating 逐项登记，只限制可选项与下发，设备上报的 P7 只要有定义就照常显示，
  不在可选项里的 P9 为未知；P6 缺失或取值未登记（如 7）时放开全部选项；P6 为 0（新风）、2（水地暖）时不支持 MODE，开机分别为
  fan_only 与 heat，选该模式只开机、不下发 P7（与 main 一致）；
- 〔基线〕p72 P6 可写：只改 (val>>6)&0x7 的 3 位，其它位保留，type 为 0xFF；由配置类
  select 下发。

PM 缺口（本文件按生产现状断言，不改生产）：
- 〔基线〕p74 的 P5 低字节为 2 的 PoE 面板（2.14.3）没有 IO 表，同样不解析、没有实体。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.config.specs import panels
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_SET_RAW_ON,
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.platform.platform_detection import (
    get_device_platform_mapping,
)
from custom_components.lifesmart_iot.core.resolver import (
    ResolutionStatus,
    get_device_resolver,
)

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)
from ..utils.typed_factories import (
    create_nature_panel_climate_p5_3,
    create_nature_panel_climate_p5_6,
    create_nature_panel_switch_p5_1,
)

# ============================================================================
# === 规格基线 2.14.1、2.14.2 参数表 ===
# ============================================================================

# 3 台 SL_NATURE 的设备标识 me；〔配置〕工厂按 P5 取值命名。
CLIMATE_3 = "nature_panel_2_14_1_p5_3"
CLIMATE_6 = "nature_panel_2_14_1_p5_6"
SWITCH_1 = "nature_panel_2_14_2_p5_1"
ALL_MES = [CLIMATE_3, CLIMATE_6, SWITCH_1]
ALL_ME_IDS = ["p5-3", "p5-6", "p5-1"]
CLIMATE_MES = [CLIMATE_3, CLIMATE_6]
CLIMATE_ME_IDS = ["p5-3", "p5-6"]
SWITCH_KEYS = ["P1", "P2", "P3"]

# 规格基线下发命令字面值。〔基线〕p72 打开 type=0x81,val=1，关闭 type=0x80,val=0；P7、
# P9 的 type 为 0xCE，P8 的 type 为 0x88。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_CONFIG = 0xCE
TYPE_SET_TEMP = 0x88
# 〔基线〕p72 P6 下发 type 保持原样，或者为 0xFF。
TYPE_SET_CFG = 0xFF

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_PRESET_MODE = "set_preset_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: dict[str, tuple[tuple[str, str | None], ...]] = {
    CLIMATE_3: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P2"),
        (BINARY_SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P10"),
        (SELECT_DOMAIN, "P6"),
    ),
    CLIMATE_6: (
        (CLIMATE_DOMAIN, None),
        (BINARY_SENSOR_DOMAIN, "P2"),
        (BINARY_SENSOR_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P4"),
        (SENSOR_DOMAIN, "P10"),
        (SELECT_DOMAIN, "P6"),
    ),
    SWITCH_1: (
        (SWITCH_DOMAIN, "P1"),
        (SWITCH_DOMAIN, "P2"),
        (SWITCH_DOMAIN, "P3"),
        (SENSOR_DOMAIN, "P5"),
    ),
}

# 工厂的初始状态。〔配置〕工厂值：P5 为 3 开机制冷（P6 为 3），P5 低字节为 6 关机制热
# （P6 为 4）。
ON_MODE = {CLIMATE_3: HVACMode.COOL, CLIMATE_6: HVACMode.HEAT}
INITIAL_POWER_TYPE = {CLIMATE_3: TYPE_ON, CLIMATE_6: TYPE_OFF}
# P9 目标风速为 45 与 75，P10 当前风速为 15 与 75。
INITIAL_FAN = {CLIMATE_3: "medium", CLIMATE_6: "high"}
INITIAL_FAN_VAL = {CLIMATE_3: 45, CLIMATE_6: 75}
INITIAL_CURRENT_FAN = {CLIMATE_3: "low", CLIMATE_6: "high"}
# 〔基线〕p72 P6 的 (val>>6)&0x7：0 新风、1 盘管单阀、2 水地暖、3 盘管加水地暖、4 盘管
# 双阀、5 水地暖加新风、6 冷热风独立。选项名〔配置〕。
CFG_OPTIONS = [
    "fresh_air",
    "fan_coil_single_valve",
    "floor_heating",
    "fan_coil_floor_heating",
    "fan_coil_dual_valve",
    "floor_heating_fresh_air",
    "cool_heat_fan_independent",
]
INITIAL_CFG = {CLIMATE_3: CFG_OPTIONS[3], CLIMATE_6: CFG_OPTIONS[4]}
INITIAL_TEMPS = {
    CLIMATE_3: {"P4": 24.5, "P8": 22.0},
    CLIMATE_6: {"P4": 21.0, "P8": 25.0},
}
TEMP_ATTRS = {"P4": "current_temperature", "P8": "temperature"}
BINARY_INITIAL = {
    (CLIMATE_3, "P2"): STATE_ON,
    (CLIMATE_3, "P3"): STATE_OFF,
    (CLIMATE_6, "P2"): STATE_OFF,
    (CLIMATE_6, "P3"): STATE_ON,
}
SWITCH_INITIAL = {"P1": STATE_ON, "P2": STATE_OFF, "P3": STATE_ON}
SWITCH_P5_INITIAL = "switch_panel"

POWER_ON = {"type": TYPE_ON, "val": 1}

# 动态模式解析：(P5 的 val, 期望模式)。〔基线〕p72、p74 val&0xFF；高字节不影响〔推论〕。
MODE_BY_P5 = [
    (1, "switch_mode"),
    (0x0201, "switch_mode"),
    (3, "climate_mode"),
    (0x0103, "climate_mode"),
    (6, "climate_mode"),
    (0x0106, "climate_mode"),
]
MODE_BY_P5_IDS = [
    "p5-1",
    "p5-0x0201",
    "p5-3",
    "p5-0x0103",
    "p5-6",
    "p5-0x0106",
]
# 不匹配任何模式的 P5（键存在）。〔基线〕2 为 PoE 面板（2.14.3），0、4、5 不在表中。
UNRESOLVED_P5 = [0, 2, 4, 5, 0x0102]
UNRESOLVED_P5_IDS = ["p5-0", "p5-2-poe", "p5-4", "p5-5", "p5-0x0102-poe"]

# P1 的 (type, val, 是否开机)。〔基线〕p72 type%2==1 表示打开，忽略 val。
POWER_CASES = [
    (TYPE_OFF, 1, False),
    (TYPE_OFF, 0, False),
    (TYPE_ON, 0, True),
    (TYPE_ON, 1, True),
]
POWER_IDS = [
    "type-0x80-val-1-off",
    "type-0x80-val-0-off",
    "type-0x81-val-0-on",
    "type-0x81-val-1-on",
]
# type 缺失或不是 int 的 P1。〔推论〕无法判断开关，状态为 unknown。
BAD_POWER_IOS = [{"val": 1}, {"type": "bad", "val": 1}, {"type": True, "val": 1}]
BAD_POWER_IDS = ["missing-type", "string-type", "bool-type"]

# P7 的 (me, val, 期望状态)。〔基线〕p72 的 1、2、3、4、7、8；〔配置〕映射见模块说明；
# 0、5、6、9 没有映射，状态为 unknown。〔基线〕p73 按 P6 限定的是可以选择的码：P5 为 3
# 的工厂 P6 为 3，1 Auto 不可选；P5 低字节为 6 的工厂 P6 为 4，8 DN_Heat 不可选；设备
# 已经报上来的码仍按 p72 显示。
_UNK = STATE_UNKNOWN
MODE_EXPECTED: dict[str, dict[int, str]] = {
    CLIMATE_3: {
        1: HVACMode.AUTO,
        2: HVACMode.FAN_ONLY,
        3: HVACMode.COOL,
        4: HVACMode.HEAT,
        7: HVACMode.HEAT,
        8: HVACMode.HEAT_COOL,
        0: _UNK,
        5: _UNK,
        6: _UNK,
        9: _UNK,
    },
    CLIMATE_6: {
        1: HVACMode.AUTO,
        2: HVACMode.FAN_ONLY,
        3: HVACMode.COOL,
        4: HVACMode.HEAT,
        7: HVACMode.HEAT,
        8: HVACMode.HEAT_COOL,
        0: _UNK,
        5: _UNK,
        6: _UNK,
        9: _UNK,
    },
}
MODE_CASES = [
    (me, code, expected)
    for me, cases in MODE_EXPECTED.items()
    for code, expected in cases.items()
]
MODE_IDS = [
    f"{me[len('nature_panel_2_14_1_') :]}-p7-{code}-{expected}"
    for me, code, expected in MODE_CASES
]
# 开机后推送的第一个可选 P7 与期望状态；用来验证关机时不显示模式。
FIRST_MODE = {CLIMATE_3: (2, HVACMode.FAN_ONLY), CLIMATE_6: (1, HVACMode.AUTO)}

# P4、P8 的 (IO 数据, 期望温度)。〔基线〕p72 v 为温度值，val 为温度值乘 10；v 为 0 也
# 算存在〔附录〕。
TEMP_CASES = [
    ({"v": 22.5, "val": 225}, 22.5),
    ({"v": 22.5, "val": 999}, 22.5),
    ({"val": 235}, 23.5),
    ({"v": 0, "val": 235}, 0.0),
    ({"val": -25}, -2.5),
]
TEMP_IDS = ["v-and-val", "v-wins-over-val", "val-only", "v-zero", "val-negative"]

# 风速 val 的 (val, 期望 fan_mode)。〔基线〕p73 区间：0 Stop、0<val<30 Low、30<=val<65
# Medium、65<=val<100 High、101 Auto；100 与大于 101 在 p73 没有定义，〔配置〕状态为
# None；0 的 Stop 对应 HA 的 off。
FAN_CASES = [
    (-1, None),
    (0, "off"),
    (1, "low"),
    (15, "low"),
    (29, "low"),
    (30, "medium"),
    (45, "medium"),
    (64, "medium"),
    (65, "high"),
    (75, "high"),
    (99, "high"),
    (100, None),
    (101, "auto"),
    (102, None),
]
FAN_IDS = [f"val-{raw}-{name or 'none'}" for raw, name in FAN_CASES]
FAN_REFRESH_CASES = [(0, "off"), (15, "low"), (100, None), (101, "auto")]
FAN_REFRESH_IDS = ["val-0-off", "val-15-low", "val-100-none", "val-101-auto"]

# set_hvac_mode 的 (me, 模式, 下发 P7 的 val)。〔基线〕p72 P7 的 1、2、3、4、8；工厂 P7
# 为 3 与 4，制热下发 4、heat_cool 下发 8〔配置〕；只含当前 P6 的可选模式。
HVAC_COMMAND_CASES = [
    (CLIMATE_3, HVACMode.FAN_ONLY, 2),
    (CLIMATE_3, HVACMode.COOL, 3),
    (CLIMATE_3, HVACMode.HEAT, 4),
    (CLIMATE_3, HVACMode.HEAT_COOL, 8),
    (CLIMATE_6, HVACMode.AUTO, 1),
    (CLIMATE_6, HVACMode.FAN_ONLY, 2),
    (CLIMATE_6, HVACMode.COOL, 3),
    (CLIMATE_6, HVACMode.HEAT, 4),
]
HVAC_COMMAND_IDS = [
    f"{me[len('nature_panel_2_14_1_') :]}-{mode.value}-{code}"
    for me, mode, code in HVAC_COMMAND_CASES
]
# 当前 P6 不可选的 (me, 模式)。〔基线〕p73：P6 为 3 没有 Auto，P6 为 4 没有 DN_Heat。
HVAC_REJECTED_CASES = [(CLIMATE_3, HVACMode.AUTO), (CLIMATE_6, HVACMode.HEAT_COOL)]
HVAC_REJECTED_IDS = ["p5-3-auto", "p5-6-heat-cool"]
# set_fan_mode 的 (风速, 下发 P9 的 val)。〔基线〕p73 下发 0、15、45、75、101。
FAN_COMMAND_CASES = [
    ("off", 0),
    ("low", 15),
    ("medium", 45),
    ("high", 75),
    ("auto", 101),
]
FAN_COMMAND_IDS = ["off-0", "low-15", "medium-45", "high-75", "auto-101"]

# P6 的 (val>>6)&0x7 对应的 (hvac_modes, fan_modes)。〔基线〕p72-p74：0 新风与 2 水地暖
# 的 P7 不支持 MODE（开机为 fan_only 与 heat〔配置〕），2 的 P9 不支持 tF，5 的 P7 为 Fan 与 DN（7 映射为 heat），6 的 P9
# 只有 Low 与 Stop。
FULL_FANS = ["off", "low", "medium", "high", "auto"]
P6_GATING = {
    0: ([HVACMode.OFF, HVACMode.FAN_ONLY], FULL_FANS),
    1: (
        [HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.COOL, HVACMode.HEAT],
        FULL_FANS,
    ),
    2: ([HVACMode.OFF, HVACMode.HEAT], []),
    3: (
        [
            HVACMode.OFF,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.HEAT_COOL,
        ],
        FULL_FANS,
    ),
    4: (
        [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
        ],
        FULL_FANS,
    ),
    5: ([HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.HEAT], FULL_FANS),
    6: (
        [HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.COOL, HVACMode.HEAT],
        ["off", "low"],
    ),
}
# 各 P6 取值下的可选预设。〔基线〕p73 P7 选项说明：Heat 为 4、DN 为 7；只有一种制热时
# 不出现预设〔配置〕。
P6_PRESETS = {
    3: ["heating", "floor_heating"],
    4: ["heating", "floor_heating"],
}
# 工厂 P7 为 3（制冷）时各 P6 取值下的状态；0、2 不看 P7，5 不能选制冷但照常
# 显示设备上报的 3。
P6_COOL_STATE = {
    0: HVACMode.FAN_ONLY,
    1: HVACMode.COOL,
    2: HVACMode.HEAT,
    3: HVACMode.COOL,
    4: HVACMode.COOL,
    5: HVACMode.COOL,
    6: HVACMode.COOL,
}

# 全部实体 (me, domain, IO 键)。
ENTITY_CASES = [
    (me, domain, io_key) for me in ALL_MES for domain, io_key in SPEC_ENTITIES[me]
]
ENTITY_IDS = [
    f"{me[len('nature_panel_') :]}-{domain}-{(io_key or 'device').lower()}".replace(
        "_", "-"
    )
    for me, domain, io_key in ENTITY_CASES
]

# 缺设备期间发送的推送 (推送 IO 键, 推送值, 期望状态)。
AVAIL_PUSH: dict[tuple[str, str, str | None], tuple[str, dict[str, Any], Any]] = {
    (CLIMATE_3, CLIMATE_DOMAIN, None): (
        "P1",
        {"type": TYPE_OFF, "val": 0},
        HVACMode.OFF,
    ),
    (CLIMATE_3, BINARY_SENSOR_DOMAIN, "P2"): (
        "P2",
        {"type": TYPE_OFF, "val": 0},
        STATE_OFF,
    ),
    (CLIMATE_3, BINARY_SENSOR_DOMAIN, "P3"): (
        "P3",
        {"type": TYPE_ON, "val": 1},
        STATE_ON,
    ),
    (CLIMATE_3, SENSOR_DOMAIN, "P4"): ("P4", {"val": 198, "v": 19.8}, "19.8"),
    (CLIMATE_3, SENSOR_DOMAIN, "P10"): ("P10", {"val": 101}, "auto"),
    (CLIMATE_3, SELECT_DOMAIN, "P6"): ("P6", {"val": 1 << 6}, CFG_OPTIONS[1]),
    (CLIMATE_6, CLIMATE_DOMAIN, None): ("P1", POWER_ON, HVACMode.HEAT),
    (CLIMATE_6, BINARY_SENSOR_DOMAIN, "P2"): ("P2", POWER_ON, STATE_ON),
    (CLIMATE_6, BINARY_SENSOR_DOMAIN, "P3"): (
        "P3",
        {"type": TYPE_OFF, "val": 0},
        STATE_OFF,
    ),
    (CLIMATE_6, SENSOR_DOMAIN, "P4"): ("P4", {"val": 198, "v": 19.8}, "19.8"),
    (CLIMATE_6, SENSOR_DOMAIN, "P10"): ("P10", {"val": 0}, "off"),
    (CLIMATE_6, SELECT_DOMAIN, "P6"): ("P6", {"val": 6 << 6}, CFG_OPTIONS[6]),
    (SWITCH_1, SWITCH_DOMAIN, "P1"): ("P1", {"type": TYPE_OFF, "val": 0}, STATE_OFF),
    (SWITCH_1, SWITCH_DOMAIN, "P2"): ("P2", POWER_ON, STATE_ON),
    (SWITCH_1, SWITCH_DOMAIN, "P3"): ("P3", {"type": TYPE_OFF, "val": 0}, STATE_OFF),
    (SWITCH_1, SENSOR_DOMAIN, "P5"): ("P5", {"val": 3}, "thermostat_panel"),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in ENTITY_CASES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, dict[str, Any]]] = {
    CLIMATE_3: {
        "P1": POWER_ON,
        "P2": {"type": TYPE_OFF, "val": 0},
        "P3": POWER_ON,
        "P4": {"val": 230, "v": 23.0},
        "P7": {"val": 2},
        "P10": {"val": 101},
    },
    CLIMATE_6: {
        "P1": POWER_ON,
        "P2": POWER_ON,
        "P3": {"type": TYPE_OFF, "val": 0},
        "P4": {"val": 185, "v": 18.5},
        "P7": {"val": 1},
        "P10": {"val": 0},
    },
    SWITCH_1: {
        "P1": {"type": TYPE_OFF, "val": 0},
        "P2": POWER_ON,
        "P3": {"type": TYPE_OFF, "val": 0},
        "P5": {"val": 0x0301},
    },
}
REFRESHED_STATES: dict[tuple[str, str, str | None], Any] = {
    (CLIMATE_3, CLIMATE_DOMAIN, None): HVACMode.FAN_ONLY,
    (CLIMATE_3, BINARY_SENSOR_DOMAIN, "P2"): STATE_OFF,
    (CLIMATE_3, BINARY_SENSOR_DOMAIN, "P3"): STATE_ON,
    (CLIMATE_3, SENSOR_DOMAIN, "P4"): "23.0",
    (CLIMATE_3, SENSOR_DOMAIN, "P10"): "auto",
    (CLIMATE_3, SELECT_DOMAIN, "P6"): CFG_OPTIONS[3],
    (CLIMATE_6, CLIMATE_DOMAIN, None): HVACMode.AUTO,
    (CLIMATE_6, BINARY_SENSOR_DOMAIN, "P2"): STATE_ON,
    (CLIMATE_6, BINARY_SENSOR_DOMAIN, "P3"): STATE_OFF,
    (CLIMATE_6, SENSOR_DOMAIN, "P4"): "18.5",
    (CLIMATE_6, SENSOR_DOMAIN, "P10"): "off",
    (CLIMATE_6, SELECT_DOMAIN, "P6"): CFG_OPTIONS[4],
    (SWITCH_1, SWITCH_DOMAIN, "P1"): STATE_OFF,
    (SWITCH_1, SWITCH_DOMAIN, "P2"): STATE_ON,
    (SWITCH_1, SWITCH_DOMAIN, "P3"): STATE_OFF,
    (SWITCH_1, SENSOR_DOMAIN, "P5"): "switch_panel",
}


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], me: str) -> dict[str, Any]:
    """按设备标识 me 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["me"] == me]
    assert len(matched) == 1, f"设备列表中应恰有一台 {me}"
    return matched[0]


def _unique_id(device: dict[str, Any], io_key: str | None) -> str:
    """按生产公式生成实体 unique_id（io_key 为 None 表示设备级 climate）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], io_key: str | None
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, io_key)
    )
    assert entity_id is not None, f"{device['me']} 的 {domain}.{io_key} 应已注册"
    return entity_id


def _climate_id(hass: HomeAssistant, device: dict[str, Any]) -> str:
    """取设备级 climate 实体的 entity_id。"""
    return _entity_id(hass, CLIMATE_DOMAIN, device, None)


def _entity_object(hass: HomeAssistant, domain: str, entity_id: str) -> Any:
    """取已加载的实体对象。"""
    entity = hass.data["entity_components"][domain].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


def _attr(hass: HomeAssistant, entity_id: str, name: str) -> Any:
    """取实体状态属性；没有该属性时为 None。"""
    return _state(hass, entity_id).attributes.get(name)


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    io_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（按 IO 的 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, io_key)),
        dict(io_data),
    )
    await hass.async_block_till_done()


async def _global_refresh_with_replaced_table(
    hass: HomeAssistant,
    entry: ConfigEntry,
    mutate: Callable[[list[dict[str, Any]]], None],
) -> None:
    """
    模拟 hub 整表替换后发全局刷新信号。

    hub 当前表换成新列表（深拷贝后由 mutate 修改），装载时交给 hub 的设备列表
    （夹具对象）保持不动。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


async def _refresh_with_table(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
) -> None:
    """把 hub 当前表整表换成 devices 并发全局刷新信号。"""
    get_attached_hub(entry).get_devices.return_value = devices
    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


def _table_with(
    devices: list[dict[str, Any]], mutate: Callable[[list[dict[str, Any]]], None]
) -> list[dict[str, Any]]:
    """返回 devices 深拷贝后经 mutate 修改的新表，夹具列表保持不动。"""
    new_devices = copy.deepcopy(devices)
    mutate(new_devices)
    return new_devices


def _set_ios(me: str, io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中目标设备的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, me)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

    return _mutate


def _drop_ios(me: str, io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, me)["data"]
        for io_key in io_keys:
            del data[io_key]

    return _mutate


def _empty_data(me: str):
    """返回 mutate 函数：把新表中目标设备的 data 换成空字典。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, me)["data"] = {}

    return _mutate


def _drop_device(me: str):
    """返回 mutate 函数：从新表中去掉目标设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["me"] != me]

    return _mutate


def _compose(*mutates: Callable[[list[dict[str, Any]]], None]):
    """返回 mutate 函数：按顺序依次执行 mutates。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        for mutate in mutates:
            mutate(devices)

    return _mutate


def _device_entry(hass: HomeAssistant, device: dict[str, Any]) -> dr.DeviceEntry:
    """取设备注册表中 (lifesmart, agt, me) 对应的唯一设备条目。"""
    identifier = (DOMAIN, device["agt"], device["me"])
    matched = [
        entry
        for entry in dr.async_get(hass).devices.values()
        if identifier in entry.identifiers
    ]
    assert len(matched) == 1, f"{identifier} 应恰有一个设备条目"
    return matched[0]


def _registry_entities(
    hass: HomeAssistant, device: dict[str, Any]
) -> set[tuple[str, str]]:
    """取设备注册表条目下全部实体的 (domain, unique_id) 集合。"""
    device_id = _device_entry(hass, device).id
    return {
        (entry.domain, entry.unique_id)
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
    }


def _assert_commands(
    mock_client: AsyncMock,
    device: dict[str, Any],
    expected: list[tuple[str, int, int]],
) -> None:
    """断言按顺序下发恰好 expected 列出的单命令 (IO 键, type, val)，每个 val 为
    int；多命令接口未被调用。"""
    sent = mock_client.async_send_single_command.await_args_list
    assert sent == [
        call(device["agt"], device["me"], io_key, cmd_type, val)
        for io_key, cmd_type, val in expected
    ]
    for item in sent:
        assert type(item.args[4]) is int, f"下发 val 应为 int，实际为 {item.args[4]!r}"
    mock_client.async_send_multi_command.assert_not_called()


async def _climate_call(
    hass: HomeAssistant, service: str, entity_id: str, **data: Any
) -> None:
    """调用 climate 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


async def _switch_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 switch 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


async def _select_call(hass: HomeAssistant, entity_id: str, option: str) -> None:
    """调用 select.select_option（阻塞到执行完成）。"""
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, "option": option},
        blocking=True,
    )


async def _power_on(hass: HomeAssistant, device: dict[str, Any]) -> None:
    """推送 P1 开机，使 P7 的模式解析可见。"""
    await _push_entity_update(hass, device, "P1", POWER_ON)


def _seed_mode_code(expected: str) -> int:
    """取一个解析结果与 expected 不同的 P7 val，用来先把状态推走。"""
    return 8 if expected == HVACMode.FAN_ONLY else 2


def _seed_fan_val(expected: str | None) -> int:
    """取一个解析结果与 expected 不同的风速 val，用来先把状态推走。"""
    return 15 if expected == "auto" else 101


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """按字符串比较实体状态（HVACMode 为 StrEnum，与字符串相等）。"""
    assert _state(hass, entity_id).state == expected


@pytest.fixture
def devices(mock_nature_panel_devices_2_14: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 4 台设备（夹具对象）。"""
    return mock_nature_panel_devices_2_14


@pytest.fixture
def entry(setup_integration_nature_panels_2_14: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_nature_panels_2_14


# ============================================================================
# === 动态模式解析：P5 低字节选择 switch_mode 或 climate_mode ===
# ============================================================================


class TestDynamicModeResolver:
    """直接调用静态解析器：P5&0xFF 为 1 → switch_mode，3 或 6 → climate_mode，其余与
    缺 P5 都不解析。"""

    @pytest.mark.parametrize(
        ("p5_val", "expected_mode"), MODE_BY_P5, ids=MODE_BY_P5_IDS
    )
    def test_r1_p5_low_byte_selects_mode(self, p5_val: int, expected_mode: str):
        """R1 P5 的 val&0xFF 为 1 → switch_mode；为 3 或 6 → climate_mode；高字节
        （0x0201、0x0103、0x0106）不影响。

        〔基线〕p72 P5 val&0xFF 为 3 或 6 是温控面板，p74 val&0xFF 为 1 是开关面板；
        panels.DEVICES["SL_NATURE"] 的 condition 与静态解析器的位与比较。
        """
        device = create_nature_panel_climate_p5_3()
        device["data"]["P5"] = {"val": p5_val}

        result = get_device_resolver().resolve_device_config(device)

        assert result.success is True
        assert result.device_config.device_mode == expected_mode

    @pytest.mark.parametrize("p5_val", UNRESOLVED_P5, ids=UNRESOLVED_P5_IDS)
    def test_r2_other_p5_values_do_not_resolve(self, p5_val: int):
        """R2 P5 的 val&0xFF 为 0、2（PoE 面板）、4、5 → 解析失败，没有设备配置，
        错误信息为未匹配动态模式；P5 键存在时不走缺省模式。

        〔基线〕p74 PoE 面板（2.14.3）没有 IO 表，p74 的缺省只针对「不存在 P5 属性」；
        〔推论〕不在表中的取值不解析。
        """
        device = create_nature_panel_climate_p5_3()
        device["data"]["P5"] = {"val": p5_val}

        result = get_device_resolver().resolve_device_config(device)

        assert result.success is False
        assert result.status == ResolutionStatus.ERROR
        assert result.device_config is None
        assert result.error_message == (
            "No matching strict dynamic mode for device SL_NATURE"
        )
        assert get_device_platform_mapping(device) == {}

    def test_r3_missing_p5_defaults_to_switch_mode(self):
        """R3 数据里没有 P5 键 → 缺省按 switch_mode 解析：switch P1、P2、P3 加 sensor
        P5；缺省标记只在 switch_mode 上，climate_mode 没有。

        〔基线〕p74「若不存在 P5 属性，则缺省认为是超能开关面板」；缺省标记
        panels.DEVICES["SL_NATURE"] 的 default_when_missing 与静态解析器 static_device_resolver.py:303-310。
        """
        device = create_nature_panel_switch_p5_1()
        device["data"] = {"P1": copy.deepcopy(POWER_ON)}

        result = get_device_resolver().resolve_device_config(device)

        assert result.success is True
        assert result.device_config.device_mode == "switch_mode"
        mode_configs = result.device_config.source_mapping["_mode_configs"]
        assert mode_configs["switch_mode"]["default_when_missing"] is True
        assert "default_when_missing" not in mode_configs["climate_mode"]
        assert {
            key: set(ios) for key, ios in get_device_platform_mapping(device).items()
        } == {"switch": {"P1", "P2", "P3"}, "sensor": {"P5"}}

    @pytest.mark.parametrize(
        "p5_io",
        [{}, {"val": 2}, {"val": 0x0102}, {"val": 0}],
        ids=["empty-p5", "p5-2-poe", "p5-0x0102-poe", "p5-0"],
    )
    def test_r3b_present_p5_does_not_default(self, p5_io: dict[str, Any]):
        """R3b P5 键存在但取值不是 1、3、6（含空字典与 PoE 的 2）→ 不走缺省，解析
        失败，设备没有任何平台映射。

        〔基线〕p74 只对「不存在 P5 属性」缺省；PoE 面板没有 IO 表。
        """
        device = create_nature_panel_switch_p5_1()
        device["data"] = {"P1": copy.deepcopy(POWER_ON), "P5": dict(p5_io)}

        result = get_device_resolver().resolve_device_config(device)

        assert result.success is False
        assert result.error_message == (
            "No matching strict dynamic mode for device SL_NATURE"
        )
        assert get_device_platform_mapping(device) == {}

    def test_r4_resolved_platforms_per_mode(self):
        """R4 解析后的平台与 IO：climate_mode 为 climate（P1、P4、P5、P6、P7、P8、P9）
        加 binary_sensor（P2、P3）加 sensor（P4、P10）加 select（P6）；switch_mode 为
        switch（P1、P2、P3）加 sensor（P5）。

        〔基线〕p72 与 p74 的 IO idx 列；平台归属〔配置〕。
        """
        climate_map = get_device_platform_mapping(create_nature_panel_climate_p5_3())
        climate_map_6 = get_device_platform_mapping(create_nature_panel_climate_p5_6())
        switch_map = get_device_platform_mapping(create_nature_panel_switch_p5_1())

        assert climate_map_6 == climate_map
        assert {key: set(ios) for key, ios in climate_map.items()} == {
            "climate": {"P1", "P4", "P5", "P6", "P7", "P8", "P9"},
            "binary_sensor": {"P2", "P3"},
            "sensor": {"P4", "P10"},
            "select": {"P6"},
        }
        assert {key: set(ios) for key, ios in switch_map.items()} == {
            "switch": {"P1", "P2", "P3"},
            "sensor": {"P5"},
        }


# ============================================================================
# === 设备层：实体集合、实体描述与初始状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestDeviceLevel:
    """3 台 SL_NATURE：实体注册表集合、设备注册表条目、实体属性与初始状态。"""

    @pytest.mark.parametrize("me", ALL_MES, ids=ALL_ME_IDS)
    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：P5 为 3 与 6 各 6 个实体（climate、
        binary_sensor P2、P3、sensor P4、P10、select P6），P5 低字节为 1 有 4 个实体（switch P1、P2、P3、sensor
        P5），不多不少。

        〔基线〕p72、p74 IO idx 列；平台归属〔配置〕。
        """
        device = _find_device(devices, me)
        expected = {
            (domain, _unique_id(device, io_key))
            for domain, io_key in SPEC_ENTITIES[me]
        }

        assert _registry_entities(hass, device) == expected

    async def test_g2_sixteen_entities_for_three_devices(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G2 3 台 SL_NATURE 共 16 个实体（6 加 6 加 4）。

        〔配置〕各模式的平台归属。
        """
        total = sum(
            len(_registry_entities(hass, _find_device(devices, me))) for me in ALL_MES
        )

        assert total == 16

    @pytest.mark.parametrize("me", ALL_MES, ids=ALL_ME_IDS)
    async def test_g3_device_registry_name(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """G3 设备注册表条目的 name 为设备名。

        〔推论〕name 取工厂设备名。
        """
        device = _find_device(devices, me)

        assert _device_entry(hass, device).name == device["name"]

    @pytest.mark.parametrize(
        ("me", "state", "fan", "target", "current", "cfg"),
        [
            (CLIMATE_3, HVACMode.COOL, "medium", 22.0, 24.5, 3),
            (CLIMATE_6, HVACMode.OFF, "high", 25.0, 21.0, 4),
        ],
        ids=CLIMATE_ME_IDS,
    )
    async def test_g4_climate_metadata_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        state: str,
        fan: str,
        target: float,
        current: float,
        cfg: int,
    ):
        """G4 climate：hvac_modes 按工厂 P6 限定（P5 为 3 的 P6 为 3 → off、fan_only、
        cool、heat；P5 低字节为 6 的 P6 为 4 → off、auto、fan_only、cool、heat），预设按
        P6_PRESETS，fan_modes 为 off、low、medium、high、auto，温度范围 5 至 35，特性为
        开关机加风速加预设加目标温度；初始：P5 为 3 开机 P7 为 3 P9 为 45 → cool、
        medium、目标 22.0、当前 24.5；P5 低字节为 6 关机 P9 为 75 → off、high、目标
        25.0、当前 21.0。

        〔基线〕p72 P1、P4、P7 与 p73 P8、P9；p73-p74 按 P6 限定 P7 选项、P9 的 0
        为 Stop；hvac_modes 与 fan_modes 顺序、温度范围与特性〔配置〕。
        """
        entity_id = _climate_id(hass, _find_device(devices, me))
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = P6_GATING[cfg][0]
        attributes = _state(hass, entity_id).attributes

        assert list(entity.hvac_modes) == expected_modes
        assert list(entity.fan_modes) == FULL_FANS
        assert (entity.min_temp, entity.max_temp) == (5.0, 35.0)
        assert entity.supported_features == features
        assert _state(hass, entity_id).state == state
        assert attributes["fan_mode"] == fan
        assert list(attributes["preset_modes"]) == P6_PRESETS[cfg]
        assert attributes["temperature"] == target
        assert attributes["current_temperature"] == current
        assert list(attributes["hvac_modes"]) == expected_modes
        assert list(attributes["fan_modes"]) == FULL_FANS
        assert attributes["min_temp"] == 5.0
        assert attributes["max_temp"] == 35.0

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    async def test_g5_binary_sensor_description_and_initial_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
    ):
        """G5 binary_sensor P2、P3：key 为 IO 键、device_class opening、处理器
        type_bit_0_switch；初始状态取工厂 type 的最低位。

        〔基线〕p72 P2、P3 阀门状态；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description

        assert description.key == io_key
        assert description.device_class == "opening"
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert _state(hass, entity_id).state == BINARY_INITIAL[(me, io_key)]
        assert _attr(hass, entity_id, "device_class") == "opening"

    @pytest.mark.parametrize("io_key", SWITCH_KEYS)
    async def test_g6_switch_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], io_key: str
    ):
        """G6 switch P1、P2、P3：key 为 IO 键、device_class switch、处理器
        type_bit_0_switch、on 与 off 命令为 (0x81, 1) 与 (0x80, 0)；初始状态取工厂
        type 的最低位（P1 开、P2 关、P3 开）。

        〔基线〕p74 P1、P2、P3 开关与下发命令；设备类与处理器〔配置〕。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        io = _entity_object(hass, SWITCH_DOMAIN, entity_id).entity_description.ios[
            io_key
        ]

        assert io.processor_type == "type_bit_0_switch"
        assert (io.commands["on"].cmd_type, io.commands["on"].val) == (TYPE_ON, 1)
        assert (io.commands["off"].cmd_type, io.commands["off"].val) == (TYPE_OFF, 0)
        assert _state(hass, entity_id).state == SWITCH_INITIAL[io_key]
        assert _attr(hass, entity_id, "device_class") == "switch"

    async def test_g7_p5_sensor_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """G7 sensor P5（设备种类）：key P5、枚举设备类，没有单位与状态类；初始 val 为
        0x0201，取低 8 位 1 → 开关面板。

        〔基线〕p74 val&0xFF 指示设备种类；选项名〔配置〕。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P5")
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description

        assert description.key == "P5"
        assert description.ios["P5"].processor_type == "direct_value"
        assert description.device_class == "enum"
        assert description.native_unit_of_measurement is None
        assert description.state_class is None
        assert _state(hass, entity_id).state == SWITCH_P5_INITIAL

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_g8_p4_temperature_sensor_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """G8 sensor P4（当前温度）：设备类 temperature、单位 °C、状态类
        measurement；初始取 v。

        〔基线〕p72 P4 的 v 为温度值；main 在温控版上有该传感器，沿用以保住老用户实体。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, _find_device(devices, me), "P4")
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description

        assert description.key == "P4"
        assert description.ios["P4"].processor_type == "val_div_10"
        assert description.device_class == "temperature"
        assert description.native_unit_of_measurement == "°C"
        assert description.state_class == "measurement"
        assert _state(hass, entity_id).state == str(INITIAL_TEMPS[me]["P4"])

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_g9_fan_sensor_and_cfg_select_description_and_initial_state(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """G9 sensor P10（当前风速）为五档枚举；select P6（CFG 配置）为配置类，0 至 6
        共七项；初始取工厂值。

        〔基线〕p73 P10（R）、p72 P6（RW）；平台与选项名〔配置〕。
        """
        device = _find_device(devices, me)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        select_id = _entity_id(hass, SELECT_DOMAIN, device, "P6")

        assert _attr(hass, sensor_id, "device_class") == "enum"
        assert _attr(hass, sensor_id, "options") == FULL_FANS
        assert _state(hass, sensor_id).state == INITIAL_CURRENT_FAN[me]
        assert _attr(hass, select_id, "options") == CFG_OPTIONS
        assert _state(hass, select_id).state == INITIAL_CFG[me]
        assert (
            er.async_get(hass).async_get(select_id).entity_category
            is EntityCategory.CONFIG
        )


# ============================================================================
# === climate：P1 开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimatePower:
    """P1：type 最低位为开关，忽略 val；关机时状态为 off，开机时按 P7 解析模式。"""

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize(
        ("io_type", "io_val", "expect_on"), POWER_CASES, ids=POWER_IDS
    )
    async def test_p1_entity_update_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_type: int,
        io_val: int,
        expect_on: bool,
    ):
        """P1 逐实体信号 P1：type 0x80 → off，type 0x81 → 开机后按 P7 解析模式
        （P5 为 3 为 cool，P5 低字节为 6 为 heat），与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p72 P1
        type%2==1 表示打开、type%2==0 表示关闭，忽略 val。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        expected = ON_MODE[me] if expect_on else HVACMode.OFF
        seed_type = TYPE_OFF if expect_on else TYPE_ON
        await _push_entity_update(hass, device, "P1", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, device, "P1", {"type": io_type, "val": io_val}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize(
        ("io_type", "io_val", "expect_on"), POWER_CASES, ids=POWER_IDS
    )
    async def test_p2_global_refresh_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_type: int,
        io_val: int,
        expect_on: bool,
    ):
        """P2 全局刷新：hub 整表替换，先刷成与期望相反的 type，再刷成目标 type 与
        val → 同逐实体信号的解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p72 P1 type%2。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        expected = ON_MODE[me] if expect_on else HVACMode.OFF
        seed_type = TYPE_OFF if expect_on else TYPE_ON
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {"P1": {"type": seed_type, "val": 0}})
        )
        assert _state(hass, entity_id).state != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {"P1": {"type": io_type, "val": io_val}})
        )

        assert _state(hass, entity_id).state == expected
        assert device["data"]["P1"]["type"] == INITIAL_POWER_TYPE[me]

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize("bad_io", BAD_POWER_IOS, ids=BAD_POWER_IDS)
    async def test_p3_invalid_type_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        bad_io: dict[str, Any],
    ):
        """P3 逐实体信号 P1：type 缺失或不是 int（字符串、bool）→ unknown，实体保持
        可用（不是 unavailable）。

        先推送关机使状态为 off。〔基线〕p72 type 最低位表示开关；非 int 的 type
        〔推论〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _push_entity_update(hass, device, "P1", bad_io)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_p4_power_off_hides_mode_until_power_on(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], me: str
    ):
        """P4 关机后推送 P7 为当前 P6 可选的第一个码（P5 为 3 的 2、P5 低字节为 6 的
        1）状态仍为 off；再开机 → fan_only 或 auto（P7 的值已保留）。

        〔基线〕p72 P1 关闭、P7 模式；关机优先于模式〔推论〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        code, expected = FIRST_MODE[me]
        await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 0})

        await _push_entity_update(hass, device, "P7", {"val": code})
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _power_on(hass, device)

        assert _state(hass, entity_id).state == expected


# ============================================================================
# === climate：P7 模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateMode:
    """P7：1 auto、2 fan_only、3 cool、4 与 7 都是 heat（用预设区分）、8 heat_cool；没有
    映射的码为 unknown，当前 P6 不可选的码照常显示。"""

    @pytest.mark.parametrize(("me", "code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m1_entity_update_decodes_mode(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        code: int,
        expected: str,
    ):
        """M1 开机后逐实体信号 P7 {val}：1 → auto、2 → fan_only、3 → cool、4 与 7 →
        heat、8 → heat_cool；0、5、6、9 没有映射 → unknown。P5 为 3 的工厂 P6 为 3 时不能
        选 1、P5 低字节为 6 的工厂 P6 为 4 时不能选 8，设备报上来仍照常显示。

        先推送另一个模式使状态变化可见。〔基线〕p72 P7 的 1、2、3、4、7、8；映射
        〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        await _power_on(hass, device)
        await _push_entity_update(
            hass, device, "P7", {"val": _seed_mode_code(expected)}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, "P7", {"val": code})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("me", "code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m2_global_refresh_decodes_mode(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        code: int,
        expected: str,
    ):
        """M2 全局刷新：hub 整表替换，开机并先刷成另一个模式，再刷成目标 val → 同
        逐实体信号的解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p72 P7。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(me, {"P1": POWER_ON, "P7": {"val": _seed_mode_code(expected)}}),
        )
        assert _state(hass, entity_id).state != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {"P1": POWER_ON, "P7": {"val": code}})
        )

        assert _state(hass, entity_id).state == expected
        assert device["data"]["P1"]["type"] == INITIAL_POWER_TYPE[me]

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_m3_missing_or_non_int_p7_is_unknown(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """M3 开机时数据里没有 P7 → unknown（不是 unavailable）；换回原表 → 回到
        工厂状态；再推送 P7 为字符串或 bool → unknown。

        〔配置〕IO 缺失值为未知，实体保持可用；非 int 的 val〔推论〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _compose(_set_ios(me, {"P1": POWER_ON}), _drop_ios(me, ("P7",))),
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
        await _power_on(hass, device)
        for bad_val in ("bad", True):
            await _push_entity_update(hass, device, "P7", {"val": 3})
            assert _state(hass, entity_id).state == HVACMode.COOL
            await _push_entity_update(hass, device, "P7", {"val": bad_val})
            assert _state(hass, entity_id).state == STATE_UNKNOWN


    @pytest.mark.parametrize(
        ("code", "preset"),
        [
            (4, "heating"),
            (7, "floor_heating"),
            (8, None),
            (3, None),
        ],
        ids=["heat", "dn", "dn-heat", "cool"],
    )
    async def test_m4_heat_codes_are_distinguished_by_preset(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        code: int,
        preset: str | None,
    ):
        """M4 P6 为 3 时 P7 的 4、7 分别为预设 heating、floor_heating，8（heat_cool）与
        制冷没有预设。〔基线〕p72 P7；映射〔配置〕。"""
        device = _find_device(devices, CLIMATE_3)

        await _push_entity_update(hass, device, "P7", {"val": code})

        assert _attr(hass, _climate_id(hass, device), "preset_mode") == preset

    @pytest.mark.parametrize(
        ("start", "expected"),
        [(2, 4), (4, 4), (7, 7), (8, 4)],
        ids=["from-fan", "keeps-heat", "keeps-dn", "from-dn-heat"],
    )
    async def test_m5_selecting_heat_keeps_the_current_heat_code(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        start: int,
        expected: int,
    ):
        """M5 选 heat 时当前码已是制热或地暖就保持该码；否则（含地暖加空调）下发 4。
        〔配置〕不因为选 heat 把地暖改成空调制热。"""
        device = _find_device(devices, CLIMATE_3)
        await _push_entity_update(hass, device, "P7", {"val": start})

        await _climate_call(
            hass,
            SERVICE_SET_HVAC_MODE,
            _climate_id(hass, device),
            hvac_mode=HVACMode.HEAT.value,
        )

        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_CONFIG, expected)],
        )

    @pytest.mark.parametrize(
        ("preset", "code"),
        [("heating", 4), ("floor_heating", 7)],
    )
    async def test_m6_set_preset_mode_sends_code_without_power_command(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        preset: str,
        code: int,
    ):
        """M6 选预设直接下发 (P7, 0xCE, 4、7)，不下发开关机。〔基线〕p72 P7。"""
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode=preset
        )

        _assert_commands(mock_client, device, [("P7", TYPE_SET_CONFIG, code)])
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert _attr(hass, entity_id, "preset_mode") == preset

    @pytest.mark.parametrize("is_on", [True, False], ids=["on", "off"])
    @pytest.mark.parametrize(
        ("cfg", "code", "new_cfg", "expected"),
        [
            (4, 1, 1, HVACMode.AUTO),
            (4, 4, 5, HVACMode.HEAT),
            (3, 8, 1, HVACMode.HEAT_COOL),
        ],
        ids=["auto-to-cfg-1", "heat-to-cfg-5", "heat-cool-to-cfg-1"],
    )
    async def test_m7_changing_p6_keeps_showing_the_reported_mode(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        cfg: int,
        code: int,
        new_cfg: int,
        expected: HVACMode,
        is_on: bool,
    ):
        """M7 用 select 改 P6 后，设备仍报原来的 P7：该模式不再可选，但开机时照常显示；
        关机时改 P6 再打开也一样，不会变成 unknown。

        〔基线〕p72 P7 的取值定义与 P6 无关，p73 按 P6 限定的是可以选择的值。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P6", {"val": cfg << 6})
        await _push_entity_update(hass, device, "P7", {"val": code})
        if not is_on:
            await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 0})

        await _select_call(
            hass, _entity_id(hass, SELECT_DOMAIN, device, "P6"), CFG_OPTIONS[new_cfg]
        )
        if not is_on:
            assert _state(hass, entity_id).state == HVACMode.OFF
            await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        assert _state(hass, entity_id).state == expected
        assert list(_attr(hass, entity_id, "hvac_modes")) == P6_GATING[new_cfg][0]


# ============================================================================
# === climate：P4 当前温度、P8 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateTemperature:
    """P4 当前温度与 P8 目标温度：有 v 取 v，缺 v 时 val 除以 10，缺 IO 为 None。"""

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize("io_key", ["P4", "P8"])
    @pytest.mark.parametrize(("io_data", "expected"), TEMP_CASES, ids=TEMP_IDS)
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 P4（当前温度）与 P8（目标温度）：有 v 取 v（v 与 val 不一致
        时以 v 为准，v 为 0 也算存在）；缺 v 时 val 除以 10（235 → 23.5，-25 → -2.5）。

        工厂值均不同于推送值。〔基线〕p72 v 为温度值，val 为温度值乘 10；v 的优先级
        〔附录〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        attr = TEMP_ATTRS[io_key]
        assert _attr(hass, entity_id, attr) == INITIAL_TEMPS[me][io_key]

        await _push_entity_update(hass, device, io_key, io_data)

        assert _attr(hass, entity_id, attr) == expected

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize("io_key", ["P4", "P8"])
    @pytest.mark.parametrize(("io_data", "expected"), TEMP_CASES, ids=TEMP_IDS)
    async def test_t2_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """T2 全局刷新：hub 整表替换，P4 与 P8 同逐实体信号的解析。装载时交给 hub
        的设备列表（夹具对象）不变。

        〔基线〕p72 v 与 val 的关系。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {io_key: io_data})
        )

        assert _attr(hass, entity_id, TEMP_ATTRS[io_key]) == expected
        assert device["data"][io_key]["v"] == INITIAL_TEMPS[me][io_key]

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_t3_missing_or_invalid_is_none_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """T3 缺 IO：设备仍在表中但数据里没有 P4、P8 → 当前温度与目标温度为 None，
        实体保持可用；换回原表 → 回到工厂值；推送 {} 或 val 为非数值字符串 → None。

        〔配置〕IO 缺失值为未知，实体保持可用；无效值不伪造为 0〔推论〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, ("P4", "P8"))
        )
        assert _attr(hass, entity_id, "current_temperature") is None
        assert _attr(hass, entity_id, "temperature") is None
        assert _state(hass, entity_id).state == initial
        await _refresh_with_table(hass, entry, devices)
        assert _attr(hass, entity_id, "current_temperature") == (
            INITIAL_TEMPS[me]["P4"]
        )
        assert _attr(hass, entity_id, "temperature") == INITIAL_TEMPS[me]["P8"]
        for bad_io in ({}, {"val": "bad"}):
            for io_key, attr in TEMP_ATTRS.items():
                await _push_entity_update(hass, device, io_key, bad_io)
                assert _attr(hass, entity_id, attr) is None
        assert _state(hass, entity_id).state == initial


# ============================================================================
# === P9 目标风速（climate）、P10 当前风速（sensor） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateFan:
    """P9 决定 climate 的 fan_mode，P10 是独立的枚举传感器；都按 p73 区间解析。"""

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize(("raw", "expected"), FAN_CASES, ids=FAN_IDS)
    async def test_f1_p9_entity_update_decodes_ranges(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        raw: int,
        expected: str | None,
    ):
        """F1 逐实体信号 P9 {val}：0 → off（Stop）、0<val<30 → low、30<=val<65 →
        medium、65<=val<100 → high、101 → auto；-1、100 与大于 101 没有定义 → None。

        先推送另一个风速使状态变化可见。〔基线〕p73 区间；0 的 Stop 对应 HA 的 off。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P9", {"val": _seed_fan_val(expected)})
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _push_entity_update(hass, device, "P9", {"val": raw})

        assert _attr(hass, entity_id, "fan_mode") == expected

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize(("raw", "expected"), FAN_CASES, ids=FAN_IDS)
    async def test_f2_p9_global_refresh_decodes_ranges(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        raw: int,
        expected: str | None,
    ):
        """F2 全局刷新：hub 整表替换，P9 先刷成另一个风速，再刷成目标 val → 同逐
        实体信号的区间解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p73 P9 区间。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {"P9": {"val": _seed_fan_val(expected)}})
        )
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {"P9": {"val": raw}})
        )

        assert _attr(hass, entity_id, "fan_mode") == expected
        assert device["data"]["P9"]["val"] == INITIAL_FAN_VAL[me]

    async def test_f3_p9_and_p10_are_independent(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """F3 推送 P10 只改当前风速传感器，推送 P9 只改 climate 的 fan_mode。

        〔基线〕p73 P9 为目标风速（RW），P10 为当前风速（R）。
        """
        device = _find_device(devices, CLIMATE_3)
        climate_id = _climate_id(hass, device)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        assert _attr(hass, climate_id, "fan_mode") == "medium"
        assert _state(hass, sensor_id).state == "low"

        await _push_entity_update(hass, device, "P10", {"val": 75})
        assert _attr(hass, climate_id, "fan_mode") == "medium"
        assert _state(hass, sensor_id).state == "high"
        await _push_entity_update(hass, device, "P9", {"val": 101})

        assert _attr(hass, climate_id, "fan_mode") == "auto"
        assert _state(hass, sensor_id).state == "high"

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_f4_fan_mode_does_not_need_p10(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """F4 数据里没有 P10 时 fan_mode 不变，当前风速传感器为 unknown（不是
        unavailable）；换回原表 → 回到工厂值。

        〔基线〕p73；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, me)
        climate_id = _climate_id(hass, device)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, ("P10",))
        )
        assert _attr(hass, climate_id, "fan_mode") == INITIAL_FAN[me]
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, sensor_id).state == INITIAL_CURRENT_FAN[me]

    @pytest.mark.parametrize(("raw", "expected"), FAN_CASES, ids=FAN_IDS)
    async def test_f5_p10_entity_update_decodes_ranges(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        raw: int,
        expected: str | None,
    ):
        """F5 逐实体信号 P10 {val}：同一组区间，没有定义的值 → unknown。

        先推送另一个风速使状态变化可见。〔基线〕p73 P10 区间。
        """
        device = _find_device(devices, CLIMATE_3)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        await _push_entity_update(
            hass, device, "P10", {"val": _seed_fan_val(expected)}
        )
        assert _state(hass, sensor_id).state != (expected or STATE_UNKNOWN)

        await _push_entity_update(hass, device, "P10", {"val": raw})

        assert _state(hass, sensor_id).state == (expected or STATE_UNKNOWN)

    @pytest.mark.parametrize(
        ("raw", "expected"), FAN_REFRESH_CASES, ids=FAN_REFRESH_IDS
    )
    async def test_f6_p10_global_refresh_decodes_ranges(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        raw: int,
        expected: str | None,
    ):
        """F6 全局刷新：P10 改为目标 val → 按区间解析（0 → off、15 → low、100 →
        unknown、101 → auto）。装载时交给 hub 的设备列表不变。

        〔基线〕p73 P10 区间。
        """
        device = _find_device(devices, CLIMATE_3)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(CLIMATE_3, {"P10": {"val": raw}})
        )

        assert _state(hass, sensor_id).state == (expected or STATE_UNKNOWN)
        assert device["data"]["P10"]["val"] == 15

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_f7_missing_or_invalid_fan_is_none_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """F7 数据里没有 P9 → fan_mode 为 None，实体保持可用；换回原表 → 回到工厂
        风速；推送 P9 为字符串或 bool → None。

        〔配置〕IO 缺失值为未知，实体保持可用；非 int 的 val〔推论〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(me, ("P9",)))
        assert _attr(hass, entity_id, "fan_mode") is None
        assert _state(hass, entity_id).state == initial
        await _refresh_with_table(hass, entry, devices)
        assert _attr(hass, entity_id, "fan_mode") == INITIAL_FAN[me]
        for bad_val in ("bad", True):
            await _push_entity_update(hass, device, "P9", {"val": bad_val})
            assert _attr(hass, entity_id, "fan_mode") is None
            await _push_entity_update(hass, device, "P9", {"val": 45})
            assert _attr(hass, entity_id, "fan_mode") == "medium"


# ============================================================================
# === P6 配置：限定 climate 的可选项，由 select 读改写 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateConfig:
    """P6：规格声明 0xFF 命令与 cfg_mode_gating；(val>>6)&0x7 限定 hvac_modes、fan_modes
    与风速、预设功能位；select 只改这 3 位。"""

    def test_c1_p6_spec_declares_raw_on_command_and_gating(self):
        """C1 panels.DEVICES["SL_NATURE"] 的 climate_mode.climate.P6：data_type config_bitmask、
        处理器 direct_value、set_config 命令的 type 为 0xFF（CMD_TYPE_SET_RAW_ON）；
        climate_config.cfg_mode_gating 读 P6 的位 6 起 3 位，登记 0 至 6 共 7 项。

        〔基线〕p72 P6 下发 type 保持原样或为 0xFF，val 为需要设置的值，(val>>6)&0x7
        指示设备类型；规格声明〔配置〕。
        """
        spec = panels.DEVICES["SL_NATURE"]
        p6 = spec["climate_mode"]["climate"]["P6"]
        gating = spec["climate_config"]["cfg_mode_gating"]

        assert CMD_TYPE_SET_RAW_ON == 0xFF
        assert p6["data_type"] == "config_bitmask"
        assert p6["processor_type"] == "direct_value"
        assert p6["commands"] == {"set_config": {"type": CMD_TYPE_SET_RAW_ON}}
        assert (gating["io_field"], gating["bit_shift"], gating["bit_mask"]) == (
            "P6",
            6,
            0x7,
        )
        assert set(gating["modes"]) == set(range(7))

    @pytest.mark.parametrize("cfg", range(7), ids=[f"cfg-{cfg}" for cfg in range(7)])
    async def test_c2_select_writes_only_the_cfg_bits(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        cfg: int,
    ):
        """C2 select P6 选第 cfg 项：下发恰一条 (P6, 0xFF, 只改 bit6-8 的 val)，其它位
        0x100A 保留；设备没有回推时 climate 的可选模式也随之改变。

        〔基线〕p72 P6 type 值为 0xFF，需要保留其它位，仅设置 newCfg&0x7<<6。
        """
        device = _find_device(devices, CLIMATE_3)
        select_id = _entity_id(hass, SELECT_DOMAIN, device, "P6")
        climate_id = _climate_id(hass, device)
        start = (cfg + 1) % 7
        await _push_entity_update(
            hass, device, "P6", {"type": 0x5E, "val": (start << 6) | 0x100A}
        )
        assert _state(hass, select_id).state == CFG_OPTIONS[start]

        await _select_call(hass, select_id, CFG_OPTIONS[cfg])

        _assert_commands(
            mock_client, device, [("P6", TYPE_SET_CFG, (cfg << 6) | 0x100A)]
        )
        assert _state(hass, select_id).state == CFG_OPTIONS[cfg]
        assert list(_attr(hass, climate_id, "hvac_modes")) == P6_GATING[cfg][0]

    @pytest.mark.parametrize(
        ("io_data", "return_value", "key"),
        [({"type": 0x5E}, 0, "io_state_unknown"), ({"val": 0}, 1, "command_failed")],
        ids=["val-unknown", "command-failed"],
    )
    async def test_c2b_select_not_sent_or_failed_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
        return_value: int,
        key: str,
    ):
        """C2b P6 的当前 val 未知时不下发（无法保留其它位）；命令返回非 0 时抛错；状态
        都不变。〔基线〕p72 需要保留其它位。"""
        device = _find_device(devices, CLIMATE_3)
        select_id = _entity_id(hass, SELECT_DOMAIN, device, "P6")
        await _push_entity_update(hass, device, "P6", io_data)
        before = _state(hass, select_id)
        mock_client.async_send_single_command.return_value = return_value

        with pytest.raises(HomeAssistantError) as exc_info:
            await _select_call(hass, select_id, CFG_OPTIONS[1])

        assert exc_info.value.translation_key == key
        assert mock_client.async_send_single_command.await_count == return_value
        assert _state(hass, select_id) == before

    @pytest.mark.parametrize(
        ("cfg", "mode"),
        [(0, HVACMode.FAN_ONLY), (2, HVACMode.HEAT)],
        ids=["fresh-air", "floor-heating"],
    )
    async def test_c2c_models_without_mode_only_power_on(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        cfg: int,
        mode: HVACMode,
    ):
        """C2c P6 为 0 或 2 时 set_hvac_mode(fan_only 或 heat) 只下发开机，不下发 P7。

        〔基线〕p73 0 新风、2 水地暖的 MODE 不支持。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P6", {"val": cfg << 6})
        await _push_entity_update(hass, device, "P1", {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
        )

        _assert_commands(mock_client, device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == mode

    @pytest.mark.parametrize("cfg", range(7), ids=[f"cfg-{cfg}" for cfg in range(7)])
    async def test_c3_p6_push_limits_modes_and_fans(
        self, hass: HomeAssistant, devices: list[dict[str, Any]], cfg: int
    ):
        """C3 推送 P6 为 cfg<<6（0 新风、1 单阀盘管、2 水地暖、3 盘管加水地暖、4 双阀
        盘管、5 水地暖加新风、6 冷热风独立）：hvac_modes 与 fan_modes 按 P6_GATING 限定，
        风速、预设功能位仅在有可选项时保留；工厂 P7 为 3 始终显示 cool，不支持
        MODE 时为开机模式；P9 为 45 → medium，medium 不可选时
        fan_mode 为 None。

        先推送另一个 P6 取值使变化可见。〔基线〕p72 P6、p73-p74 P7 与 P9 选项说明。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        seed = (cfg + 1) % 7
        await _push_entity_update(hass, device, "P6", {"val": seed << 6})
        assert list(entity.hvac_modes) == P6_GATING[seed][0]
        hvac_modes, fan_modes = P6_GATING[cfg]

        await _push_entity_update(hass, device, "P6", {"val": (cfg << 6) | 0x100A})

        after = _state(hass, entity_id)
        has_fan = bool(fan_modes)
        assert list(entity.hvac_modes) == hvac_modes
        assert list(entity.fan_modes) == fan_modes
        assert list(after.attributes["hvac_modes"]) == hvac_modes
        features = after.attributes["supported_features"]
        assert bool(features & ClimateEntityFeature.FAN_MODE) is has_fan
        assert after.state == P6_COOL_STATE[cfg]
        assert after.attributes.get("fan_mode") == ("medium" if has_fan else None)
        has_preset = bool(features & ClimateEntityFeature.PRESET_MODE)
        assert has_preset is (cfg in P6_PRESETS)
        assert after.attributes.get("preset_modes") == P6_PRESETS.get(cfg)

    async def test_c4_missing_or_unknown_p6_exposes_full_tables(
        self, hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
    ):
        """C4 P6 取值未登记（推送 7）或数据里没有 P6（全局刷新去掉）→ 放开全部
        hvac_modes 与 fan_modes，风速功能位保留；先推送 P6 为 2 使选项被限定。

        〔配置〕无法判定 P6 时不限定选项；〔基线〕p72 P6 的 (val>>6)&0x7 只有 0 至 6。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        full_modes = [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.FAN_ONLY,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.HEAT_COOL,
        ]

        await _push_entity_update(hass, device, "P6", {"val": 2 << 6})
        assert list(entity.hvac_modes) == P6_GATING[2][0]
        await _push_entity_update(hass, device, "P6", {"val": 7 << 6})
        assert list(entity.hvac_modes) == full_modes
        assert list(entity.fan_modes) == FULL_FANS
        await _push_entity_update(hass, device, "P6", {"val": 2 << 6})
        assert list(entity.hvac_modes) == P6_GATING[2][0]
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(CLIMATE_3, ("P6",))
        )

        assert list(entity.hvac_modes) == full_modes
        assert list(entity.fan_modes) == FULL_FANS
        features = _attr(hass, entity_id, "supported_features")
        assert features & ClimateEntityFeature.FAN_MODE
        assert _state(hass, entity_id).state == HVACMode.COOL

    async def test_c5_global_refresh_follows_p6(
        self, hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
    ):
        """C5 全局刷新：P6 换成 6 → fan_modes 只有 off 与 low；换回原表 → 回到工厂 P6
        为 3 的选项。装载时交给 hub 的设备列表不变。

        〔基线〕p74 P6 为 6 时 P9 只有 Low 与 Stop；刷新路径同推送路径〔配置〕。
        """
        device = _find_device(devices, CLIMATE_3)
        entity = _entity_object(hass, CLIMATE_DOMAIN, _climate_id(hass, device))

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(CLIMATE_3, {"P6": {"val": 6 << 6}})
        )
        assert list(entity.fan_modes) == ["off", "low"]
        assert list(entity.hvac_modes) == P6_GATING[6][0]
        await _refresh_with_table(hass, entry, devices)

        assert list(entity.fan_modes) == FULL_FANS
        assert list(entity.hvac_modes) == P6_GATING[3][0]
        assert device["data"]["P6"]["val"] == 3 << 6


# ============================================================================
# === climate：命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateCommands:
    """开关机 (P1)、模式 (P7，type 0xCE)、风速 (P9，type 0xCE)、目标温度 (P8，type
    0x88)；命令成功之后才更新状态。"""

    @pytest.mark.parametrize(
        ("me", "service", "cmd_type", "cmd_val", "expected"),
        [
            (CLIMATE_3, SERVICE_TURN_ON, TYPE_ON, 1, HVACMode.COOL),
            (CLIMATE_3, SERVICE_TURN_OFF, TYPE_OFF, 0, HVACMode.OFF),
            (CLIMATE_6, SERVICE_TURN_ON, TYPE_ON, 1, HVACMode.HEAT),
            (CLIMATE_6, SERVICE_TURN_OFF, TYPE_OFF, 0, HVACMode.OFF),
        ],
        ids=["p5-3-on", "p5-3-off", "p5-6-on", "p5-6-off"],
    )
    async def test_c1_turn_on_and_turn_off(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        service: str,
        cmd_type: int,
        cmd_val: int,
        expected: str,
    ):
        """C1 climate.turn_on 下发 (P1, 0x81, 1)，turn_off 下发 (P1, 0x80, 0)；成功后
        开机状态为按 P7 解析的模式（cool 或 heat），关机状态为 off。

        〔基线〕p72 P1 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)

        await _climate_call(hass, service, entity_id)

        _assert_commands(mock_client, device, [("P1", cmd_type, cmd_val)])
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    async def test_c2_set_hvac_mode_off_sends_single_power_off(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
    ):
        """C2 climate.set_hvac_mode(off) 只下发 (P1, 0x80, 0)，不下发 P7，状态为
        off。

        〔基线〕p72 P1 关闭下发 type=0x80,val=0；P7 没有关机取值。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.OFF.value
        )

        _assert_commands(mock_client, device, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("me", "mode", "code"), HVAC_COMMAND_CASES, ids=HVAC_COMMAND_IDS
    )
    async def test_c3_set_hvac_mode_sends_power_on_then_mode(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        mode: HVACMode,
        code: int,
    ):
        """C3 climate.set_hvac_mode 先下发开机 (P1, 0x81, 1)，再下发 (P7, 0xCE, 模式值)：
        P5 为 3（P6 为 3）的 fan_only、cool、heat、heat_cool 下发 2、3、4、8，P5 低字节为 6（P6 为 4）
        的 auto、fan_only、cool、heat 下发 1、2、3、4；成功后状态为该模式（P5 低字节为 6
        的设备从关机变为开机）。

        〔基线〕p72 P7 下发 type 为 0xCE，val 为模式值，p73 按 P6 限定可选模式；工厂不在
        地暖码上时制热取 4〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
        )

        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_CONFIG, code)],
        )
        assert _state(hass, entity_id).state == mode

    @pytest.mark.parametrize(("me", "mode"), HVAC_REJECTED_CASES, ids=HVAC_REJECTED_IDS)
    async def test_c3b_set_hvac_mode_outside_p6_options_is_rejected(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        mode: HVACMode,
    ):
        """C3b 当前 P6 不可选的模式（P5 为 3 的 auto、P5 低字节为 6 的 heat_cool）→
        抛 ServiceValidationError，没有下发命令，状态与属性保持原值。

        〔基线〕p73 P7 选项说明：P6 为 3 没有 Auto，P6 为 4 没有 DN_Heat。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)

        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
            )

        mock_client.async_send_single_command.assert_not_called()
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_c3c_p6_5_heat_sends_dn_code_7(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """C3c P6 推送为 5（水地暖加新风，P7 只有 Fan 与 DN）后 set_hvac_mode(heat) 下发
        (P1, 0x81, 1) 与 (P7, 0xCE, 7)，成功后状态为 heat；heat_cool 被拒绝。

        〔基线〕p73 P6 为 5 时 P7 选项只有 Fan 与 DN；7 为 DN，映射为 heat〔配置〕。main
        在 P6 为 5 时列过 heat_cool，差异登记在 test_main_user_continuity.py。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P6", {"val": 5 << 6})
        with pytest.raises(ServiceValidationError):
            await _climate_call(
                hass,
                SERVICE_SET_HVAC_MODE,
                entity_id,
                hvac_mode=HVACMode.HEAT_COOL.value,
            )
        mock_client.async_send_single_command.assert_not_called()

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
        )

        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_CONFIG, 7)],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize(
        ("fan_mode", "val"), FAN_COMMAND_CASES, ids=FAN_COMMAND_IDS
    )
    async def test_c4_set_fan_mode_sends_p9_and_keeps_p10(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        fan_mode: str,
        val: int,
    ):
        """C4 climate.set_fan_mode(off、low、medium、high、auto) 下发恰一条 (P9, 0xCE, 0、
        15、45、75、101)，成功后 fan_mode 为该风速；当前风速 P10 等设备上报才变。

        〔基线〕p73 P9 下发 type 为 0xCE，val 为 0（Stop）、15、45、75、101；P10 为当前
        风速，只读。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(mock_client, device, [("P9", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        assert _state(hass, sensor_id).state == INITIAL_CURRENT_FAN[me]

    async def test_c4b_set_fan_mode_outside_p6_options_is_rejected(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """C4b P6 为 6（冷热风独立，P9 只有 Low 与 Stop）：medium、high、auto 经服务被
        拒绝，low 与 off 下发 15 与 0；P6 为 2（水地暖，P9 不支持 tF）：直调实体的
        set_fan_mode(low) 抛 ServiceValidationError，没有下发命令。

        〔基线〕p74 P9 选项说明：P6 为 6 为 Low、Stop，P6 为 2 为 tF 不支持。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        await _push_entity_update(hass, device, "P6", {"val": 6 << 6})

        for rejected in ("medium", "high", "auto"):
            with pytest.raises(ServiceValidationError):
                await _climate_call(
                    hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=rejected
                )
        mock_client.async_send_single_command.assert_not_called()
        for allowed in ("low", "off"):
            await _climate_call(hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=allowed)
        _assert_commands(
            mock_client,
            device,
            [("P9", TYPE_SET_CONFIG, 15), ("P9", TYPE_SET_CONFIG, 0)],
        )

        mock_client.reset_mock()
        await _push_entity_update(hass, device, "P6", {"val": 2 << 6})
        with pytest.raises(ServiceValidationError):
            await entity.async_set_fan_mode("low")
        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        ("fan_mode", "val"), FAN_COMMAND_CASES, ids=FAN_COMMAND_IDS
    )
    async def test_c5_set_fan_mode_without_p10_updates_state(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        fan_mode: str,
        val: int,
    ):
        """C5 数据里没有 P10 时 climate.set_fan_mode 下发 (P9, 0xCE, val)，成功后
        fan_mode 取 P9 → 为设定的风速。

        〔基线〕p73 P9 下发；fan_mode 只取目标风速。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(CLIMATE_3, ("P10",))
        )

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(mock_client, device, [("P9", TYPE_SET_CONFIG, val)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(25.5, 255), (5.0, 50), (35.0, 350)],
        ids=["25-5", "min-5", "max-35"],
    )
    async def test_c6_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        temperature: float,
        val: int,
    ):
        """C6 经 climate.set_temperature：下发恰一条单命令 (P8, 0x88, 实际值乘 10)，
        val 为 int，成功后目标温度为设定值。

        〔基线〕p73 P8 下发 type 为 0x88，val 为目标温度乘 10（25 度下发 250）；范围
        5 至 35〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
            blocking=True,
        )

        _assert_commands(mock_client, device, [("P8", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == temperature

    @pytest.mark.parametrize(
        ("temperature", "val", "clamped"),
        [(2.0, 50, 5.0), (45.0, 350, 35.0)],
        ids=["below-min", "above-max"],
    )
    async def test_c7_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """C7 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：2.0 夹到
        5.0 下发 50，45.0 夹到 35.0 下发 350，目标温度为夹取后的值。

        〔配置〕温度范围 5 至 35，越界值夹取。
        """
        device = _find_device(devices, CLIMATE_3)
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, device, [("P8", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    @pytest.mark.parametrize(
        ("me", "service", "data"),
        [
            (CLIMATE_3, SERVICE_TURN_OFF, {}),
            (CLIMATE_6, SERVICE_TURN_ON, {}),
            (CLIMATE_3, SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.HEAT.value}),
            (CLIMATE_3, SERVICE_SET_FAN_MODE, {"fan_mode": "high"}),
            (CLIMATE_3, SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: 25.5}),
        ],
        ids=["turn-off", "turn-on", "set-hvac-mode", "set-fan-mode", "set-temperature"],
    )
    async def test_c8_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        me: str,
        service: str,
        data: dict[str, Any],
    ):
        """C8 下发返回非 0：各命令都抛 command_failed，状态与属性保持原值。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, me)
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_c9_mode_command_failure_after_power_on_shows_powered_on(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """C9 关机设备 climate.set_hvac_mode(cool)：开机命令成功、P7 命令返回非 0 →
        抛 command_failed，两条命令都已下发，状态为开机且保持原模式 heat，不显示成
        cool。

        〔配置〕状态只反映已经成功的命令。
        """
        device = _find_device(devices, CLIMATE_6)
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)
        assert before.state == HVACMode.OFF
        mock_client.async_send_single_command.side_effect = [0, 1]

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.COOL.value
            )

        assert exc_info.value.translation_key == "command_failed"
        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_CONFIG, 3)],
        )
        after = _state(hass, entity_id)
        assert after.state == HVACMode.HEAT
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === climate 模式下的 binary_sensor P2、P3（阀门状态） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestValveBinarySensors:
    """P2 阀门 1、P3 阀门 2：type 最低位为开关，忽略 val。"""

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    @pytest.mark.parametrize(
        ("io_type", "io_val", "expected"),
        [
            (TYPE_OFF, 1, STATE_OFF),
            (TYPE_ON, 0, STATE_ON),
        ],
        ids=["type-0x80-val-1-off", "type-0x81-val-0-on"],
    )
    async def test_v1_entity_update_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
        io_type: int,
        io_val: int,
        expected: str,
    ):
        """V1 逐实体信号 P2、P3：type 0x80 与 val 1 → off，type 0x81 与 val 0 → on，
        与 val 无关；P2 与 P3 的实体互相独立。

        先推送与期望相反的 type。〔基线〕p72 P2、P3 阀门状态没有写 type 规则；按
        type%2 解析且忽略 val 为〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        other_key = "P3" if io_key == "P2" else "P2"
        other_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, other_key)
        other_before = _state(hass, other_id).state
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, device, io_key, {"type": seed_type, "val": io_val}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, device, io_key, {"type": io_type, "val": io_val}
        )

        assert _state(hass, entity_id).state == expected
        assert _state(hass, other_id).state == other_before

    @pytest.mark.parametrize("me", CLIMATE_MES, ids=CLIMATE_ME_IDS)
    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    async def test_v2_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        io_key: str,
    ):
        """V2 全局刷新：IO 改为与工厂相反的 type → 状态翻转；去掉 IO → unknown（不是
        unavailable）；换回原表 → 回到工厂状态。装载时交给 hub 的设备列表不变。

        〔基线〕p72 P2、P3；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        initial = BINARY_INITIAL[(me, io_key)]
        flipped = STATE_OFF if initial == STATE_ON else STATE_ON
        flipped_type = TYPE_OFF if initial == STATE_ON else TYPE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(me, {io_key: {"type": flipped_type, "val": 0}})
        )
        assert _state(hass, entity_id).state == flipped
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(me, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial


# ============================================================================
# === 开关模式（P5 低字节为 1）：switch P1、P2、P3 与 sensor P5 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestSwitchMode:
    """P1、P2、P3 开关（type 最低位，忽略 val）与 P5 设备种类（原样显示）。"""

    @pytest.mark.parametrize("io_key", SWITCH_KEYS)
    @pytest.mark.parametrize(
        ("io_type", "io_val", "expected"),
        [
            (TYPE_OFF, 1, STATE_OFF),
            (TYPE_ON, 0, STATE_ON),
        ],
        ids=["type-0x80-val-1-off", "type-0x81-val-0-on"],
    )
    async def test_w1_entity_update_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        io_key: str,
        io_type: int,
        io_val: int,
        expected: str,
    ):
        """W1 逐实体信号 P1、P2、P3：type 0x80 与 val 1 → off，type 0x81 与 val 0 →
        on，与 val 无关。

        先推送与期望相反的 type。〔基线〕p74 type%2==1 表示打开、type%2==0 表示关闭，
        忽略 val。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        seed_type = TYPE_ON if expected == STATE_OFF else TYPE_OFF
        await _push_entity_update(
            hass, device, io_key, {"type": seed_type, "val": io_val}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, device, io_key, {"type": io_type, "val": io_val}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize("io_key", SWITCH_KEYS)
    async def test_w2_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        io_key: str,
    ):
        """W2 全局刷新：IO 改为与工厂相反的 type → 状态翻转；去掉 IO → unknown（不是
        unavailable）；换回原表 → 回到工厂状态。装载时交给 hub 的设备列表不变。

        〔基线〕p74 P1、P2、P3；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        initial = SWITCH_INITIAL[io_key]
        flipped = STATE_OFF if initial == STATE_ON else STATE_ON
        flipped_type = TYPE_OFF if initial == STATE_ON else TYPE_ON

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(SWITCH_1, {io_key: {"type": flipped_type, "val": 0}}),
        )
        assert _state(hass, entity_id).state == flipped
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(SWITCH_1, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial

    @pytest.mark.parametrize("io_key", SWITCH_KEYS)
    @pytest.mark.parametrize(
        ("service", "cmd_type", "cmd_val", "expected"),
        [
            (SERVICE_TURN_ON, TYPE_ON, 1, STATE_ON),
            (SERVICE_TURN_OFF, TYPE_OFF, 0, STATE_OFF),
        ],
        ids=["turn-on", "turn-off"],
    )
    async def test_w3_turn_on_and_turn_off_send_commands(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io_key: str,
        service: str,
        cmd_type: int,
        cmd_val: int,
        expected: str,
    ):
        """W3 switch.turn_on 下发 (Pn, 0x81, 1)，turn_off 下发 (Pn, 0x80, 0)，成功后
        状态为 on 或 off；其余两路的状态不变。

        〔基线〕p74 P1、P2、P3 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        device = _find_device(devices, SWITCH_1)
        entity_ids = {
            key: _entity_id(hass, SWITCH_DOMAIN, device, key) for key in SWITCH_KEYS
        }
        others = {
            key: _state(hass, entity_id).state
            for key, entity_id in entity_ids.items()
            if key != io_key
        }

        await _switch_call(hass, service, entity_ids[io_key])

        _assert_commands(mock_client, device, [(io_key, cmd_type, cmd_val)])
        assert _state(hass, entity_ids[io_key]).state == expected
        for key, state in others.items():
            assert _state(hass, entity_ids[key]).state == state

    @pytest.mark.parametrize(
        ("io_key", "service"),
        [
            ("P1", SERVICE_TURN_OFF),
            ("P2", SERVICE_TURN_ON),
            ("P3", SERVICE_TURN_OFF),
        ],
        ids=["p1-turn-off", "p2-turn-on", "p3-turn-off"],
    )
    async def test_w4_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io_key: str,
        service: str,
    ):
        """W4 下发返回非 0：turn_on 或 turn_off 抛 command_failed，状态保持原值。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, io_key)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _switch_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        assert _state(hass, entity_id).state == before.state

    @pytest.mark.parametrize(
        ("val", "expected"),
        [
            (1, "switch_panel"),
            (2, "poe_panel"),
            (6, "thermostat_panel"),
            (0, STATE_UNKNOWN),
            (0x0301, "switch_panel"),
        ],
        ids=["val-1", "val-2", "val-6", "val-0", "val-0x0301"],
    )
    async def test_w5_p5_entity_update_shows_raw_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        val: int,
        expected: str,
    ):
        """W5 sensor.P5 逐实体信号 {val}：原样显示为字符串（含高字节，0 不是缺值），
        推送 {} → unknown，实体保持可用。

        工厂值为 513，推送值均不同。〔基线〕p72 P5 的 val 为设备种类原始值；不经数值
        过滤〔配置〕。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P5")
        assert _state(hass, entity_id).state == SWITCH_P5_INITIAL

        await _push_entity_update(hass, device, "P5", {"val": val})
        assert _state(hass, entity_id).state == expected
        await _push_entity_update(hass, device, "P5", {})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_w6_p5_global_refresh_and_missing_io(
        self, hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
    ):
        """W6 全局刷新：P5 改为 val 0x0301 → 开关面板；去掉 P5 → unknown（不是
        unavailable）；换回原表 → 回到 "switch_panel"。装载时交给 hub 的设备列表
        不变。

        〔基线〕p74 P5；缺 IO 为未知〔配置〕。
        """
        device = _find_device(devices, SWITCH_1)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P5")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(SWITCH_1, {"P5": {"val": 0x0301}})
        )
        assert _state(hass, entity_id).state == "switch_panel"
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(SWITCH_1, ("P5",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == SWITCH_P5_INITIAL
        assert device["data"]["P5"]["val"] == 0x0201


# ============================================================================
# === 可用性：设备缺失、推送恢复、刷新恢复、空数据 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestAvailability:
    """缺设备 → 该设备全部实体 unavailable，只有刷新恢复，推送不恢复；设备 data 为空 → unknown。"""

    @pytest.mark.parametrize("me", ALL_MES, ids=ALL_ME_IDS)
    async def test_a1_missing_device_makes_its_entities_unavailable(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 该设备的全部实体 unavailable，其余
        设备的实体不受影响。

        〔配置〕设备缺失即不可用。
        """
        device = _find_device(devices, me)
        entity_ids = [
            _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES[me]
        ]
        other_ids = [
            _entity_id(hass, domain, _find_device(devices, other), io_key)
            for other in ALL_MES
            if other != me
            for domain, io_key in SPEC_ENTITIES[other]
        ]

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))

        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        for entity_id in other_ids:
            assert _state(hass, entity_id).state != STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        ("me", "domain", "io_key", "push_io", "io_data", "expected"),
        AVAIL_PUSH_CASES,
        ids=ENTITY_IDS,
    )
    async def test_a2_push_while_missing_only_entities_of_the_pushed_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
        domain: str,
        io_key: str | None,
        push_io: str,
        io_data: dict[str, Any],
        expected: Any,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新；同设备的其余
        实体只有同样订阅该 IO 的才恢复（climate 也用 P4 与 P6），其余仍为
        unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用；climate 订阅其全部 IO 的信号。
        """
        device = _find_device(devices, me)
        entity_id = _entity_id(hass, domain, device, io_key)
        others = {
            _entity_id(hass, other_domain, device, other_key): other_domain
            for other_domain, other_key in SPEC_ENTITIES[me]
        }
        del others[entity_id]
        before = {
            other: hass.states.get(other).state for other in others
        }
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        _assert_state_matches(hass, entity_id, expected)
        for other_id, other_domain in others.items():
            subscribed = other_domain == CLIMATE_DOMAIN and push_io in ("P4", "P6")
            if not subscribed:
                assert _state(hass, other_id).state == before[other_id]

    @pytest.mark.parametrize("me", ALL_MES, ids=ALL_ME_IDS)
    async def test_a3_device_back_refresh_restores_all_entities(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """A3 设备回到表中并带新值的全局刷新：先去掉设备（全部 unavailable），再换成
        带新值的表 → 全部实体可用且取刷新后的值。装载时的设备列表不变。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        device = _find_device(devices, me)
        entity_ids = {
            (domain, io_key): _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES[me]
        }
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(me))
        assert all(
            _state(hass, entity_id).state == STATE_UNAVAILABLE
            for entity_id in entity_ids.values()
        )

        await _refresh_with_table(
            hass, entry, _table_with(devices, _set_ios(me, REFRESHED_IOS[me]))
        )

        for (domain, io_key), entity_id in entity_ids.items():
            _assert_state_matches(
                hass, entity_id, REFRESHED_STATES[(me, domain, io_key)]
            )

    @pytest.mark.parametrize("me", ALL_MES, ids=ALL_ME_IDS)
    async def test_a4_empty_device_data_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        me: str,
    ):
        """A4 设备仍在表中但 data 为空字典 → 全部实体 unknown（不是 unavailable）；
        换回原表后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        device = _find_device(devices, me)
        entity_ids = [
            _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES[me]
        ]
        initial = [_state(hass, entity_id).state for entity_id in entity_ids]

        await _global_refresh_with_replaced_table(hass, entry, _empty_data(me))
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert [_state(hass, entity_id).state for entity_id in entity_ids] == initial
