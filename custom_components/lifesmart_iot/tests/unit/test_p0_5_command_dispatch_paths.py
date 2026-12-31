"""P0-5 focused command-dispatch write-path closure tests.

Synthetic helpers in this module are explicitly PURE UNIT branch fixtures.
Their fake devtypes and command metadata validate dispatch/control-flow
semantics only and must not be cited as release-positive device metadata
evidence.  Tests using create_gen2_devices() remain the release metadata
boundaries.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.button import (
    LifeSmartButton,
    build_button_description,
)
from custom_components.lifesmart_iot.core.command_dispatch import (
    _raise_for_command,
    async_run_command,
    async_run_query,
)
from custom_components.lifesmart_iot.core.client_base import LifeSmartClientBase
from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.light import (
    LifeSmartBrightnessLight,
    LifeSmartDualIORGBWLight,
    build_light_description,
)
from custom_components.lifesmart_iot.number import (
    LifeSmartNumber,
    build_number_description,
)
from custom_components.lifesmart_iot.siren import (
    LifeSmartSiren,
    build_siren_description,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.switch import (
    LifeSmartSwitch,
    build_switch_description,
)
from custom_components.lifesmart_iot.core.config.effect_mappings import DYN_EFFECT_MAP
from custom_components.lifesmart_iot.tests.utils.helpers import (
    attach_hub,
    create_mock_hub,
    resolve_test_io_command,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
)


@pytest.mark.asyncio
async def test_sl_p_sw_button_p1_press_uses_resolved_command_metadata(hass):
    """SL_P_SW button P1 press must dispatch device_specs/resolver command metadata."""
    device = create_gen2_devices(["SL_P_SW"])[0]
    client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    resolver = get_device_resolver()
    config = resolver.resolve_device_config(device).device_config
    io_config = (resolver.get_platform_config(device, "button") or {}).get("P1")
    button = LifeSmartButton(
        entry, device, config.model, build_button_description("P1", io_config)
    )
    button.hass = hass
    button.entity_id = "button.p0_5_sl_p_sw_p1"

    await button.async_press()

    expected = resolve_test_io_command(device, "button", "P1", "press")
    client.async_send_single_command.assert_awaited_once_with(
        device["agt"],
        device["me"],
        expected.idx,
        expected.command_type,
        expected.val,
    )


def _build_p1_switch(hass, device, client) -> LifeSmartSwitch:
    """按真实 SL_P_SW 配置经新签名构造 P1 开关实体。"""
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    resolver = get_device_resolver()
    config = resolver.resolve_device_config(device).device_config
    io_config = (resolver.get_platform_config(device, "switch") or {}).get("P1")
    switch = LifeSmartSwitch(
        entry, device, config.model, build_switch_description("P1", io_config)
    )
    switch.hass = hass
    switch.entity_id = "switch.p0_5_sl_p_sw_p1"
    switch.async_write_ha_state = MagicMock()
    return switch


@pytest.mark.asyncio
async def test_sl_p_sw_switch_turn_on_uses_commands_not_light_switch_helper(hass):
    """Switch writes must consume Gen2 commands and not legacy light helper calls."""
    device = create_gen2_devices(["SL_P_SW"])[0]
    client = SimpleNamespace(
        async_send_single_command=AsyncMock(return_value=0),
        turn_on_light_switch_async=AsyncMock(
            side_effect=AssertionError("legacy helper used")
        ),
        turn_off_light_switch_async=AsyncMock(
            side_effect=AssertionError("legacy helper used")
        ),
    )
    switch = _build_p1_switch(hass, device, client)

    await switch.async_turn_on()

    expected = resolve_test_io_command(device, "switch", "P1", "on")
    client.async_send_single_command.assert_awaited_once_with(
        device["agt"],
        device["me"],
        expected.idx,
        expected.command_type,
        expected.val,
    )
    client.turn_on_light_switch_async.assert_not_awaited()
    client.turn_off_light_switch_async.assert_not_awaited()
    assert switch.is_on is True


@pytest.mark.asyncio
async def test_switch_nonzero_result_raises_command_failed_contract_error(hass):
    """PURE UNIT command-dispatch contract: non-zero result raises command_failed."""
    device = _command_device("P0_5_RESULT_CONTRACT")
    client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=17))
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    io_config = {
        "processor_type": "type_bit_0_switch",
        "commands": {"on": {"idx": "RESULT_META", "type": 802, "val": 1}},
    }
    switch = LifeSmartSwitch(
        entry,
        device,
        "P0_5_RESULT_CONTRACT",
        build_switch_description("P1", io_config),
    )
    switch.hass = hass
    switch.entity_id = "switch.p0_5_result_contract"
    switch.async_write_ha_state = MagicMock()

    with pytest.raises(HomeAssistantError) as exc_info:
        await switch.async_turn_on()

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_failed"
    assert exc_info.value.translation_placeholders == {"code": "17"}
    client.async_send_single_command.assert_awaited_once_with(
        "hub-p0-5", "device-p0-5", "RESULT_META", 802, 1
    )


@pytest.mark.asyncio
async def test_sl_p_sw_real_device_specs_switch_p1_command_dispatch_success(hass):
    """Real DEVICE_SPECS_DATA boundary: SL_P_SW switch.P1 on dispatch succeeds."""
    device = create_gen2_devices(["SL_P_SW"])[0]
    client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
    switch = _build_p1_switch(hass, device, client)

    await switch.async_turn_on()

    expected = resolve_test_io_command(device, "switch", "P1", "on")
    client.async_send_single_command.assert_awaited_once_with(
        device["agt"], device["me"], expected.idx, expected.command_type, expected.val
    )


@pytest.mark.asyncio
async def test_sl_p_sw_switch_nonzero_dispatch_result_does_not_mark_on(hass):
    """Caller boundary: failed control error propagates and does not mark local success."""
    device = create_gen2_devices(["SL_P_SW"])[0]
    device["data"]["P1"]["type"] = 0
    client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=23))
    switch = _build_p1_switch(hass, device, client)

    with pytest.raises(HomeAssistantError) as exc_info:
        await switch.async_turn_on()

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_failed"
    assert exc_info.value.translation_placeholders == {"code": "23"}

    expected = resolve_test_io_command(device, "switch", "P1", "on")
    client.async_send_single_command.assert_awaited_once_with(
        device["agt"], device["me"], expected.idx, expected.command_type, expected.val
    )
    assert switch.is_on is False


def _command_device(devtype: str = "P0_5_DEV") -> dict:
    """PURE UNIT/SYNTHETIC command device; not release-positive metadata evidence."""
    return {
        "agt": "hub-p0-5",
        "me": "device-p0-5",
        "devtype": devtype,
        "name": "P0-5 Device",
        "data": {"P1": {"type": 0, "val": 1, "name": "P1"}},
    }


def _patch_platform_resolver(
    monkeypatch, module_path: str, platform_config: dict
) -> MagicMock:
    resolver = MagicMock()
    resolver.get_platform_config.return_value = platform_config
    monkeypatch.setattr(
        f"{module_path}.get_device_resolver",
        lambda: resolver,
    )
    monkeypatch.setattr(
        "custom_components.lifesmart_iot.core.resolver.get_device_resolver",
        lambda: resolver,
    )
    return resolver


def _client_base_with_send_spy(monkeypatch) -> LifeSmartClientBase:
    monkeypatch.setattr(LifeSmartClientBase, "__abstractmethods__", frozenset())
    client = LifeSmartClientBase()
    client._async_send_single_command = AsyncMock(return_value=0)
    return client


@pytest.mark.asyncio
async def test_synthetic_siren_boundary_turn_off_uses_resolved_command_metadata(hass):
    """PURE UNIT/SYNTHETIC boundary; not release-positive metadata evidence."""
    device = _command_device("P0_5_SIREN")
    client = SimpleNamespace(
        async_send_single_command=AsyncMock(return_value=0),
        async_send_command=AsyncMock(
            side_effect=AssertionError("legacy siren send used")
        ),
    )
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    io_config = {
        "processor_type": "type_bit_0_switch",
        "commands": {"off": {"idx": "SIREN_META", "type": 903, "val": 99}},
    }
    siren = LifeSmartSiren(
        entry, device, "P0_5_SIREN", build_siren_description("P1", io_config)
    )
    siren.hass = hass
    siren.entity_id = "siren.p0_5"
    siren.async_write_ha_state = MagicMock()

    await siren.async_turn_off()

    client.async_send_single_command.assert_awaited_once_with(
        "hub-p0-5", "device-p0-5", "SIREN_META", 903, 99
    )
    client.async_send_command.assert_not_awaited()
    assert siren.is_on is False


@pytest.mark.asyncio
async def test_cover_open_close_position_use_resolved_command_metadata(monkeypatch):
    """Cover client helpers must consume resolved commands metadata, not defaults."""
    import custom_components.lifesmart_iot.core.client_base as client_base_module

    device = _command_device("P0_5_COVER")
    client = _client_base_with_send_spy(monkeypatch)
    resolver = _patch_platform_resolver(
        monkeypatch,
        "custom_components.lifesmart_iot.core.client_base",
        {
            "P1": {
                "description": "cover control",
                "data_type": "position_control",
                "commands": {
                    "open": {"type": 911, "val": 44},
                    "close": {"type": 912, "val": 45},
                    "set_position": {"type": 913},
                },
            }
        },
    )
    monkeypatch.setattr(client_base_module, "is_cover", lambda device: True)

    await client.open_cover_async(device["agt"], device["me"], device)
    await client.close_cover_async(device["agt"], device["me"], device)
    await client.set_cover_position_async(device["agt"], device["me"], 37, device)

    assert resolver.get_platform_config.call_args_list == [
        call(device, "cover"),
        call(device, "cover"),
        call(device, "cover"),
    ]
    assert client._async_send_single_command.await_args_list == [
        call("hub-p0-5", "device-p0-5", "P1", 911, 44),
        call("hub-p0-5", "device-p0-5", "P1", 912, 45),
        call("hub-p0-5", "device-p0-5", "P1", 913, 37),
    ]


@pytest.mark.asyncio
async def test_climate_set_hvac_mode_uses_resolved_command_metadata(monkeypatch):
    """Climate mode writes must use Gen2 set_mode command metadata."""
    device = _command_device("P0_5_CLIMATE")
    client = _client_base_with_send_spy(monkeypatch)
    resolver = _patch_platform_resolver(
        monkeypatch,
        "custom_components.lifesmart_iot.core.client_base",
        {
            "P1": {
                "description": "climate power",
                "data_type": "binary_switch",
                "commands": {"on": {"type": 921, "val": 46}},
            },
            "P2": {
                "description": "climate mode",
                "data_type": "hvac_mode",
                "commands": {
                    "set_mode": {
                        "type": 922,
                        "hvac_modes": {"cool": 47, "heat": 48},
                    }
                },
            },
        },
    )

    await client.async_set_climate_hvac_mode(
        device["agt"], device["me"], device, HVACMode.COOL
    )

    resolver.get_platform_config.assert_called_once_with(device, "climate")
    assert client._async_send_single_command.await_args_list == [
        call("hub-p0-5", "device-p0-5", "P1", 921, 46),
        call("hub-p0-5", "device-p0-5", "P2", 922, 47),
    ]


@pytest.mark.asyncio
async def test_number_set_value_uses_resolved_command_metadata(hass):
    """Number set_value must dispatch through command metadata, not async_send_command."""
    device = _command_device("P0_5_NUMBER")
    client = SimpleNamespace(
        async_send_single_command=AsyncMock(return_value=0),
        async_send_command=AsyncMock(
            side_effect=AssertionError("legacy number send used")
        ),
    )
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    io_config = {
        "processor_type": "direct_value",
        "min_value": 0,
        "max_value": 100,
        "step": 1,
        "commands": {"set_value": {"idx": "NUMBER_META", "type": 931}},
    }
    number = LifeSmartNumber(
        entry, device, "P0_5_NUMBER", build_number_description("P1", io_config)
    )
    number.hass = hass
    number.entity_id = "number.p0_5"

    await number.async_set_native_value(62)

    client.async_send_single_command.assert_awaited_once_with(
        "hub-p0-5", "device-p0-5", "NUMBER_META", 931, 62
    )
    client.async_send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_light_brightness_turn_on_uses_resolved_command_metadata(hass):
    """Light single-command writes must use the command metadata in the description."""
    device = _command_device("P0_5_LIGHT_BRIGHTNESS")
    # PURE UNIT/SYNTHETIC: fake devtype P0_5_LIGHT_BRIGHTNESS is a command
    # dispatch seam only; the fake IO config is not release-positive evidence.
    description = build_light_description(
        "P1",
        {
            "P1": {
                "data_type": "brightness_light",
                "processor_type": "direct_value",
                "commands": {"set_brightness": {"idx": "LIGHT_META", "type": 941}},
            }
        },
    )
    client = SimpleNamespace(
        async_send_single_command=AsyncMock(return_value=0),
        turn_on_light_switch_async=AsyncMock(
            side_effect=AssertionError("legacy light helper used")
        ),
        turn_off_light_switch_async=AsyncMock(
            side_effect=AssertionError("legacy light helper used")
        ),
    )
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    light = LifeSmartBrightnessLight(entry, device, "P0_5_LIGHT", description)
    light.hass = hass
    light.entity_id = "light.p0_5_brightness"
    light.async_write_ha_state = MagicMock()

    await light.async_turn_on(brightness=66)

    client.async_send_single_command.assert_awaited_once_with(
        "hub-p0-5", "device-p0-5", "LIGHT_META", 941, 66
    )
    client.turn_on_light_switch_async.assert_not_awaited()
    client.turn_off_light_switch_async.assert_not_awaited()
    assert light.brightness == 66


@pytest.mark.asyncio
async def test_light_dual_rgbw_effect_uses_resolved_multi_command_metadata(hass):
    """PURE UNIT/SYNTHETIC: fake dual-IO light must use fake per-IO metadata."""
    # PURE UNIT / SYNTHETIC fixture only:
    # - P0_5_LIGHT_DUAL is a deliberately fake device label for this unit test.
    # - Command metadata 951/952 is deliberately fake IO config output.
    # - RGBW_META/DYN_META are not release-positive metadata evidence.
    # - Do not treat this as a production device or official command source.
    device = {
        "agt": "hub-p0-5",
        "me": "device-p0-5",
        "devtype": "P0_5_LIGHT_DUAL",
        "name": "Synthetic P0-5 Dual Light Fixture",
        "data": {
            "RGBW": {"type": 0, "val": 1, "name": "Synthetic RGBW"},
            "DYN": {"type": 0, "val": 0, "name": "Synthetic DYN"},
        },
    }
    description = build_light_description(
        "RGBW",
        {
            "RGBW": {
                "data_type": "dual_rgbw_light",
                "processor_type": "direct_value",
                "commands": {"on": {"idx": "RGBW_META", "type": 951, "val": 7}},
            },
            "DYN": {
                "data_type": "dynamic_effect",
                "processor_type": "direct_value",
                "commands": {"set_effect_on": {"idx": "DYN_META", "type": 952}},
            },
        },
    )
    client = SimpleNamespace(async_send_multi_command=AsyncMock(return_value=0))
    entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry-p0-5")
    light = LifeSmartDualIORGBWLight(entry, device, "P0_5_LIGHT_DUAL", description)
    light.hass = hass
    light.entity_id = "light.p0_5_dual"
    light.async_write_ha_state = MagicMock()

    await light.async_turn_on(effect="魔力红")

    client.async_send_multi_command.assert_awaited_once_with(
        "hub-p0-5",
        "device-p0-5",
        [
            {"idx": "RGBW_META", "type": 951, "val": 7},
            {"idx": "DYN_META", "type": 952, "val": DYN_EFFECT_MAP["魔力红"]},
        ],
    )


def _loaded_entry(hass: HomeAssistant) -> MockConfigEntry:
    """返回已加载状态的 entry（reauth 流程要求 entry 已加入 hass）。"""
    entry = MockConfigEntry(domain=DOMAIN, data=create_mock_config_data())
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    return entry


async def _fail_with(err: BaseException) -> int:
    raise err


async def _return_code(code: int) -> int:
    return code


@pytest.mark.asyncio
async def test_async_run_command_nonzero_code_raises_command_failed(
    hass: HomeAssistant,
):
    """N1'：返回码非 0 → command_failed，占位符为返回码。"""
    entry = _loaded_entry(hass)

    with pytest.raises(HomeAssistantError) as exc_info:
        await async_run_command(hass, entry, _return_code(17))

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_failed"
    assert exc_info.value.translation_placeholders == {"code": "17"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "err,translation_key,reauth_started",
    [
        (LifeSmartAuthError("bad auth", 10005), "auth_error", True),
        (LifeSmartAPIError("boom", 10008), "api_error", False),
        (ConnectionResetError("drop"), "communication_error", False),
    ],
    ids=["credential_error", "api_error", "os_error"],
)
async def test_async_run_command_maps_client_errors(
    hass: HomeAssistant, err, translation_key, reauth_started
):
    """N2'：客户端异常按类型映射；只有凭据错误对该 entry 发起 reauth。"""
    entry = _loaded_entry(hass)

    with pytest.raises(HomeAssistantError) as exc_info:
        await async_run_command(hass, entry, _fail_with(err))

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == translation_key
    assert exc_info.value.translation_placeholders == {"error": str(err)}
    assert exc_info.value.__cause__ is err
    await hass.async_block_till_done()
    flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
    assert bool(flows) is reauth_started


@pytest.mark.asyncio
async def test_raise_for_command_returns_int_zero_on_success(hass: HomeAssistant):
    """N3r：返回码 0 正常返回 0（int）。"""
    entry = _loaded_entry(hass)

    res = await _raise_for_command(hass, entry, _return_code(0))

    assert res == 0
    assert type(res) is int


async def _return_payload(payload):
    return payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"state": 2, "agt_ver": "1.0.68p8"},
        [{"agt": "agt1", "stat": 1}],
        "AI_IR_2718_1470028017",
    ],
    ids=["dict", "list", "str"],
)
async def test_async_run_query_returns_payload_unchanged(hass: HomeAssistant, payload):
    """entry-config-11：async_run_query 原样返回结构化载荷（dict/list/str）。"""
    entry = _loaded_entry(hass)

    result = await async_run_query(hass, entry, _return_payload(payload))

    assert result == payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "err,translation_key,reauth_started",
    [
        (LifeSmartAuthError("not auth", 10005), "auth_error", True),
        (LifeSmartAuthError("expired", 10006), "auth_error", True),
        (LifeSmartAuthError("bad sign", 10004), "api_error", False),
        (LifeSmartAPIError("boom", 10008), "api_error", False),
        (ConnectionResetError("drop"), "communication_error", False),
    ],
    ids=["auth_10005", "auth_10006", "sign_10004_no_reauth", "api_error", "os_error"],
)
async def test_async_run_query_maps_errors_and_reauth_contract(
    hass: HomeAssistant, err, translation_key, reauth_started
):
    """entry-config-11：10005/10006 触发 reauth；10004 不触发 reauth 仍报 api_error。"""
    entry = _loaded_entry(hass)

    with pytest.raises(HomeAssistantError) as exc_info:
        await async_run_query(hass, entry, _fail_with(err))

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == translation_key
    assert exc_info.value.translation_placeholders == {"error": str(err)}
    assert exc_info.value.__cause__ is err
    await hass.async_block_till_done()
    flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
    assert bool(flows) is reauth_started


@pytest.mark.asyncio
async def test_async_run_query_preserves_capability_unsupported_error(
    hass: HomeAssistant,
):
    """HomeAssistantError（如 capability_unsupported）在 async_run_query 中原样透传。"""
    entry = _loaded_entry(hass)
    unsupported = HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="capability_unsupported",
        translation_placeholders={"capability": "get_all_agts"},
    )

    with pytest.raises(HomeAssistantError) as exc_info:
        await async_run_query(hass, entry, _fail_with(unsupported))

    assert exc_info.value is unsupported
