"""LifeSmart siren 平台测试：描述构造、实体创建、开关命令与错误映射。"""

import copy
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.siren import (
    DOMAIN as SIREN_DOMAIN,
    SirenEntityFeature,
)
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.siren as siren_module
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
from custom_components.lifesmart_iot.siren import (
    LifeSmartSiren,
    LifeSmartSirenEntityDescription,
    build_siren_description,
)
from custom_components.lifesmart_iot.tests.utils.helpers import (
    async_return_to_table,
    attach_hub,
    create_mock_hub,
    current_table,
    get_hub_id,
    get_loaded_entry_id,
    patched_hub_setup,
    resolve_test_io_command,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_mock_config_data,
)

_A34_ENTRY_ID = "siren_a34_entry"


def _a34_client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _a34_siren(on: bool | None = False, name: str | None = None) -> dict:
    """SL_DF_SR 设备；on 为 None 时去掉 P1 的数据，name 为 P1 加子设备名称。"""
    data = {}
    if on is not None:
        data["P1"] = {"type": 0x81 if on else 0x80, "val": int(on)}
        if name is not None:
            data["P1"]["name"] = name
    return {
        "agt": get_hub_id(0),
        "me": "df_sr_a34",
        "devtype": "SL_DF_SR",
        "name": "Indoor Siren",
        "data": data,
        "stat": 1,
        "ver": "0.0.0.7",
    }


def _a34_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取 siren 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        SIREN_DOMAIN,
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


async def _a34_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    await hass.services.async_call(
        SIREN_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


class TestBuildSirenDescription:
    """build_siren_description 的校验与取值规则。"""

    def test_builds_description_with_commands(self):
        description = build_siren_description(
            "P1",
            {
                "processor_type": "type_bit_0_switch",
                "conversion": "type_bit_0",
                "commands": {
                    "on": {"type": 0x81, "val": 1},
                    "off": {"type": 0x80, "val": 0},
                },
            },
        )

        assert isinstance(description, LifeSmartSirenEntityDescription)
        assert description.key == "P1"
        io = description.ios["P1"]
        assert io.processor_type == "type_bit_0_switch"
        assert io.conversion == "type_bit_0"
        assert set(io.commands) == {"on", "off"}
        assert io.commands["on"].cmd_type == 0x81
        assert io.commands["off"].val == 0

    def test_missing_processor_type_raises(self):
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_siren_description("P1", {"commands": {}})

    @pytest.mark.asyncio
    async def test_features_follow_declared_commands(self, hass: HomeAssistant):
        """只声明 on 命令时只支持开（避免受 _patch_unload 的 autospec 冲突）。"""
        device = _a34_siren()
        entry = attach_hub(
            hass, create_mock_hub([device], _a34_client()), entry_id="siren_unit"
        )
        description = build_siren_description(
            "P1",
            {
                "processor_type": "type_bit_0_switch",
                "commands": {"on": {"type": 0x81, "val": 1}},
            },
        )

        siren = LifeSmartSiren(entry, device, "SL_DF_SR", description)

        assert siren.supported_features == SirenEntityFeature.TURN_ON


class TestSirenA34Contracts:
    """A3-4：siren 平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """设备注册表条目的厂商、标识符、上级网关与固件版本。"""
        with_ver = _a34_siren()
        no_ver = _a34_siren()
        no_ver.update({"me": "df_sr_nover", "name": "No Ver Siren"})
        no_ver.pop("ver", None)

        async with _a34_loaded_entry(
            hass, [with_ver, no_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(with_ver["agt"])
            assert gateway_id is not None

            for device, sw_version in ((with_ver, with_ver["ver"]), (no_ver, None)):
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_naming_features_and_parallel_updates(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称取 IO 名称或键；支持开关与 p44 的三个参数。"""
        assert siren_module.PARALLEL_UPDATES == 0
        named = _a34_siren(name="Hall Alarm")
        unnamed = _a34_siren()
        unnamed.update({"me": "df_sr_unnamed", "name": "Unnamed Siren"})

        async with _a34_loaded_entry(hass, [named, unnamed]):
            registry = er.async_get(hass)
            for device, expected_name in ((named, "Hall Alarm"), (unnamed, "P1")):
                entity_id = _a34_entity_id(hass, device, "P1")
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name == expected_name
                features = (
                    SirenEntityFeature.TURN_ON
                    | SirenEntityFeature.TURN_OFF
                    | SirenEntityFeature.DURATION
                    | SirenEntityFeature.VOLUME_SET
                    | SirenEntityFeature.TONES
                )
                assert entry.supported_features == features
                entity = hass.data["entity_components"][SIREN_DOMAIN].get_entity(
                    entity_id
                )
                assert entity.has_entity_name is True

    @pytest.mark.asyncio
    async def test_turn_on_and_off_send_metadata_commands(self, hass: HomeAssistant):
        device = _a34_siren(on=False)
        client = _a34_client()

        async with _a34_loaded_entry(hass, [device], client):
            entity_id = _a34_entity_id(hass, device, "P1")
            assert hass.states.get(entity_id).state == STATE_OFF

            for service, command_name, state in (
                (SERVICE_TURN_ON, "on", STATE_ON),
                (SERVICE_TURN_OFF, "off", STATE_OFF),
            ):
                client.async_send_single_command.reset_mock()
                await _a34_call(hass, service, entity_id)

                expected = resolve_test_io_command(
                    device, "siren", "P1", command_name
                )
                client.async_send_single_command.assert_called_once_with(
                    device["agt"],
                    device["me"],
                    expected.idx,
                    expected.command_type,
                    expected.val,
                )
                assert hass.states.get(entity_id).state == state

    @pytest.mark.parametrize(
        ("service", "error", "translation_key", "reauth", "placeholders"),
        [
            (SERVICE_TURN_ON, 5, "command_failed", False, {"code": "5"}),
            (
                SERVICE_TURN_OFF,
                LifeSmartAuthError("expired", 10005),
                "auth_error",
                True,
                None,
            ),
            (
                SERVICE_TURN_ON,
                LifeSmartAPIError("boom", 10008),
                "api_error",
                False,
                None,
            ),
            (
                SERVICE_TURN_OFF,
                ConnectionResetError("lost"),
                "communication_error",
                False,
                None,
            ),
        ],
        ids=["command_failed", "auth_error", "api_error", "communication_error"],
    )
    @pytest.mark.asyncio
    async def test_command_error_mapping(
        self,
        hass: HomeAssistant,
        service,
        error,
        translation_key,
        reauth,
        placeholders,
    ):
        """T2：命令错误按类型映射；失败时状态不变，仅凭据错误发起 reauth。"""
        initially_on = service == SERVICE_TURN_OFF
        device = _a34_siren(on=initially_on)
        client = _a34_client()
        if isinstance(error, int):
            client.async_send_single_command.return_value = error
        else:
            client.async_send_single_command.side_effect = error

        async with _a34_loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _a34_entity_id(hass, device, "P1")
            before = hass.states.get(entity_id).state
            assert before == (STATE_ON if initially_on else STATE_OFF)

            with pytest.raises(HomeAssistantError) as exc_info:
                await _a34_call(hass, service, entity_id)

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
        """T3：设备缺失致不可用；该 IO 的推送不让实体恢复可用；回到设备表后实体可用并带上新状态。"""
        device = _a34_siren(on=False)

        async with _a34_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a34_entity_id(hass, device, "P1")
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
            assert hass.states.get(entity_id).state == STATE_ON

    @pytest.mark.asyncio
    async def test_missing_io_is_unknown_and_stays_available(
        self, hass: HomeAssistant
    ):
        """T3：设备数据里没有 P1 时实体照常创建，状态未知而非不可用。"""
        device = _a34_siren(on=None)

        async with _a34_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a34_entity_id(hass, device, "P1")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            with_io = copy.deepcopy(device)
            with_io["data"]["P1"] = {"type": 0x81, "val": 1}
            get_devices.return_value = [with_io]
            await _a34_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_ON

            get_devices.return_value = [device]
            await _a34_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN
