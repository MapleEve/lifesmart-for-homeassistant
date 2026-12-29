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
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart import async_remove_config_entry_device
from custom_components.lifesmart.core.client import (
    LifeSmartLocalWebClient,
    LifeSmartOpenAPIClient,
    LifeSmartTCPClient,
)
from custom_components.lifesmart.core.client_base import ClientCapability
from custom_components.lifesmart.core.const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    DEVICE_DATA_KEY,
    DEVICE_FULLCLS_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import refresh_signal
from custom_components.lifesmart.core.hub import LifeSmartHub
from custom_components.lifesmart.core.ir_remotes import (
    is_ir_transmitter,
    parse_ir_ac_ability,
    resolve_remote_transmitter_me,
)
from custom_components.lifesmart.tests.utils.helpers import (
    attach_hub,
    create_mock_hub,
    patched_hub_setup,
)
from custom_components.lifesmart.tests.utils.typed_factories import (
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
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=create_mock_config_data(),
        options=options or {},
        entry_id=entry_id,
    )
    entry.add_to_hass(hass)
    with (
        patched_hub_setup(devices, client),
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub.async_setup",
            new=_register_gateways,
        ),
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub.async_unload",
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
                "AI_IR_other_1", {"me": "explicit"}, ["0001", "0002"]
            )
            == "explicit"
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
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_BOX_AI}"
        )
        tv_eid = ent_reg.async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_TV_AI}"
        )
        ac_eid = ent_reg.async_get_entity_id(
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}"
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
            identifiers={(DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}")}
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
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}"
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
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}"
        )
        assert hass.states.get(ac_eid).state == HVACMode.OFF

        # 关机状态调温 -> power_independent/power_flip 需发 key="power"
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_temperature",
            {ATTR_ENTITY_ID: ac_eid, ATTR_TEMPERATURE: 26},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args[1]["key"] == "power"
        assert client.async_ir_control.await_args.args[1]["power"] == 1

        # 已开机再调 turn_on -> 发 key="mode" 避免翻转关机
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "turn_on",
            {ATTR_ENTITY_ID: ac_eid},
            blocking=True,
        )
        assert client.async_ir_control.await_args.args[1]["key"] == "mode"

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
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}"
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
        client.async_ir_control.assert_not_awaited()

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
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}"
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
            CLIMATE_DOMAIN, DOMAIN, f"{entry.entry_id}_ir_climate_{_AC_AI}"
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
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{_AC_AI}"
        )
        custom_eid = ent_reg.async_get_entity_id(
            REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{custom_ai}"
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
            if r.name.startswith("custom_components.lifesmart")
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
