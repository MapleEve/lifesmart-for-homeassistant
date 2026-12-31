"""红外遥控器自动发现与状态型空调实体（LifeSmartIRClimateEntity）测试。

依据：
- 云平台服务接口超级碗分册：GetRemoteList(p11-13)、SendKeys(p20-22)、
  SendACKeys(p23-26)、GetCustomKeys(p27-28)、GetACRemoteState(p41-42)、
  GetRemoteFeature(p42-48)；
- 本地 Web 超级碗分册：GetRemoteList(p3-4)、SendKeys(p6-7)、GetCustomKeys(p7-8)、
  GetRemoteFeature(p13-16)（无 SendACKeys）；
- 实机脱敏帧形状：SL_P_IR_V2（me="0001"）+ xiaomi box + Systemax tv + gree full AC。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_SWING_MODE,
    ATTR_SWING_MODES,
    DOMAIN as CLIMATE_DOMAIN,
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    ATTR_TEMPERATURE,
    CONF_TYPE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot import async_remove_config_entry_device
from custom_components.lifesmart_iot.core.client import (
    LifeSmartLocalWebClient,
    LifeSmartOpenAPIClient,
    LifeSmartTCPClient,
)
from custom_components.lifesmart_iot.core.client_base import ClientCapability
from custom_components.lifesmart_iot.core.const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    CONN_TYPE_LOCAL_WEB,
    DEVICE_DATA_KEY,
    DEVICE_FULLCLS_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.core.helpers import refresh_signal
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from custom_components.lifesmart_iot.core.ir_remotes import (
    is_ir_transmitter,
    parse_ir_ac_ability,
    resolve_remote_transmitter_me,
)
from custom_components.lifesmart_iot.tests.utils.helpers import (
    attach_hub,
    create_mock_hub,
    patched_hub_setup,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
)

_HUB = "SYNTH_HUB_IR_0001"
_BOX_AI = "AI_IR_0001_1798556147"
_TV_AI = "AI_IR_0001_1754417874"
_AC_AI = "AI_IR_0001_1798556246"

_BOX_KEYS = [
    "HOME",
    "VOLUMEDOWN",
    "OK",
    "RIGHT",
    "LEFT",
    "VOLUMEUP",
    "POWER",
    "RETURN",
    "DOWN",
    "MENU",
    "UP",
    "SETUP",
]
_TV_KEYS = [
    "FORWARD",
    "MENU",
    "DOWN",
    "VOLUMEDOWN",
    "VOLUMEUP",
    "MUTE",
    "OK",
    "CYCLEWINDOWS",
    "BACKWARD",
    "STOP",
    "POWER",
    "PAUSE",
    "PLAY",
    "MODE",
    "UP",
    "0",
]
_GREE_TEMPS = "16,17,18,19,20,21,22,23,24,25,26,27,28,29,30"
_GREE_FULL_FEATURES = {
    "code_mode": "full",
    "frequency": 38000,
    "ability": [
        {
            "temperature": _GREE_TEMPS,
            "wind": "0,1,2,3",
            "mode": mode,
            "swing": "0,1,2,3,4",
        }
        for mode in range(5)
    ],
}
# 超级碗 PDF p44 大金部分模式示例（dry 无温度无摆风，fan_only 无温度无摆风）
_DAIKIN_PARTIAL_FEATURES = {
    "code_mode": "full",
    "frequency": 38000,
    "ability": [
        {
            "temperature": "18,19,20,21,22,23,24,25,26,27,28,29,30",
            "mode": 0,
            "wind": "0,1,2,3",
        },
        {
            "temperature": "18,19,20,21,22,23,24,25,26,27,28,29,30",
            "mode": 1,
            "wind": "0,1,2,3",
        },
        {"mode": 2, "wind": "0"},
        {"mode": 3, "wind": "0,1,2,3"},
        {
            "temperature": "18,19,20,21,22,23,24,25,26,27,28,29,30",
            "mode": 4,
            "wind": "0,1,2,3",
        },
    ],
}
_KEYS_AC_FEATURES = {
    "code_mode": "keys",
    "frequency": 37910,
    "keys": ["POWER", "COOL", "TEMPUP", "TEMPDOWN", "WIND_SPEED"],
}


def _ir_hub_device(
    agt: str = _HUB,
    me: str = "0001",
    devtype: str = "SL_P_IR",
    full_cls: str = "SL_P_IR_V2",
    stat: int = 1,
) -> dict:
    return {
        HUB_ID_KEY: agt,
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_FULLCLS_KEY: full_cls,
        DEVICE_NAME_KEY: "IR",
        "stat": stat,
        "ver": "0.0.0.0",
        DEVICE_DATA_KEY: {},
    }


def _real_shape_remote_list() -> dict:
    return {
        _BOX_AI: {
            "brand": "xiaomi",
            "idx": "004.irxs",
            "category": "box",
            "me": "0001",
            "name": "小米盒子遥控器",
            "ts": 1798556147,
        },
        _TV_AI: {
            "brand": "Systemax",
            "idx": "6871",
            "category": "tv",
            "me": "0001",
            "name": "Systemax电视遥控器",
            "ts": 1797852119,
        },
        _AC_AI: {
            "brand": "gree",
            "idx": "242.irxs",
            "category": "ac",
            "me": "0001",
            "name": "格力空调遥控器",
            "ts": 1798556246,
        },
    }


def _cloud_client(remote_list=None, features_by_ai=None, ac_state=None) -> MagicMock:
    client = MagicMock()
    client.supports_ir_ac_control = True
    supported = {
        ClientCapability.SCENE_LIST,
        ClientCapability.IR_REMOTE_LIST,
        ClientCapability.GET_AC_REMOTE_STATE,
    }
    client.supports = MagicMock(side_effect=lambda cap: cap in supported)
    client.async_get_scene_list = AsyncMock(return_value=[])
    client.async_get_ir_remote_list = AsyncMock(
        return_value=_real_shape_remote_list() if remote_list is None else remote_list
    )
    feature_map = (
        {
            _BOX_AI: {"keys": _BOX_KEYS},
            _TV_AI: {"keys": _TV_KEYS},
            _AC_AI: _GREE_FULL_FEATURES,
        }
        if features_by_ai is None
        else features_by_ai
    )

    async def _fetch_feature(category, brand="", idx="", agt="", ai=""):
        return feature_map.get(ai, {})

    client.get_ir_remote_feature_async = AsyncMock(side_effect=_fetch_feature)
    client.get_ir_custom_keys_async = AsyncMock(return_value={})
    client.async_get_ac_remote_state = AsyncMock(
        return_value={} if ac_state is None else ac_state
    )
    client.async_send_ir_key = AsyncMock(return_value=0)
    client.async_ir_control = AsyncMock(return_value=0)
    return client


async def _register_gateways(hub: LifeSmartHub) -> bool:
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


async def _setup_entry(
    hass: HomeAssistant,
    devices: list[dict],
    client,
    *,
    entry_id: str = "ir_auto_entry",
    options: dict | None = None,
    data: dict | None = None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=create_mock_config_data() if data is None else data,
        options=options or {},
        entry_id=entry_id,
    )
    entry.add_to_hass(hass)
    with (
        patched_hub_setup(devices, client),
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
            new=_register_gateways,
        ),
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload",
            return_value=True,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


class TestIRRemotePureHelpers:
    """core/ir_remotes.py 纯函数边界与协议兼容性。"""

    def test_client_ac_control_flag_and_local_only_feature_cap(self):
        assert LifeSmartOpenAPIClient.supports_ir_ac_control is True
        assert LifeSmartLocalWebClient.supports_ir_ac_control is False
        assert LifeSmartTCPClient.supports_ir_ac_control is False
        openapi = object.__new__(LifeSmartOpenAPIClient)
        assert openapi.supports(ClientCapability.GET_IR_REMOTE_FEATURE) is False

    @pytest.mark.parametrize(
        ("devtype", "expected"),
        [
            ("MSL_IRCTL", True),
            ("OD_WE_IRCTL", True),
            ("SL_SPOT", True),
            ("SL_SPOT_V1", True),
            ("SL_P_IR", True),
            ("SL_P_IR_V2", True),
            ("SL_LI_IR", True),
            ("SL_OL", False),
            ("", False),
            (None, False),
        ],
    )
    def test_is_ir_transmitter(self, devtype, expected):
        assert is_ir_transmitter({DEVICE_TYPE_KEY: devtype}) is expected

    def test_parse_ir_ac_ability_variants(self):
        full = parse_ir_ac_ability(_GREE_FULL_FEATURES)
        assert full is not None
        assert full.code_mode == "full"
        assert list(full.modes) == [0, 1, 2, 3, 4]
        assert full.all_temps == tuple(range(16, 31))
        assert full.all_winds == (0, 1, 2, 3)
        assert full.all_swings == (0, 1, 2, 3, 4)

        partial = parse_ir_ac_ability(_DAIKIN_PARTIAL_FEATURES)
        assert partial is not None
        assert partial.modes[2].temps == ()
        assert partial.all_swings == ()

        for code_mode in ("power_independent", "power_flip"):
            parsed = parse_ir_ac_ability(
                {**_GREE_FULL_FEATURES, "code_mode": code_mode}
            )
            assert parsed is not None
            assert parsed.code_mode == code_mode

        assert parse_ir_ac_ability(_KEYS_AC_FEATURES) is None
        assert parse_ir_ac_ability({"keys": ["POWER"]}) is None
        assert parse_ir_ac_ability({"code_mode": "unknown", "ability": []}) is None
        assert parse_ir_ac_ability({"code_mode": "full", "ability": []}) is None
        assert parse_ir_ac_ability("bad") is None

    def test_resolve_remote_transmitter_me_precedence(self):
        assert (
            resolve_remote_transmitter_me(
                "AI_IR_0002_1", {"me": "0001"}, ["0001", "0002"]
            )
            == "0001"
        )
        assert (
            resolve_remote_transmitter_me(
                "AI_IR_0001_1", {"me": "000a"}, ["000A", "000B"]
            )
            == "000A"
        )
        # m3：显式 me 不在本网关发射器列表时直接返回 None，不回退到其他发射器
        assert (
            resolve_remote_transmitter_me("AI_IR_0001_1", {"me": "ffff"}, ["0001"])
            is None
        )
        assert (
            resolve_remote_transmitter_me("AI_IR_000a_1", {}, ["000A", "000B"])
            == "000A"
        )
        assert resolve_remote_transmitter_me("CUSTOM_ID", {}, ["2718"]) == "2718"
        assert resolve_remote_transmitter_me("CUSTOM_ID", {}, ["2718", "2719"]) is None


class TestRealHubAutoDiscoveryAndIRClimate:
    """基于实机脱敏帧形状的自动发现与空调控制全链路。"""

    @pytest.mark.asyncio
    async def test_setup_discovers_real_shape_remotes_without_duplicate_fetch(
        self, hass: HomeAssistant
    ):
        client = _cloud_client()
        entry = await _setup_entry(hass, [_ir_hub_device()], client)

        assert Platform.REMOTE in entry.runtime_data.platforms
        assert Platform.CLIMATE in entry.runtime_data.platforms
        assert client.get_ir_remote_feature_async.await_count == 3

        ent_reg = er.async_get(hass)
        dev_reg = dr.async_get(hass)
        gw = dev_reg.async_get_device(identifiers={(DOMAIN, _HUB)})
        assert gw is not None

        box_eid = ent_reg.async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_HUB}_{_BOX_AI}"
        )
        tv_eid = ent_reg.async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_HUB}_{_TV_AI}"
        )
        ac_eid = ent_reg.async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        assert box_eid is not None
        assert tv_eid is not None
        assert ac_eid is not None

        box_state = hass.states.get(box_eid)
        tv_state = hass.states.get(tv_eid)
        assert box_state.attributes["available_keys"] == _BOX_KEYS
        assert box_state.attributes["ai"] == _BOX_AI
        assert tv_state.attributes["available_keys"] == _TV_KEYS
        assert tv_state.attributes["ai"] == _TV_AI

        ac_state = hass.states.get(ac_eid)
        assert ac_state.state == STATE_UNKNOWN
        assert ac_state.attributes[ATTR_HVAC_MODES] == [
            HVACMode.OFF,
            HVACMode.AUTO,
            HVACMode.COOL,
            HVACMode.DRY,
            HVACMode.FAN_ONLY,
            HVACMode.HEAT,
        ]
        assert ac_state.attributes["fan_modes"] == [
            FAN_AUTO,
            FAN_LOW,
            FAN_MEDIUM,
            FAN_HIGH,
        ]
        assert ac_state.attributes[ATTR_SWING_MODES] == [
            "auto",
            "position_1",
            "position_2",
            "position_3",
            "position_4",
        ]
        assert ac_state.attributes[ATTR_MIN_TEMP] == 16
        assert ac_state.attributes[ATTR_MAX_TEMP] == 30
        ac_device = dev_reg.async_get_device(
            identifiers={(DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}")}
        )
        assert ac_device.via_device_id == gw.id

    @pytest.mark.asyncio
    async def test_ir_climate_control_sequence_and_send_ac_keys_payload(
        self, hass: HomeAssistant
    ):
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _GREE_FULL_FEATURES},
            ac_state={},
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )

        # 初始状态 {} 下开机 -> 默认制冷 25℃ 自动风 自动摆风，不带 idx
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args == (
            "0001",
            {
                "agt": _HUB,
                "me": "0001",
                "category": "ac",
                "brand": "gree",
                "ai": _AC_AI,
                "key": "power",
                "power": 1,
                "mode": 1,
                "temp": 25,
                "wind": 0,
                "swing": 0,
            },
        )
        assert hass.states.get(ac_eid).state == HVACMode.COOL

        # 已开机切换模式 -> key="mode"
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_hvac_mode",
            {ATTR_ENTITY_ID: ac_eid, ATTR_HVAC_MODE: HVACMode.HEAT},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args[1]["key"] == "mode"
        assert client.async_ir_control.await_args.args[1]["mode"] == 4

        # 升温/降温 -> TEMP_UP / TEMP_DOWN
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_temperature",
            {ATTR_ENTITY_ID: ac_eid, ATTR_TEMPERATURE: 27},
            blocking=True,
        )
        up_payload = client.async_ir_control.await_args.args[1]
        assert up_payload["key"] == "temp"
        assert up_payload["keyDetail"] == "TEMP_UP"
        assert up_payload["temp"] == 27

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_temperature",
            {ATTR_ENTITY_ID: ac_eid, ATTR_TEMPERATURE: 23},
            blocking=True,
        )
        down_payload = client.async_ir_control.await_args.args[1]
        assert down_payload["key"] == "temp"
        assert down_payload["keyDetail"] == "TEMP_DOWN"
        assert down_payload["temp"] == 23

        # 风速与摆风
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_fan_mode",
            {ATTR_ENTITY_ID: ac_eid, ATTR_FAN_MODE: FAN_HIGH},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args[1]["key"] == "wind"
        assert client.async_ir_control.await_args.args[1]["wind"] == 3

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_swing_mode",
            {ATTR_ENTITY_ID: ac_eid, ATTR_SWING_MODE: "position_2"},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args[1]["key"] == "swing"
        assert client.async_ir_control.await_args.args[1]["swing"] == 2

        # 关机 -> 再开机恢复上次模式（heat=4）
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_off",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        off_payload = client.async_ir_control.await_args.args[1]
        assert off_payload["key"] == "power"
        assert off_payload["power"] == 0
        assert hass.states.get(ac_eid).state == HVACMode.OFF

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        restore_payload = client.async_ir_control.await_args.args[1]
        assert restore_payload["key"] == "power"
        assert restore_payload["power"] == 1
        assert restore_payload["mode"] == 4
        assert hass.states.get(ac_eid).state == HVACMode.HEAT

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code_mode", ["power_independent", "power_flip"])
    async def test_split_power_mode_avoids_duplicate_power_when_on(
        self, hass: HomeAssistant, code_mode: str
    ):
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: {**_GREE_FULL_FEATURES, "code_mode": code_mode}},
            ac_state={"power": 0, "mode": 1, "temp": 24, "wind": 1, "swing": 0},
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        assert hass.states.get(ac_eid).state == HVACMode.OFF

        # M2：power_flip 已关机时再关机不发命令；power_independent 仍发 power=0
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_off",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        if code_mode == "power_flip":
            client.async_ir_control.assert_not_awaited()
        else:
            assert client.async_ir_control.await_args.args[1]["power"] == 0
            client.async_ir_control.reset_mock()

        # M1：关机态不带 hvac_mode 调温仅缓存，不误开机
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_temperature",
            {ATTR_ENTITY_ID: ac_eid, ATTR_TEMPERATURE: 26},
            blocking=True,
        )
        client.async_ir_control.assert_not_awaited()
        assert hass.states.get(ac_eid).state == HVACMode.OFF
        assert hass.states.get(ac_eid).attributes["temperature"] == 26

        # 随后 turn_on() -> 发 key="power", power=1, temp=26
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        on_payload = client.async_ir_control.await_args.args[1]
        assert on_payload["key"] == "power"
        assert on_payload["power"] == 1
        assert on_payload["temp"] == 26

        # 已开机再调 turn_on -> 发 key="mode" 避免翻转关机
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args[1]["key"] == "mode"

        # 关机态显式带 hvac_mode=cool 调温 -> 发 key="power", power=1
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_off",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_temperature",
            {
                ATTR_ENTITY_ID: ac_eid,
                ATTR_HVAC_MODE: HVACMode.COOL,
                ATTR_TEMPERATURE: 24,
            },
            blocking=True,
        )
        explicit_on = client.async_ir_control.await_args.args[1]
        assert explicit_on["key"] == "power"
        assert explicit_on["power"] == 1
        assert explicit_on["temp"] == 24

    @pytest.mark.asyncio
    async def test_off_scene_reproduce_sequence_does_not_turn_on(
        self, hass: HomeAssistant
    ):
        """M1：模拟 HA 场景恢复「关机空调」的调用顺序，不发出误开机命令。"""
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _GREE_FULL_FEATURES},
            ac_state={"power": 1, "mode": 1, "temp": 26, "wind": 0, "swing": 0},
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_hvac_mode",
            {ATTR_ENTITY_ID: ac_eid, ATTR_HVAC_MODE: HVACMode.OFF},
            blocking=True,
        )
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_temperature",
            {ATTR_ENTITY_ID: ac_eid, ATTR_TEMPERATURE: 24},
            blocking=True,
        )
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_fan_mode",
            {ATTR_ENTITY_ID: ac_eid, ATTR_FAN_MODE: FAN_LOW},
            blocking=True,
        )
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_swing_mode",
            {ATTR_ENTITY_ID: ac_eid, ATTR_SWING_MODE: "position_1"},
            blocking=True,
        )

        assert client.async_ir_control.await_count == 1
        assert client.async_ir_control.await_args.args[1]["power"] == 0
        state = hass.states.get(ac_eid)
        assert state.state == HVACMode.OFF
        assert state.attributes["temperature"] == 24
        assert state.attributes[ATTR_FAN_MODE] == FAN_LOW
        assert state.attributes[ATTR_SWING_MODE] == "position_1"

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        on_payload = client.async_ir_control.await_args.args[1]
        assert on_payload["power"] == 1
        assert on_payload["temp"] == 24
        assert on_payload["wind"] == 1
        assert on_payload["swing"] == 1

    @pytest.mark.asyncio
    async def test_partial_mode_ability_hides_swing_and_rejects_dry_temp(
        self, hass: HomeAssistant
    ):
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _DAIKIN_PARTIAL_FEATURES},
            ac_state={"power": 1, "mode": 2, "wind": 0},
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        state = hass.states.get(ac_eid)
        assert state.state == HVACMode.DRY
        assert not (
            state.attributes[ATTR_SUPPORTED_FEATURES] & ClimateEntityFeature.SWING_MODE
        )
        assert state.attributes.get("temperature") is None

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                "set_temperature",
                {ATTR_ENTITY_ID: ac_eid, ATTR_TEMPERATURE: 24},
                blocking=True,
            )
        assert exc_info.value.translation_key == "command_not_supported"

        # m6：dry 模式仅支持 wind=0，HA 服务层与实体锁内校验均拒绝 high
        with pytest.raises(ServiceValidationError) as fan_exc:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                "set_fan_mode",
                {ATTR_ENTITY_ID: ac_eid, ATTR_FAN_MODE: FAN_HIGH},
                blocking=True,
            )
        assert fan_exc.value.translation_key == "not_valid_fan_mode"
        entity = hass.data["entity_components"][CLIMATE_DOMAIN].get_entity(ac_eid)
        with pytest.raises(ServiceValidationError) as direct_fan_exc:
            await entity.async_set_fan_mode(FAN_HIGH)
        assert direct_fan_exc.value.translation_key == "command_not_supported"
        client.async_ir_control.assert_not_awaited()

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_off",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        client.async_ir_control.reset_mock()
        with pytest.raises(ServiceValidationError) as off_fan_exc:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                "set_fan_mode",
                {ATTR_ENTITY_ID: ac_eid, ATTR_FAN_MODE: FAN_HIGH},
                blocking=True,
            )
        assert off_fan_exc.value.translation_key == "not_valid_fan_mode"
        with pytest.raises(ServiceValidationError) as direct_off_fan_exc:
            await entity.async_set_fan_mode(FAN_HIGH)
        assert direct_off_fan_exc.value.translation_key == "command_not_supported"
        client.async_ir_control.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_real_openapi_send_ac_keys_all_fields_and_uppercase_category(
        self, hass: HomeAssistant
    ):
        """M3 + m2 + n2：经真实 OpenAPI._async_ir_control 校验 6 必填字段与小写 ac。"""
        real_client = LifeSmartOpenAPIClient(
            hass, "cn2", "ak", "at", "ut", "uid"
        )
        real_client._async_call_api = AsyncMock(
            return_value={"code": 0, "message": "ok"}
        )
        remote_info = {**_real_shape_remote_list()[_AC_AI], "category": "AC"}
        real_client.async_get_scene_list = AsyncMock(return_value=[])
        real_client.async_get_ir_remote_list = AsyncMock(
            return_value={_AC_AI: remote_info}
        )
        real_client.get_ir_remote_feature_async = AsyncMock(
            return_value=_DAIKIN_PARTIAL_FEATURES
        )
        real_client.async_get_ac_remote_state = AsyncMock(return_value={})

        entry = await _setup_entry(
            hass, [_ir_hub_device()], real_client, entry_id="real_oapi_ac_entry"
        )
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )

        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        call = real_client._async_call_api.await_args
        assert call.args[0] == "SendACKeys"
        assert call.kwargs == {"api_path": "/irapi"}
        assert call.args[1] == {
            "agt": _HUB,
            "me": "0001",
            "category": "ac",
            "brand": "gree",
            "ai": _AC_AI,
            "key": "power",
            "power": 1,
            "mode": 1,
            "temp": 25,
            "wind": 0,
            "swing": 0,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("outcome", "translation_key", "expects_reauth"),
        [
            (LifeSmartAPIError("boom", code=10001), "api_error", False),
            (LifeSmartAuthError("expired", code=10005), "auth_error", True),
            (17, "command_failed", False),
        ],
    )
    async def test_command_failure_does_not_mutate_state(
        self, hass: HomeAssistant, outcome, translation_key, expects_reauth
    ):
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _GREE_FULL_FEATURES},
            ac_state={"power": 0, "mode": 1, "temp": 25, "wind": 1, "swing": 0},
        )
        if isinstance(outcome, int):
            client.async_ir_control.return_value = outcome
        else:
            client.async_ir_control.side_effect = outcome

        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                CLIMATE_DOMAIN,
                "set_hvac_mode",
                {ATTR_ENTITY_ID: ac_eid, ATTR_HVAC_MODE: HVACMode.COOL},
                blocking=True,
            )
        assert exc_info.value.translation_key == translation_key
        assert hass.states.get(ac_eid).state == HVACMode.OFF
        await hass.async_block_till_done()
        flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
        assert len(flows) == (1 if expects_reauth else 0)

    @pytest.mark.asyncio
    async def test_offline_transmitter_and_async_update(self, hass: HomeAssistant):
        device = _ir_hub_device(stat=1)
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _GREE_FULL_FEATURES},
            ac_state={},
        )
        entry = await _setup_entry(hass, [device], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        assert hass.states.get(ac_eid).state == STATE_UNKNOWN

        # 主动刷新从 GetACRemoteState 回填状态
        client.async_get_ac_remote_state.return_value = {
            "power": 1,
            "mode": 1,
            "temp": 22,
            "wind": 2,
            "swing": 1,
        }
        component = hass.data["entity_components"][CLIMATE_DOMAIN]
        entity = component.get_entity(ac_eid)
        await entity.async_update()
        entity.async_write_ha_state()
        assert hass.states.get(ac_eid).state == HVACMode.COOL
        assert hass.states.get(ac_eid).attributes["temperature"] == 22

        # 发射器离线 -> 刷新后实体变为 unavailable
        device["stat"] = 0
        async_dispatcher_send(hass, refresh_signal(entry.entry_id), False)
        await hass.async_block_till_done()
        assert hass.states.get(ac_eid).state == STATE_UNAVAILABLE

    @pytest.mark.asyncio
    async def test_async_update_serialized_with_command_lock(
        self, hass: HomeAssistant
    ):
        """m5：慢速旧 async_update 与命令并发时受 _command_lock 串行保护。"""
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _GREE_FULL_FEATURES},
            ac_state={"power": 0, "mode": 1, "temp": 25, "wind": 0, "swing": 0},
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        entity = hass.data["entity_components"][CLIMATE_DOMAIN].get_entity(ac_eid)

        started = asyncio.Event()
        release = asyncio.Event()

        async def _slow_stale_state(agt, ai):
            started.set()
            await release.wait()
            return {"power": 0, "mode": 1, "temp": 25, "wind": 0, "swing": 0}

        client.async_get_ac_remote_state.side_effect = _slow_stale_state
        update_task = asyncio.create_task(entity.async_update())
        await started.wait()

        # 命令必须等旧刷新释放锁后才执行并覆盖为最终状态 cool
        cmd_task = asyncio.create_task(entity.async_set_hvac_mode(HVACMode.COOL))
        await asyncio.sleep(0)
        assert client.async_ir_control.await_count == 0

        release.set()
        await asyncio.gather(update_task, cmd_task)
        assert hass.states.get(ac_eid).state == HVACMode.COOL

    @pytest.mark.asyncio
    async def test_discovery_ac_state_failure_retries_on_added(
        self, hass: HomeAssistant
    ):
        """m7：发现阶段 GetACRemoteState 失败时不写入 _ac_state，挂载时补查一次。"""
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _GREE_FULL_FEATURES},
        )
        client.async_get_ac_remote_state.side_effect = [
            LifeSmartAPIError("transient", code=10001),
            {"power": 1, "mode": 4, "temp": 23, "wind": 2, "swing": 0},
        ]
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        assert client.async_get_ac_remote_state.await_count == 2
        assert hass.states.get(ac_eid).state == HVACMode.HEAT
        assert hass.states.get(ac_eid).attributes["temperature"] == 23


class TestDiscoveryModesDeduplicationAndResilience:
    """keys 空调、custom 遥控器、本地 Web、去重、排除项、故障降级与设备删除。"""

    @pytest.mark.asyncio
    async def test_keys_ac_and_custom_remote_fallback(self, hass: HomeAssistant):
        custom_ai = "AI_IR_0001_9999999"
        client = _cloud_client(
            remote_list={
                _AC_AI: _real_shape_remote_list()[_AC_AI],
                custom_ai: {
                    "brand": "custom",
                    "category": "custom",
                    "me": "0001",
                    "name": "自定义遥控器",
                },
            },
            features_by_ai={_AC_AI: _KEYS_AC_FEATURES, custom_ai: {}},
        )
        client.get_ir_custom_keys_async = AsyncMock(
            return_value={"电源": "CS_1", "灯光": "CS_2"}
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)

        assert Platform.CLIMATE not in entry.runtime_data.platforms
        ent_reg = er.async_get(hass)
        ac_eid = ent_reg.async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_HUB}_{_AC_AI}"
        )
        custom_eid = ent_reg.async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_HUB}_{custom_ai}"
        )
        assert ac_eid is not None
        assert custom_eid is not None
        assert hass.states.get(custom_eid).attributes["available_keys"] == [
            "CS_1",
            "CS_2",
        ]

        await hass.services.async_call(
            REMOTE_DOMAIN,
            "send_command",
            {ATTR_ENTITY_ID: ac_eid, "command": ["power", "temp_up"]},
            blocking=True,
        )
        client.async_send_ir_key.assert_awaited_once_with(
            agt=_HUB,
            me="0001",
            category="ac",
            brand="gree",
            keys=["POWER", "TEMPUP"],
            ai=_AC_AI,
        )

    @pytest.mark.asyncio
    async def test_local_web_discovers_tv_skips_stateful_ac_and_deduplicates(
        self, hass: HomeAssistant
    ):
        local_caps = {
            ClientCapability.IR_REMOTE_LIST,
            ClientCapability.GET_IR_REMOTE_FEATURE,
            ClientCapability.GET_CUSTOM_IR_KEYS,
        }
        client = SimpleNamespace(
            supports_ir_ac_control=False,
            supports=lambda cap: cap in local_caps,
            async_get_ir_remote_list=AsyncMock(
                return_value={
                    _BOX_AI: _real_shape_remote_list()[_BOX_AI],
                    _TV_AI: _real_shape_remote_list()[_TV_AI],
                    _AC_AI: _real_shape_remote_list()[_AC_AI],
                }
            ),
            async_get_ir_remote_feature=AsyncMock(
                side_effect=lambda agt, cat, ai: (
                    _GREE_FULL_FEATURES
                    if ai == _AC_AI
                    else {"keys": _BOX_KEYS if ai == _BOX_AI else _TV_KEYS}
                )
            ),
            async_send_ir_key=AsyncMock(return_value=0),
        )
        entry = await _setup_entry(
            hass,
            [_ir_hub_device()],
            client,
            entry_id="local_web_ir_entry",
            data={**create_mock_config_data(), CONF_TYPE: CONN_TYPE_LOCAL_WEB},
            options={
                "remotes": {
                    _TV_AI: {
                        "name": "手动电视覆盖名",
                        "hub_id": _HUB,
                        "device_id": "0001",
                        "category": "tv",
                        "brand": "Systemax",
                        "ai": _TV_AI,
                    }
                }
            },
        )
        assert Platform.CLIMATE not in entry.runtime_data.platforms
        ent_reg = er.async_get(hass)
        remotes = {
            e.unique_id: e.entity_id
            for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
            if e.domain == REMOTE_DOMAIN
        }
        assert set(remotes) == {
            f"{entry.entry_id}_remote_{_BOX_AI}",
            f"{entry.entry_id}_remote_{_TV_AI}",
        }
        assert (
            hass.states.get(remotes[f"{entry.entry_id}_remote_{_TV_AI}"]).name
            == "手动电视覆盖名"
        )
        assert (
            hass.states.get(
                remotes[f"{entry.entry_id}_remote_{_BOX_AI}"]
            ).attributes["available_keys"]
            == _BOX_KEYS
        )

    @pytest.mark.asyncio
    async def test_exclusions_no_transmitter_and_list_failure_resilience(
        self, hass: HomeAssistant, caplog
    ):
        # 1. 无红外发射器的中枢不调用 GetRemoteList
        plain_client = _cloud_client()
        await _setup_entry(
            hass,
            create_gen2_devices(["SL_OL"]),
            plain_client,
            entry_id="no_ir_entry",
        )
        plain_client.async_get_ir_remote_list.assert_not_awaited()

        # 2. exclude_items 排除 ai / exclude_hubs 排除中枢
        excl_client = _cloud_client()
        excl_entry = await _setup_entry(
            hass,
            [_ir_hub_device()],
            excl_client,
            entry_id="excl_ir_entry",
            options={CONF_EXCLUDE_ITEMS: _AC_AI},
        )
        assert Platform.CLIMATE not in excl_entry.runtime_data.platforms
        assert Platform.REMOTE in excl_entry.runtime_data.platforms

        hub_excl_client = _cloud_client()
        await _setup_entry(
            hass,
            [_ir_hub_device()],
            hub_excl_client,
            entry_id="excl_hub_entry",
            options={CONF_EXCLUDE_AGTS: _HUB},
        )
        hub_excl_client.async_get_ir_remote_list.assert_not_awaited()

        # 3. GetRemoteList 失败只记 warning，不阻断加载且标记 discovery 不完整
        err_client = _cloud_client()
        err_client.async_get_ir_remote_list.side_effect = LifeSmartAPIError(
            "gateway offline", code=10001
        )
        caplog.clear()
        err_entry = await _setup_entry(
            hass,
            [_ir_hub_device()],
            err_client,
            entry_id="err_ir_entry",
        )
        assert err_entry.state is ConfigEntryState.LOADED
        assert err_entry.runtime_data.ir_discovery_complete is False
        warnings = [
            r
            for r in caplog.records
            if r.name.startswith("custom_components.lifesmart_iot")
            and r.levelname == "WARNING"
        ]
        assert any("获取中枢" in r.message for r in warnings)

    @pytest.mark.asyncio
    async def test_remove_auto_discovered_devices_respects_completeness(
        self, hass: HomeAssistant
    ):
        entry = MockConfigEntry(domain=DOMAIN, entry_id="rm_ir_entry")
        entry.add_to_hass(hass)
        hub = create_mock_hub([_ir_hub_device()], _cloud_client())
        attach_hub(hass, hub, entry)

        dev_reg = dr.async_get(hass)
        active_remote_dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_remote_{_TV_AI}")},
        )
        gone_remote_dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_remote_GONE_AI")},
        )
        active_climate_dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}")},
        )
        gone_climate_dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_ir_climate_GONE_AC")},
        )

        discovered = (
            {"entity_platform": "remote", "remote_id": _TV_AI},
            {"entity_platform": "climate", "remote_id": _AC_AI},
        )
        type(hub).discovered_ir_remotes = PropertyMock(return_value=discovered)
        type(hub).ir_discovery_complete = PropertyMock(return_value=True)

        assert not await async_remove_config_entry_device(
            hass, entry, active_remote_dev
        )
        assert await async_remove_config_entry_device(hass, entry, gone_remote_dev)
        assert not await async_remove_config_entry_device(
            hass, entry, active_climate_dev
        )
        assert await async_remove_config_entry_device(hass, entry, gone_climate_dev)

        type(hub).ir_discovery_complete = PropertyMock(return_value=False)
        assert not await async_remove_config_entry_device(hass, entry, gone_remote_dev)
        assert not await async_remove_config_entry_device(hass, entry, gone_climate_dev)

    @pytest.mark.asyncio
    async def test_multi_hub_same_ai_no_unique_id_collision(
        self, hass: HomeAssistant
    ):
        """m4：同条目两个中枢存在相同 ai 时，云端 unique_id 含 agt 不冲突。"""
        hub2 = "SYNTH_HUB_IR_0002"
        client = _cloud_client(
            remote_list={_TV_AI: _real_shape_remote_list()[_TV_AI]},
            features_by_ai={_TV_AI: {"keys": _TV_KEYS}},
        )
        entry = await _setup_entry(
            hass,
            [_ir_hub_device(_HUB, "0001"), _ir_hub_device(hub2, "0001")],
            client,
            entry_id="multi_hub_ir_entry",
        )
        ent_reg = er.async_get(hass)
        remotes = {
            e.unique_id
            for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
            if e.domain == REMOTE_DOMAIN
        }
        assert remotes == {
            f"{entry.entry_id}_remote_{_HUB}_{_TV_AI}",
            f"{entry.entry_id}_remote_{hub2}_{_TV_AI}",
        }

    @pytest.mark.asyncio
    async def test_feature_failure_blocks_delete_and_retry_recovers(
        self, hass: HomeAssistant
    ):
        """M4：GetRemoteFeature 失败置不完整并后台退避重试，恢复后触发重载。"""
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
        )
        client.get_ir_remote_feature_async.side_effect = [
            LifeSmartAPIError("feature timeout", code=10001),
            _GREE_FULL_FEATURES,
        ]
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id="ir_retry_entry",
        )
        entry.add_to_hass(hass)
        hub = LifeSmartHub(hass, entry)
        hub.devices = [_ir_hub_device()]
        hub.client = client
        entry.runtime_data = hub
        entry.mock_state(hass, ConfigEntryState.LOADED)

        await hub.async_discover_ir_remotes()
        assert hub.ir_discovery_complete is False
        assert hub.discovered_ir_remotes == ()

        ac_dev = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}")},
        )
        assert not await async_remove_config_entry_device(hass, entry, ac_dev)

        with (
            patch(
                "custom_components.lifesmart_iot.core.hub.asyncio.sleep",
                new=AsyncMock(),
            ),
            patch.object(hass.config_entries, "async_schedule_reload") as reload_mock,
        ):
            await hub._async_retry_ir_discovery()

        assert hub.ir_discovery_complete is True
        assert len(hub.discovered_ir_remotes) == 1
        reload_mock.assert_called_once_with(entry.entry_id)

        # 验证 schedule_ir_discovery_retry 启动的任务在真实 async_unload 中被干净取消
        hub._ir_discovery_complete = False
        hub._reload_scheduled = False
        hub.schedule_ir_discovery_retry()
        assert hub._ir_retry_task is not None
        await hub.async_unload()
        assert hub._ir_retry_task is None

    @pytest.mark.asyncio
    async def test_manual_ai_ac_remote_refuses_state_and_resolves_keys(
        self, hass: HomeAssistant
    ):
        """m10：options['remotes'] 手动配置带 ai 的空调按特性区分状态型与按键型。"""
        state_client = _cloud_client(features_by_ai={_AC_AI: _GREE_FULL_FEATURES})
        state_entry = await _setup_entry(
            hass,
            [],
            state_client,
            entry_id="manual_ai_state_ac",
            options={
                "remotes": {
                    "manual_ac": {
                        "name": "手动状态空调",
                        "hub_id": _HUB,
                        "device_id": "0001",
                        "category": "AC",
                        "brand": "gree",
                        "ai": _AC_AI,
                    }
                }
            },
        )
        state_eid = er.async_get(hass).async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{state_entry.entry_id}_remote_manual_ac"
        )
        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                REMOTE_DOMAIN,
                "send_command",
                {ATTR_ENTITY_ID: state_eid, "command": ["power"]},
                blocking=True,
            )
        assert exc_info.value.translation_key == "ac_state_unknown"
        state_client.async_send_ir_key.assert_not_awaited()

        keys_client = _cloud_client(features_by_ai={_AC_AI: _KEYS_AC_FEATURES})
        keys_entry = await _setup_entry(
            hass,
            [],
            keys_client,
            entry_id="manual_ai_keys_ac",
            options={
                "remotes": {
                    "manual_keys_ac": {
                        "name": "手动按键空调",
                        "hub_id": _HUB,
                        "device_id": "0001",
                        "category": "AC",
                        "brand": "gree",
                        "ai": _AC_AI,
                    }
                }
            },
        )
        keys_eid = er.async_get(hass).async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{keys_entry.entry_id}_remote_manual_keys_ac"
        )
        assert hass.states.get(keys_eid).attributes["raw_keys"] == _KEYS_AC_FEATURES[
            "keys"
        ]
        await hass.services.async_call(
            REMOTE_DOMAIN,
            "send_command",
            {ATTR_ENTITY_ID: keys_eid, "command": ["power", "temp_down"]},
            blocking=True,
        )
        keys_client.async_send_ir_key.assert_awaited_once_with(
            agt=_HUB,
            me="0001",
            category="AC",
            brand="gree",
            keys=["POWER", "TEMPDOWN"],
            ai=_AC_AI,
        )

    @pytest.mark.asyncio
    async def test_retry_shrink_does_not_reload_or_drop_healthy_remotes(
        self, hass: HomeAssistant
    ):
        """R1：重试中健康中枢瞬态失败导致结果变少时，不覆盖也不重载。"""
        hub2 = "SYNTH_HUB_IR_0002"
        list_calls = {_HUB: 0, hub2: 0}
        feat_calls = {_HUB: 0, hub2: 0}

        async def _get_list(agt: str):
            list_calls[agt] += 1
            if agt == _HUB:
                # 初始正常；第 1 轮重试列表失败；第 2、3 轮恢复正常
                if list_calls[agt] == 2:
                    raise LifeSmartAPIError("h1 list blip", code=10001)
                return {
                    _TV_AI: _real_shape_remote_list()[_TV_AI],
                    _AC_AI: _real_shape_remote_list()[_AC_AI],
                }
            # hub2 初始与前 2 轮重试失败，第 3 轮重试恢复
            if list_calls[agt] < 4:
                raise LifeSmartAPIError("h2 offline", code=10001)
            return {_BOX_AI: _real_shape_remote_list()[_BOX_AI]}

        async def _get_feat(category, brand="", idx="", agt="", ai=""):
            feat_calls[agt] += 1
            if agt == _HUB and ai == _AC_AI and feat_calls[agt] == 4:
                raise LifeSmartAPIError("h1 ac feat blip", code=10001)
            if ai == _AC_AI:
                return _GREE_FULL_FEATURES
            return {"keys": _TV_KEYS if ai == _TV_AI else _BOX_KEYS}

        client = _cloud_client()
        client.async_get_ir_remote_list = AsyncMock(side_effect=_get_list)
        client.get_ir_remote_feature_async = AsyncMock(side_effect=_get_feat)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id="ir_r1_shrink_entry",
        )
        entry.add_to_hass(hass)
        hub = LifeSmartHub(hass, entry)
        hub.devices = [_ir_hub_device(_HUB, "0001"), _ir_hub_device(hub2, "0001")]
        hub.client = client
        entry.runtime_data = hub
        entry.mock_state(hass, ConfigEntryState.LOADED)

        await hub.async_discover_ir_remotes()
        assert hub.ir_discovery_complete is False
        initial_ids = {item["remote_id"] for item in hub.discovered_ir_remotes}
        assert initial_ids == {f"{_HUB}_{_TV_AI}", f"{_HUB}_{_AC_AI}"}

        with (
            patch(
                "custom_components.lifesmart_iot.core.hub.asyncio.sleep",
                new=AsyncMock(),
            ),
            patch.object(hass.config_entries, "async_schedule_reload") as reload_mock,
        ):
            await hub._async_retry_ir_discovery()

        assert hub.ir_discovery_complete is True
        assert {item["remote_id"] for item in hub.discovered_ir_remotes} == {
            f"{_HUB}_{_TV_AI}",
            f"{_HUB}_{_AC_AI}",
            f"{hub2}_{_BOX_AI}",
        }
        reload_mock.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    async def test_retry_partial_recovery_merges_added_without_dropping_healthy(
        self, hass: HomeAssistant
    ):
        """R1b：部分中枢恢复且仍有中枢失败时，仅合并新增项并保留健康中枢。"""
        hub2 = "SYNTH_HUB_IR_0002"
        hub3 = "SYNTH_HUB_IR_0003"
        calls = {_HUB: 0, hub2: 0, hub3: 0}

        async def _get_list(agt: str):
            calls[agt] += 1
            if agt == _HUB:
                # 初始健康；重试时瞬态失败
                if calls[agt] == 1:
                    return {_TV_AI: _real_shape_remote_list()[_TV_AI]}
                raise LifeSmartAPIError("h1 blip", code=10001)
            if agt == hub2:
                if calls[agt] == 1:
                    raise LifeSmartAPIError("h2 down", code=10001)
                return {_BOX_AI: _real_shape_remote_list()[_BOX_AI]}
            raise LifeSmartAPIError("h3 still down", code=10001)

        client = _cloud_client(
            features_by_ai={_TV_AI: {"keys": _TV_KEYS}, _BOX_AI: {"keys": _BOX_KEYS}}
        )
        client.async_get_ir_remote_list = AsyncMock(side_effect=_get_list)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id="ir_r1_merge_entry",
        )
        entry.add_to_hass(hass)
        hub = LifeSmartHub(hass, entry)
        hub.devices = [
            _ir_hub_device(_HUB, "0001"),
            _ir_hub_device(hub2, "0001"),
            _ir_hub_device(hub3, "0001"),
        ]
        hub.client = client
        entry.runtime_data = hub
        entry.mock_state(hass, ConfigEntryState.LOADED)

        await hub.async_discover_ir_remotes()
        assert hub.ir_discovery_complete is False
        assert {item["remote_id"] for item in hub.discovered_ir_remotes} == {
            f"{_HUB}_{_TV_AI}"
        }

        with (
            patch(
                "custom_components.lifesmart_iot.core.hub.asyncio.sleep",
                new=AsyncMock(),
            ),
            patch.object(hass.config_entries, "async_schedule_reload") as reload_mock,
        ):
            await hub._async_retry_ir_discovery()

        assert hub.ir_discovery_complete is False
        assert {item["remote_id"] for item in hub.discovered_ir_remotes} == {
            f"{_HUB}_{_TV_AI}",
            f"{hub2}_{_BOX_AI}",
        }
        reload_mock.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    async def test_off_after_dry_mode_hides_unsupported_temp_and_fan(
        self, hass: HomeAssistant
    ):
        """R2：上次为 dry（无温度且仅支持 auto 风速）关机后隐藏不支持属性。"""
        client = _cloud_client(
            remote_list={_AC_AI: _real_shape_remote_list()[_AC_AI]},
            features_by_ai={_AC_AI: _DAIKIN_PARTIAL_FEATURES},
            ac_state={"power": 0, "mode": 2, "temp": 25, "wind": 3},
        )
        entry = await _setup_entry(hass, [_ir_hub_device()], client)
        ac_eid = er.async_get(hass).async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_HUB}_{_AC_AI}"
        )
        state = hass.states.get(ac_eid)
        assert state.state == HVACMode.OFF
        assert state.attributes.get("temperature") is None
        assert state.attributes.get(ATTR_FAN_MODE) is None

    @pytest.mark.asyncio
    async def test_retry_scheduled_from_setup_and_periodic_refresh(
        self, hass: HomeAssistant
    ):
        """R6：覆盖 __init__.py（含空平台）与 _async_periodic_refresh 两处调度入口。"""
        client = _cloud_client()
        client.async_get_ir_remote_list = AsyncMock(
            side_effect=LifeSmartAPIError("offline", code=10001)
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id="ir_r6_schedule_entry",
        )
        entry.add_to_hass(hass)
        with (
            patched_hub_setup([_ir_hub_device()], client),
            patch(
                "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                new=_register_gateways,
            ),
            patch(
                "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload",
                return_value=True,
            ),
            patch(
                "custom_components.lifesmart_iot.core.hub.LifeSmartHub"
                ".schedule_ir_discovery_retry"
            ) as schedule_mock,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            assert schedule_mock.call_count == 1

            hub = entry.runtime_data
            hub.client = client
            client.async_get_all_devices = AsyncMock(return_value=[_ir_hub_device()])
            assert await hub._async_periodic_refresh() is True
            assert schedule_mock.call_count == 2
