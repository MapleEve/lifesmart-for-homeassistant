"""
规格基线 2.14.4 逐 IO 测试（SL_FCU 星玉温控面板）。

依据：规格基线 PDF v2.32 p74（2.14.4 标题与 P1、P2 行）、p75（P3 至 P10 行与下发命令）、
p76（P7、P9 选项说明）、附录 3.5.1（p86-88）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B12 命名工厂（经 setup_integration_nature_panels_2_14 装载 4 台，本文件取
  其中 SL_FCU 一台，共 6 个实体：1 个 climate、sensor P4 与 P10、select P6、
  binary_sensor P2 与 P3）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 需要观察状态变化的用例先把状态推到与期望不同的值，再推期望值；
- 目标温度越界由 HA 服务层拦截，夹取直调实体的 async_set_temperature；下发断言
  mock_client 的 async_send_single_command。

与 SL_NATURE 的区别（〔基线〕p75 与 p72、p73 的下发命令不同）：
- P7 模式与 P9 风速的 type 为 0xCF（SL_NATURE 为 0xCE），P8 目标温度的 type 为 0x89
  （SL_NATURE 为 0x88），val 同为原始值（目标温度乘 10）；
- P4 当前温度写明 type==0x08，v 为温度值、val 为温度值乘 10；
- P4 同时是 sensor 与 climate 的数据来源；P2 与 P3 阀门状态的 binary_sensor
  与 SL_NATURE 一样取 type 最低位；
- P6 的 (val>>6)&0x7 只有 0 至 5（SL_NATURE 另有 6 冷热风独立），p76 的 P7 与 P9
  选项说明同 SL_NATURE 的 0 至 5。

模式与映射：
- 〔基线〕p75 P7 为 1 Auto、2 Fan、3 Cool、4 Heat、7 DN、8 DN_Heat；〔配置〕映射为
  auto、fan_only、cool、heat、heat、heat_cool，4 与 7 用预设 heating、floor_heating
  区分，8 与 main 一致；选 heat 时当前码已是 4 或 7 且可选就保持该码，否则下发当前 P6
  下第一个制热码（P6 为 5 时是 7）；
- 〔基线〕p75 P9、P10 的 val：0 Stop（off）、0<val<30 Low、30<=val<65 Medium、
  65<=val<100 High、101 Auto，100 与大于 101 没有定义；P9 是目标风速（RW），决定
  climate 的 fan_mode，P10 是当前风速（R），为独立的枚举传感器；
- 〔基线〕p75 P6 的 (val>>6)&0x7 为设备类型，p76 的 P7、P9 选项说明按它限定可选项；
  cfg_mode_gating 逐项登记，只限制可选项与下发，设备上报的 P7 只要有定义就照常显示，
  不在可选项里的 P9 为未知；P6 缺失或取值未登记（如 6）时放开全部选项；P6 为 0（新风）、2（水地暖）时不支持 MODE，开机分别为
  fan_only 与 heat，选该模式只开机、不下发 P7（与 main 一致）；
- 〔基线〕p75 P6 可写：只改 (val>>6)&0x7 的 3 位，其它位保留，type 为 0xFF；由配置类
  select 下发；
- 〔基线〕p57、p60 的阀门状态为 type 0x80 阀门关、0x81 阀门开；
  section_2_14_4 的阀门 IO 与 SL_NATURE（section_2_14_1 的 _valve_io）一样按
  type 最低位取开关；
- sensor.P4（section_2_14_4）声明 state_class 为 measurement，进入长期统计；
  sensor.P4 走 v_field（缺 v 时按附录 3.5.1 换算，conversion.py:91-129、:354-361，
  type 为 0x08 时精度为 10，val 大于 0x7FFF 按有符号 16 位取负）；climate 的当前温度走
  climate.py 的 _read_temperature，type 为温度类时同样经 conversion.py 的换算，缺 type 时 val 除以
  10；两者对同一份 P4 数据：type 为 0x08、val 为 0xFFE7 时同为 -2.5。

PM 缺口（本文件按生产现状断言，不改生产）：
- 缺 type 时 sensor.P4 显示原始 val（235）而 climate 为 23.5。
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
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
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

from custom_components.lifesmart.core.config.specs import (
    section_2_14_1,
    section_2_14_4,
)
from custom_components.lifesmart.core.const import (
    CMD_TYPE_SET_RAW_ON,
    DOMAIN,
)
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)

from ..utils.helpers import get_attached_hub, get_loaded_entry_id

# ============================================================================
# === 规格基线 2.14.4 参数表 ===
# ============================================================================

FCU_ME = "fcu_thermostat_2_14_4_sl_fcu"
# 同一张表里的另一台设备，用来确认缺 SL_FCU 不影响其它设备。〔配置〕
NATURE_ME = "nature_panel_2_14_1_p5_3"

# 规格基线下发命令字面值。〔基线〕p74 P1 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# p75 P7、P9 的 type 为 0xCF，P8 的 type 为 0x89。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_VAL = 0xCF
TYPE_SET_TEMP = 0x89
# 〔基线〕p75 P6 下发 type 保持原样，或者为 0xFF。
TYPE_SET_CFG = 0xFF

SERVICE_SET_HVAC_MODE = "set_hvac_mode"
SERVICE_SET_FAN_MODE = "set_fan_mode"
SERVICE_SET_PRESET_MODE = "set_preset_mode"
SERVICE_SET_TEMPERATURE = "set_temperature"

# 实体 (domain, IO 键)；climate 为设备级实体，IO 键为 None。〔基线〕IO idx 列；平台归属
# 与设备类〔配置〕。
SPEC_ENTITIES: tuple[tuple[str, str | None], ...] = (
    (CLIMATE_DOMAIN, None),
    (SENSOR_DOMAIN, "P4"),
    (SENSOR_DOMAIN, "P10"),
    (SELECT_DOMAIN, "P6"),
    (BINARY_SENSOR_DOMAIN, "P2"),
    (BINARY_SENSOR_DOMAIN, "P3"),
)
ENTITY_IDS = [
    f"{domain}-{(io_key or 'device').lower()}" for domain, io_key in SPEC_ENTITIES
]
# climate 也用到的其他实体的 IO。〔配置〕P4 为当前温度，P6 限定可选项。
SHARED_IOS = ("P4", "P6")

POWER_ON = {"type": TYPE_ON, "val": 1}
POWER_OFF = {"type": TYPE_OFF, "val": 0}

# 工厂的初始状态。〔配置〕工厂值：开机、制冷、P9 为 45、P10 为 15、目标 24.0、当前
# 23.5、P6 为 1（单阀盘管）。
INITIAL_FAN = "medium"
INITIAL_CURRENT_FAN = "low"
INITIAL_TARGET = 24.0
INITIAL_CURRENT = 23.5
BINARY_INITIAL = {"P2": STATE_ON, "P3": STATE_OFF}
TEMP_ATTRS = {"P4": "current_temperature", "P8": "temperature"}
INITIAL_TEMPS = {"P4": INITIAL_CURRENT, "P8": INITIAL_TARGET}

# P1 的 (type, val, 是否开机)。〔基线〕p74 type%2==1 表示打开，忽略 val。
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

# P7 的 (val, 期望状态)。〔基线〕p75 的 1、2、3、4、7、8；〔配置〕映射见模块说明；
# 0、5、6、9 没有映射，状态为 unknown。〔基线〕p76 按 P6 限定的是可以选择的码：工厂 P6
# 为 1（单阀盘管）只能选 Fan、Cool、Heat，设备已经报上来的 1、7、8 仍按 p75 显示。
MODE_CASES = [
    (1, HVACMode.AUTO),
    (2, HVACMode.FAN_ONLY),
    (3, HVACMode.COOL),
    (4, HVACMode.HEAT),
    (7, HVACMode.HEAT),
    (8, HVACMode.HEAT_COOL),
    (0, STATE_UNKNOWN),
    (5, STATE_UNKNOWN),
    (6, STATE_UNKNOWN),
    (9, STATE_UNKNOWN),
]
MODE_IDS = [
    "p7-1-auto",
    "p7-2-fan-only",
    "p7-3-cool",
    "p7-4-heat",
    "p7-7-heat",
    "p7-8-heat-cool",
    "p7-0-unknown",
    "p7-5-unknown",
    "p7-6-unknown",
    "p7-9-unknown",
]

# P4、P8 的 (IO 数据, climate 期望温度)。〔基线〕p75 v 为温度值，val 为温度值乘 10；v
# 为 0 也算存在〔附录〕。
TEMP_CASES = [
    ({"v": 22.5, "val": 225}, 22.5),
    ({"v": 22.5, "val": 999}, 22.5),
    ({"val": 186}, 18.6),
    ({"v": 0, "val": 235}, 0.0),
    ({"val": -25}, -2.5),
]
TEMP_IDS = ["v-and-val", "v-wins-over-val", "val-only", "v-zero", "val-negative"]

# sensor.P4 的 (IO 数据, sensor 期望值, 同一份数据下 climate 当前温度)。〔基线〕p75 P4
# 写明 type==0x08；〔附录〕缺 v 时精度为 10，val 大于 0x7FFF 取负。缺 type 时 sensor
# 与 climate 不一致（PM 缺口，见模块说明）。
P4_CASES = [
    ({"type": 0x08, "v": 19.9, "val": 199}, 19.9, 19.9),
    ({"type": 0x08, "v": 19.9, "val": 999}, 19.9, 19.9),
    ({"type": 0x08, "v": 0, "val": 235}, 0.0, 0.0),
    ({"type": 0x08, "val": 186}, 18.6, 18.6),
    ({"type": 0x08, "val": 0}, 0.0, 0.0),
    ({"type": 0x08, "val": 0xFFE7}, -2.5, -2.5),
    ({"val": 235}, 235.0, 23.5),
]
P4_IDS = [
    "v-and-val",
    "v-wins-over-val",
    "v-zero",
    "type-0x08-val-only",
    "type-0x08-val-zero",
    "type-0x08-negative",
    "no-type-raw-val",
]
# 无法得到温度的 P4。〔推论〕无效值不伪造为 0。
BAD_P4_IOS = [{}, {"val": "bad"}, {"type": 0x08, "val": "bad"}]
BAD_P4_IDS = ["empty", "non-numeric-val", "type-0x08-non-numeric-val"]

# 风速 val 的 (val, 期望 fan_mode)。〔基线〕p75 区间：0 Stop、0<val<30 Low、30<=val<65
# Medium、65<=val<100 High、101 Auto；100 与大于 101 在 p75 没有定义，〔配置〕状态为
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

# binary_sensor P2、P3 的 (IO 数据, 期望状态)。〔基线〕p74 P2、p75 P3 阀门状态，p57、
# p60 阀门状态 type 0x80 阀门关、0x81 阀门开；〔配置〕取 type 最低位（type_bit_0_switch），
# val 不参与。
BINARY_CASES = [
    ({"type": TYPE_ON, "val": 1}, STATE_ON),
    ({"type": TYPE_OFF, "val": 0}, STATE_OFF),
    ({"type": TYPE_OFF, "val": 1}, STATE_OFF),
    ({"type": TYPE_ON, "val": 0}, STATE_ON),
]
BINARY_IDS = [
    "type-0x81-val-1-on",
    "type-0x80-val-0-off",
    "type-0x80-val-1-off",
    "type-0x81-val-0-on",
]
# 取不到 type 的 P2、P3。〔配置〕没有 type 时按 0 取最低位，状态为 off。
BAD_BINARY_IOS = [{}, {"val": 1}]
BAD_BINARY_IDS = ["empty", "val-only"]

# set_hvac_mode 的 (模式, 下发 P7 的 val)。〔基线〕p75 P7 的 2、3、4；制热下发 4
# 〔配置〕；只含工厂 P6 为 1 的可选模式。
HVAC_COMMAND_CASES = [
    (HVACMode.FAN_ONLY, 2),
    (HVACMode.COOL, 3),
    (HVACMode.HEAT, 4),
]
HVAC_COMMAND_IDS = ["fan-only-2", "cool-3", "heat-4"]
# 当前 P6 不可选的模式。〔基线〕p76 P6 为 1 只有 Fan、Cool、Heat。
HVAC_REJECTED_CASES = [HVACMode.AUTO, HVACMode.HEAT_COOL]
HVAC_REJECTED_IDS = ["auto", "heat-cool"]
# P6 推送后 set_hvac_mode 的 (P6 取值, 模式, 下发 P7 的 val)。〔基线〕p76：P6 为 3 有
# DN_Heat（8 映射为 heat_cool），为 4 有 Auto，为 5 只有 Fan 与 DN（7 映射为 heat，制热下发 7）。
P6_HVAC_COMMAND_CASES = [
    (3, HVACMode.HEAT, 4),
    (3, HVACMode.HEAT_COOL, 8),
    (4, HVACMode.AUTO, 1),
    (4, HVACMode.HEAT, 4),
    (5, HVACMode.HEAT, 7),
    (5, HVACMode.FAN_ONLY, 2),
]
P6_HVAC_COMMAND_IDS = [
    "cfg-3-heat-4",
    "cfg-3-heat-cool-8",
    "cfg-4-auto-1",
    "cfg-4-heat-4",
    "cfg-5-heat-7",
    "cfg-5-fan-only-2",
]
# set_fan_mode 的 (风速, 下发 P9 的 val)。〔基线〕p75 下发 0、15、45、75、101。
FAN_COMMAND_CASES = [
    ("off", 0),
    ("low", 15),
    ("medium", 45),
    ("high", 75),
    ("auto", 101),
]
FAN_COMMAND_IDS = ["off-0", "low-15", "medium-45", "high-75", "auto-101"]

# P6 的 (val>>6)&0x7 对应的 (hvac_modes, fan_modes)。〔基线〕p75-p76：0 新风与 2 水地暖
# 的 P7 不支持 MODE（开机为 fan_only 与 heat〔配置〕），2 的 P9 不支持 tF，5 的 P7 为 Fan 与 DN（7 映射为 heat）。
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
}
# 〔基线〕p75 P6 的 (val>>6)&0x7：0 新风、1 盘管单阀、2 水地暖、3 盘管加水地暖、4 盘管
# 双阀、5 水地暖加新风。选项名〔配置〕。
CFG_OPTIONS = [
    "fresh_air",
    "fan_coil_single_valve",
    "floor_heating",
    "fan_coil_floor_heating",
    "fan_coil_dual_valve",
    "floor_heating_fresh_air",
]
# 各 P6 取值下的可选预设。〔基线〕p76 P7 选项说明；只有一种制热时不出现预设〔配置〕。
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
}

# 缺设备后用来恢复可用的推送 (推送 IO 键, 推送值, 期望状态)。浮点期望按数值比较。
AVAIL_PUSH: dict[tuple[str, str | None], tuple[str, dict[str, Any], Any]] = {
    (CLIMATE_DOMAIN, None): ("P1", POWER_OFF, HVACMode.OFF),
    (SENSOR_DOMAIN, "P4"): ("P4", {"type": 0x08, "val": 186}, 18.6),
    (SENSOR_DOMAIN, "P10"): ("P10", {"val": 75}, "high"),
    (SELECT_DOMAIN, "P6"): ("P6", {"val": 5 << 6}, CFG_OPTIONS[5]),
    (BINARY_SENSOR_DOMAIN, "P2"): ("P2", POWER_OFF, STATE_OFF),
    (BINARY_SENSOR_DOMAIN, "P3"): ("P3", POWER_ON, STATE_ON),
}
AVAIL_PUSH_CASES = [(*case, *AVAIL_PUSH[case]) for case in SPEC_ENTITIES]

# 设备回到表中并带新值的全局刷新 (IO 替换表, 实体期望状态)。
REFRESHED_IOS: dict[str, dict[str, Any]] = {
    "P1": POWER_ON,
    "P2": POWER_OFF,
    "P3": POWER_ON,
    "P4": {"type": 0x08, "val": 186},
    "P7": {"val": 2},
    "P10": {"val": 75},
}
REFRESHED_STATES: dict[tuple[str, str | None], Any] = {
    (CLIMATE_DOMAIN, None): HVACMode.FAN_ONLY,
    (SENSOR_DOMAIN, "P4"): 18.6,
    (SENSOR_DOMAIN, "P10"): "high",
    (SELECT_DOMAIN, "P6"): CFG_OPTIONS[1],
    (BINARY_SENSOR_DOMAIN, "P2"): STATE_OFF,
    (BINARY_SENSOR_DOMAIN, "P3"): STATE_ON,
}


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], me: str = FCU_ME) -> dict[str, Any]:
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


def _float_state(hass: HomeAssistant, entity_id: str) -> float:
    """取 sensor 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
    return float(_state(hass, entity_id).state)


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


def _set_ios(io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中 SL_FCU 的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

    return _mutate


def _drop_ios(*io_keys: str):
    """返回 mutate 函数：从新表中去掉 SL_FCU 的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices)["data"]
        for io_key in io_keys:
            del data[io_key]

    return _mutate


def _empty_data():
    """返回 mutate 函数：把新表中 SL_FCU 的 data 换成空字典。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices)["data"] = {}

    return _mutate


def _drop_device():
    """返回 mutate 函数：从新表中去掉 SL_FCU。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["me"] != FCU_ME]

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


async def _select_call(hass: HomeAssistant, entity_id: str, option: str) -> None:
    """调用 select.select_option（阻塞到执行完成）。"""
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, "option": option},
        blocking=True,
    )


def _seed_mode_code(expected: str) -> int:
    """取一个解析结果与 expected 不同的 P7 val，用来先把状态推走。"""
    return 8 if expected == HVACMode.FAN_ONLY else 2


def _seed_fan_val(expected: str | None) -> int:
    """取一个解析结果与 expected 不同的风速 val，用来先把状态推走。"""
    return 15 if expected == "auto" else 101


def _assert_state_matches(hass: HomeAssistant, entity_id: str, expected: Any) -> None:
    """浮点期望按数值比较（状态字符串可能为 18.6 或 18.60），其余按字符串比较。"""
    if isinstance(expected, float):
        assert _float_state(hass, entity_id) == expected
    else:
        assert _state(hass, entity_id).state == expected


@pytest.fixture
def devices(mock_nature_panel_devices_2_14: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 4 台设备（夹具对象）。"""
    return mock_nature_panel_devices_2_14


@pytest.fixture
def entry(setup_integration_nature_panels_2_14: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_nature_panels_2_14


@pytest.fixture
def device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_FCU 设备。"""
    return _find_device(devices)


# ============================================================================
# === 设备层：实体集合、实体描述与初始状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestDeviceLevel:
    """SL_FCU 一台：实体注册表集合、设备注册表条目、实体属性与初始状态。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：6 个实体（climate、sensor P4 与 P10、
        select P6、binary_sensor P2 与 P3），不多不少。

        〔基线〕p74、p75 IO idx 列；平台归属〔配置〕。
        """
        expected = {
            (domain, _unique_id(device, io_key)) for domain, io_key in SPEC_ENTITIES
        }

        assert _registry_entities(hass, device) == expected
        assert len(expected) == 6

    async def test_g2_device_registry_name(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G2 设备注册表条目的 name 为设备名。

        〔推论〕name 取工厂设备名。
        """
        assert _device_entry(hass, device).name == device["name"]

    async def test_g3_climate_metadata_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G3 climate：hvac_modes 按工厂 P6（为 1，单阀盘管）限定为 off、fan_only、
        cool、heat，fan_modes 为 off、low、medium、high、auto，温度范围 5 至 35，特性为
        开关机加风速加目标温度；初始：工厂 P1 为开、P7 为 3、P9 为 45、P8 的 v 为
        24.0、P4 的 v 为 23.5 → cool、medium、目标 24.0、当前 23.5。单阀盘管只有一种
        制热，不出现预设。

        〔基线〕p74 P1、p75 P4、P7、P8、P9，p76 按 P6 限定 P7 选项、P9 的 0 为 Stop；
        hvac_modes 与 fan_modes 顺序、温度范围与特性〔配置〕。
        """
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        features = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )
        expected_modes = P6_GATING[1][0]
        state = _state(hass, entity_id)

        assert list(entity.hvac_modes) == expected_modes
        assert list(entity.fan_modes) == FULL_FANS
        assert (entity.min_temp, entity.max_temp) == (5.0, 35.0)
        assert entity.supported_features == features
        assert state.state == HVACMode.COOL
        assert state.attributes["fan_mode"] == INITIAL_FAN
        assert state.attributes["temperature"] == INITIAL_TARGET
        assert state.attributes["current_temperature"] == INITIAL_CURRENT
        assert list(state.attributes["hvac_modes"]) == expected_modes
        assert list(state.attributes["fan_modes"]) == FULL_FANS
        assert state.attributes["min_temp"] == 5.0
        assert state.attributes["max_temp"] == 35.0

    async def test_g4_sensor_p4_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G4 sensor P4（当前温度）：key P4、处理器 v_field、device_class
        temperature、单位 °C、state_class measurement；初始：工厂 v 为 23.5 → 23.5。

        〔基线〕p75 P4 的 v 为温度值；设备类、单位与状态类（section_2_14_4，
        进入长期统计）〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P4"
        assert description.ios["P4"].processor_type == "v_field"
        assert description.device_class == "temperature"
        assert description.native_unit_of_measurement == "°C"
        assert description.state_class == "measurement"
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "°C"
        assert attributes.get("device_class") == "temperature"
        assert attributes.get("state_class") == "measurement"
        assert _float_state(hass, entity_id) == INITIAL_CURRENT

    async def test_g5_sensor_p10_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G5 sensor P10（当前风速）：key P10、处理器 direct_value、设备类 enum，五档
        选项，没有单位与状态类；初始：工厂 val 为 15 → low。

        〔基线〕p75 P10 val 表示风速的五档；设备类〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        description = _entity_object(hass, SENSOR_DOMAIN, entity_id).entity_description

        assert description.key == "P10"
        assert description.ios["P10"].processor_type == "direct_value"
        assert description.device_class == "enum"
        assert description.options == FULL_FANS
        assert description.native_unit_of_measurement is None
        assert description.state_class is None
        assert _state(hass, entity_id).state == INITIAL_CURRENT_FAN

    async def test_g7_cfg_select_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G7 select P6（CFG 配置）：配置类，0 至 5 共六项（没有 6）；初始：工厂 P6 为
        1 → 单阀盘管。〔基线〕p75 P6；选项名〔配置〕。"""
        entity_id = _entity_id(hass, SELECT_DOMAIN, device, "P6")

        assert _attr(hass, entity_id, "options") == CFG_OPTIONS
        assert _state(hass, entity_id).state == CFG_OPTIONS[1]
        assert (
            er.async_get(hass).async_get(entity_id).entity_category
            is EntityCategory.CONFIG
        )

    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    async def test_g6_binary_sensor_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any], io_key: str
    ):
        """G6 binary_sensor P2、P3：key 为 IO 键、device_class opening、处理器
        type_bit_0_switch；初始：P2 的 type 为 0x81 → on，P3 的 type 为 0x80 → off。

        〔基线〕p74 P2、p75 P3 阀门状态，p57、p60 阀门状态 type 0x80 阀门关、0x81 阀门
        开；设备类与处理器〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        description = _entity_object(
            hass, BINARY_SENSOR_DOMAIN, entity_id
        ).entity_description

        assert description.key == io_key
        assert description.device_class == "opening"
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert _state(hass, entity_id).state == BINARY_INITIAL[io_key]
        assert _attr(hass, entity_id, "device_class") == "opening"


# ============================================================================
# === climate：P1 开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimatePower:
    """P1：type 最低位为开关，忽略 val；关机时状态为 off，开机时按 P7 解析模式。"""

    @pytest.mark.parametrize(
        ("io_type", "io_val", "expect_on"), POWER_CASES, ids=POWER_IDS
    )
    async def test_p1_entity_update_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_type: int,
        io_val: int,
        expect_on: bool,
    ):
        """P1 逐实体信号 P1：type 0x80 → off，type 0x81 → 开机后按 P7 解析为 cool，
        与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p74 P1
        type%2==1 表示打开、type%2==0 表示关闭，忽略 val。
        """
        entity_id = _climate_id(hass, device)
        expected = HVACMode.COOL if expect_on else HVACMode.OFF
        seed_type = TYPE_OFF if expect_on else TYPE_ON
        await _push_entity_update(hass, device, "P1", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(
            hass, device, "P1", {"type": io_type, "val": io_val}
        )

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("io_type", "io_val", "expect_on"), POWER_CASES, ids=POWER_IDS
    )
    async def test_p2_global_refresh_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        io_type: int,
        io_val: int,
        expect_on: bool,
    ):
        """P2 全局刷新：hub 整表替换，先刷成与期望相反的 type，再刷成目标 type 与
        val → 同逐实体信号的解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p74 P1 type%2。
        """
        entity_id = _climate_id(hass, device)
        expected = HVACMode.COOL if expect_on else HVACMode.OFF
        seed_type = TYPE_OFF if expect_on else TYPE_ON
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P1": {"type": seed_type, "val": 0}})
        )
        assert _state(hass, entity_id).state != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P1": {"type": io_type, "val": io_val}})
        )

        assert _state(hass, entity_id).state == expected
        assert device["data"]["P1"]["type"] == TYPE_ON

    @pytest.mark.parametrize("bad_io", BAD_POWER_IOS, ids=BAD_POWER_IDS)
    async def test_p3_invalid_type_is_unknown_and_stays_available(
        self, hass: HomeAssistant, device: dict[str, Any], bad_io: dict[str, Any]
    ):
        """P3 逐实体信号 P1：type 缺失或不是 int（字符串、bool）→ unknown，实体保持
        可用（不是 unavailable）。

        先推送关机使状态为 off。〔基线〕p74 type 最低位表示开关；非 int 的 type
        〔推论〕。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", POWER_OFF)
        assert _state(hass, entity_id).state == HVACMode.OFF

        await _push_entity_update(hass, device, "P1", bad_io)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_p4_power_off_hides_mode_until_power_on(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """P4 关机后推送 P7 为 2 状态仍为 off；再开机 → fan_only（P7 的值已保留）。

        〔基线〕p74 P1 关闭、p75 P7 模式；关机优先于模式〔推论〕。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P1", POWER_OFF)

        await _push_entity_update(hass, device, "P7", {"val": 2})
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _push_entity_update(hass, device, "P1", POWER_ON)

        assert _state(hass, entity_id).state == HVACMode.FAN_ONLY


# ============================================================================
# === climate：P7 模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateMode:
    """P7：1 auto、2 fan_only、3 cool、4 与 7 heat、8 heat_cool；工厂 P6（为 1）下不可选
    的 1、7、8 照常显示，没有映射的码为 unknown。"""

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m1_entity_update_decodes_mode(
        self, hass: HomeAssistant, device: dict[str, Any], code: int, expected: str
    ):
        """M1 开机时逐实体信号 P7 {val}：1 → auto、2 → fan_only、3 → cool、4 与 7 → heat、
        8 → heat_cool（1、7、8 在 P6 为 1 时不可选，仍照常显示），0、5、6、9 没有映射 →
        unknown。

        先推送另一个模式使状态变化可见。〔基线〕p75 P7 的 1、2、3、4、7、8；映射
        〔配置〕。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(
            hass, device, "P7", {"val": _seed_mode_code(expected)}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, "P7", {"val": code})

        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("code", "expected"), MODE_CASES, ids=MODE_IDS)
    async def test_m2_global_refresh_decodes_mode(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        code: int,
        expected: str,
    ):
        """M2 全局刷新：hub 整表替换，P7 先刷成另一个模式，再刷成目标 val → 同逐实体
        信号的解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p75 P7。
        """
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P7": {"val": _seed_mode_code(expected)}})
        )
        assert _state(hass, entity_id).state != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P7": {"val": code}})
        )

        assert _state(hass, entity_id).state == expected
        assert device["data"]["P7"]["val"] == 3

    async def test_m3_missing_or_non_int_p7_is_unknown(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """M3 开机时数据里没有 P7 → unknown（不是 unavailable）；换回原表 → cool；
        再推送 P7 为字符串或 bool → unknown。

        〔配置〕IO 缺失值为未知，实体保持可用；非 int 的 val〔推论〕。
        """
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P7"))
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == HVACMode.COOL
        for bad_val in ("bad", True):
            await _push_entity_update(hass, device, "P7", {"val": 3})
            assert _state(hass, entity_id).state == HVACMode.COOL
            await _push_entity_update(hass, device, "P7", {"val": bad_val})
            assert _state(hass, entity_id).state == STATE_UNKNOWN


    @pytest.mark.parametrize(
        ("cfg", "start", "preset", "code"),
        [
            (3, 4, "floor_heating", 7),
            (3, 8, "floor_heating", 7),
            (4, 3, "heating", 4),
        ],
        ids=["cfg-3-heat-to-dn", "cfg-3-dn-heat-to-dn", "cfg-4-heat"],
    )
    async def test_m4_presets_select_the_heat_code(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        cfg: int,
        start: int,
        preset: str,
        code: int,
    ):
        """M4 选预设直接下发 (P7, 0xCF, 4、7)，不下发开关机；随后选 heat 保持该码。

        〔基线〕p75 P7 的 4 Heat、7 DN；映射〔配置〕。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P6", {"val": cfg << 6})
        await _push_entity_update(hass, device, "P7", {"val": start})
        assert list(_attr(hass, entity_id, "preset_modes")) == P6_PRESETS[cfg]

        await _climate_call(
            hass, SERVICE_SET_PRESET_MODE, entity_id, preset_mode=preset
        )
        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
        )

        _assert_commands(
            mock_client,
            device,
            [
                ("P7", TYPE_SET_VAL, code),
                ("P1", TYPE_ON, 1),
                ("P7", TYPE_SET_VAL, code),
            ],
        )
        assert _state(hass, entity_id).state == HVACMode.HEAT
        assert _attr(hass, entity_id, "preset_mode") == preset


# ============================================================================
# === climate：P4 当前温度、P8 目标温度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateTemperature:
    """P4 当前温度与 P8 目标温度：有 v 取 v，缺 v 时 val 除以 10，缺 IO 为 None。"""

    @pytest.mark.parametrize("io_key", ["P4", "P8"])
    @pytest.mark.parametrize(("io_data", "expected"), TEMP_CASES, ids=TEMP_IDS)
    async def test_t1_entity_update_reads_v_or_val(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """T1 逐实体信号 P4（当前温度）与 P8（目标温度）：有 v 取 v（v 与 val 不一致
        时以 v 为准，v 为 0 也算存在）；缺 v 时 val 除以 10（186 → 18.6，-25 → -2.5）。

        工厂值均不同于推送值。〔基线〕p75 v 为温度值，val 为温度值乘 10；v 的优先级
        〔附录〕。
        """
        entity_id = _climate_id(hass, device)
        attr = TEMP_ATTRS[io_key]
        assert _attr(hass, entity_id, attr) == INITIAL_TEMPS[io_key]

        await _push_entity_update(hass, device, io_key, io_data)

        assert _attr(hass, entity_id, attr) == expected

    @pytest.mark.parametrize("io_key", ["P4", "P8"])
    @pytest.mark.parametrize(("io_data", "expected"), TEMP_CASES, ids=TEMP_IDS)
    async def test_t2_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """T2 全局刷新：hub 整表替换，P4 与 P8 同逐实体信号的解析。装载时交给 hub
        的设备列表（夹具对象）不变。

        〔基线〕p75 v 与 val 的关系。
        """
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({io_key: io_data})
        )

        assert _attr(hass, entity_id, TEMP_ATTRS[io_key]) == expected
        assert device["data"][io_key]["v"] == INITIAL_TEMPS[io_key]

    async def test_t3_missing_or_invalid_is_none_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """T3 缺 IO：设备仍在表中但数据里没有 P4、P8 → 当前温度与目标温度为 None，
        实体保持可用；换回原表 → 回到工厂值；推送 {} 或 val 为非数值字符串 → None。

        〔配置〕IO 缺失值为未知，实体保持可用；无效值不伪造为 0〔推论〕。
        """
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P4", "P8"))
        assert _attr(hass, entity_id, "current_temperature") is None
        assert _attr(hass, entity_id, "temperature") is None
        assert _state(hass, entity_id).state == HVACMode.COOL
        await _refresh_with_table(hass, entry, devices)
        assert _attr(hass, entity_id, "current_temperature") == INITIAL_CURRENT
        assert _attr(hass, entity_id, "temperature") == INITIAL_TARGET
        for bad_io in ({}, {"val": "bad"}):
            for io_key, attr in TEMP_ATTRS.items():
                await _push_entity_update(hass, device, io_key, bad_io)
                assert _attr(hass, entity_id, attr) is None
        assert _state(hass, entity_id).state == HVACMode.COOL


# ============================================================================
# === P9 目标风速（climate）、P10 当前风速（sensor） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateFan:
    """P9 决定 climate 的 fan_mode，P10 是独立的枚举传感器；都按 p75 区间解析。"""

    @pytest.mark.parametrize(("raw", "expected"), FAN_CASES, ids=FAN_IDS)
    async def test_f1_p9_entity_update_decodes_ranges(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        raw: int,
        expected: str | None,
    ):
        """F1 逐实体信号 P9 {val}：0 → off（Stop）、0<val<30 → low、30<=val<65 →
        medium、65<=val<100 → high、101 → auto；-1、100 与大于 101 没有定义 → None。

        先推送另一个风速使状态变化可见。〔基线〕p75 区间；0 的 Stop 对应 HA 的 off。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P9", {"val": _seed_fan_val(expected)})
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _push_entity_update(hass, device, "P9", {"val": raw})

        assert _attr(hass, entity_id, "fan_mode") == expected

    @pytest.mark.parametrize(("raw", "expected"), FAN_CASES, ids=FAN_IDS)
    async def test_f2_p9_global_refresh_decodes_ranges(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        raw: int,
        expected: str | None,
    ):
        """F2 全局刷新：hub 整表替换，P9 先刷成另一个风速，再刷成目标 val → 同逐
        实体信号的区间解析。装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p75 P9 区间。
        """
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P9": {"val": _seed_fan_val(expected)}})
        )
        assert _attr(hass, entity_id, "fan_mode") != expected

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P9": {"val": raw}})
        )

        assert _attr(hass, entity_id, "fan_mode") == expected
        assert device["data"]["P9"]["val"] == 45

    async def test_f3_p9_and_p10_are_independent(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """F3 推送 P10 只改当前风速传感器，推送 P9 只改 climate 的 fan_mode。

        〔基线〕p75 P9 为目标风速（RW），P10 为当前风速（R）。
        """
        climate_id = _climate_id(hass, device)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        assert _attr(hass, climate_id, "fan_mode") == INITIAL_FAN
        assert _state(hass, sensor_id).state == INITIAL_CURRENT_FAN

        await _push_entity_update(hass, device, "P10", {"val": 75})
        assert _attr(hass, climate_id, "fan_mode") == INITIAL_FAN
        assert _state(hass, sensor_id).state == "high"
        await _push_entity_update(hass, device, "P9", {"val": 101})

        assert _attr(hass, climate_id, "fan_mode") == "auto"
        assert _state(hass, sensor_id).state == "high"

    @pytest.mark.parametrize(("raw", "expected"), FAN_CASES, ids=FAN_IDS)
    async def test_f5_p10_entity_update_decodes_ranges(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        raw: int,
        expected: str | None,
    ):
        """F5 逐实体信号 P10 {val}：同一组区间，没有定义的值 → unknown。

        先推送另一个风速使状态变化可见。〔基线〕p75 P10 区间。
        """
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
        device: dict[str, Any],
        raw: int,
        expected: str | None,
    ):
        """F6 全局刷新：P10 改为目标 val → 按区间解析（0 → off、15 → low、100 →
        unknown、101 → auto）；climate 的 fan_mode 不变。

        〔基线〕p75 P10 区间。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P10": {"val": raw}})
        )

        assert _state(hass, sensor_id).state == (expected or STATE_UNKNOWN)
        assert _attr(hass, _climate_id(hass, device), "fan_mode") == INITIAL_FAN
        assert device["data"]["P10"]["val"] == 15

    async def test_f7_missing_or_invalid_fan_is_none_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """F7 数据里没有 P9 → fan_mode 为 None，实体保持可用；换回原表 → 回到
        medium；推送 P9 为字符串或 bool → None。

        〔配置〕IO 缺失值为未知，实体保持可用；非 int 的 val〔推论〕。
        """
        entity_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P9"))
        assert _attr(hass, entity_id, "fan_mode") is None
        assert _state(hass, entity_id).state == HVACMode.COOL
        await _refresh_with_table(hass, entry, devices)
        assert _attr(hass, entity_id, "fan_mode") == INITIAL_FAN
        for bad_val in ("bad", True):
            await _push_entity_update(hass, device, "P9", {"val": bad_val})
            assert _attr(hass, entity_id, "fan_mode") is None
            await _push_entity_update(hass, device, "P9", {"val": 45})
            assert _attr(hass, entity_id, "fan_mode") == "medium"


# ============================================================================
# === sensor P4（v_field，与 climate 共用）、sensor P10（枚举） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestSharedSensors:
    """P4 同时是 sensor 与 climate 的来源，两者订阅同一个逐实体信号；P10 只有
    sensor。"""

    @pytest.mark.parametrize(
        ("io_data", "sensor_expected", "climate_expected"), P4_CASES, ids=P4_IDS
    )
    async def test_s1_p4_push_updates_sensor_and_climate(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_data: dict[str, Any],
        sensor_expected: float,
        climate_expected: float,
    ):
        """S1 对 P4 的一次逐实体推送同时更新 sensor.P4 与 climate 的当前温度：有 v 取
        v；type 为 0x08 缺 v 时两者按附录取 val 除以 10（186 → 18.6，0xFFE7 → -2.5，
        val 大于 0x7FFF 取有符号 16 位）；缺 type 时 sensor 显示原始 val（235），
        climate 的 val 除以 10（23.5）。

        PM 缺口：缺 type 时（sensor 235、climate 23.5）两个实体对同一份 P4 数据不一
        致。〔基线〕p75 P4 写明 type==0x08，v 为温度值、val 为温度值乘 10；〔附录〕
        3.5.1 精度与 0x7FFF 符号处理见 conversion.py:52-71、:126-129，climate 当前温度见
        climate.py 的 _read_temperature。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        climate_id = _climate_id(hass, device)
        assert _float_state(hass, sensor_id) == INITIAL_CURRENT
        assert _attr(hass, climate_id, "current_temperature") == INITIAL_CURRENT

        await _push_entity_update(hass, device, "P4", io_data)

        assert _float_state(hass, sensor_id) == sensor_expected
        assert _attr(hass, climate_id, "current_temperature") == climate_expected

    @pytest.mark.parametrize("io_data", BAD_P4_IOS, ids=BAD_P4_IDS)
    async def test_s2_p4_invalid_push_is_unknown_and_none(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """S2 对 P4 推送 {} 或 val 为非数值字符串：sensor.P4 为 unknown 且保持可用，
        climate 的当前温度为 None 且状态不变，不当作 0。

        先推送一个有效值使状态为数值。〔推论〕无效值不伪造为 0。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        climate_id = _climate_id(hass, device)
        await _push_entity_update(
            hass, device, "P4", {"type": 0x08, "v": 19.9, "val": 199}
        )
        assert _float_state(hass, sensor_id) == 19.9

        await _push_entity_update(hass, device, "P4", io_data)

        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        assert _state(hass, climate_id).state == HVACMode.COOL

    async def test_s3_p4_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """S3 全局刷新：P4 改为 type 0x08 与 val 186 → sensor 与 climate 当前温度同为
        18.6；去掉 P4 → sensor 为 unknown、当前温度为 None；换回原表 → 回到 23.5。

        〔基线〕p75 P4；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")
        climate_id = _climate_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P4": {"type": 0x08, "val": 186}})
        )
        assert _float_state(hass, sensor_id) == 18.6
        assert _attr(hass, climate_id, "current_temperature") == 18.6
        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P4"))
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        assert _attr(hass, climate_id, "current_temperature") is None
        await _refresh_with_table(hass, entry, devices)

        assert _float_state(hass, sensor_id) == INITIAL_CURRENT
        assert _attr(hass, climate_id, "current_temperature") == INITIAL_CURRENT

    async def test_s5_p10_empty_push_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """S5 sensor.P10：推送 {} → unknown 且保持可用；全局刷新 val 75 → high；去掉
        P10 → unknown（不是 unavailable）；换回原表 → 回到 low。装载时交给 hub 的
        设备列表不变。

        〔基线〕p75 P10；缺 IO 为未知〔配置〕。
        """
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")

        await _push_entity_update(hass, device, "P10", {})
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P10": {"val": 75}})
        )
        assert _state(hass, sensor_id).state == "high"
        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P10"))
        assert _state(hass, sensor_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, sensor_id).state == INITIAL_CURRENT_FAN


# ============================================================================
# === binary_sensor P2、P3（阀门状态，type_bit_0_switch） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestValveBinarySensors:
    """P2 阀门 1、P3 阀门 2：type 最低位为开关（0x80 阀门关、0x81 阀门开），val 不参与。"""

    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    @pytest.mark.parametrize(("io_data", "expected"), BINARY_CASES, ids=BINARY_IDS)
    async def test_v1_entity_update_follows_type_ignoring_val(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_key: str,
        io_data: dict[str, Any],
        expected: str,
    ):
        """V1 逐实体信号 P2、P3：type 0x81 → on，type 0x80 → off，与 val 无关（type
        0x80 与 val 1 → off，type 0x81 与 val 0 → on）；P2 与 P3 的实体互相独立。

        先推送与期望相反的 type。〔基线〕p57、p60 阀门状态 type 0x80 阀门关、0x81 阀门
        开，p74 P2、p75 P3 没有写 type 规则；按 type%2 解析且忽略 val 为〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        other_key = "P3" if io_key == "P2" else "P2"
        other_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, other_key)
        other_before = _state(hass, other_id).state
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
        await _push_entity_update(
            hass, device, io_key, {"type": seed_type, "val": io_data["val"]}
        )
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == expected
        assert _state(hass, other_id).state == other_before

    def test_v2_same_declaration_as_nature(self):
        """V2 规格声明：SL_FCU 的 P2、P3 阀门状态与 SL_NATURE（2.14.1）一样为
        type_bit_0_switch、device_class opening；同一份 {"type": 0x80, "val": 1} 两个型号
        都为 off。

        〔基线〕p57、p60 阀门状态 type 0x80 阀门关、0x81 阀门开；p72 的 SL_NATURE 与 p74、
        p75 的 SL_FCU 对阀门状态没有写 type 规则，按 type 最低位取开关为〔配置〕。
        """
        fcu_io = section_2_14_4.DEVICES["SL_FCU"]["platforms"]["binary_sensor"][
            "io_configs"
        ]
        nature_io = section_2_14_1.DEVICES["SL_NATURE"]["climate_mode"][
            "binary_sensor"
        ]

        for io_key in ("P2", "P3"):
            assert fcu_io[io_key]["processor_type"] == "type_bit_0_switch"
            assert nature_io[io_key]["processor_type"] == "type_bit_0_switch"
            assert fcu_io[io_key]["device_class"] == "opening"
            assert nature_io[io_key]["device_class"] == "opening"

    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    @pytest.mark.parametrize("bad_io", BAD_BINARY_IOS, ids=BAD_BINARY_IDS)
    async def test_v3_missing_type_reads_as_off_and_stays_available(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_key: str,
        bad_io: dict[str, Any],
    ):
        """V3 推送 {} 或只有 val 没有 type → off（type 缺失按 0 取最低位），实体保持
        可用（不是 unavailable）。

        先推送一个有效值使状态为 on。〔配置〕type 缺失时按 0 处理。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, POWER_ON)
        assert _state(hass, entity_id).state == STATE_ON

        await _push_entity_update(hass, device, io_key, bad_io)

        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize("io_key", ["P2", "P3"])
    async def test_v4_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
        io_key: str,
    ):
        """V4 全局刷新：IO 改为与工厂相反的 type → 状态翻转；去掉 IO → unknown（不是
        unavailable）；换回原表 → 回到工厂状态。装载时交给 hub 的设备列表不变。

        〔基线〕p74 P2、p75 P3；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
        initial = BINARY_INITIAL[io_key]
        flipped = STATE_OFF if initial == STATE_ON else STATE_ON
        flipped_type = TYPE_OFF if initial == STATE_ON else TYPE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({io_key: {"type": flipped_type, "val": 0}})
        )
        assert _state(hass, entity_id).state == flipped
        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(io_key))
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial


# ============================================================================
# === P6 配置：限定 climate 的可选项，由 select 读改写 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateConfig:
    """P6：规格声明 0xFF 命令与 cfg_mode_gating；(val>>6)&0x7 限定 hvac_modes、fan_modes
    与风速、预设功能位；select 只改这 3 位。"""

    def test_c1_p6_spec_declares_raw_on_command_and_gating(self):
        """C1 section_2_14_4 的 climate 平台 P6：data_type config_bitmask、处理器
        direct_value、set_config 命令的 type 为 0xFF（CMD_TYPE_SET_RAW_ON）；
        climate_config.cfg_mode_gating 读 P6 的位 6 起 3 位，登记 0 至 5 共 6 项（没有 6）。

        〔基线〕p75 P6 下发 type 保持原样或为 0xFF，val 为需要设置的值，(val>>6)&0x7
        指示设备类型 0 至 5；规格声明〔配置〕。
        """
        spec = section_2_14_4.DEVICES["SL_FCU"]
        p6 = spec["platforms"]["climate"]["io_configs"]["P6"]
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
        assert set(gating["modes"]) == set(range(6))

    @pytest.mark.parametrize("cfg", range(6), ids=[f"cfg-{cfg}" for cfg in range(6)])
    async def test_c2_select_writes_only_the_cfg_bits(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        cfg: int,
    ):
        """C2 select P6 选第 cfg 项：下发恰一条 (P6, 0xFF, 只改 bit6-8 的 val)，其它位
        0x100A 保留；设备没有回推时 climate 的可选模式也随之改变。

        〔基线〕p75 P6 type 值为 0xFF，需要保留其它位，仅设置 newCfg&0x7<<6。
        """
        select_id = _entity_id(hass, SELECT_DOMAIN, device, "P6")
        climate_id = _climate_id(hass, device)
        start = (cfg + 1) % 6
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
        device: dict[str, Any],
        mock_client: AsyncMock,
        io_data: dict[str, Any],
        return_value: int,
        key: str,
    ):
        """C2b P6 的当前 val 未知时不下发（无法保留其它位）；命令返回非 0 时抛错；状态
        都不变。〔基线〕p75 需要保留其它位。"""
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
        device: dict[str, Any],
        mock_client: AsyncMock,
        cfg: int,
        mode: HVACMode,
    ):
        """C2c P6 为 0 或 2 时 set_hvac_mode(fan_only 或 heat) 只下发开机，不下发 P7。

        〔基线〕p76 0 新风、2 水地暖的 MODE 不支持。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P6", {"val": cfg << 6})
        await _push_entity_update(hass, device, "P1", POWER_OFF)

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
        )

        _assert_commands(mock_client, device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == mode

    @pytest.mark.parametrize("cfg", range(6), ids=[f"cfg-{cfg}" for cfg in range(6)])
    async def test_c3_p6_push_limits_modes_and_fans(
        self, hass: HomeAssistant, device: dict[str, Any], cfg: int
    ):
        """C3 推送 P6 为 cfg<<6（0 新风、1 单阀盘管、2 水地暖、3 盘管加水地暖、4 双阀
        盘管、5 水地暖加新风）：hvac_modes 与 fan_modes 按 P6_GATING 限定，风速、预设
        功能位仅在有可选项时保留；工厂 P7 为 3 始终显示 cool，不支持 MODE 时为开机
        模式；P9 为 45 → medium，没有可选风速时 fan_mode 为 None。

        先推送另一个 P6 取值使变化可见。〔基线〕p75 P6、p76 P7 与 P9 选项说明。
        """
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)
        seed = (cfg + 1) % 6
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
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
    ):
        """C4 P6 取值未登记（推送 6，SL_FCU 没有 6）或数据里没有 P6（全局刷新去掉）→
        放开全部 hvac_modes 与 fan_modes，风速功能位保留；先推送 P6 为 2 使选项被限定。

        〔配置〕无法判定 P6 时不限定选项；〔基线〕p75 P6 的 (val>>6)&0x7 只有 0 至 5。
        """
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
        await _push_entity_update(hass, device, "P6", {"val": 6 << 6})
        assert list(entity.hvac_modes) == full_modes
        assert list(entity.fan_modes) == FULL_FANS
        await _push_entity_update(hass, device, "P6", {"val": 2 << 6})
        assert list(entity.hvac_modes) == P6_GATING[2][0]
        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P6"))

        assert list(entity.hvac_modes) == full_modes
        assert list(entity.fan_modes) == FULL_FANS
        features = _attr(hass, entity_id, "supported_features")
        assert features & ClimateEntityFeature.FAN_MODE
        assert _state(hass, entity_id).state == HVACMode.COOL

    async def test_c5_global_refresh_follows_p6(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """C5 全局刷新：P6 换成 4 → hvac_modes 含 auto；换回原表 → 回到
        工厂 P6 为 1 的选项。装载时交给 hub 的设备列表不变。

        〔基线〕p76 P6 为 4 时 P7 为 Auto、Fan、Cool、Heat、DN；刷新路径同推送路径
        〔配置〕。
        """
        entity = _entity_object(hass, CLIMATE_DOMAIN, _climate_id(hass, device))

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P6": {"val": 4 << 6}})
        )
        assert list(entity.hvac_modes) == P6_GATING[4][0]
        await _refresh_with_table(hass, entry, devices)

        assert list(entity.hvac_modes) == P6_GATING[1][0]
        assert device["data"]["P6"]["val"] == 1 << 6


# ============================================================================
# === climate：命令（type 为 0xCF、0x89，不同于 SL_NATURE 的 0xCE、0x88） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestClimateCommands:
    """开关机 (P1)、模式 (P7，type 0xCF)、风速 (P9，type 0xCF)、目标温度 (P8，type
    0x89)；命令成功之后才更新状态。"""

    @pytest.mark.parametrize(
        ("service", "cmd_type", "cmd_val", "expected"),
        [
            (SERVICE_TURN_ON, TYPE_ON, 1, HVACMode.COOL),
            (SERVICE_TURN_OFF, TYPE_OFF, 0, HVACMode.OFF),
        ],
        ids=["turn-on", "turn-off"],
    )
    async def test_c1_turn_on_and_turn_off(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        cmd_type: int,
        cmd_val: int,
        expected: str,
    ):
        """C1 climate.turn_on 下发 (P1, 0x81, 1)，turn_off 下发 (P1, 0x80, 0)；成功后
        开机状态为按 P7 解析的 cool，关机状态为 off。

        〔基线〕p74 P1 打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。
        """
        entity_id = _climate_id(hass, device)

        await _climate_call(hass, service, entity_id)

        _assert_commands(mock_client, device, [("P1", cmd_type, cmd_val)])
        assert _state(hass, entity_id).state == expected

    async def test_c2_turn_on_after_power_off_restores_mode(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C2 先 turn_off 再 turn_on：依次下发 (P1, 0x80, 0)、(P1, 0x81, 1)，状态
        off 后回到保留的 P7 模式 cool。

        〔基线〕p74 P1 下发；P7 的值开关机不变〔推论〕。
        """
        entity_id = _climate_id(hass, device)

        await _climate_call(hass, SERVICE_TURN_OFF, entity_id)
        assert _state(hass, entity_id).state == HVACMode.OFF
        await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(
            mock_client, device, [("P1", TYPE_OFF, 0), ("P1", TYPE_ON, 1)]
        )
        assert _state(hass, entity_id).state == HVACMode.COOL

    async def test_c3_set_hvac_mode_off_sends_single_power_off(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C3 climate.set_hvac_mode(off) 只下发 (P1, 0x80, 0)，不下发 P7，状态为
        off。

        〔基线〕p74 P1 关闭下发 type=0x80,val=0；P7 没有关机取值。
        """
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.OFF.value
        )

        _assert_commands(mock_client, device, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    @pytest.mark.parametrize(
        ("mode", "code"), HVAC_COMMAND_CASES, ids=HVAC_COMMAND_IDS
    )
    async def test_c4_set_hvac_mode_sends_power_on_then_mode(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        mode: HVACMode,
        code: int,
    ):
        """C4 climate.set_hvac_mode(fan_only、cool、heat) 先下发开机 (P1, 0x81, 1)，再
        下发 (P7, 0xCF, 2、3、4)，type 是 0xCF 而不是 0xCE；制热下发 4 而不是 7；成功后
        状态为该模式。

        〔基线〕p75 P7 下发 type 为 0xCF，val 为模式值 2、3、4，p76 工厂 P6 为 1 时只有
        这三种可选。
        """
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
        )

        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_VAL, code)],
        )
        assert _state(hass, entity_id).state == mode

    @pytest.mark.parametrize("mode", HVAC_REJECTED_CASES, ids=HVAC_REJECTED_IDS)
    async def test_c4b_set_hvac_mode_outside_p6_options_is_rejected(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        mode: HVACMode,
    ):
        """C4b 工厂 P6 为 1 时不可选的模式（auto、heat_cool）→ 抛
        ServiceValidationError，没有下发命令，状态与属性保持原值。

        〔基线〕p76 P7 选项说明：P6 为 1 只有 Fan、Cool、Heat。
        """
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

    @pytest.mark.parametrize(
        ("cfg", "mode", "code"), P6_HVAC_COMMAND_CASES, ids=P6_HVAC_COMMAND_IDS
    )
    async def test_c4c_p6_push_changes_the_mode_codes(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        cfg: int,
        mode: HVACMode,
        code: int,
    ):
        """C4c P6 推送后 set_hvac_mode 下发新选项里的码：P6 为 3 的 heat 与 heat_cool
        下发 4 与 8，为 4 的 auto 与 heat 下发 1 与 4，为 5（水地暖加新风，只有 Fan 与 DN）的 heat
        下发 7、fan_only 下发 2；type 为 0xCF。

        〔基线〕p76 P6 为 3、4、5 的 P7 选项；7 为 DN，映射为 heat，8 为 DN_Heat，映射为
        heat_cool〔配置〕。
        """
        entity_id = _climate_id(hass, device)
        await _push_entity_update(hass, device, "P6", {"val": cfg << 6})

        await _climate_call(
            hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=mode.value
        )

        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_VAL, code)],
        )
        assert _state(hass, entity_id).state == mode

    async def test_c4d_set_fan_mode_without_p6_options_is_rejected(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C4d P6 为 2（水地暖，P9 不支持 tF）：直调实体的 set_fan_mode(low) 抛
        ServiceValidationError，没有下发命令。

        〔基线〕p76 P9 选项说明：P6 为 2 为 tF 不支持。
        """
        entity = _entity_object(hass, CLIMATE_DOMAIN, _climate_id(hass, device))
        await _push_entity_update(hass, device, "P6", {"val": 2 << 6})

        with pytest.raises(ServiceValidationError):
            await entity.async_set_fan_mode("low")

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        ("fan_mode", "val"), FAN_COMMAND_CASES, ids=FAN_COMMAND_IDS
    )
    async def test_c5_set_fan_mode_sends_p9_and_keeps_p10(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        fan_mode: str,
        val: int,
    ):
        """C5 climate.set_fan_mode(off、low、medium、high、auto) 下发恰一条 (P9, 0xCF, 0、
        15、45、75、101)，type 是 0xCF 而不是 0xCE；成功后 fan_mode 为该风速，当前
        风速 P10 等设备上报才变。

        〔基线〕p75 P9 下发 type 为 0xCF，val 为 0（Stop）、15、45、75、101；P10 为当前
        风速，只读。
        """
        entity_id = _climate_id(hass, device)

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(mock_client, device, [("P9", TYPE_SET_VAL, val)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P10")
        assert _state(hass, sensor_id).state == INITIAL_CURRENT_FAN

    @pytest.mark.parametrize(
        ("fan_mode", "val"), FAN_COMMAND_CASES, ids=FAN_COMMAND_IDS
    )
    async def test_c6_set_fan_mode_without_p10_updates_state(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
        fan_mode: str,
        val: int,
    ):
        """C6 数据里没有 P10 时 climate.set_fan_mode 下发 (P9, 0xCF, val)，成功后
        fan_mode 取 P9 → 为设定的风速。

        〔基线〕p75 P9 下发；fan_mode 只取目标风速。
        """
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(hass, entry, _drop_ios("P10"))

        await _climate_call(
            hass, SERVICE_SET_FAN_MODE, entity_id, fan_mode=fan_mode
        )

        _assert_commands(mock_client, device, [("P9", TYPE_SET_VAL, val)])
        assert _attr(hass, entity_id, "fan_mode") == fan_mode

    @pytest.mark.parametrize(
        ("temperature", "val"),
        [(25.5, 255), (5.0, 50), (35.0, 350)],
        ids=["25-5", "min-5", "max-35"],
    )
    async def test_c7_set_temperature_sends_val_times_ten(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
    ):
        """C7 经 climate.set_temperature：下发恰一条单命令 (P8, 0x89, 实际值乘 10)，
        type 是 0x89 而不是 0x88，val 为 int，成功后目标温度为设定值。

        〔基线〕p75 P8 下发 type 为 0x89，val 为目标温度乘 10（25 度下发 250）；范围
        5 至 35〔配置〕。
        """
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
    async def test_c8_direct_set_temperature_clamps_to_range(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        temperature: float,
        val: int,
        clamped: float,
    ):
        """C8 直调实体 async_set_temperature（HA 服务层会先拦截越界值）：2.0 夹到
        5.0 下发 50，45.0 夹到 35.0 下发 350，目标温度为夹取后的值。

        〔配置〕温度范围 5 至 35，越界值夹取。
        """
        entity_id = _climate_id(hass, device)
        entity = _entity_object(hass, CLIMATE_DOMAIN, entity_id)

        await entity.async_set_temperature(temperature=temperature)
        await hass.async_block_till_done()

        _assert_commands(mock_client, device, [("P8", TYPE_SET_TEMP, val)])
        assert _attr(hass, entity_id, "temperature") == clamped

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_TURN_OFF, {}),
            (SERVICE_SET_HVAC_MODE, {"hvac_mode": HVACMode.HEAT.value}),
            (SERVICE_SET_FAN_MODE, {"fan_mode": "high"}),
            (SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: 25.5}),
        ],
        ids=["turn-off", "set-hvac-mode", "set-fan-mode", "set-temperature"],
    )
    async def test_c9_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        data: dict[str, Any],
    ):
        """C9 下发返回非 0：各命令都抛 command_failed，状态与属性保持原值。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, device)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, service, entity_id, **data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    async def test_c10_turn_on_failure_keeps_power_off(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C10 关机时 climate.turn_on 下发返回非 0：抛 command_failed，状态仍为 off。

        先刷新为关机。〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P1": POWER_OFF})
        )
        before = _state(hass, entity_id)
        assert before.state == HVACMode.OFF
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(hass, SERVICE_TURN_ON, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        _assert_commands(mock_client, device, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == HVACMode.OFF

    async def test_c11_mode_command_failure_after_power_on_shows_powered_on(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        mock_client: AsyncMock,
    ):
        """C11 关机时 climate.set_hvac_mode(heat)：开机命令成功、P7 命令返回非 0 →
        抛 command_failed，两条命令都已下发，状态为开机且保持原模式 cool，不显示成
        heat。

        先刷新为关机。〔配置〕状态只反映已经成功的命令。
        """
        entity_id = _climate_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios({"P1": POWER_OFF})
        )
        before = _state(hass, entity_id)
        assert before.state == HVACMode.OFF
        mock_client.async_send_single_command.side_effect = [0, 1]

        with pytest.raises(HomeAssistantError) as exc_info:
            await _climate_call(
                hass, SERVICE_SET_HVAC_MODE, entity_id, hvac_mode=HVACMode.HEAT.value
            )

        assert exc_info.value.translation_key == "command_failed"
        _assert_commands(
            mock_client,
            device,
            [("P1", TYPE_ON, 1), ("P7", TYPE_SET_VAL, 4)],
        )
        after = _state(hass, entity_id)
        assert after.state == HVACMode.COOL
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性：设备缺失、推送恢复、刷新恢复、空数据 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_nature_panels_2_14")
class TestAvailability:
    """缺设备 → 6 个实体全部 unavailable，推送或刷新恢复；设备 data 为空 → unknown。"""

    async def test_a1_missing_device_makes_all_entities_unavailable(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """A1 缺设备：hub 整表替换去掉 SL_FCU → 它的 6 个实体全部 unavailable，同一
        张表里的 SL_NATURE 实体不受影响。

        〔配置〕设备缺失即不可用。
        """
        entity_ids = [
            _entity_id(hass, domain, device, io_key) for domain, io_key in SPEC_ENTITIES
        ]
        nature_id = _climate_id(hass, _find_device(devices, NATURE_ME))
        assert all(
            _state(hass, entity_id).state != STATE_UNAVAILABLE
            for entity_id in entity_ids
        )

        await _global_refresh_with_replaced_table(hass, entry, _drop_device())

        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        assert _state(hass, nature_id).state != STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        ("domain", "io_key", "push_io", "io_data", "expected"),
        AVAIL_PUSH_CASES,
        ids=ENTITY_IDS,
    )
    async def test_a2_push_restores_only_the_pushed_entity(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        domain: str,
        io_key: str | None,
        push_io: str,
        io_data: dict[str, Any],
        expected: Any,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新；对共用 IO
        （P4、P6）的实体，一次推送恢复该实体与 climate 两个实体，其余实体仍为
        unavailable。

        〔配置〕_handle_push 先置可用再更新；climate 订阅其全部 IO 的信号。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        restored = {entity_id}
        if io_key in SHARED_IOS:
            restored.add(_climate_id(hass, device))
        others = [
            _entity_id(hass, other_domain, device, other_key)
            for other_domain, other_key in SPEC_ENTITIES
        ]
        others = [other for other in others if other not in restored]
        await _global_refresh_with_replaced_table(hass, entry, _drop_device())
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, push_io, io_data)

        _assert_state_matches(hass, entity_id, expected)
        for restored_id in restored:
            assert _state(hass, restored_id).state != STATE_UNAVAILABLE
        for other_id in others:
            assert _state(hass, other_id).state == STATE_UNAVAILABLE

    async def test_a3_device_back_refresh_restores_all_entities(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """A3 设备回到表中并带新值的全局刷新：先去掉设备（全部 unavailable），再换成
        带新值的表 → 6 个实体全部可用且取刷新后的值。装载时的设备列表不变。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        entity_ids = {
            (domain, io_key): _entity_id(hass, domain, device, io_key)
            for domain, io_key in SPEC_ENTITIES
        }
        await _global_refresh_with_replaced_table(hass, entry, _drop_device())
        assert all(
            _state(hass, entity_id).state == STATE_UNAVAILABLE
            for entity_id in entity_ids.values()
        )

        await _refresh_with_table(
            hass, entry, _table_with(devices, _set_ios(REFRESHED_IOS))
        )

        for key, entity_id in entity_ids.items():
            _assert_state_matches(hass, entity_id, REFRESHED_STATES[key])

    async def test_a4_empty_device_data_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
    ):
        """A4 设备仍在表中但 data 为空字典 → 6 个实体全部 unknown（不是
        unavailable）；换回原表后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_ids = [
            _entity_id(hass, domain, device, io_key) for domain, io_key in SPEC_ENTITIES
        ]
        initial = [_state(hass, entity_id).state for entity_id in entity_ids]

        await _global_refresh_with_replaced_table(hass, entry, _empty_data())
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert [_state(hass, entity_id).state for entity_id in entity_ids] == initial
