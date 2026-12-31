"""ZigBee 设备实体端到端平台测试（switch / light / cover / sensor / binary_sensor）。

依据《LifeSmart 云平台服务接口 - ZigBeeAPI.pdf》(v2.4) 与
《LifeSmart 智慧中心本地web服务接口 - ZigBeeAPI.pdf》(v1.0)：
- 多路开关 O1/O2 与 L1（§1.2 p4、§1.3 p6、§3 p53）
- 灯光 RGB1、WW1、RGB1+WW1 聚合及多路不冲突（§1.3 p7）
- 窗帘 tD1/tD2 独立实体与开关停位置命令（§1.3 p8）
- 传感器 T/H/V/Z/PM/PM(1)/PM(10)/CH2O/EE/EP/BAT/HISLK（§1.3 p5-7、§3 p53）
- 二元传感器 A/ALM/ALM0001/ALM0009/ALM0FA0/ALM_T/AXS/B/G/M/EVTLO（§1.3 p4-6、§2.5 p37-41）
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.config.effect_mappings import DYN_EFFECT_MAP

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import generate_unique_id, push_signal
from ..utils.helpers import get_hub_id, patched_hub_setup
from ..utils.typed_factories import create_mock_config_data

_ENTRY_ID = "zigbee_entities_f2c1_entry"


def _client(return_code: int = 0) -> MagicMock:
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    client.async_send_multi_command = AsyncMock(return_value=return_code)
    return client


def _zg(
    devtype: str, me: str, name: str, data: dict
) -> dict:
    return {
        "agt": get_hub_id(0),
        "me": me,
        "devtype": devtype,
        "name": name,
        "data": data,
        "stat": 1,
        "zg_homeid": 12596,
        "zg_nodeid": 100,
    }


@asynccontextmanager
async def _loaded(hass: HomeAssistant, devices: list[dict], client: MagicMock):
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry


def _eid(hass: HomeAssistant, domain: str, device: dict, key: str) -> str:
    uid = generate_unique_id(device["devtype"], device["agt"], device["me"], key)
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, uid)
    assert entity_id is not None, f"Missing {domain} entity for {device['devtype']}.{key}"
    return entity_id


async def _push(hass: HomeAssistant, device: dict, io_key: str, payload: dict) -> None:
    uid = generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)
    async_dispatcher_send(hass, push_signal(_ENTRY_ID, uid), payload)
    await hass.async_block_till_done()


# ==================== 1. 多路开关与插座（§1.2 p4、§1.3 p6、§3 p53） ====================


@pytest.mark.asyncio
async def test_zigbee_multi_switch_and_plug_entities(hass: HomeAssistant) -> None:
    client = _client()
    plug = _zg(
        "ZG#TS0121",
        "zg_sw_01",
        "UK Smart Plug",
        {
            "O1": {"type": 0x81, "val": 1},
            "O2": {"type": 0x80, "val": 0},
            "EE1": {"type": 0x02, "val": 1024913643},  # §1.3 p5 -> 0.03685085 kWh
            "EP1": {"type": 0x02, "val": 0x42C80000},  # 100.0 W
        },
    )
    us_plug = _zg(
        "ZG#ZBT-OnOffPlug-D0#",
        "zg_sw_02",
        "US Plug",
        {"L1": {"type": 0x80, "val": 0}},
    )
    async with _loaded(hass, [plug, us_plug], client):
        o1 = _eid(hass, SWITCH_DOMAIN, plug, "O1")
        o2 = _eid(hass, SWITCH_DOMAIN, plug, "O2")
        ee1 = _eid(hass, SENSOR_DOMAIN, plug, "EE1")
        ep1 = _eid(hass, SENSOR_DOMAIN, plug, "EP1")
        l1 = _eid(hass, SWITCH_DOMAIN, us_plug, "L1")

        assert hass.states.get(o1).state == STATE_ON
        assert hass.states.get(o2).state == STATE_OFF
        assert float(hass.states.get(ee1).state) == pytest.approx(0.03685085, rel=1e-5)
        assert float(hass.states.get(ep1).state) == pytest.approx(100.0)
        assert hass.states.get(l1).state == STATE_OFF

        # 下发开关命令（§1.3 p6: on 0x81/1, off 0x80/0）
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: o1}, blocking=True
        )
        client.async_send_single_command.assert_called_with(
            plug["agt"], plug["me"], "O1", CMD_TYPE_OFF, 0
        )

        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: o2}, blocking=True
        )
        client.async_send_single_command.assert_called_with(
            plug["agt"], plug["me"], "O2", CMD_TYPE_ON, 1
        )

        # 推送匹配原始 devtype（含截断 # 结尾）
        await _push(hass, us_plug, "L1", {"type": 0x81, "val": 1})
        assert hass.states.get(l1).state == STATE_ON


# ==================== 2. 灯光 RGB / WW / RGB+WW 聚合（§1.3 p7） ====================


@pytest.mark.asyncio
async def test_zigbee_rgb_ww_and_standalone_lights(hass: HomeAssistant) -> None:
    client = _client()
    bulb = _zg(
        "ZG#RGB_CCT_BULB",
        "zg_li_01",
        "ZigBee RGB CCT",
        {
            "RGB1": {"type": 0x81, "val": 0x00FF0000},
            "WW1": {"type": 0xCF, "val": 32768},
            "WW2": {"type": 0xCF, "val": 0},  # 独立 16 位色温灯（0 -> 2700K）
        },
    )
    async with _loaded(hass, [bulb], client):
        rgb_ww = _eid(hass, LIGHT_DOMAIN, bulb, "RGB1")
        ww2 = _eid(hass, LIGHT_DOMAIN, bulb, "WW2")
        # WW1 已聚合到 RGB1，不应重复建独立实体
        assert (
            er.async_get(hass).async_get_entity_id(
                LIGHT_DOMAIN,
                DOMAIN,
                generate_unique_id(bulb["devtype"], bulb["agt"], bulb["me"], "WW1"),
            )
            is None
        )

        st_rgb = hass.states.get(rgb_ww)
        assert st_rgb.state == STATE_ON
        assert st_rgb.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
        assert st_rgb.attributes[ATTR_RGB_COLOR] == (255, 0, 0)
        assert st_rgb.attributes[ATTR_BRIGHTNESS] == 255

        st_ww2 = hass.states.get(ww2)
        assert st_ww2.state == STATE_ON
        assert st_ww2.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st_ww2.attributes[ATTR_COLOR_TEMP_KELVIN] == 2700

        # 调节聚合灯色温 -> 下发 WW1 type=0xCF, val=65535（§1.3 p7）
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_COLOR_TEMP_KELVIN: 6500},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "WW1", CMD_TYPE_SET_VAL, 65535
        )
        assert hass.states.get(rgb_ww).attributes[ATTR_COLOR_MODE] == (
            ColorMode.COLOR_TEMP
        )
        assert hass.states.get(rgb_ww).attributes[ATTR_COLOR_TEMP_KELVIN] == 6500

        # 调节聚合灯 RGB -> 下发 RGB1 type=0xFF, val=0x0000FF00（§1.3 p7）
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_RGB_COLOR: (0, 255, 0), ATTR_BRIGHTNESS: 255},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_SET_RAW_ON, 0x0000FF00
        )

        # 关闭聚合灯（颜色已知 -> 带值关灯 0xFE，§1.3 p7）
        await hass.services.async_call(
            LIGHT_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: rgb_ww}, blocking=True
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_SET_RAW_OFF, 0x0000FF00
        )

        # 独立 WW2 设中间色温 4600K -> 0xCF, 32768
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: ww2, ATTR_COLOR_TEMP_KELVIN: 4600},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "WW2", CMD_TYPE_SET_VAL, 32768
        )


@pytest.mark.asyncio
async def test_zigbee_rgb_ww_color_temp_mode_invariants(hass: HomeAssistant) -> None:
    """聚合 RGB+WW 灯色温模式不变量：效果切色温、开关回执、色温关灯、色温调亮与外部改色。"""
    client = _client()
    bulb = _zg(
        "ZG#RGB_CCT_BULB",
        "zg_li_02",
        "ZigBee RGB CCT Invariants",
        {
            "RGB1": {"type": 0x80, "val": 0x00FF0000},  # 关灯态残留旧红
            "WW1": {"type": 0xCF, "val": 32768},
        },
    )
    async with _loaded(hass, [bulb], client):
        rgb_ww = _eid(hass, LIGHT_DOMAIN, bulb, "RGB1")

        # 1. 关灯态调 color_temp_kelvin=3000 -> 多命令开灯 RGB1(0x81) + WW1(0xCF)
        raw_3000 = round((3000 - 2700) * 0xFFFF / (6500 - 2700))
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_COLOR_TEMP_KELVIN: 3000},
            blocking=True,
        )
        client.async_send_multi_command.assert_called_with(
            bulb["agt"],
            bulb["me"],
            [
                {"idx": "RGB1", "type": CMD_TYPE_ON, "val": 1},
                {"idx": "WW1", "type": CMD_TYPE_SET_VAL, "val": raw_3000},
            ],
        )
        st = hass.states.get(rgb_ww)
        assert st.state == STATE_ON
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st.attributes[ATTR_COLOR_TEMP_KELVIN] == 3000
        assert st.attributes.get(ATTR_EFFECT) is None

        # 模拟 WW1 先推送、RGB1(type=0x81, val=0x00FF0000) 晚推送 -> 保持 COLOR_TEMP 3000K
        await _push(hass, bulb, "WW1", {"type": 0xCF, "val": raw_3000})
        await _push(hass, bulb, "RGB1", {"type": 0x81, "val": 0x00FF0000})
        st = hass.states.get(rgb_ww)
        assert st.state == STATE_ON
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st.attributes[ATTR_COLOR_TEMP_KELVIN] == 3000
        # HA LightEntity 在 COLOR_TEMP 模式下会按色温自动派生 rgb_color，确认未回退到旧红
        assert st.attributes.get(ATTR_RGB_COLOR) != (255, 0, 0)
        assert st.attributes.get(ATTR_EFFECT) is None

        # 2. 色温模式下仅传 brightness=128（灯已开）-> 绝不下发 0xFF 旧红，保持 COLOR_TEMP
        client.async_send_single_command.reset_mock()
        client.async_send_multi_command.reset_mock()
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_BRIGHTNESS: 128},
            blocking=True,
        )
        client.async_send_single_command.assert_not_called()
        client.async_send_multi_command.assert_not_called()
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st.attributes[ATTR_COLOR_TEMP_KELVIN] == 3000
        assert st.attributes.get(ATTR_RGB_COLOR) != (255, 0, 0)

        # 3. 色温模式下 turn_off() 下发 0x80/0（非 0xFE 旧红），回推及下次裸开保持 COLOR_TEMP
        client.async_send_single_command.reset_mock()
        await hass.services.async_call(
            LIGHT_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: rgb_ww}, blocking=True
        )
        client.async_send_single_command.assert_called_once_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_OFF, 0
        )
        await _push(hass, bulb, "RGB1", {"type": 0x80, "val": 0x00FF0000})
        assert hass.states.get(rgb_ww).state == STATE_OFF

        # 关灯色温态仅传 brightness=128 -> 按需 0x81/1 开灯，绝不下发 0xFF，保持 COLOR_TEMP
        client.async_send_single_command.reset_mock()
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_BRIGHTNESS: 128},
            blocking=True,
        )
        client.async_send_single_command.assert_called_once_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_ON, 1
        )
        st = hass.states.get(rgb_ww)
        assert st.state == STATE_ON
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st.attributes[ATTR_COLOR_TEMP_KELVIN] == 3000

        # 再次关灯并收到 val=0 回推，随后裸 turn_on() 仍保持 COLOR_TEMP
        await hass.services.async_call(
            LIGHT_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: rgb_ww}, blocking=True
        )
        await _push(hass, bulb, "RGB1", {"type": 0x80, "val": 0})
        client.async_send_single_command.reset_mock()
        await hass.services.async_call(
            LIGHT_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: rgb_ww}, blocking=True
        )
        client.async_send_single_command.assert_called_once_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_ON, 1
        )
        await _push(hass, bulb, "RGB1", {"type": 0x81, "val": 0x00FF0000})
        st = hass.states.get(rgb_ww)
        assert st.state == STATE_ON
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st.attributes[ATTR_COLOR_TEMP_KELVIN] == 3000

        # 4. 从色温态显式传 effect="青草" -> 切到动态效果；再调 color_temp_kelvin=4600 立即切回色温
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_EFFECT: "青草"},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_SET_RAW_ON, DYN_EFFECT_MAP["青草"]
        )
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.BRIGHTNESS
        assert st.attributes[ATTR_EFFECT] == "青草"

        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_COLOR_TEMP_KELVIN: 4600},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "WW1", CMD_TYPE_SET_VAL, 32768
        )
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        assert st.attributes[ATTR_COLOR_TEMP_KELVIN] == 4600
        assert st.attributes.get(ATTR_EFFECT) is None

        # 5. 从色温态显式传 rgb_color -> 切到 RGB；RGB 模式下仅调 brightness 仍正常缩放
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_RGB_COLOR: (0, 255, 0)},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_SET_RAW_ON, 0x0000FF00
        )
        assert hass.states.get(rgb_ww).attributes[ATTR_COLOR_MODE] == ColorMode.RGB

        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: rgb_ww, ATTR_BRIGHTNESS: 128},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            bulb["agt"], bulb["me"], "RGB1", CMD_TYPE_SET_RAW_ON, 0x00008000
        )
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
        assert st.attributes[ATTR_RGB_COLOR] == (0, 255, 0)
        assert st.attributes[ATTR_BRIGHTNESS] == 128

        # 6. 外部真实改色推送（type=0xFF 或非开关回执的新颜色 val 变化）切回 RGB / effect
        await _push(hass, bulb, "WW1", {"type": 0xCF, "val": 32768})
        assert hass.states.get(rgb_ww).attributes[ATTR_COLOR_MODE] == (
            ColorMode.COLOR_TEMP
        )

        await _push(hass, bulb, "RGB1", {"type": 0xFF, "val": 0x000000FF})
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
        assert st.attributes[ATTR_RGB_COLOR] == (0, 0, 255)
        assert st.attributes.get(ATTR_EFFECT) is None

        await _push(hass, bulb, "WW1", {"type": 0xCF, "val": 32768})
        await _push(hass, bulb, "RGB1", {"type": 0xFF, "val": DYN_EFFECT_MAP["青草"]})
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.BRIGHTNESS
        assert st.attributes[ATTR_EFFECT] == "青草"

        await _push(hass, bulb, "WW1", {"type": 0xCF, "val": 32768})
        await _push(hass, bulb, "RGB1", {"type": 0x01, "val": 0x00FF00FF})
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
        assert st.attributes[ATTR_RGB_COLOR] == (255, 0, 255)

        # val 未变的非 0xFF 推送保持 COLOR_TEMP；同 val 但显式 type=0xFF 切回 RGB
        await _push(hass, bulb, "WW1", {"type": 0xCF, "val": 32768})
        await _push(hass, bulb, "RGB1", {"type": 0x01, "val": 0x00FF00FF})
        assert hass.states.get(rgb_ww).attributes[ATTR_COLOR_MODE] == (
            ColorMode.COLOR_TEMP
        )
        # 缺失或不可解析 type 的异常推送：电源态变为 unknown，且不得误清 _prefer_color_temp
        for bad_payload in (
            {"val": 0x00112233},
            {"type": "invalid", "val": 0x00445566},
            {"type": True, "val": 0x00778899},
        ):
            await _push(hass, bulb, "RGB1", bad_payload)
            assert hass.states.get(rgb_ww).state == STATE_UNKNOWN
            await _push(hass, bulb, "RGB1", {"type": 0x81, "val": bad_payload["val"]})
            st = hass.states.get(rgb_ww)
            assert st.state == STATE_ON
            assert st.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
        await _push(hass, bulb, "RGB1", {"type": 0xFF, "val": 0x00FF00FF})
        st = hass.states.get(rgb_ww)
        assert st.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
        assert st.attributes[ATTR_RGB_COLOR] == (255, 0, 255)


# ==================== 3. 窗帘 tD 多路控制（§1.3 p8） ====================


@pytest.mark.asyncio
async def test_zigbee_multi_curtain_td_entities(hass: HomeAssistant) -> None:
    client = _client()
    curtain = _zg(
        "ZG#CURTAIN_DUAL",
        "zg_cv_01",
        "ZigBee Curtain",
        {"tD1": {"type": 0xCF, "val": 30}, "tD2": {"type": 0xCF, "val": 75}},
    )
    async with _loaded(hass, [curtain], client):
        td1 = _eid(hass, COVER_DOMAIN, curtain, "tD1")
        td2 = _eid(hass, COVER_DOMAIN, curtain, "tD2")

        assert hass.states.get(td1).attributes[ATTR_CURRENT_POSITION] == 30
        assert hass.states.get(td2).attributes[ATTR_CURRENT_POSITION] == 75

        # tD2 全开/全关/停止/设位置均必须下发到 tD2，不得串路到 tD1（§1.3 p8）
        await hass.services.async_call(
            COVER_DOMAIN, SERVICE_OPEN_COVER, {ATTR_ENTITY_ID: td2}, blocking=True
        )
        client.async_send_single_command.assert_called_with(
            curtain["agt"], curtain["me"], "tD2", CMD_TYPE_SET_VAL, 100
        )

        await hass.services.async_call(
            COVER_DOMAIN, SERVICE_CLOSE_COVER, {ATTR_ENTITY_ID: td2}, blocking=True
        )
        client.async_send_single_command.assert_called_with(
            curtain["agt"], curtain["me"], "tD2", CMD_TYPE_SET_VAL, 0
        )

        await hass.services.async_call(
            COVER_DOMAIN, SERVICE_STOP_COVER, {ATTR_ENTITY_ID: td2}, blocking=True
        )
        client.async_send_single_command.assert_called_with(
            curtain["agt"], curtain["me"], "tD2", CMD_TYPE_SET_CONFIG, 0x80
        )

        await hass.services.async_call(
            COVER_DOMAIN,
            SERVICE_SET_COVER_POSITION,
            {ATTR_ENTITY_ID: td1, ATTR_POSITION: 55},
            blocking=True,
        )
        client.async_send_single_command.assert_called_with(
            curtain["agt"], curtain["me"], "tD1", CMD_TYPE_SET_VAL, 55
        )


# ==================== 4. 环境传感器 + 门锁 + 告警（§1.3 p4-7、§2.5 p37-41、§3 p53） ====================


@pytest.mark.asyncio
async def test_zigbee_sensors_locks_and_alarms(hass: HomeAssistant) -> None:
    client = _client()
    air = _zg(
        "ZG#PMT300-S-ZTN",
        "zg_air_01",
        "Air Monitor",
        {
            "T1": {"val": 256},
            "H1": {"val": 512},
            "PM1": {"val": 24},
            "PM(1)1": {"val": 15},
            "PM(10)1": {"val": 42},
            "CH2O1": {"val": 45},
            "Z1": {"val": 520},
        },
    )
    lock = _zg(
        "ZG11520104000A",
        "zg_lk_01",
        "ZigBee Door Lock",
        {
            "BAT1": {"val": 78},
            "V1": {"val": 59},
            "EVTLO1": {"type": 0x81, "val": 0x0002000A, "valts": 1700000000000},
            "HISLK1": {"type": 0x80, "val": 0x020D0001},
            "ALM1": {"val": 0x08},
            "ALM00011": {"val": 0x01},
            "ALM00091": {"val": 0x010106},
            "ALM0FA01": {"val": 0x0302FFF9},
        },
    )
    sensor = _zg(
        "ZG#MIR-HE200",
        "zg_sen_01",
        "Presence Sensor",
        {
            "M1": {"val": 1},
            "G1": {"val": 0},
            "A1": {"val": 1},
            "ALM_T1": {"val": 1},
            "AXS1": {"val": 1},
            "B1": {"val": 0},
        },
    )
    async with _loaded(hass, [air, lock, sensor], client):
        # 空气环境传感（§1.3 p5-7, §3 p53）
        assert float(hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "T1")).state) == (
            25.6
        )
        assert float(hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "H1")).state) == (
            51.2
        )
        assert float(hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "PM1")).state) == 24
        assert (
            float(hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "PM(1)1")).state) == 15
        )
        assert (
            float(hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "PM(10)1")).state)
            == 42
        )
        ch2o_eid = _eid(hass, SENSOR_DOMAIN, air, "CH2O1")
        ch2o_st = hass.states.get(ch2o_eid)
        assert float(ch2o_st.state) == pytest.approx(0.045)
        assert ch2o_st.attributes[ATTR_UNIT_OF_MEASUREMENT] == "mg/m³"
        await _push(hass, air, "CH2O1", {"val": 86})
        ch2o_st = hass.states.get(ch2o_eid)
        assert float(ch2o_st.state) == pytest.approx(0.086)
        assert ch2o_st.attributes[ATTR_UNIT_OF_MEASUREMENT] == "mg/m³"
        assert (
            hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "PM1")).attributes[
                ATTR_UNIT_OF_MEASUREMENT
            ]
            == "\u03bcg/m\u00b3"
        )
        assert (
            float(hass.states.get(_eid(hass, SENSOR_DOMAIN, air, "Z1")).state) == 520
        )

        # 门锁与扩展告警（§1.2 p4, §1.3 p5-7, §2.5 p37-40, §2.7.1 p51-52）
        assert float(hass.states.get(_eid(hass, SENSOR_DOMAIN, lock, "BAT1")).state) == (
            78
        )
        assert float(hass.states.get(_eid(hass, SENSOR_DOMAIN, lock, "V1")).state) == (
            5.9
        )
        evtlo_st = hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, lock, "EVTLO1"))
        assert evtlo_st.state == STATE_ON
        assert evtlo_st.attributes["event_source"] == "Keypad"
        assert evtlo_st.attributes["event_name"] == "Unlock"
        assert evtlo_st.attributes["user_id"] == 10

        hislk_st = hass.states.get(_eid(hass, SENSOR_DOMAIN, lock, "HISLK1"))
        assert hislk_st.attributes["event_source"] == "Manual"
        assert hislk_st.attributes["event_name"] == "Manual Lock (Key or Thumbturn)"
        assert hislk_st.attributes["door_open"] is False

        alm1_st = hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, lock, "ALM1"))
        assert alm1_st.state == STATE_ON
        assert alm1_st.attributes["alm_profile"] == "door_lock"
        assert alm1_st.attributes["unlock_failure_invalid_pin_or_id"] is True

        alm0001_st = hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, lock, "ALM00011"))
        assert alm0001_st.state == STATE_ON
        assert alm0001_st.attributes["battery_source_1_min_threshold"] is True

        alm0009_st = hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, lock, "ALM00091"))
        assert alm0009_st.state == STATE_ON
        assert alm0009_st.attributes["alarm_condition"] == (
            "Forced Door Open under Door Locked Condition"
        )

        alm0fa0_st = hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, lock, "ALM0FA01"))
        assert alm0fa0_st.state == STATE_ON
        assert alm0fa0_st.attributes["aux_event"] == "low_voltage_alarm"

        # 感应器与警报（§1.3 p4-6, §2.5.6-7 p40-41）
        assert (
            hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, sensor, "M1")).state
            == STATE_ON
        )
        assert (
            hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, sensor, "G1")).state
            == STATE_ON
        )
        assert (
            hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, sensor, "A1")).state
            == STATE_ON
        )
        assert (
            hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, sensor, "ALM_T1")).state
            == STATE_ON
        )
        assert (
            hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, sensor, "AXS1")).state
            == STATE_ON
        )
        assert (
            hass.states.get(_eid(hass, BINARY_SENSOR_DOMAIN, sensor, "B1")).state
            == STATE_OFF
        )

        # 设备注册表 model 保留原始 ZigBee devtype
        dev_reg = dr.async_get(hass)
        lock_entry = dev_reg.async_get_device(
            identifiers={(DOMAIN, lock["agt"], lock["me"])}
        )
        assert lock_entry is not None
        assert lock_entry.model == "ZG11520104000A"
