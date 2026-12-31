"""LifeSmart button 平台测试：描述构造、实体创建、按下命令与错误映射。"""

import copy
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.button import (
    DOMAIN as BUTTON_DOMAIN,
    SERVICE_PRESS,
    ButtonDeviceClass,
)
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.button as button_module
from custom_components.lifesmart_iot.button import (
    LifeSmartButtonEntityDescription,
    build_button_description,
)
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
    MANUFACTURER,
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
from custom_components.lifesmart_iot.tests.utils.helpers import (
    async_return_to_table,
    current_table,
    get_loaded_entry_id,
    patched_hub_setup,
    resolve_test_io_command,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
)

_A34_ENTRY_ID = "button_a34_entry"


def _a34_client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _a34_nine_way(name: str | None = None) -> dict:
    """SL_P_SW 工厂设备；name 不为 None 时给 P1 加上子设备名称。"""
    device = create_gen2_devices(["SL_P_SW"])[0]
    if name is not None:
        device["data"]["P1"]["name"] = name
    return device


def _a34_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取 button 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        BUTTON_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], io_key),
    )


async def _a34_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a34_loaded_entry(hass, devices, client=None, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A34_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _a34_client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                        new=_a34_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _a34_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


async def _a34_press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


class TestBuildButtonDescription:
    """build_button_description 的校验与取值规则。"""

    def test_builds_description_with_commands(self):
        description = build_button_description(
            "P1",
            {
                "processor_type": "type_bit_0_switch",
                "device_class": "restart",
                "commands": {"press": {"type": 0x89, "val": 1}},
            },
        )

        assert isinstance(description, LifeSmartButtonEntityDescription)
        assert description.key == "P1"
        assert description.device_class == ButtonDeviceClass.RESTART
        io = description.ios["P1"]
        assert io.processor_type == "type_bit_0_switch"
        assert io.commands["press"].cmd_type == 0x89
        assert io.commands["press"].val == 1
        assert io.commands["press"].idx == "P1"

    def test_device_class_defaults_to_none(self):
        description = build_button_description(
            "P1", {"processor_type": "type_bit_0_switch"}
        )

        assert description.device_class is None
        assert description.ios["P1"].commands == {}

    def test_missing_processor_type_raises(self):
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_button_description("P1", {"device_class": "restart"})

    def test_invalid_device_class_raises(self):
        with pytest.raises(ValueError):
            build_button_description(
                "P1", {"processor_type": "type_bit_0_switch", "device_class": "bad"}
            )


class TestButtonA34Contracts:
    """A3-4：button 平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """设备注册表条目的厂商、标识符、上级网关与固件版本。"""
        with_ver = _a34_nine_way()
        no_ver = _a34_nine_way()
        no_ver.update({"me": "sw_p_sw_nover", "name": "No Ver Nine"})
        no_ver.pop("ver", None)
        with_ver["ver"] = "1.2.3"

        async with _a34_loaded_entry(
            hass, [with_ver, no_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(with_ver["agt"])
            assert gateway_id is not None

            for device, sw_version in ((with_ver, "1.2.3"), (no_ver, None)):
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_entity_naming_and_parallel_updates(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称按 has_entity_name 取 IO 名称或键。"""
        assert button_module.PARALLEL_UPDATES == 0
        named = _a34_nine_way(name="Doorbell")
        unnamed = _a34_nine_way()
        unnamed.update({"me": "sw_p_sw_unnamed", "name": "Unnamed Nine"})

        async with _a34_loaded_entry(hass, [named, unnamed]):
            registry = er.async_get(hass)
            for device, expected_name in ((named, "Doorbell"), (unnamed, "P1")):
                entity_id = _a34_entity_id(hass, device, "P1")
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name == expected_name
                entity = hass.data["entity_components"][BUTTON_DOMAIN].get_entity(
                    entity_id
                )
                assert entity.has_entity_name is True
            assert _a34_entity_id(hass, unnamed, "P9") is not None

    @pytest.mark.asyncio
    async def test_press_sends_the_press_command(self, hass: HomeAssistant):
        device = _a34_nine_way()
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            await _a34_press(hass, _a34_entity_id(hass, device, "P1"))

            expected = resolve_test_io_command(device, "button", "P1", "press")
            client.async_send_single_command.assert_called_once_with(
                device["agt"],
                device["me"],
                expected.idx,
                expected.command_type,
                expected.val,
            )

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
    async def test_press_command_error_mapping(
        self, hass: HomeAssistant, error, translation_key, reauth, placeholders
    ):
        """T2：命令错误按类型映射，仅凭据错误发起 reauth。

        HA 的 button 在调用 async_press 之前就已写入时间戳状态，所以不断言状态不变。
        """
        device = _a34_nine_way()
        client = _a34_client()
        if isinstance(error, int):
            client.async_send_single_command.return_value = error
        else:
            client.async_send_single_command.side_effect = error

        async with _a34_loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _a34_entity_id(hass, device, "P1")

            with pytest.raises(HomeAssistantError) as exc_info:
                await _a34_press(hass, entity_id)

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)

    @pytest.mark.asyncio
    async def test_missing_device_stays_unavailable_after_push(
        self, hass: HomeAssistant
    ):
        """T3：设备缺失致不可用；该 IO 的推送不让实体恢复可用；回到设备表后实体可用。"""
        device = _a34_nine_way()

        async with _a34_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a34_entity_id(hass, device, "P1")
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

            table = current_table(hass)
            get_devices.return_value = []
            await _a34_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            unique_id = generate_unique_id(
                device["devtype"], device["agt"], device["me"], "P1"
            )
            async_dispatcher_send(
                hass,
                push_signal(get_loaded_entry_id(hass), unique_id),
                {"type": 0x81, "val": 1},
            )
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

    @pytest.mark.asyncio
    async def test_missing_io_still_creates_available_entity(
        self, hass: HomeAssistant
    ):
        """T3：设备数据里没有 P1 时实体仍创建且可用，按下照常下发。"""
        device = _a34_nine_way()
        del device["data"]["P1"]
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client) as (_, get_devices):
            entity_id = _a34_entity_id(hass, device, "P1")
            assert entity_id is not None
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

            refreshed = copy.deepcopy(device)
            get_devices.return_value = [refreshed]
            await _a34_refresh(hass)
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

            await _a34_press(hass, entity_id)
            client.async_send_single_command.assert_called_once()
