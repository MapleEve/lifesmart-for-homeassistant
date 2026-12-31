"""LifeSmart select 平台测试：描述构造、状态解析、位段写入、共用 IO 的同步与错误。

设备依据规格书 v2.32：V_FRESH_P 的 F2、MODE（第 59-60 页）、SL_DN 的 P2（第 60 页）、
SL_NATURE 温控版的 P6（第 72 页）。
"""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.select as select_module
from custom_components.lifesmart_iot import _get_active_platforms
from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.number import build_number_description
from custom_components.lifesmart_iot.select import build_select_description
from custom_components.lifesmart_iot.sensor import build_sensor_description
from custom_components.lifesmart_iot.switch import build_switch_description

from ..utils.helpers import async_return_to_table, patched_hub_setup
from ..utils.typed_factories import create_mock_config_data

_ENTRY_ID = "select_entry"
_TYPE = 0xCD
_TRANSLATIONS = Path(__file__).parents[2] / "translations"


def _device(devtype: str, data: dict) -> dict:
    return {
        "agt": "hub_select",
        "me": f"{devtype.lower()}_select",
        "devtype": devtype,
        "name": devtype,
        "data": data,
        "stat": 1,
        "ver": "0.0.0.3",
    }


def _fresh(**overrides) -> dict:
    """V_FRESH_P：关机，手动加热交换，排风机低档；各 IO 带当前 type。"""
    data = {
        "O": {"type": 0x80, "val": 0},
        "MODE": {"type": _TYPE, "val": 0b0101},
        "F1": {"type": _TYPE, "val": 45},
        "F2": {"type": _TYPE, "val": 15},
        "T": {"type": 0x08, "val": 220, "v": 22.0},
    }
    return _device("V_FRESH_P", {**data, **overrides})


def _client(return_code: int = 0) -> MagicMock:
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _entity_id(hass: HomeAssistant, domain: str, device: dict, key: str | None):
    return er.async_get(hass).async_get_entity_id(
        domain,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], key),
    )


@asynccontextmanager
async def _loaded(hass: HomeAssistant, devices: list[dict], client: MagicMock):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client) as (_, get_devices, _c):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield get_devices


async def _push(hass: HomeAssistant, device: dict, io_key: str, io: dict) -> None:
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(hass, push_signal(_ENTRY_ID, unique_id), dict(io))
    await hass.async_block_till_done()


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


def _sent(device: dict, io_key: str, cmd_type: int, val: int):
    return call(device["agt"], device["me"], io_key, cmd_type, val)


# ==================== 描述构造 ====================

_COMMANDS = {"set_value": {"type_from_state": True}}
_VALID = {
    "processor_type": "direct_value",
    "options": {0: "in", 1: "in", 2: "out"},
    "commands": _COMMANDS,
}


class TestBuildSelectDescription:
    """build_select_description 的取值规则与校验（不需要 hass）。"""

    def test_options_io_and_bits(self):
        description = build_select_description(
            "P2_control_mode",
            {
                **_VALID,
                "io": "P2",
                "bit_shift": 10,
                "bit_mask": 3,
                "entity_category": "config",
                "translation_key": "control_mode",
            },
        )

        assert description.key == "P2_control_mode"
        assert description.io == "P2"
        assert set(description.ios) == {"P2"}
        assert description.ios["P2"].commands["set_value"].idx == "P2"
        assert description.options == ["in", "out"]
        assert (description.bit_shift, description.bit_mask) == (10, 3)
        assert description.entity_category is EntityCategory.CONFIG
        assert description.translation_key == "control_mode"

    def test_defaults(self):
        description = build_select_description("F2", _VALID)

        assert description.io == description.key == "F2"
        assert (description.bit_shift, description.bit_mask) == (0, 0)
        assert description.entity_category is None
        assert description.value_ranges == ()

    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"processor_type": None}, "Missing processor_type"),
            ({"options": {}}, "must map int to str"),
            ({"options": {"0": "in"}}, "must map int to str"),
            ({"options": {True: "in"}}, "must map int to str"),
            ({"commands": {}}, "exactly one command"),
            ({"bit_shift": -1}, "bit_shift"),
            ({"bit_mask": True}, "bit_mask"),
            ({"value_ranges": [(0, 1, "other")]}, "unknown option"),
            ({"value_ranges": [(5, 5, "in")]}, "invalid item"),
            ({"value_ranges": "in"}, "must be a list"),
            (
                {"commands": {"set": {"type": 0xCE, "fallback_type": 0xCE}}},
                "without type_from_state",
            ),
            (
                {"commands": {"set": {"type": 0xCE, "type_from_state": True}}},
                "both type and type_from_state",
            ),
        ],
    )
    def test_invalid_configs_raise_value_error(self, changes, message):
        with pytest.raises(ValueError, match=message):
            build_select_description("F2", {**_VALID, **changes})


class TestSharedDescriptionFields:
    """number、switch、sensor 为拆分 IO 与枚举新增的描述字段校验。"""

    @pytest.mark.parametrize("scale", [0, -1, True, "1"])
    def test_number_scale_must_be_positive(self, scale):
        with pytest.raises(ValueError, match="scale"):
            build_number_description(
                "P1_x",
                {"processor_type": "direct_value", "scale": scale},
            )

    @pytest.mark.parametrize("bit", [-1, 32, True, "1"])
    def test_switch_bit_must_be_in_word(self, bit):
        with pytest.raises(ValueError, match="bit"):
            build_switch_description(
                "P1_x", {"processor_type": "direct_value", "bit": bit}
            )

    @pytest.mark.parametrize(
        ("config", "message"),
        [
            ({"value_map": {0: "auto"}}, "needs enum class"),
            ({"device_class": "enum", "value_map": {"0": "a"}}, "map int to str"),
            (
                {
                    "device_class": "enum",
                    "value_map": {0: "a"},
                    "value_ranges": [(0, 1, "a")],
                },
                "both value_map and value_ranges",
            ),
        ],
    )
    def test_sensor_enum_config(self, config, message):
        with pytest.raises(ValueError, match=message):
            build_sensor_description("P3", {"processor_type": "direct_value", **config})


# ==================== 实体行为 ====================


class TestSelectEntities:
    """select 平台经真实 async_setup_entry 加载后的行为。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    def test_platform_is_forwarded_only_for_devices_with_select(self):
        """平台清单按设备映射得出，不需要改 __init__.py。"""
        assert select_module.PARALLEL_UPDATES == 0
        assert Platform.SELECT in _get_active_platforms([_fresh()])
        assert Platform.SELECT not in _get_active_platforms(
            [_device("SL_OL", {"O": {"type": 0x80}})]
        )

    async def test_push_refresh_and_availability(self, hass: HomeAssistant):
        """初始、推送（只有 val 与同时带 v）、刷新、缺 IO、缺设备时推送与回到设备表。"""
        device = _fresh()
        async with _loaded(hass, [device], _client()) as get_devices:
            entity_id = _entity_id(hass, SELECT_DOMAIN, device, "F2")
            state = hass.states.get(entity_id)
            assert state.state == "low"
            assert state.attributes[ATTR_OPTIONS] == ["off", "low", "medium", "high"]

            await _push(hass, device, "F2", {"type": _TYPE, "val": 64})
            assert hass.states.get(entity_id).state == "medium"
            await _push(hass, device, "F2", {"type": _TYPE, "val": 65, "v": 65})
            assert hass.states.get(entity_id).state == "high"
            for bad_val in (-1, "bad", True, None):
                await _push(hass, device, "F2", {"type": _TYPE, "val": bad_val})
                assert hass.states.get(entity_id).state == STATE_UNKNOWN

            missing_io = _fresh()
            del missing_io["data"]["F2"]
            for table, expected in (
                ([_fresh(F2={"type": _TYPE, "val": 0})], "off"),
                ([missing_io], STATE_UNKNOWN),
                ([], STATE_UNAVAILABLE),
            ):
                get_devices.return_value = table
                async_dispatcher_send(hass, refresh_signal(_ENTRY_ID))
                await hass.async_block_till_done()
                assert hass.states.get(entity_id).state == expected

            await _push(hass, device, "F2", {"type": _TYPE, "val": 1})
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, [missing_io])
            assert hass.states.get(entity_id).state == "low"

    async def test_unknown_option_is_rejected(self, hass: HomeAssistant):
        device, client = _fresh(), _client()
        async with _loaded(hass, [device], client):
            entity_id = _entity_id(hass, SELECT_DOMAIN, device, "F2")
            entity = hass.data["entity_components"][SELECT_DOMAIN].get_entity(entity_id)

            with pytest.raises(ServiceValidationError):
                await _select(hass, entity_id, "auto")
            with pytest.raises(ServiceValidationError) as exc_info:
                await entity.async_select_option("auto")

            assert exc_info.value.translation_key == "command_not_supported"
            client.async_send_single_command.assert_not_awaited()

    async def test_parallel_writes_to_one_io_keep_both_changes(
        self, hass: HomeAssistant
    ):
        """climate 的预设与 select 并行写 MODE：串行执行，后一条带上前一条的修改。"""
        device, client = _fresh(), _client()

        async def _slow_send(*args):
            await asyncio.sleep(0)
            return 0

        client.async_send_single_command.side_effect = _slow_send
        async with _loaded(hass, [device], client):
            await asyncio.gather(
                _select(
                    hass,
                    _entity_id(hass, SELECT_DOMAIN, device, "MODE_function"),
                    "anti_frost",
                ),
                hass.services.async_call(
                    CLIMATE_DOMAIN,
                    "set_preset_mode",
                    {
                        ATTR_ENTITY_ID: _entity_id(hass, CLIMATE_DOMAIN, device, None),
                        "preset_mode": "timer",
                    },
                    blocking=True,
                ),
            )

        sent = client.async_send_single_command.await_args_list
        assert len(sent) == 2
        assert sent[-1] == _sent(device, "MODE", _TYPE, 0b1010)

    async def test_same_me_on_another_hub_does_not_share_the_value(
        self, hass: HomeAssistant
    ):
        """写入后的同步只到同一网关、同一设备。"""
        first, second = _fresh(), {**_fresh(), "agt": "hub_other"}
        client = _client()
        async with _loaded(hass, [first, second], client):
            first_id = _entity_id(hass, SELECT_DOMAIN, first, "F2")
            second_id = _entity_id(hass, SELECT_DOMAIN, second, "F2")

            await _select(hass, first_id, "high")

            assert hass.states.get(first_id).state == "high"
            assert hass.states.get(second_id).state == "low"
            assert client.async_send_single_command.await_args_list == [
                _sent(first, "F2", _TYPE, 75)
            ]

    async def test_command_failure_keeps_state(self, hass: HomeAssistant):
        device = _fresh()
        async with _loaded(hass, [device], _client(return_code=5)):
            entity_id = _entity_id(hass, SELECT_DOMAIN, device, "F2")

            with pytest.raises(HomeAssistantError) as exc_info:
                await _select(hass, entity_id, "high")

            assert exc_info.value.translation_key == "command_failed"
            assert hass.states.get(entity_id).state == "low"


# ==================== 翻译 ====================


def test_every_translation_key_and_option_is_translated():
    """规格里的 translation_key、选项与预设名在全部 7 种语言里都有文案。"""
    filenames = sorted(p.name for p in _TRANSLATIONS.glob("*.json"))
    assert len(filenames) == 7
    for filename in filenames:
        entity = json.loads((_TRANSLATIONS / filename).read_text(encoding="utf-8"))[
            "entity"
        ]
        presets = entity["climate"]["thermostat"]["state_attributes"]["preset_mode"]
        checked = 0
        for devtype, config in get_device_resolver().configs.items():
            climate_config = config.get("climate_config", {})
            for name in (
                climate_config.get("preset_modes", {}).get("modes", {}).values()
            ):
                assert name in presets["state"], (filename, devtype, name)
            platform_sets = [config["platforms"]] + [
                mode["platforms"] for mode in config.get("_mode_configs", {}).values()
            ]
            for platforms in platform_sets:
                for platform, ios in platforms.items():
                    for io_config in ios.values():
                        key = io_config.get("translation_key")
                        if key is None:
                            continue
                        text = entity[platform][key]
                        assert text["name"], (filename, devtype, key)
                        values = {
                            *io_config.get("options", {}).values(),
                            *io_config.get("value_map", {}).values(),
                            *(item[2] for item in io_config.get("value_ranges", ())),
                        }
                        assert values <= set(text.get("state", {})), (devtype, key)
                        checked += 1
        assert checked


def test_every_declared_select_io_config_builds_a_description():
    """静态规格里的 select IO（含位段配置）都能按真实 IO 名构造描述。"""
    declared = list(_declared_io_configs("select"))

    assert declared
    for devtype, io_key, io_config in declared:
        description = build_select_description(io_key, io_config)
        io_name = io_config.get("io", io_key)
        assert description.key == io_key, devtype
        assert description.io == io_name, devtype
        assert list(description.ios) == [io_name], devtype
        assert description.ios[io_name].processor_type, devtype


def _declared_io_configs(platform: str):
    """静态设备规格里声明的某平台全部 IO 配置（含各版本模式）。"""
    for devtype, spec in DEVICE_SPECS_DATA.items():
        for container in (spec, *spec.get("version_modes", {}).values()):
            section = container.get("platforms", {}).get(platform)
            if section:
                for io_key, io_config in section["io_configs"].items():
                    yield devtype, io_key, io_config


class TestIOTypeHandling:
    """字符串 type 归一后下发；无效数据（规格书 p86）显示未知且不下发。"""

    async def test_bit_switch_sends_normalized_string_type(self, hass: HomeAssistant):
        device = _device("SL_CP_DN", {"P1": {"type": "0x81", "val": 0}})
        client = _client()
        async with _loaded(hass, [device], client):
            entity_id = _entity_id(hass, "switch", device, "P1_backlight")

            await hass.services.async_call(
                "switch", "turn_on", {ATTR_ENTITY_ID: entity_id}, blocking=True
            )

            assert client.async_send_single_command.await_args_list == [
                _sent(device, "P1", 0x81, 1)
            ]

    @pytest.mark.parametrize("io_type", [0x1E, 0x1F, 0x9E, 0x9F, "0x1F"])
    async def test_invalid_type_is_unknown_and_not_sent(
        self, hass: HomeAssistant, io_type
    ):
        device = _device("SL_CP_DN", {"P1": {"type": 0x81, "val": 1}})
        client = _client()
        async with _loaded(hass, [device], client):
            switch_id = _entity_id(hass, "switch", device, "P1_backlight")
            number_id = _entity_id(hass, "number", device, "P1_limit_temp")

            await _push(hass, device, "P1", {"type": io_type, "val": 1})

            assert hass.states.get(switch_id).state == STATE_UNKNOWN
            assert hass.states.get(number_id).state == STATE_UNKNOWN
            with pytest.raises(ServiceValidationError) as exc_info:
                await hass.services.async_call(
                    "switch", "turn_off", {ATTR_ENTITY_ID: switch_id}, blocking=True
                )
            assert exc_info.value.translation_key == "io_state_unknown"
            client.async_send_single_command.assert_not_called()

    async def test_invalid_type_select_is_unknown(self, hass: HomeAssistant):
        device = _device(
            "SL_NATURE",
            {"P5": {"type": _TYPE, "val": 3}, "P6": {"type": _TYPE, "val": 1 << 6}},
        )
        async with _loaded(hass, [device], _client()):
            entity_id = _entity_id(hass, SELECT_DOMAIN, device, "P6")
            assert hass.states.get(entity_id).state != STATE_UNKNOWN

            await _push(hass, device, "P6", {"type": 0x1E, "val": 1 << 6})

            assert hass.states.get(entity_id).state == STATE_UNKNOWN
