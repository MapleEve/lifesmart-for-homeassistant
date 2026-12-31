"""LifeSmart number 平台测试：描述构造、实体创建、命令选择与错误映射。"""

import copy
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN, NumberMode
from homeassistant.components.number.const import ATTR_VALUE, SERVICE_SET_VALUE
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.number as number_module
from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.number import (
    LifeSmartNumberEntityDescription,
    async_setup_entry,
    build_number_description,
)
from custom_components.lifesmart_iot.tests.utils.helpers import (
    async_return_to_table,
    attach_hub,
    create_mock_hub,
    current_table,
    get_loaded_entry_id,
    patched_hub_setup,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_dimmer_motion_controller_v1,
    create_gen2_devices,
    create_mock_config_data,
)

# 规格基线 2.1.2 P4：使能并设门限 207（0xCF）、不使能并设门限 206（0xCE）。
TYPE_ENABLE_AND_SET = 207
TYPE_DISABLE_AND_SET = 206

_A34_ENTRY_ID = "number_a34_entry"


def _number_device(data=None):
    return {
        "agt": "hub_number",
        "me": "noise_sensor",
        "devtype": "SL_SC_CN",
        "name": "Noise Sensor",
        "data": data or {},
        "stat": 1,
        "ver": "0.0.0.7",
    }


def _meter_plug(p4=None, name=None) -> dict:
    """SL_OE_3C 工厂设备；p4 为 None 时去掉 P4 的数据。"""
    device = create_gen2_devices(["SL_OE_3C"])[0]
    if p4 is None:
        del device["data"]["P4"]
    else:
        device["data"]["P4"] = dict(p4)
        if name is not None:
            device["data"]["P4"]["name"] = name
    return device


def _p4_config() -> dict:
    return DEVICE_SPECS_DATA["SL_OE_3C"]["platforms"]["number"]["io_configs"]["P4"]


def _dimmer_with_config_types(**current_types) -> dict:
    """SL_SW_DM1 V1 工厂设备；current_types 给 P5/P6 当前上报的 type（None 为去掉）。"""
    device = copy.deepcopy(create_dimmer_motion_controller_v1())
    for io_key, io_type in current_types.items():
        if io_type is None:
            device["data"][io_key].pop("type", None)
        else:
            device["data"][io_key]["type"] = io_type
    return device


def _a34_client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _a34_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取 number 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        NUMBER_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], io_key),
    )


def _a34_entity(hass: HomeAssistant, entity_id: str):
    """取已加载的实体对象。"""
    entity = hass.data["entity_components"][NUMBER_DOMAIN].get_entity(entity_id)
    assert entity is not None
    return entity


@asynccontextmanager
async def _a34_loaded_entry(hass, devices, client=None):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A34_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _a34_client()) as (_, get_devices, _c):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, get_devices


async def _a34_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


async def _a34_push(hass: HomeAssistant, device: dict, io_key: str, io: dict) -> None:
    """发该 IO 的逐实体推送信号。"""
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(hass, push_signal(get_loaded_entry_id(hass), unique_id), io)
    await hass.async_block_till_done()


async def _a34_set_value(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


@pytest.mark.asyncio
async def test_number_setup_consumes_gen2_platform_io_configs(
    hass: HomeAssistant,
    mock_client,
    mock_config_entry,
):
    """setup 从 hub 已解析设备配置创建实体，范围、步长、模式与单位取自配置。"""
    device = _number_device(
        {
            "P2": {"val": 100},
            "P4": {"val": 0},
        }
    )
    hub = create_mock_hub([device], mock_client)
    hub.get_exclude_config.return_value = (set(), set())
    attach_hub(hass, hub, mock_config_entry)

    async_add_entities = MagicMock()
    await async_setup_entry(hass, mock_config_entry, async_add_entities)

    async_add_entities.assert_called_once()
    entities = async_add_entities.call_args[0][0]
    entities_by_key = {entity.entity_description.key: entity for entity in entities}

    assert set(entities_by_key) == {
        "P2_threshold",
        "P2_over_count",
        "P2_sample_count",
        "P2_alarm_duration",
        "P3_duration",
        "P3_volume",
        "P4",
    }

    # p46：门限是 P2 的 bit0-7
    threshold = entities_by_key["P2_threshold"]
    assert threshold.native_min_value == 0
    assert threshold.native_max_value == 255
    assert threshold.native_step == 1
    assert threshold.mode == NumberMode.BOX

    calibration = entities_by_key["P4"]
    assert calibration.native_min_value == -128
    assert calibration.native_max_value == 127
    assert calibration.native_step == 1
    assert calibration.mode == NumberMode.BOX
    assert calibration.native_unit_of_measurement == "dB"


@pytest.mark.asyncio
async def test_number_setup_creates_entities_for_ios_missing_from_device_data(
    hass: HomeAssistant, mock_client, mock_config_entry
):
    """D7b：设备数据里没有的 IO 也建实体，数值为 None。"""
    device = _number_device({"P2": {"val": 100}})
    attach_hub(hass, create_mock_hub([device], mock_client), mock_config_entry)

    async_add_entities = MagicMock()
    await async_setup_entry(hass, mock_config_entry, async_add_entities)

    entities = {
        entity.entity_description.key: entity
        for entity in async_add_entities.call_args[0][0]
    }
    assert {"P2_threshold", "P3_volume", "P4"} <= set(entities)
    assert entities["P2_threshold"].native_value == 100
    assert entities["P3_volume"].native_value is None
    assert entities["P4"].native_value is None


@pytest.mark.asyncio
async def test_number_setup_skips_devices_without_number_platform(
    hass: HomeAssistant, mock_client, mock_config_entry
):
    """没有 number 平台配置的设备不创建实体，但仍调用 async_add_entities。"""
    device = create_gen2_devices(["SL_OL"])[0]
    attach_hub(hass, create_mock_hub([device], mock_client), mock_config_entry)

    async_add_entities = MagicMock()
    await async_setup_entry(hass, mock_config_entry, async_add_entities)

    async_add_entities.assert_called_once_with([])


class TestBuildNumberDescription:
    """build_number_description 的校验与取值规则。"""

    def test_defaults_when_config_declares_nothing(self):
        description = build_number_description("P1", {"processor_type": "direct_value"})

        assert isinstance(description, LifeSmartNumberEntityDescription)
        assert description.key == "P1"
        assert description.native_min_value == 0
        assert description.native_max_value == 100
        assert description.native_step == 1
        assert description.mode == NumberMode.SLIDER
        assert description.device_class is None
        assert description.device_value_type is None
        assert description.set_command_by_state is None
        assert description.set_command_name is None
        assert set(description.ios) == {"P1"}

    def test_min_max_aliases_and_explicit_fields(self):
        description = build_number_description(
            "P1",
            {
                "processor_type": "direct_value",
                "min": 5,
                "max": 10,
                "step": 0.5,
                "mode": "box",
                "unit_of_measurement": "dB",
            },
        )

        assert description.native_min_value == 5
        assert description.native_max_value == 10
        assert description.native_step == 0.5
        assert description.mode == NumberMode.BOX
        assert description.native_unit_of_measurement == "dB"

    @pytest.mark.parametrize(
        ("extra", "message"),
        [
            ({"processor_type": None}, "Missing processor_type"),
            ({}, "Missing processor_type"),
        ],
        ids=["none", "absent"],
    )
    def test_missing_processor_type_raises(self, extra, message):
        with pytest.raises(ValueError, match=message):
            build_number_description("P1", extra)

    def test_invalid_mode_raises(self):
        with pytest.raises(ValueError):
            build_number_description(
                "P1", {"processor_type": "direct_value", "mode": "bad"}
            )

    def test_invalid_device_class_raises(self):
        with pytest.raises(ValueError):
            build_number_description(
                "P1", {"processor_type": "direct_value", "device_class": "bad"}
            )

    def test_invalid_device_value_type_raises(self):
        with pytest.raises(ValueError, match="Unsupported device_value_type"):
            build_number_description(
                "P1", {"processor_type": "direct_value", "device_value_type": "float"}
            )

    def test_ambiguous_val_less_commands_raise(self):
        with pytest.raises(ValueError, match="Ambiguous number set commands"):
            build_number_description(
                "P1",
                {
                    "processor_type": "direct_value",
                    "commands": {
                        "set_value": {"type": 0xCF},
                        "set_config": {"type": 0xCE},
                    },
                },
            )

    def test_sole_val_less_command_is_the_set_command(self):
        description = build_number_description(
            "P1",
            {
                "processor_type": "direct_value",
                "commands": {
                    "on": {"type": 0x81, "val": 1},
                    "off": {"type": 0x80, "val": 0},
                    "set_brightness": {"type": 0xCF},
                },
            },
        )

        assert description.set_command_name == "set_brightness"
        assert set(description.ios["P1"].commands) == {"on", "off", "set_brightness"}

    def test_no_val_less_command_leaves_set_command_unset(self):
        description = build_number_description(
            "P1",
            {
                "processor_type": "direct_value",
                "commands": {"on": {"type": 0x81, "val": 1}},
            },
        )

        assert description.set_command_name is None

    def test_state_rule_from_real_threshold_config(self):
        description = build_number_description("P4", _p4_config())

        assert description.device_value_type == "int"
        assert dict(description.set_command_by_state) == {
            "state_processor_type": "type_bit_0_switch",
            "on": "enable_and_set",
            "off": "disable_and_set",
        }
        assert description.set_command_name is None

    @pytest.mark.parametrize(
        "rule",
        [
            "not-a-mapping",
            {"on": "enable_and_set", "off": "disable_and_set"},
            {
                "state_processor_type": "type_bit_0_switch",
                "on": "",
                "off": "disable_and_set",
            },
            {"state_processor_type": "type_bit_0_switch", "on": "enable_and_set"},
            {
                "state_processor_type": "type_bit_0_switch",
                "on": "enable_and_set",
                "off": "missing_command",
            },
        ],
        ids=["not-mapping", "no-processor", "empty-on", "no-off", "unknown-command"],
    )
    def test_invalid_state_rule_raises(self, rule):
        with pytest.raises(ValueError):
            build_number_description(
                "P4",
                {
                    "processor_type": "direct_value",
                    "set_command_by_state": rule,
                    "commands": {
                        "enable_and_set": {"type": 0xCF},
                        "disable_and_set": {"type": 0xCE},
                    },
                },
            )


    def test_entity_category_is_wired(self):
        description = build_number_description(
            "P2", {"processor_type": "direct_value", "entity_category": "config"}
        )

        assert description.entity_category is EntityCategory.CONFIG

    def test_entity_category_defaults_to_none(self):
        description = build_number_description("P2", {"processor_type": "direct_value"})

        assert description.entity_category is None

    def test_invalid_entity_category_raises(self):
        with pytest.raises(ValueError):
            build_number_description(
                "P2", {"processor_type": "direct_value", "entity_category": "bad"}
            )

    def test_type_from_state_and_non_volatile_command(self):
        description = build_number_description(
            "P5",
            {
                "processor_type": "direct_value",
                "commands": {
                    "set_config": {"type_from_state": True, "non_volatile": True}
                },
            },
        )

        command = description.ios["P5"].commands["set_config"]
        assert command.cmd_type is None
        assert command.type_from_state is True
        assert command.non_volatile is True
        assert command.val is None
        assert command.idx == "P5"
        assert description.set_command_name == "set_config"

    def test_command_flags_default_to_false(self):
        description = build_number_description(
            "P1",
            {
                "processor_type": "direct_value",
                "commands": {"set_value": {"type": 0xCF}},
            },
        )

        command = description.ios["P1"].commands["set_value"]
        assert command.cmd_type == 0xCF
        assert command.type_from_state is False
        assert command.non_volatile is False

    def test_command_with_both_type_and_type_from_state_raises(self):
        with pytest.raises(ValueError, match="type_from_state"):
            build_number_description(
                "P5",
                {
                    "processor_type": "direct_value",
                    "commands": {"set_config": {"type": 0xCE, "type_from_state": True}},
                },
            )

    @pytest.mark.parametrize("flag", ["type_from_state", "non_volatile"])
    @pytest.mark.parametrize("bad_value", [1, "true"], ids=["int-1", "str-true"])
    def test_non_bool_command_flag_raises(self, flag, bad_value):
        """type_from_state、non_volatile 必须是严格 bool，不做 bool() 隐式转换。"""
        cmd_meta = {flag: bad_value}
        if flag != "type_from_state":
            cmd_meta["type"] = 0xCE

        with pytest.raises(ValueError, match=f"non-bool {flag}"):
            build_number_description(
                "P5",
                {
                    "processor_type": "direct_value",
                    "commands": {"set_config": cmd_meta},
                },
            )

    def test_dimmer_spec_p5_p6_build_type_from_state_commands(self):
        """规格里 SL_SW_DM1 V1 的 P5/P6 位段：类型取自当前 type，且要求掉电保存。"""
        device = create_dimmer_motion_controller_v1()
        resolver = get_device_resolver()

        for key, io_key, maximum in (
            ("P5_min_brightness", "P5", 255),
            ("P6_lock_time", "P6", 1022),
        ):
            io_config = (resolver.get_platform_config(device, "number") or {}).get(key)
            description = build_number_description(key, io_config)
            command = description.ios[io_key].commands["set_value"]

            assert description.entity_category is EntityCategory.CONFIG
            assert description.native_max_value == maximum
            assert description.mode == NumberMode.BOX
            assert command.cmd_type is None
            assert command.type_from_state is True
            assert command.non_volatile is True


class TestNumberA34Contracts:
    """A3-4：number 平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_dimmer_indicator_brightness_uses_sole_val_less_command(
        self, hass: HomeAssistant
    ):
        """SL_SW_DM1 V1 的开灯指示亮度是 P2 的 bit8-15（p14），下发 type=223。"""
        device = create_dimmer_motion_controller_v1()
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P2_on_brightness")
            assert entity_id is not None
            entity = _a34_entity(hass, entity_id)
            assert entity.entity_description.set_command_name == "set_value"

            await _a34_set_value(hass, entity_id, 60)

            # 工厂 val 12825：开 50、关 25
            client.async_send_single_command.assert_called_once_with(
                device["agt"], device["me"], "P2", 223, (60 << 8) | 25
            )

    @pytest.mark.parametrize(
        ("current_type", "expected_type"),
        [(0x81, TYPE_ENABLE_AND_SET), (0x80, TYPE_DISABLE_AND_SET)],
        ids=["enabled-207", "disabled-206"],
    )
    @pytest.mark.asyncio
    async def test_threshold_command_follows_reported_type(
        self, hass: HomeAssistant, current_type, expected_type
    ):
        """SL_OE_3C P4：按当前上报 type 的奇偶选 207/206，val 为 int。"""
        device = _meter_plug({"type": current_type, "val": 3000})
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P4")
            assert float(hass.states.get(entity_id).state) == 3000

            await _a34_set_value(hass, entity_id, 1500)

            client.async_send_single_command.assert_called_once_with(
                device["agt"], device["me"], "P4", expected_type, 1500
            )
            sent_val = client.async_send_single_command.call_args.args[4]
            assert type(sent_val) is int

    @pytest.mark.asyncio
    async def test_threshold_after_disable_keeps_value_and_uses_new_type(
        self, hass: HomeAssistant
    ):
        """停用 P4 后、推送到达前：number、sensor 数值不变，改门限按停用态发 206。"""
        device = _meter_plug({"type": 0x81, "val": 3000})
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            registry = er.async_get(hass)
            unique_id = generate_unique_id(
                device["devtype"], device["agt"], device["me"], "P4"
            )
            number_id = _a34_entity_id(hass, device, "P4")
            sensor_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            switch_id = registry.async_get_entity_id("switch", DOMAIN, unique_id)

            await hass.services.async_call(
                "switch", "turn_off", {"entity_id": switch_id}, blocking=True
            )
            await hass.async_block_till_done()

            assert float(hass.states.get(number_id).state) == 3000
            assert float(hass.states.get(sensor_id).state) == 3000

            client.async_send_single_command.reset_mock()
            await _a34_set_value(hass, number_id, 1500)

            client.async_send_single_command.assert_called_once_with(
                device["agt"], device["me"], "P4", TYPE_DISABLE_AND_SET, 1500
            )

    @pytest.mark.asyncio
    async def test_threshold_without_reported_type_is_not_sent(
        self, hass: HomeAssistant
    ):
        device = _meter_plug({"val": 3000})
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P4")

            with pytest.raises(HomeAssistantError, match="no reported type"):
                await _a34_set_value(hass, entity_id, 1500)

            client.async_send_single_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_threshold_non_integer_is_not_sent(self, hass: HomeAssistant):
        device = _meter_plug({"type": 0x81, "val": 3000})
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P4")

            with pytest.raises(HomeAssistantError, match="not an integer"):
                await _a34_set_value(hass, entity_id, 1500.5)

            client.async_send_single_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_threshold_is_clamped_to_configured_maximum(
        self, hass: HomeAssistant
    ):
        """HA 的 set_value 服务会先拒绝越界值，所以直接调实体方法验证夹取。"""
        device = _meter_plug({"type": 0x81, "val": 3000})
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity = _a34_entity(hass, _a34_entity_id(hass, device, "P4"))

            await entity.async_set_native_value(4000)

            client.async_send_single_command.assert_called_once_with(
                device["agt"], device["me"], "P4", TYPE_ENABLE_AND_SET, 3500
            )

    @pytest.mark.asyncio
    async def test_parallel_updates_and_entity_naming(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称按 has_entity_name 取 IO 名称或键。"""
        assert number_module.PARALLEL_UPDATES == 0
        named = _meter_plug({"type": 0x81, "val": 3000}, name="Threshold")
        unnamed = _meter_plug({"type": 0x81, "val": 3000})
        unnamed.update({"me": "meter_unnamed", "name": "Unnamed Plug"})
        same_as_key = _meter_plug({"type": 0x81, "val": 3000}, name="P4")
        same_as_key.update({"me": "meter_keyname", "name": "Keyname Plug"})

        async with _a34_loaded_entry(hass, [named, unnamed, same_as_key]):
            registry = er.async_get(hass)
            for device, expected_name in (
                (named, "Threshold"),
                (unnamed, "P4"),
                (same_as_key, "P4"),
            ):
                entity_id = _a34_entity_id(hass, device, "P4")
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name == expected_name
                assert _a34_entity(hass, entity_id).has_entity_name is True

    @pytest.mark.parametrize(
        ("error", "translation_key", "reauth", "placeholders"),
        [
            (5, "command_failed", False, {"code": "5"}),
            (LifeSmartAuthError("expired", 10005), "auth_error", True, None),
            (LifeSmartAPIError("boom", 10008), "api_error", False, None),
            (ConnectionResetError("lost"), "communication_error", False, None),
        ],
        ids=["command_failed", "auth_error", "api_error", "communication_error"],
    )
    @pytest.mark.asyncio
    async def test_set_value_command_error_mapping(
        self, hass: HomeAssistant, error, translation_key, reauth, placeholders
    ):
        """T2：命令错误按类型映射；失败时状态不变，仅凭据错误发起 reauth。"""
        device = _meter_plug({"type": 0x81, "val": 3000})
        client = _a34_client()
        if isinstance(error, int):
            client.async_send_single_command.return_value = error
        else:
            client.async_send_single_command.side_effect = error

        async with _a34_loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _a34_entity_id(hass, device, "P4")
            before = hass.states.get(entity_id).state

            with pytest.raises(HomeAssistantError) as exc_info:
                await _a34_set_value(hass, entity_id, 1500)

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)
            assert hass.states.get(entity_id).state == before

    @pytest.mark.asyncio
    async def test_missing_device_stays_unavailable_after_push(
        self, hass: HomeAssistant
    ):
        """T3：设备缺失致不可用；该 IO 的推送不让实体恢复可用；回到设备表后实体可用并带上新值。"""
        device = _meter_plug({"type": 0x81, "val": 3000})

        async with _a34_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a34_entity_id(hass, device, "P4")
            table = current_table(hass)
            get_devices.return_value = []
            await _a34_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _a34_push(hass, device, "P4", {"type": 0x81, "val": 2000})
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            assert float(hass.states.get(entity_id).state) == 2000

    @pytest.mark.asyncio
    async def test_missing_io_is_unknown_and_stays_available(
        self, hass: HomeAssistant
    ):
        """T3：设备数据里没有 P4 时实体照常创建，状态未知而非不可用。"""
        device = _meter_plug(None)

        async with _a34_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a34_entity_id(hass, device, "P4")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            with_io = copy.deepcopy(device)
            with_io["data"]["P4"] = {"type": 0x81, "val": 2500}
            get_devices.return_value = [with_io]
            await _a34_refresh(hass)
            assert float(hass.states.get(entity_id).state) == 2500

            get_devices.return_value = [device]
            await _a34_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_non_numeric_io_value_is_unknown(self, hass: HomeAssistant):
        """val 无法转成数值（或为布尔）时数值为 None。

        SL_OE_3C 的 P4 同时映射为 sensor（单位 W）与 number，共用推送信号；
        此处直调 number 实体 _handle_push，避免触发 sensor 的非数值校验报错。
        """
        device = _meter_plug({"type": 0x81, "val": 3000})

        async with _a34_loaded_entry(hass, [device]):
            entity_id = _a34_entity_id(hass, device, "P4")
            entity = hass.data["entity_components"][NUMBER_DOMAIN].get_entity(
                entity_id
            )

            entity._handle_push("P4", {"type": 0x81, "val": "bad"})
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            entity._handle_push("P4", {"type": 0x81, "val": 1500})
            assert float(hass.states.get(entity_id).state) == 1500

            entity._handle_push("P4", {"type": 0x81, "val": True})
            assert hass.states.get(entity_id).state == STATE_UNKNOWN


    @pytest.mark.parametrize(
        ("io_key", "current_type"),
        [("P5", 0x80), ("P5", 0x81), ("P6", 0x80), ("P6", 0x81)],
        ids=["P5-0x80", "P5-0x81", "P6-0x80", "P6-0x81"],
    )
    @pytest.mark.asyncio
    async def test_dimmer_config_numbers_send_current_type_and_non_volatile(
        self, hass: HomeAssistant, io_key, current_type
    ):
        """p17：EpSet 改 P5/P6 时 type 取该 IO 当前 type，nonVolatile 需为 1。"""
        device = _dimmer_with_config_types(**{io_key: current_type})
        client = _a34_client()
        key, value, expected = {
            # p15-16：工厂 P5 为最大 150、最小 50；P6 锁定时间码 60
            "P5": ("P5_min_brightness", 60, (150 << 24) | (60 << 16)),
            "P6": ("P6_lock_time", 10, 2),
        }[io_key]

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, key)
            assert entity_id is not None
            assert (
                er.async_get(hass).async_get(entity_id).entity_category
                is EntityCategory.CONFIG
            )

            await _a34_set_value(hass, entity_id, value)

            client.async_send_single_command.assert_called_once_with(
                device["agt"],
                device["me"],
                io_key,
                current_type,
                expected,
                non_volatile=True,
            )
            assert type(client.async_send_single_command.call_args.args[4]) is int

    @pytest.mark.parametrize(
        "bad_type",
        [None, "bad", True, 129.0],
        ids=["missing", "bad-str", "bool", "float"],
    )
    @pytest.mark.asyncio
    async def test_dimmer_config_number_without_int_type_is_not_sent(
        self, hass: HomeAssistant, bad_type
    ):
        """P5/P6 当前上报缺 type 或 type 无法归一为整数时不下发，避免写错类型。"""
        device = _dimmer_with_config_types(P5=bad_type)
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P5_min_brightness")

            with pytest.raises(HomeAssistantError) as exc_info:
                await _a34_set_value(hass, entity_id, 60)

            assert exc_info.value.translation_key == "io_state_unknown"
            client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize("raw_type", [0x1E, 0x1F, 0x9E, 0x9F, "0x1E"])
    @pytest.mark.parametrize("io_key", ["P5", "P6"])
    @pytest.mark.asyncio
    async def test_dimmer_config_number_invalid_type_is_not_sent(
        self, hass: HomeAssistant, io_key, raw_type
    ):
        """type 是无效数据（规格书 p86）时不下发。"""
        device = _dimmer_with_config_types(**{io_key: raw_type})
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            key = "P5_min_brightness" if io_key == "P5" else "P6_lock_time"
            entity_id = _a34_entity_id(hass, device, key)

            with pytest.raises(HomeAssistantError) as exc_info:
                await _a34_set_value(hass, entity_id, 62)

            assert exc_info.value.translation_key == "io_state_unknown"
            client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize("raw_type", ["0x81", "129"], ids=["hex", "decimal"])
    @pytest.mark.asyncio
    async def test_dimmer_config_number_string_type_is_normalized(
        self, hass: HomeAssistant, raw_type
    ):
        """上报的 type 是字符串时归一为整数再下发（规格书 p86：type 是 8 位数字）。"""
        device = _dimmer_with_config_types(P5=raw_type)
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P5_min_brightness")
            await _a34_set_value(hass, entity_id, 60)

            args = client.async_send_single_command.call_args.args
            assert args[2:] == ("P5", 129, (150 << 24) | (60 << 16))
            assert type(args[3]) is int

    @pytest.mark.asyncio
    async def test_dimmer_config_number_local_tcp_rejection_propagates(
        self, hass: HomeAssistant
    ):
        """本地 TCP 不支持 nonVolatile：原样抛出该错误，不映射为 api_error 也不发起 reauth。"""
        device = _dimmer_with_config_types(P6=0x81)
        client = _a34_client()
        client.async_send_single_command.side_effect = HomeAssistantError(
            translation_domain=DOMAIN, translation_key="non_volatile_unsupported"
        )

        async with _a34_loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _a34_entity_id(hass, device, "P6_lock_time")
            before = hass.states.get(entity_id).state

            with pytest.raises(HomeAssistantError) as exc_info:
                await _a34_set_value(hass, entity_id, 62)

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == "non_volatile_unsupported"
            await hass.async_block_till_done()
            assert not list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert hass.states.get(entity_id).state == before


def _declared_number_io_configs():
    """静态设备规格里声明的全部 number IO 配置（含各版本模式）。"""
    for devtype, spec in DEVICE_SPECS_DATA.items():
        for container in (spec, *spec.get("version_modes", {}).values()):
            number = container.get("platforms", {}).get("number")
            if number:
                for io_key, io_config in number["io_configs"].items():
                    yield devtype, io_key, io_config


def test_every_declared_number_io_config_builds_a_description():
    """静态规格里的 number IO 都能构造描述，setup 不会因配置抛 ValueError。"""
    declared = list(_declared_number_io_configs())

    assert declared
    for devtype, io_key, io_config in declared:
        description = build_number_description(io_key, io_config)
        assert description.key == io_key, devtype
        # 位段配置的实体键与 IO 名不同，描述里的 IO 以配置的 io 字段为准
        io_name = io_config.get("io", io_key)
        assert description.io == io_name, devtype
        assert list(description.ios) == [io_name], devtype
        assert description.ios[io_name].processor_type, devtype


def test_removed_number_mapping_helpers_are_gone():
    """旧的 number 映射辅助函数已删除。"""
    assert not hasattr(number_module, "_get_number_mapping")
    assert not hasattr(number_module, "_get_number_platform_config")
