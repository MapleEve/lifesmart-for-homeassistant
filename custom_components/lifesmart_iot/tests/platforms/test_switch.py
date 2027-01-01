"""
LifeSmart 开关平台测试套件。

此测试套件专门测试 switch.py 中的开关平台功能，包括：
- 开关实体的设置和初始化
- 各种开关类型的支持（三路开关、智能插座、通用控制器、九路控制器）
- 开关状态控制（开启、关闭）
- 设备排除配置的处理
- 状态更新和回调处理
- 不同开关模式和设备类别的验证

测试使用结构化的类组织，每个类专注于特定的开关类型，
并包含详细的中文注释以确保可维护性。
"""

import copy
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN, SwitchDeviceClass
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_OFF, STATE_ON, STATE_OFF
from homeassistant.const import SERVICE_TURN_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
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
from custom_components.lifesmart_iot.switch import (
    async_setup_entry,
    build_switch_description,
)

# Gen2-only static resolver imports
from custom_components.lifesmart_iot.core.resolver import (
    get_device_resolver,
)
from ..utils.constants import (
    FRIENDLY_DEVICE_NAMES,
)
from ..utils.typed_factories import create_gen2_devices, create_mock_config_data
from ..utils.typed_factories import (
    create_dimmer_motion_controller_v1,
    create_traditional_switch_devices,
    create_smart_plug_devices,
    create_nature_switch_panel,
)
from ..utils.helpers import (
    assert_platform_entity_count_matches_devices,
    async_return_to_table,
    attach_hub,
    create_mock_hub,
    current_table,
    find_device_by_friendly_name,
    get_entity_unique_id,
    get_hub_id,
    get_loaded_entry_id,
    patched_hub_setup,
    resolve_test_io_command,
    validate_device_data,
    verify_platform_entity_count,
)


def get_platform_config(device, platform):
    return get_device_resolver().get_platform_config(device, platform)


def validate_device_support(device, platform):
    return bool(get_device_resolver().get_platform_config(device, platform))


def _assert_last_switch_command_matches_metadata(
    mock_client, device, sub_key, command_name
):
    """断言开关写入命令来自 Gen2 command metadata，而不是测试内硬编码协议值。"""
    expected = resolve_test_io_command(device, "switch", sub_key, command_name)
    mock_client.async_send_single_command.assert_called_with(
        device["agt"],
        device["me"],
        expected.idx,
        expected.command_type,
        expected.val,
    )


# ==================== 开关平台设置测试类 ====================


class TestSwitchSetup:
    """测试开关平台的设置和初始化功能。"""

    @pytest.mark.asyncio
    async def test_setup_all_switches(
        self,
        hass: HomeAssistant,
        setup_integration_switch_only: ConfigEntry,
        mock_switch_devices_only: list,
    ):
        """测试从conftest中成功设置所有开关实体。

        验证所有类型的开关设备都能正确创建和注册：
        - 3个三路开关 (sw_if3)
        - 1个智能插座 (sw_ol)
        - 3个自然风开关 (sw_nature)
        - 3个通用控制器开关模式 (generic_p_switch_mode)
        - 9个九路控制器 (sw_p9)
        总计19个开关实体。
        """
        # 使用 Gen2 static resolver 验证设备支持
        get_device_resolver()

        # 使用与switch-only集成fixture相同的当前Gen2设备覆盖集合。
        devices_list = mock_switch_devices_only

        # 验证设备数据完整性
        for device in devices_list:
            validate_device_data(device)

        # 使用 Gen2 static resolver 验证设备switch平台支持
        switch_supported_devices = []
        for device in devices_list:
            if validate_device_support(device, "switch"):
                switch_supported_devices.append(device)

        # 使用FRIENDLY_DEVICE_NAMES验证关键设备
        switch_friendly_names = [
            name
            for name, device_type in FRIENDLY_DEVICE_NAMES.items()
            if "switch" in device_type.lower() or "plug" in device_type.lower()
        ]

        for friendly_name in switch_friendly_names[:3]:  # 验证前3个
            device = find_device_by_friendly_name(
                switch_supported_devices, friendly_name
            )
            if device:
                assert device is not None, f"{friendly_name}设备应该存在"
                # Phase 3: 验证设备确实支持switch平台
                assert validate_device_support(
                    device, "switch"
                ), f"{friendly_name}设备应该支持switch平台"

        # 验证平台实体数量
        verify_platform_entity_count(hass, SWITCH_DOMAIN, switch_supported_devices)
        assert_platform_entity_count_matches_devices(
            hass, SWITCH_DOMAIN, switch_supported_devices
        )

        assert hass.states.get("switch.nine_switch_p4") is not None

    @pytest.mark.asyncio
    async def test_setup_with_exclusions(
        self,
        hass: HomeAssistant,
        mock_client: AsyncMock,
        mock_config_data: dict,
    ):
        """测试设备和Hub可以从设置中排除。

        验证排除配置功能：
        - 通过CONF_EXCLUDE_ITEMS排除特定设备
        - 通过CONF_EXCLUDE_AGTS排除特定Hub
        - 确保排除的设备不会创建实体
        - 验证剩余设备正确创建
        """
        # 1. 创建一个带有自定义排除选项的 ConfigEntry
        custom_options = {
            CONF_EXCLUDE_ITEMS: "sw_ol, sw_p9",  # Exclude Outlet and 9-way
            CONF_EXCLUDE_AGTS: "excluded_hub",  # Exclude Power Plug
        }
        entry_with_exclusions = MockConfigEntry(
            domain=DOMAIN,
            data=mock_config_data,
            options=custom_options,
            entry_id="exclusion_test_entry",
        )

        # 使用 Gen2 static resolver 创建和验证设备
        get_device_resolver()

        # 使用当前Gen2 switch覆盖集合，并验证排除逻辑。
        all_devices = create_gen2_devices(
            ["SL_SW_IF3", "SL_SW_IF3", "SL_OL", "SL_P", "SL_P_SW"]
        ) + [create_nature_switch_panel()]
        mock_lifesmart_devices = []
        for device in all_devices:
            if validate_device_support(device, "switch"):
                mock_lifesmart_devices.append(device)
        mock_hub = create_mock_hub(mock_lifesmart_devices, mock_client)
        mock_hub.get_exclude_config.return_value = (
            {"sw_ol", "SL_P_SW"},  # exclude_devices
            {"excluded_hub"},  # exclude_hubs
        )

        attach_hub(hass, mock_hub, entry_with_exclusions)

        # 3. 调用被测试的函数
        # async_add_entities is a synchronous function, not a coroutine.
        async_add_entities = MagicMock()
        await async_setup_entry(hass, entry_with_exclusions, async_add_entities)

        # 4. 断言
        # 预期: 6 (two SL_SW_IF3) + 3 (SL_P switch mode) + 3 (SL_NATURE switch mode)
        # （PDF p62：SL_P 的 P1 现为只读诊断传感器，不再创建延迟关闭开关）
        created_entities = async_add_entities.call_args[0][0]
        assert len(created_entities) == 12

        entity_ids = {entity.unique_id for entity in created_entities}
        assert not any("sw_ol" in eid for eid in entity_ids)
        assert not any("SL_P_SW" in eid for eid in entity_ids)
        assert not any("excluded_hub" in eid for eid in entity_ids)


# ==================== 标准三路开关测试类 ====================


class TestStandardSwitch:
    """测试标准三路开关 (SL_SW_IF3) 的功能。"""

    @pytest.mark.asyncio
    async def test_initial_properties_and_control(
        self, hass: HomeAssistant, setup_integration_switch_only, mock_client: AsyncMock
    ):
        """测试开关实体的初始属性和控制功能。

        验证：
        - 实体存在性和初始状态
        - 设备类型正确设置
        - 控制命令正确传递
        - 状态更新机制正常
        """
        # 使用 Gen2 static resolver 查找和验证三路开关设备
        get_device_resolver()
        devices = create_traditional_switch_devices()

        # 使用 Gen2 static resolver 查找支持switch平台的SL_SW_IF3设备
        switch_device = None
        for device in devices:
            if device.get("devtype") == "SL_SW_IF3" and validate_device_support(
                device, "switch"
            ):
                switch_device = device
                break

        assert switch_device is not None, "应该找到三路开关测试设备"

        # 验证 Gen2 static resolver 可以解析设备配置
        platform_config = get_platform_config(switch_device, "switch")
        assert platform_config is not None, "Gen2 resolver 应该能解析switch平台配置"

        # 构建实体ID（基于设备实际数据）
        sub_name = switch_device["data"]["L1"].get("name", "L1")
        entity_id = (
            f"switch.{switch_device['name'].lower().replace(' ', '_')}_"
            f"{sub_name.lower().replace(' ', '_')}"
        )

        # 测试初始属性
        state = hass.states.get(entity_id)
        assert state is not None, "开关实体应存在"
        assert state.state == STATE_ON, "初始状态应为开启"
        assert (
            state.attributes.get("device_class") == SwitchDeviceClass.SWITCH
        ), "设备类别应为开关"

        # 测试控制功能
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )
        assert (
            hass.states.get(entity_id).state == STATE_OFF
        ), "关闭服务调用后状态应为关闭"

        # 验证底层命令来自 Gen2 metadata dispatch（不恢复 legacy helper）
        _assert_last_switch_command_matches_metadata(
            mock_client, switch_device, "L1", "off"
        )

        # 测试状态更新
        unique_id = get_entity_unique_id(hass, entity_id)
        async_dispatcher_send(
            hass,
            push_signal(setup_integration_switch_only.entry_id, unique_id),
            {"type": CMD_TYPE_ON},
        )
        await hass.async_block_till_done()
        assert (
            hass.states.get(entity_id).state == STATE_ON
        ), "接收dispatcher更新后状态应为开启"


# ==================== 智能插座测试类 ====================


class TestSmartOutlet:
    """测试智能插座 (SL_OL) 的功能。"""

    @pytest.mark.asyncio
    async def test_initial_properties_and_control(
        self, hass: HomeAssistant, setup_integration_switch_only, mock_client: AsyncMock
    ):
        """测试智能插座的初始属性和控制功能。

        验证：
        - 实体存在性和初始状态
        - 设备类型为插座
        - 控制命令正确传递
        """
        # 使用 Gen2 static resolver 查找和验证智能插座设备
        get_device_resolver()
        devices = create_smart_plug_devices()

        # 使用 Gen2 static resolver 查找支持switch平台的SL_OL设备
        outlet_device = None
        for device in devices:
            if device.get("devtype") == "SL_OL" and validate_device_support(
                device, "switch"
            ):
                outlet_device = device
                break

        assert outlet_device is not None, "应该找到智能插座测试设备"

        # 验证 Gen2 static resolver 可以解析设备配置
        platform_config = get_platform_config(outlet_device, "switch")
        assert platform_config is not None, "Gen2 resolver 应该能解析switch平台配置"

        # 构建实体ID（基于设备实际数据）
        entity_id = f"switch.{outlet_device['name'].lower().replace(' ', '_')}_o"

        # 测试初始属性
        state = hass.states.get(entity_id)
        assert state is not None, "插座实体应存在"
        assert state.state == STATE_ON, "初始状态应为开启"
        assert (
            state.attributes.get("device_class") == SwitchDeviceClass.OUTLET
        ), "设备类别应为插座"

        # 测试控制功能
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        # 验证底层命令来自 Gen2 metadata dispatch（不恢复 legacy helper）
        _assert_last_switch_command_matches_metadata(
            mock_client, outlet_device, "O", "off"
        )


# ==================== 通用控制器开关模式测试类 ====================


class TestGenericControllerAsSwitch:
    """测试通用控制器 (SL_P) 在三路开关模式下的功能。"""

    @pytest.mark.parametrize(
        ("sub_key", "expected_initial_state"),
        [
            ("P2", STATE_ON),
            ("P3", STATE_OFF),
            ("P4", STATE_ON),
        ],
        ids=[
            "GenControllerChannelP2On",
            "GenControllerChannelP3Off",
            "GenControllerChannelP4On",
        ],
    )
    @pytest.mark.asyncio
    async def test_channel_behavior(
        self,
        hass: HomeAssistant,
        mock_client: AsyncMock,
        setup_integration_switch_only,
        sub_key: str,
        expected_initial_state: str,
    ):
        """测试通用控制器各通道的行为。

        验证不同通道：
        - P2通道初始状态为开启
        - P3通道初始状态为关闭
        - P4通道初始状态为开启
        - 关闭服务调用正确传递参数
        """
        # 使用 Gen2 static resolver 查找和验证通用控制器设备
        get_device_resolver()
        devices = create_gen2_devices(["SL_P"])

        # 使用 Gen2 static resolver 查找支持switch平台的SL_P设备
        controller_device = None
        for device in devices:
            if device.get("devtype") == "SL_P" and validate_device_support(
                device, "switch"
            ):
                controller_device = device
                break

        assert controller_device is not None, "应该找到通用控制器测试设备"

        # 验证 Gen2 static resolver 可以解析设备配置
        platform_config = get_platform_config(controller_device, "switch")
        assert platform_config is not None, "Gen2 resolver 应该能解析switch平台配置"

        # 构建实体ID（基于设备实际数据）
        entity_id_suffix = sub_key.lower()
        entity_id = f"switch.{controller_device['name'].lower().replace(' ', '_')}_{entity_id_suffix}"

        # 测试初始状态
        state = hass.states.get(entity_id)
        assert state is not None, f"Entity {entity_id} not found"
        assert (
            state.state == expected_initial_state
        ), f"初始状态应为 {expected_initial_state}"

        # 测试控制功能
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )

        # 验证底层命令来自 Gen2 metadata dispatch（不恢复 legacy helper）
        _assert_last_switch_command_matches_metadata(
            mock_client, controller_device, sub_key, "off"
        )


# ==================== 九路控制器测试类 ====================


class TestNineWayController:
    """测试九路开关控制器 (SL_P_SW) 的功能。"""

    @pytest.mark.parametrize(
        ("sub_key", "expected_initial_state"),
        [
            ("P1", STATE_ON),
            ("P8", STATE_OFF),
            ("P9", STATE_ON),
        ],
        ids=["NineWayChannelP1On", "NineWayChannelP8Off", "NineWayChannelP9On"],
    )
    @pytest.mark.asyncio
    async def test_channel_behavior(
        self,
        hass: HomeAssistant,
        mock_client: AsyncMock,
        setup_integration_switch_only,
        sub_key: str,
        expected_initial_state: str,
    ):
        """测试九路控制器各通道的行为。

        验证不同通道：
        - P1通道初始状态为开启
        - P8通道初始状态为关闭
        - P9通道初始状态为开启
        - 关闭服务调用正确传递到对应通道
        """
        # 使用 Gen2 static resolver 查找和验证九路控制器设备
        get_device_resolver()
        devices = create_gen2_devices(["SL_P_SW"])

        # 使用 Gen2 static resolver 查找支持switch平台的SL_P_SW设备
        controller_device = None
        for device in devices:
            if device.get("devtype") == "SL_P_SW" and validate_device_support(
                device, "switch"
            ):
                controller_device = device
                break

        assert controller_device is not None, "应该找到九路控制器测试设备"

        # 验证 Gen2 static resolver 可以解析设备配置
        platform_config = get_platform_config(controller_device, "switch")
        assert platform_config is not None, "Gen2 resolver 应该能解析switch平台配置"

        # 构建实体ID（基于设备实际数据）
        entity_id_suffix = sub_key.lower()
        entity_id = f"switch.{controller_device['name'].lower().replace(' ', '_')}_{entity_id_suffix}"

        # 测试初始状态
        state = hass.states.get(entity_id)
        assert state is not None, f"Entity {entity_id} not found"
        assert (
            state.state == expected_initial_state
        ), f"初始状态应为 {expected_initial_state}"

        # 测试控制功能
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )

        # 验证底层命令来自 Gen2 metadata dispatch（不恢复 legacy helper）
        _assert_last_switch_command_matches_metadata(
            mock_client, controller_device, sub_key, "off"
        )


# ==================== A3-2 合同测试 ====================

_A32_HUB_ENTRY_ID = "switch_a32_entry"


def _a32_client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _a32_outlet(on: bool | None = True) -> dict:
    """SL_OL 工厂设备；on 为 None 时去掉 O 的数据。"""
    device = create_gen2_devices(["SL_OL"])[0]
    if on is None:
        del device["data"]["O"]
    else:
        device["data"]["O"] = {"type": 0x81 if on else 0x80, "val": int(on)}
    return device


def _a32_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取开关实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        SWITCH_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], io_key),
    )


async def _a32_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a32_loaded_entry(hass, devices, client=None, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A32_HUB_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _a32_client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                        new=_a32_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _a32_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


class TestSwitchA32Contracts:
    """A3-2：开关平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """N4：设备注册表条目的厂商、标识符、上级网关与固件版本。"""
        with_ver = _a32_outlet()
        no_ver = _a32_outlet()
        no_ver.update({"me": "sw_ol_nover", "name": "No Ver Outlet"})
        del no_ver["ver"]
        blank_ver = _a32_outlet()
        blank_ver.update({"me": "sw_ol_blank", "name": "Blank Ver Outlet", "ver": ""})

        async with _a32_loaded_entry(
            hass, [with_ver, no_ver, blank_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(with_ver["agt"])
            assert gateway_id is not None

            for device, sw_version in (
                (with_ver, with_ver["ver"]),
                (no_ver, None),
                (blank_ver, None),
            ):
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_missing_io_data_creates_unknown_available_entity(
        self, hass: HomeAssistant
    ):
        """N14：设备数据里没有 O 时实体仍创建，状态未知而非不可用。"""
        device = _a32_outlet(on=None)

        async with _a32_loaded_entry(hass, [device]):
            entity_id = _a32_entity_id(hass, device, "O")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_global_refresh_availability_and_missing_io(
        self, hass: HomeAssistant
    ):
        """N16：全局刷新按设备表更新可用性；IO 缺失为未知，设备缺失为不可用。"""
        device = _a32_outlet(on=False)

        async with _a32_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a32_entity_id(hass, device, "O")
            assert hass.states.get(entity_id).state == STATE_OFF

            without_io = copy.deepcopy(device)
            del without_io["data"]["O"]
            get_devices.return_value = [without_io]
            await _a32_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            get_devices.return_value = []
            await _a32_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            restored = copy.deepcopy(device)
            restored["data"]["O"] = {"type": 0x81, "val": 1}
            get_devices.return_value = [restored]
            await _a32_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_ON

    @pytest.mark.asyncio
    async def test_push_while_missing_keeps_unavailable(
        self, hass: HomeAssistant
    ):
        """N16b：设备缺失致不可用后，该 IO 的推送不让实体恢复可用；回到设备表后实体可用并带上新状态。"""
        device = _a32_outlet(on=False)

        async with _a32_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a32_entity_id(hass, device, "O")
            table = current_table(hass)
            get_devices.return_value = []
            await _a32_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            unique_id = get_entity_unique_id(hass, entity_id)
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
    async def test_no_legacy_extra_state_attributes(self, hass: HomeAssistant):
        """N17：开关状态属性不再带 agt、me、idx。"""
        device = _a32_outlet()

        async with _a32_loaded_entry(hass, [device]):
            state = hass.states.get(_a32_entity_id(hass, device, "O"))
            assert state is not None
            assert not {"agt", "me", "idx"} & set(state.attributes)

    @pytest.mark.parametrize(
        ("service", "error", "translation_key", "reauth", "placeholders"),
        [
            (
                SERVICE_TURN_ON,
                LifeSmartAuthError("expired", 10005),
                "auth_error",
                True,
                None,
            ),
            (
                SERVICE_TURN_OFF,
                LifeSmartAPIError("boom", 10008),
                "api_error",
                False,
                None,
            ),
            (
                SERVICE_TURN_ON,
                ConnectionResetError("lost"),
                "communication_error",
                False,
                None,
            ),
            (SERVICE_TURN_OFF, 17, "command_failed", False, {"code": "17"}),
        ],
        ids=["auth_error", "api_error", "communication_error", "command_failed"],
    )
    @pytest.mark.asyncio
    async def test_turn_on_off_command_error_mapping(
        self,
        hass: HomeAssistant,
        service,
        error,
        translation_key,
        reauth,
        placeholders,
    ):
        """N22：开关命令的错误映射；失败时状态不变，仅凭据错误发起 reauth。"""
        initially_on = service == SERVICE_TURN_OFF
        device = _a32_outlet(on=initially_on)
        client = _a32_client()
        if isinstance(error, int):
            client.async_send_single_command.return_value = error
        else:
            client.async_send_single_command.side_effect = error

        async with _a32_loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _a32_entity_id(hass, device, "O")
            before = hass.states.get(entity_id).state
            assert before == (STATE_ON if initially_on else STATE_OFF)

            with pytest.raises(HomeAssistantError) as exc_info:
                await hass.services.async_call(
                    SWITCH_DOMAIN,
                    service,
                    {ATTR_ENTITY_ID: entity_id},
                    blocking=True,
                )

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)
            assert hass.states.get(entity_id).state == before

    @pytest.mark.asyncio
    async def test_sl_alm_p2_on_off_commands(self, hass: HomeAssistant):
        """SL_ALM 的 P2 作为开关：on 下发 0x81/1，off 下发 0x80/0。"""
        agt, me = get_hub_id(0), "alm_a32"
        device = {
            "agt": agt,
            "me": me,
            "devtype": "SL_ALM",
            "name": "Alarm",
            "data": {
                "P1": {"type": 0x80, "val": 0},
                "P2": {"type": 0x80, "val": 0},
            },
        }
        client = _a32_client()

        async with _a32_loaded_entry(hass, [device], client):
            entity_id = _a32_entity_id(hass, device, "P2")
            assert entity_id is not None

            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
            client.async_send_single_command.assert_called_with(agt, me, "P2", 0x81, 1)

            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
            client.async_send_single_command.assert_called_with(agt, me, "P2", 0x80, 0)

    @pytest.mark.asyncio
    async def test_v_fresh_p_has_climate_and_select_instead_of_switch(
        self, hass: HomeAssistant
    ):
        """规格书第 59 页：V_FRESH_P 的开关 O 由温控实体承担（与 main 的设备级标识
        一致），MODE 的 2-3 位为选项实体，两者都不是开关实体。"""
        device = {
            "agt": get_hub_id(0),
            "me": "fresh_a32",
            "devtype": "V_FRESH_P",
            "name": "Fresh",
            "data": {"O": {"type": 0x80, "val": 0}, "MODE": {"type": 0, "val": 1}},
        }

        async with _a32_loaded_entry(hass, [device]):
            assert _a32_entity_id(hass, device, "O") is None
            assert _a32_entity_id(hass, device, "MODE") is None
            registry = er.async_get(hass)
            for platform, io_key in (("climate", None), ("select", "MODE_function")):
                assert registry.async_get_entity_id(
                    platform,
                    DOMAIN,
                    generate_unique_id(
                        device["devtype"], device["agt"], device["me"], io_key
                    ),
                )

    @pytest.mark.asyncio
    async def test_dimmer_indicator_switch_is_config_entity_with_on_off(
        self, hass: HomeAssistant
    ):
        """SL_SW_DM1 V1 P2（p14 指示灯）：配置类开关，开 0x81/1、关 0x80/0。"""
        device = create_dimmer_motion_controller_v1()
        agt, me = device["agt"], device["me"]
        client = _a32_client()

        async with _a32_loaded_entry(hass, [device], client):
            entity_id = _a32_entity_id(hass, device, "P2")
            assert entity_id is not None
            entity_entry = er.async_get(hass).async_get(entity_id)
            assert entity_entry.entity_category is EntityCategory.CONFIG

            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
            client.async_send_single_command.assert_called_with(agt, me, "P2", 0x81, 1)

            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
            client.async_send_single_command.assert_called_with(agt, me, "P2", 0x80, 0)

    @pytest.mark.asyncio
    async def test_v_485_p_wildcard_switch_expands_numeric_lx_only(
        self, hass: HomeAssistant
    ):
        """V_485_P 规格 ``Lx(x取值为数字)``：L* 只按数据里的 L1/L2 展开。

        创建 O、L1、L2；不创建字面量 L*，也不匹配无数字后缀的 L 与 LX。
        """
        agt, me = get_hub_id(0), "rs485_a32"
        device = {
            "agt": agt,
            "me": me,
            "devtype": "V_485_P",
            "name": "RS485",
            "data": {
                "O": {"type": 0x80, "val": 0},
                "L1": {"type": 0x80, "val": 0},
                "L2": {"type": 0x81, "val": 1},
                "L": {"type": 0x80, "val": 0},
                "LX": {"type": 0x80, "val": 0},
            },
        }
        client = _a32_client()

        async with _a32_loaded_entry(hass, [device], client):
            for io_key in ("O", "L1", "L2"):
                assert _a32_entity_id(hass, device, io_key) is not None
            for io_key in ("L*", "L", "LX"):
                assert _a32_entity_id(hass, device, io_key) is None

            entity_id = _a32_entity_id(hass, device, "L1")
            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
            client.async_send_single_command.assert_called_with(agt, me, "L1", 0x81, 1)

            await hass.services.async_call(
                SWITCH_DOMAIN,
                SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
            client.async_send_single_command.assert_called_with(agt, me, "L1", 0x80, 0)


class TestBuildSwitchDescriptionEntityCategory:
    """build_switch_description 的 entity_category 取值规则。"""

    def test_declared_config_category_is_wired(self):
        description = build_switch_description(
            "P2",
            {"processor_type": "type_bit_0_switch", "entity_category": "config"},
        )

        assert description.entity_category is EntityCategory.CONFIG

    def test_undeclared_category_is_none(self):
        description = build_switch_description(
            "P1", {"processor_type": "type_bit_0_switch"}
        )

        assert description.entity_category is None

    def test_invalid_category_raises(self):
        with pytest.raises(ValueError):
            build_switch_description(
                "P2",
                {"processor_type": "type_bit_0_switch", "entity_category": "bad"},
            )

    def test_dimmer_spec_p2_declares_config_category(self):
        """规格里 SL_SW_DM1 的 switch.P2 声明 entity_category=config。"""
        io_config = (get_device_resolver().get_platform_config(create_dimmer_motion_controller_v1(), "switch") or {}).get("P2")

        assert io_config["entity_category"] == "config"
        assert (
            build_switch_description("P2", io_config).entity_category
            is EntityCategory.CONFIG
        )


class TestBuildSwitchDescriptionCommands:
    """build_switch_description 的命令构造：type_from_state 与非 bool 拒绝。"""

    @staticmethod
    def _config(**cmd_meta) -> dict:
        return {
            "processor_type": "type_bit_0_switch",
            "commands": {"set_config_keep": cmd_meta},
        }

    def test_type_from_state_command_has_no_fixed_type(self):
        description = build_switch_description(
            "P1", self._config(type_from_state=True)
        )

        command = description.ios["P1"].commands["set_config_keep"]
        assert command.type_from_state is True
        assert command.cmd_type is None
        assert command.val is None
        assert command.non_volatile is False

    def test_fixed_type_command_defaults(self):
        description = build_switch_description(
            "P1", self._config(type=CMD_TYPE_ON, val=1)
        )

        command = description.ios["P1"].commands["set_config_keep"]
        assert command.type_from_state is False
        assert command.cmd_type == CMD_TYPE_ON
        assert command.val == 1
        assert command.non_volatile is False

    @pytest.mark.parametrize("bad_value", [1, 0, "true", None])
    def test_non_bool_type_from_state_is_rejected(self, bad_value):
        with pytest.raises(ValueError, match="non-bool type_from_state"):
            build_switch_description("P1", self._config(type_from_state=bad_value))

    @pytest.mark.parametrize("bad_value", [1, 0, "true", None])
    def test_non_bool_non_volatile_is_rejected(self, bad_value):
        with pytest.raises(ValueError, match="non-bool non_volatile"):
            build_switch_description(
                "P1", self._config(type=CMD_TYPE_ON, non_volatile=bad_value)
            )

    def test_type_and_type_from_state_together_are_rejected(self):
        with pytest.raises(ValueError, match="declares both type and type_from_state"):
            build_switch_description(
                "P1", self._config(type=CMD_TYPE_ON, type_from_state=True)
            )


def test_every_declared_switch_io_config_builds_a_description():
    """静态规格里的 switch IO（含按位开关）都能按真实 IO 名构造描述。"""
    declared = [
        (devtype, io_key, io_config)
        for devtype, spec in DEVICE_SPECS_DATA.items()
        for container in (spec, *spec.get("version_modes", {}).values())
        for io_key, io_config in container.get("platforms", {})
        .get("switch", {})
        .get("io_configs", {})
        .items()
    ]

    assert any("bit" in io_config for _, _, io_config in declared)
    for devtype, io_key, io_config in declared:
        description = build_switch_description(io_key, io_config)
        io_name = io_config.get("io", io_key)
        assert description.key == io_key, devtype
        assert description.io == io_name, devtype
        assert list(description.ios) == [io_name], devtype
        assert description.ios[io_name].processor_type, devtype
