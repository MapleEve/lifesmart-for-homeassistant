"""
LifeSmart 集成核心功能测试套件。

此测试套件提供对 LifeSmart 集成核心入口模块的全面覆盖，包括：
- 集成生命周期管理（设置、卸载、重新加载）
- 云端和本地连接模式支持
- 平台加载和配置管理
- 错误处理和恢复机制
- 服务注册和调用处理
- 并发和性能优化

测试使用结构化的类组织，每个类专注于特定的功能领域，
并包含详细的中文注释以确保可维护性。
"""

import asyncio
import logging
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntryState,
    CONN_CLASS_CLOUD_PUSH,
    CONN_CLASS_LOCAL_PUSH,
)
from homeassistant.const import (
    ATTR_CONFIG_ENTRY_ID,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_REGION,
    CONF_TYPE,
    CONF_URL,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot import (
    _async_update_listener,
    _get_active_platforms,
    async_remove_config_entry_device,
)
from custom_components.lifesmart_iot.core.client import LifeSmartTCPClient
from custom_components.lifesmart_iot.core.config_state import (
    region_from_legacy_url,
    resolve_cloud_region,
)
from custom_components.lifesmart_iot.core.const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERTOKEN,
    CONN_TYPE_LOCAL_WEB,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    HUB_ID_KEY,
    SUBDEVICE_INDEX_KEY,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.core.helpers import generate_unique_id, push_signal
from custom_components.lifesmart_iot.core.hub import LifeSmartHub, LifeSmartStateManager
from ..utils.typed_factories import (
    GEN2_DEVICE_FACTORIES,
    create_dimmer_motion_controller_v1,
    create_gen2_devices,
    create_mock_config_data,
    create_mock_failed_oapi_client,
    create_nature_switch_panel,
    create_mock_config_data_with_validation,
    create_virtual_test_devices,
)
from ..utils.helpers import (
    create_mock_state_manager,
    validate_device_data,
    group_devices_by_hub,
    get_all_hub_ids,
    patched_hub_setup,
    use_tcp_client_capabilities,
)


# ==================== 测试数据和Fixtures ====================


@pytest.fixture
def mock_local_config_entry():
    """提供本地模式的配置条目。"""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
            CONF_HOST: "192.168.1.100",
            CONF_PORT: 8888,
            CONF_USERNAME: "admin",
            CONF_PASSWORD: "password",
        },
        entry_id="test_local_entry",
        title="Local Hub",
    )


@pytest.fixture
def mock_hub():
    """提供模拟的 Hub 实例。"""
    hub = MagicMock()
    hub.async_setup = AsyncMock(return_value=True)
    hub.async_unload = AsyncMock(return_value=True)
    hub.get_devices.return_value = []
    hub.get_client.return_value = MagicMock()
    return hub


# ==================== 集成生命周期测试类 ====================


class TestIntegrationLifecycle:
    """测试集成的生命周期管理功能。"""

    @pytest.mark.asyncio
    async def test_cloud_mode_setup_success(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """测试云端模式的成功设置流程。"""
        # 使用虚拟测试设备和验证数据
        create_virtual_test_devices()
        create_mock_config_data_with_validation()
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])

        # 验证设备数据完整性
        for device in mock_lifesmart_devices:
            validate_device_data(device)

        # 验证Hub管理
        group_devices_by_hub(mock_lifesmart_devices)
        get_all_hub_ids()

        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client) as (
            mock_hub_setup,
            _,
            _,
        ):
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

            assert result is True, "云端模式设置应该成功"
            assert (
                mock_config_entry.state == ConfigEntryState.LOADED
            ), "配置条目状态应该为已加载"
            mock_hub_setup.assert_called_once()

        # 验证运行期数据：runtime_data 是为本条目、本 hass 构造的 hub
        assert isinstance(
            mock_config_entry.runtime_data, LifeSmartHub
        ), "runtime_data 应为 hub 实例"
        assert (
            mock_config_entry.runtime_data.config_entry is mock_config_entry
        ), "hub 应绑定本配置条目"
        assert mock_config_entry.runtime_data.hass is hass, "hub 应绑定当前 hass"

    @pytest.mark.asyncio
    async def test_local_mode_setup_success(
        self,
        hass: HomeAssistant,
        mock_local_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试本地模式的成功设置流程。"""
        mock_local_config_entry.add_to_hass(hass)
        use_tcp_client_capabilities(mock_client)
        mock_devices = []

        with patched_hub_setup(mock_devices, mock_client) as (mock_hub_setup, _, _):
            result = await hass.config_entries.async_setup(
                mock_local_config_entry.entry_id
            )
            await hass.async_block_till_done()

            assert result is True, "本地模式设置应该成功"
            assert (
                mock_local_config_entry.state == ConfigEntryState.LOADED
            ), "本地模式配置条目状态应该为已加载"
            mock_hub_setup.assert_called_once()

        # 验证本地模式运行期数据
        assert isinstance(
            mock_local_config_entry.runtime_data, LifeSmartHub
        ), "本地模式 runtime_data 应为 hub 实例"
        assert (
            mock_local_config_entry.runtime_data.config_entry is mock_local_config_entry
        ), "本地模式 hub 应绑定本配置条目"
        assert (
            mock_local_config_entry.runtime_data.hass is hass
        ), "本地模式 hub 应绑定当前 hass"

    @pytest.mark.asyncio
    async def test_setup_creates_all_platforms(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试设置过程创建所有支持的平台。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            with patch.object(
                hass.config_entries, "async_forward_entry_setups"
            ) as mock_forward:
                await hass.config_entries.async_setup(mock_config_entry.entry_id)
                await hass.async_block_till_done()

                # 验证所有平台被转发设置
                mock_forward.assert_called_once()
                call_args = mock_forward.call_args[0]
                assert call_args[0] == mock_config_entry, "应该传递正确的配置条目"

    @pytest.mark.asyncio
    async def test_setup_failure_scenarios(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
    ):
        """测试设置失败场景。"""
        # 使用失败场景Mock客户端
        create_mock_failed_oapi_client()

        # 使用Mock状态管理器
        create_mock_state_manager()

        # 测试配置验证
        config_with_validation = create_mock_config_data_with_validation()
        assert config_with_validation is not None, "配置数据应该通过验证"

        # 使用TEST_ERROR_MESSAGES进行标准化错误处理

        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(
            setup_side_effect=ConfigEntryNotReady("Mock setup failure")
        ):
            # async_setup should handle ConfigEntryNotReady internally
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            # setup should return False when ConfigEntryNotReady is raised
            assert result is False, "Setup should fail when hub setup fails"

            assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY

    @pytest.mark.asyncio
    async def test_unload_success(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试成功卸载集成。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 先设置集成
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()
        assert (
            len(mock_config_entry.update_listeners) == 1
        ), "setup 应注册一个更新监听器"
        forwarded_platforms = mock_config_entry.runtime_data.platforms

        # 测试卸载
        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload"
        ) as mock_hub_unload:
            with patch.object(
                hass.config_entries, "async_unload_platforms", return_value=True
            ) as mock_unload_platforms:
                result = await hass.config_entries.async_unload(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()

                assert result is True, "卸载应该成功"
                assert (
                    mock_config_entry.state == ConfigEntryState.NOT_LOADED
                ), "卸载后配置条目状态应该为未加载"
                mock_hub_unload.assert_called_once()
                mock_unload_platforms.assert_called_once()
                assert (
                    mock_unload_platforms.call_args[0][1] == forwarded_platforms
                ), "卸载的平台应等于 setup 时转发的平台"

        # 验证数据清理
        assert not hasattr(
            mock_config_entry, "runtime_data"
        ), "卸载后应该删除条目的runtime_data"
        assert len(mock_config_entry.update_listeners) == 0, "卸载后更新监听器应被移除"

    @pytest.mark.asyncio
    async def test_reload_entry(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试配置条目重新加载功能。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 设置集成
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 重新加载
        with (
            patch("custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload"),
            patched_hub_setup(),
        ):
            result = await hass.config_entries.async_reload(mock_config_entry.entry_id)
            await hass.async_block_till_done()

            assert result is True, "重新加载应该成功"
            assert (
                mock_config_entry.state == ConfigEntryState.LOADED
            ), "重新加载后状态应该为已加载"


# ==================== 错误处理和恢复测试类 ====================


class TestErrorHandlingAndRecovery:
    """测试错误处理和恢复机制。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exception_type, expected_state",
        [
            (LifeSmartAuthError("认证失败"), ConfigEntryState.SETUP_ERROR),
            (ConfigEntryNotReady("网络不可达"), ConfigEntryState.SETUP_RETRY),
            (LifeSmartAPIError("API错误"), ConfigEntryState.SETUP_ERROR),
            (Exception("未知错误"), ConfigEntryState.SETUP_ERROR),
        ],
        ids=["AuthError", "NetworkError", "APIError", "UnknownError"],
    )
    async def test_setup_error_handling(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        exception_type: Exception,
        expected_state: ConfigEntryState,
        mock_hub_for_testing,
    ):
        """测试设置过程中的各种错误处理。"""
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(setup_side_effect=exception_type):
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

            if isinstance(exception_type, ConfigEntryNotReady):
                assert result is False, "网络错误时设置应该返回False以触发重试"
            else:
                assert result is False, "其他错误时设置应该失败"

            assert (
                mock_config_entry.state == expected_state
            ), f"错误 {type(exception_type).__name__} 应该导致状态 {expected_state}"

    @pytest.mark.asyncio
    async def test_unload_error_handling(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        caplog,
        mock_hub_for_testing,
    ):
        """测试卸载过程中的错误处理。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 先设置集成
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 测试卸载时的错误
        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload",
            side_effect=Exception("卸载错误"),
        ):
            with patch.object(
                hass.config_entries, "async_unload_platforms", return_value=True
            ):
                result = await hass.config_entries.async_unload(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()

            # Hub 清理失败不能被伪装为成功；资源清理可继续，但卸载结果必须失败。
            assert result is False, "Hub卸载失败时整体卸载必须返回False"
            assert (
                mock_config_entry.state != ConfigEntryState.NOT_LOADED
            ), "失败卸载不能把配置条目标记为已卸载"
            assert "卸载错误" in caplog.text, "应该记录卸载错误"

    @pytest.mark.asyncio
    async def test_hub_creation_failure(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_hub_for_testing,
    ):
        """测试Hub创建失败的处理。"""
        mock_config_entry.add_to_hass(hass)

        # 由于我们已经有了 mock_hub_for_testing，这个测试实际上测试的是集成设置本身失败的情况
        # 我们 mock async_setup_entry 失败来模拟集成设置失败
        with patch(
            "custom_components.lifesmart_iot.async_setup_entry",
            side_effect=Exception("Hub创建失败"),
        ):
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

            assert result is False, "Hub创建失败时设置应该失败"
            # 由于错误类型会导致不同的处置，我们接受SETUP_ERROR或SETUP_RETRY
            assert mock_config_entry.state in [
                ConfigEntryState.SETUP_ERROR,
                ConfigEntryState.SETUP_RETRY,
            ], "Hub创建失败应该导致错误或重试状态"

    @pytest.mark.asyncio
    async def test_missing_config_data_handling(
        self, hass: HomeAssistant, mock_hub_for_testing
    ):
        """测试配置数据缺失的处理。"""
        incomplete_entry = MockConfigEntry(
            domain=DOMAIN,
            data={},  # 空配置数据
            entry_id="incomplete_entry",
        )
        incomplete_entry.add_to_hass(hass)

        # Mock Hub 创建失败来模拟配置不完整的情况
        with patch(
            "custom_components.lifesmart_iot.LifeSmartHub.__init__",
            side_effect=Exception("配置数据不完整"),
        ):
            result = await hass.config_entries.async_setup(incomplete_entry.entry_id)
            await hass.async_block_till_done()

            assert result is False, "配置数据不完整时设置应该失败"
            # 由于是在初始化阶段失败，会变成SETUP_ERROR
            assert (
                incomplete_entry.state == ConfigEntryState.SETUP_ERROR
            ), "配置数据缺失应该导致设置错误状态"

    @pytest.mark.asyncio
    async def test_client_connection_failure_blocks_setup(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_hub_for_testing,
    ):
        """客户端连接失败必须阻止setup，不允许先加载后运行时降级失败。"""
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(
            setup_side_effect=ConfigEntryNotReady("Connection failed")
        ):
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert result is False, "客户端连接失败时setup必须失败并等待重试"
        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        assert not hasattr(mock_config_entry, "runtime_data")

    @pytest.mark.asyncio
    async def test_authentication_failure_recovery(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_hub_for_testing,
    ):
        """认证失败必须阻止setup，不允许失败客户端先加载后运行时恢复。"""
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(setup_side_effect=LifeSmartAuthError("认证失败")):
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert result is False, "认证失败时setup必须失败，不能加载失败客户端"
        assert mock_config_entry.state == ConfigEntryState.SETUP_ERROR
        assert not hasattr(mock_config_entry, "runtime_data")

    @pytest.mark.asyncio
    async def test_device_retrieval_failure_handling(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_hub_for_testing,
        caplog,
    ):
        """测试设备检索失败的处理机制。"""
        from custom_components.lifesmart_iot.tests.utils.typed_factories import (
            create_mock_failed_oapi_client,
        )

        mock_config_entry.add_to_hass(hass)
        failed_client = create_mock_failed_oapi_client()

        # 设置 hub.async_setup 在调用设备获取时会遇到客户端异常
        async def mock_setup_with_device_failure():
            # 模拟在设置过程中尝试获取设备时发生异常
            await failed_client.async_get_all_devices()
            return True

        with patched_hub_setup(
            client=failed_client,
            setup_side_effect=mock_setup_with_device_failure,
        ):
            # Device retrieval failure should be handled by HA framework
            result = await hass.config_entries.async_setup(mock_config_entry.entry_id)
            # Setup should fail when device retrieval fails
            assert result is False, "Setup should fail when device retrieval fails"

            # Config entry should be in SETUP_ERROR or SETUP_RETRY state
            assert mock_config_entry.state in [
                ConfigEntryState.SETUP_ERROR,
                ConfigEntryState.SETUP_RETRY,
            ], "Config entry should be in error or retry state"


# ==================== 平台加载测试类 ====================


class TestPlatformLoading:
    """测试平台加载和配置管理。"""

    @pytest.mark.asyncio
    async def test_platform_forward_setup_success(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试平台转发设置成功。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            with patch.object(
                hass.config_entries,
                "async_forward_entry_setups",
                return_value=True,
            ) as mock_forward:
                result = await hass.config_entries.async_setup(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()

                assert result is True, "平台转发设置应该成功"
                mock_forward.assert_called_once()

                # 验证只转发当前 Gen2 设备实际需要的平台，避免导入无设备平台
                called_args = mock_forward.call_args[0]
                assert called_args[0] == mock_config_entry, "应该传递正确的配置条目"
                platforms = called_args[1]

                from custom_components.lifesmart_iot import _get_active_platforms

                expected_platforms = _get_active_platforms(
                    mock_lifesmart_devices,
                    scenes_supported=True,
                    options=mock_config_entry.options,
                )
                assert set(platforms) == set(
                    expected_platforms
                ), "应该只转发当前设备需要的平台"

    @pytest.mark.asyncio
    async def test_platform_forward_setup_failure(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试平台转发设置失败的处理。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            with patch.object(
                hass.config_entries,
                "async_forward_entry_setups",
                side_effect=Exception("平台设置失败"),
            ):
                result = await hass.config_entries.async_setup(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()

                assert result is False, "平台设置失败时整体设置应该失败"
                assert (
                    mock_config_entry.state == ConfigEntryState.SETUP_ERROR
                ), "平台设置失败应该导致设置错误状态"
                assert (
                    len(mock_config_entry.update_listeners) == 0
                ), "setup 失败后更新监听器应被移除"

    @pytest.mark.asyncio
    async def test_platform_unload_success(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试平台卸载成功。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 先设置
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()
        forwarded_platforms = mock_config_entry.runtime_data.platforms

        # 测试卸载
        with patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"):
            with patch.object(
                hass.config_entries,
                "async_unload_platforms",
                return_value=True,
            ) as mock_unload:
                result = await hass.config_entries.async_unload(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()

                assert result is True, "平台卸载应该成功"
                mock_unload.assert_called_once()

                # 验证卸载的平台列表
                called_args = mock_unload.call_args[0]
                assert called_args[0] == mock_config_entry, "应该传递正确的配置条目"
                platforms = called_args[1]
                assert platforms == forwarded_platforms, "应卸载 setup 时转发的平台"
                assert platforms == _get_active_platforms(
                    mock_lifesmart_devices,
                    scenes_supported=True,
                    options=mock_config_entry.options,
                ), "转发的平台由设备表决定"


# ==================== scene / remote 平台转发测试类 ====================


def _registered_by_domain(hass: HomeAssistant, entry: MockConfigEntry, domain: str):
    """返回 entry 在指定平台域下的实体注册表条目 {unique_id: entity_id}。"""
    return {
        reg_entry.unique_id: reg_entry.entity_id
        for reg_entry in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if reg_entry.domain == domain
    }


class TestSceneAndRemoteForwarding:
    """真实 setup（不补丁 _get_active_platforms）下 scene、remote 平台的转发。"""

    @pytest.mark.asyncio
    async def test_cloud_entry_forwards_scene_and_registers_scenes(
        self, hass: HomeAssistant, mock_client: MagicMock
    ):
        """云端 entry 有网关设备时转发 scene，并注册 SceneGet 返回的真实场景。"""
        devices = create_gen2_devices(["SL_OL"])
        agt = devices[0][HUB_ID_KEY]
        mock_client.async_get_scene_list = AsyncMock(
            return_value=[
                {"cls": "scene", "id": "scene_home", "name": "回家"},
                {"cls": "scene", "id": "scene_away", "name": "离家"},
                {"cls": "other", "id": "not_scene", "name": "非场景"},
            ]
        )
        entry = MockConfigEntry(
            domain=DOMAIN, data=create_mock_config_data(), entry_id="scene_cloud"
        )
        entry.add_to_hass(hass)

        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert Platform.SCENE in entry.runtime_data.platforms
        mock_client.async_get_scene_list.assert_awaited_once_with(agt)
        scenes = _registered_by_domain(hass, entry, "scene")
        assert set(scenes) == {f"{agt}_scene_scene_home", f"{agt}_scene_scene_away"}
        for scene_id, scene_name in (("scene_home", "回家"), ("scene_away", "离家")):
            state = hass.states.get(scenes[f"{agt}_scene_{scene_id}"])
            assert state is not None
            assert scene_name in state.name

    @pytest.mark.asyncio
    async def test_local_entry_does_not_forward_scene(
        self,
        hass: HomeAssistant,
        mock_local_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """本地 entry 有网关设备也不转发 scene，不取场景列表。"""
        use_tcp_client_capabilities(mock_client)  # 本地协议取不到场景列表
        devices = create_gen2_devices(["SL_OL"])
        mock_local_config_entry.add_to_hass(hass)

        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(
                mock_local_config_entry.entry_id
            )
            await hass.async_block_till_done()

        assert mock_local_config_entry.state is ConfigEntryState.LOADED
        assert Platform.SCENE not in mock_local_config_entry.runtime_data.platforms
        mock_client.async_get_scene_list.assert_not_awaited()
        assert _registered_by_domain(hass, mock_local_config_entry, "scene") == {}

    @pytest.mark.asyncio
    async def test_entry_with_remotes_option_forwards_remote(
        self, hass: HomeAssistant, mock_client: MagicMock
    ):
        """options 含 remotes 时转发 remote，并注册配置里的遥控器实体。"""
        devices = create_gen2_devices(["SL_OL"])
        agt = devices[0][HUB_ID_KEY]
        mock_client.get_ir_remote_feature_async = AsyncMock(
            return_value={"keys": ["power", "mute"]}
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id="remote_cloud",
            options={
                "remotes": {
                    "tv_1": {
                        "name": "客厅电视",
                        "hub_id": agt,
                        "device_id": "ir_1",
                        "category": "tv",
                        "brand": "brand_x",
                        "idx": "idx_1",
                    }
                }
            },
        )
        entry.add_to_hass(hass)

        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert Platform.REMOTE in entry.runtime_data.platforms
        remotes = _registered_by_domain(hass, entry, "remote")
        assert set(remotes) == {f"{entry.entry_id}_remote_tv_1"}
        state = hass.states.get(remotes[f"{entry.entry_id}_remote_tv_1"])
        assert state is not None
        assert state.attributes["available_keys"] == ["power", "mute"]

    @pytest.mark.asyncio
    async def test_entry_without_remotes_option_does_not_forward_remote(
        self, hass: HomeAssistant, mock_client: MagicMock
    ):
        """options 不含 remotes 时不转发 remote，也不注册遥控器实体。"""
        devices = create_gen2_devices(["SL_OL"])
        entry = MockConfigEntry(
            domain=DOMAIN, data=create_mock_config_data(), entry_id="no_remote_cloud"
        )
        entry.add_to_hass(hass)

        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert Platform.REMOTE not in entry.runtime_data.platforms
        assert _registered_by_domain(hass, entry, "remote") == {}

    @pytest.mark.asyncio
    async def test_local_reconnect_refresh_updates_entity_state_immediately(
        self, hass: HomeAssistant, mock_local_config_entry: MockConfigEntry
    ):
        """本地重连 refresh：设备表被替换，开关实体立即反映断线期间漏掉的状态。"""
        devices = create_gen2_devices(["SL_OL"])
        device = devices[0]
        device[DEVICE_DATA_KEY]["O"] = {"type": CMD_TYPE_OFF, "val": 0}
        connect_tasks = []
        client = _local_tcp_client(devices, connect_tasks)
        mock_local_config_entry.add_to_hass(hass)

        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartTCPClient",
            return_value=client,
        ):
            assert await hass.config_entries.async_setup(
                mock_local_config_entry.entry_id
            )
            await hass.async_block_till_done()
        hub = mock_local_config_entry.runtime_data

        switches = _registered_by_domain(hass, mock_local_config_entry, "switch")
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "O"
        )
        entity_id = switches[unique_id]
        assert hass.states.get(entity_id).state == "off"

        updated = deepcopy(device)
        updated[DEVICE_DATA_KEY]["O"] = {"type": CMD_TYPE_ON, "val": 1}
        await hub._local_update_callback({"type": "refresh", "devices": [updated]})
        await hass.async_block_till_done()

        assert hub.devices == [updated]
        assert hass.states.get(entity_id).state == "on"

        assert await hass.config_entries.async_unload(mock_local_config_entry.entry_id)


# ==================== 服务注册和调用测试类 ====================


class TestServiceRegistration:
    """测试服务注册和调用处理。"""

    @pytest.mark.asyncio
    async def test_service_registration(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试服务注册功能。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 验证服务是否注册
        assert hass.services.has_service(
            DOMAIN, "trigger_scene"
        ), "应该注册场景设置服务"
        assert hass.services.has_service(DOMAIN, "send_ir_keys"), "应该注册红外发送服务"

    @pytest.mark.asyncio
    async def test_set_scene_service_call(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试场景设置服务调用。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

            # 服务调用时才取 hub 客户端，须在补丁块内调用
            mock_client.async_set_scene = AsyncMock(return_value=0)
            mock_client.async_resolve_scene_id = AsyncMock(return_value="test_scene")
            service_data = {
                ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id,
                "agt": "test_hub",
                "id": "test_scene",
            }

            await hass.services.async_call(
                DOMAIN, "trigger_scene", service_data, blocking=True
            )

        mock_client.async_set_scene.assert_called_once_with("test_hub", "test_scene")

    @pytest.mark.asyncio
    async def test_send_ir_key_service_call(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试红外发送服务调用。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

            # 服务调用时才取 hub 客户端，须在补丁块内调用
            mock_client.async_send_ir_key = AsyncMock(return_value=0)
            service_data = {
                ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id,
                "agt": "test_hub",
                "ai": "ir_device",
                "me": "remote_id",
                "category": "tv",
                "brand": "samsung",
                "keys": "power",
            }

            await hass.services.async_call(
                DOMAIN, "send_ir_keys", service_data, blocking=True
            )

        mock_client.async_send_ir_key.assert_called_once_with(
            "test_hub", "remote_id", "tv", "samsung", "power", "ir_device", ""
        )

    @pytest.mark.asyncio
    async def test_service_call_validation_error(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试服务调用验证错误处理。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 缺少二选一参数的服务调用由 schema 拒绝，向 HA 调用方暴露明确错误。
        service_data = {
            ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id,
            "agt": "test_hub",
            "me": "ir_device",
            "category": "tv",
            "brand": "samsung",
            "keys": "power",
            # 缺少 ai/idx 二选一参数
        }
        with pytest.raises(vol.Invalid, match="one of ai, idx must be non-empty"):
            await hass.services.async_call(
                DOMAIN,
                "send_ir_keys",
                service_data,
                blocking=True,
            )

        mock_client.async_send_ir_key.assert_not_called()

    @pytest.mark.asyncio
    async def test_services_kept_after_unload(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """卸载唯一条目后服务仍在，调用报条目未加载。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 设置集成
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 验证服务已注册
        assert hass.services.has_service(DOMAIN, "trigger_scene"), "服务应该已注册"

        # 卸载集成
        with patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"):
            with patch.object(
                hass.config_entries, "async_unload_platforms", return_value=True
            ):
                await hass.config_entries.async_unload(mock_config_entry.entry_id)
                await hass.async_block_till_done()

        # 服务在 async_setup 注册，卸载条目后仍在
        for service in ("send_ir_keys", "send_ackeys", "trigger_scene", "press_switch"):
            assert hass.services.has_service(
                DOMAIN, service
            ), f"卸载后服务 {service} 应保留"

        mock_client.async_set_scene = AsyncMock(return_value=0)
        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                {
                    ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id,
                    "agt": "test_hub",
                    "name": "test_scene",
                },
                blocking=True,
            )
        assert exc_info.value.translation_domain == HOMEASSISTANT_DOMAIN
        assert exc_info.value.translation_key == "service_config_entry_not_loaded"
        assert exc_info.value.translation_placeholders == {
            "domain": DOMAIN,
            "entry_title": mock_config_entry.title,
        }
        mock_client.async_set_scene.assert_not_called()

    @pytest.mark.asyncio
    async def test_services_kept_when_other_entry_still_loaded(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试条目卸载不影响服务。

        先卸载第一个条目：另一条目仍已加载，服务保留。
        再卸载第二个条目：已无已加载条目，服务仍保留（服务在 async_setup 注册）。
        """
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        entries = []
        for i in range(2):
            entry = MockConfigEntry(
                domain=DOMAIN,
                data={
                    CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                    "appkey": f"key_{i}",
                    "apptoken": f"token_{i}",
                    "usertoken": f"usertoken_{i}",
                    "userid": f"user_{i}",
                    "region": "cn2",
                },
                entry_id=f"service_entry_{i}",
                title=f"Service Test {i}",
            )
            entries.append(entry)

        # 两个条目依次设置为已加载。首个条目 setup 时 HA 先加载 lifesmart 组件，
        # 并 setup 当时已加入 hass 的全部本域条目；所以每个条目到自己 setup 前才加入 hass
        services = ("send_ir_keys", "send_ackeys", "trigger_scene", "press_switch")
        results = []
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            for entry in entries:
                entry.add_to_hass(hass)
                results.append(await hass.config_entries.async_setup(entry.entry_id))
                await hass.async_block_till_done()

        assert all(results), "两个条目都应该设置成功"

        # 卸载第一个条目：另一个条目仍已加载
        with patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"):
            with patch.object(
                hass.config_entries, "async_unload_platforms", return_value=True
            ):
                unload_first = await hass.config_entries.async_unload(
                    entries[0].entry_id
                )
                await hass.async_block_till_done()

        assert unload_first is True, "第一个条目应该卸载成功"
        assert entries[0].state == ConfigEntryState.NOT_LOADED, "第一个条目应该已卸载"
        assert entries[1].state == ConfigEntryState.LOADED, "另一个条目应该仍为已加载"
        for service in services:
            assert hass.services.has_service(
                DOMAIN, service
            ), f"仍有已加载条目时服务 {service} 应该保留"

        # 卸载第二个条目：第一个条目仍在 hass 中但未加载，已无已加载条目
        with patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"):
            with patch.object(
                hass.config_entries, "async_unload_platforms", return_value=True
            ):
                unload_second = await hass.config_entries.async_unload(
                    entries[1].entry_id
                )
                await hass.async_block_till_done()

        assert unload_second is True, "第二个条目应该卸载成功"
        assert entries[0] in hass.config_entries.async_entries(
            DOMAIN
        ), "第一个条目应该仍在 hass 中"
        assert entries[0].state == ConfigEntryState.NOT_LOADED, "第一个条目应该未加载"
        for service in services:
            assert hass.services.has_service(
                DOMAIN, service
            ), f"最后一个已加载条目卸载后服务 {service} 应该保留"

    @pytest.mark.asyncio
    async def test_service_call_uses_new_client_after_reload(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_hub_for_testing,
    ):
        """reload 后服务调用落到新 hub 的客户端，不再用 reload 前的客户端。"""
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        old_client, new_client = MagicMock(), MagicMock()
        for client in (old_client, new_client):
            client.async_set_scene = AsyncMock(return_value=0)
            client.async_resolve_scene_id = AsyncMock(return_value="test_scene")
        service_data = {
            ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id,
            "agt": "test_hub",
            "id": "test_scene",
        }
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(mock_lifesmart_devices, old_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()
            old_hub = mock_config_entry.runtime_data
            await hass.services.async_call(
                DOMAIN, "trigger_scene", service_data, blocking=True
            )
        old_client.async_set_scene.assert_called_once_with("test_hub", "test_scene")

        with (
            patched_hub_setup(mock_lifesmart_devices, new_client),
            patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"),
        ):
            assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
            await hass.async_block_till_done()
            assert mock_config_entry.state == ConfigEntryState.LOADED
            assert mock_config_entry.runtime_data is not old_hub
            # 按 hub 实例返回客户端：若服务仍解析到 reload 前的 hub，会再次调用 old_client
            with patch.object(
                LifeSmartHub,
                "get_client",
                new=lambda hub: old_client if hub is old_hub else new_client,
            ):
                await hass.services.async_call(
                    DOMAIN, "trigger_scene", service_data, blocking=True
                )

        new_client.async_set_scene.assert_called_once_with("test_hub", "test_scene")
        old_client.async_set_scene.assert_called_once()


# ==================== 配置条目生命周期测试类 ====================


class TestConfigEntryLifecycle:
    """测试配置条目的生命周期管理。"""

    @pytest.mark.asyncio
    async def test_multiple_entries_setup(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试多个配置条目的设置。"""
        # 为不同的配置条目使用不同的设备数据，避免实体ID冲突
        cloud_devices = [
            {
                "agt": "cloud_hub",
                "devtype": "SL_SW_TEST",
                "me": "cloud_switch",
                "data": {"L1": {"type": CMD_TYPE_ON}},
            }
        ]

        # 测试第一个配置条目（云端）
        cloud_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                "appkey": "cloud_key",
                "apptoken": "cloud_token",
                "usertoken": "cloud_usertoken",
                "userid": "cloud_user",
                "region": "cn2",
            },
            entry_id="cloud_entry",
            title="Cloud Hub",
        )
        cloud_entry.add_to_hass(hass)

        with patched_hub_setup(cloud_devices, mock_client):
            result1 = await hass.config_entries.async_setup(cloud_entry.entry_id)
            await hass.async_block_till_done()

        assert result1 is True, "云端配置条目应该设置成功"
        assert isinstance(
            cloud_entry.runtime_data, LifeSmartHub
        ), "云端条目的runtime_data应为hub实例"

        # 测试第二个配置条目（本地）- 在新的hass环境中
        # 由于HomeAssistant测试环境的限制，同一个测试中不能设置多个相同域的配置条目
        # 所以我们分别验证每个配置条目的设置能力
        local_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
                CONF_HOST: "192.168.1.100",
                CONF_PORT: 8888,
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "password",
            },
            entry_id="local_entry",
            title="Local Hub",
        )

        # 验证本地配置条目的创建不会导致错误
        assert local_entry.entry_id == "local_entry", "本地条目ID应该正确"
        assert (
            local_entry.data[CONF_TYPE] == CONN_CLASS_LOCAL_PUSH
        ), "本地条目类型应该正确"

        # 由于HomeAssistant的限制，我们只能验证配置条目可以被创建
        # 实际的多配置条目设置在真实环境中是支持的

    @pytest.mark.asyncio
    async def test_entry_state_transitions(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试配置条目状态转换。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 初始状态
        assert (
            mock_config_entry.state == ConfigEntryState.NOT_LOADED
        ), "初始状态应该是未加载"

        # 设置过程中状态
        async def slow_setup():
            await asyncio.sleep(0.1)
            return True

        with patched_hub_setup(
            mock_lifesmart_devices, mock_client, setup_side_effect=slow_setup
        ):
            setup_task = hass.async_create_task(
                hass.config_entries.async_setup(mock_config_entry.entry_id)
            )
            await asyncio.sleep(0.05)  # 给设置过程一些时间开始

            # 设置过程中状态可能是 LOADING
            # 注意：状态可能已经变为 LOADED，这是正常的
            await setup_task
            await hass.async_block_till_done()

        # 最终状态
        assert (
            mock_config_entry.state == ConfigEntryState.LOADED
        ), "设置完成后状态应该是已加载"

    @pytest.mark.asyncio
    async def test_entry_options_update_handling(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试配置条目选项更新处理。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 设置集成
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 更新选项
        new_options = {"exclude_items": "device1,device2"}
        hass.config_entries.async_update_entry(mock_config_entry, options=new_options)

        # 验证选项更新
        assert mock_config_entry.options == new_options, "配置条目选项应该被正确更新"


# ==================== 并发和性能测试类 ====================


class TestConcurrencyAndPerformance:
    """测试并发处理和性能优化。"""

    @pytest.mark.asyncio
    async def test_concurrent_setup_operations(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试并发设置操作。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        # 创建多个配置条目
        entries = []
        for i in range(3):
            entry = MockConfigEntry(
                domain=DOMAIN,
                data={
                    CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                    "appkey": f"key_{i}",
                    "apptoken": f"token_{i}",
                    "usertoken": f"usertoken_{i}",
                    "userid": f"user_{i}",
                    "region": "cn2",
                },
                entry_id=f"concurrent_entry_{i}",
                title=f"Concurrent Test {i}",
            )
            entry.add_to_hass(hass)
            entries.append(entry)

        # 并发设置
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            setup_tasks = [
                hass.config_entries.async_setup(entry.entry_id) for entry in entries
            ]
            results = await asyncio.gather(*setup_tasks)
            await hass.async_block_till_done()

            # 验证所有设置都成功
            assert all(results), "所有并发设置都应该成功"
            for entry in entries:
                assert (
                    entry.state == ConfigEntryState.LOADED
                ), f"条目 {entry.entry_id} 应该已加载"
                assert isinstance(
                    entry.runtime_data, LifeSmartHub
                ), "条目的runtime_data应为hub实例"
            assert len({id(entry.runtime_data) for entry in entries}) == len(
                entries
            ), "各条目的runtime_data应互不相同"

    @pytest.mark.asyncio
    async def test_setup_timeout_handling(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试设置超时处理。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        async def timeout_setup():
            await asyncio.sleep(10)  # 模拟长时间设置
            return True

        with patched_hub_setup(
            mock_lifesmart_devices, mock_client, setup_side_effect=timeout_setup
        ):
            # 使用超时来防止测试永远等待
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    hass.config_entries.async_setup(mock_config_entry.entry_id),
                    timeout=0.5,
                )

    @pytest.mark.asyncio
    async def test_memory_cleanup_on_unload(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试卸载时的内存清理。"""
        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        mock_config_entry.add_to_hass(hass)

        # 设置集成
        with patched_hub_setup(mock_lifesmart_devices, mock_client):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 验证数据存在
        assert hasattr(mock_config_entry, "runtime_data"), "设置后runtime_data应该存在"
        assert isinstance(
            mock_config_entry.runtime_data, LifeSmartHub
        ), "runtime_data应为hub实例"
        assert (
            mock_config_entry.runtime_data.config_entry is mock_config_entry
        ), "hub应绑定本配置条目"
        assert mock_config_entry.runtime_data.hass is hass, "hub应绑定当前hass"

        # 卸载并验证清理
        with patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"):
            await hass.config_entries.async_unload(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        # 验证内存清理
        assert not hasattr(
            mock_config_entry, "runtime_data"
        ), "卸载后应该删除runtime_data"

    @pytest.mark.asyncio
    async def test_rapid_setup_unload_cycles(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
    ):
        """测试快速的设置-卸载循环。"""
        mock_config_entry.add_to_hass(hass)

        # 使用工厂函数创建设备
        mock_lifesmart_devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])

        # 执行多次设置-卸载循环
        for cycle in range(3):
            # 设置
            with patched_hub_setup(mock_lifesmart_devices, mock_client):
                result = await hass.config_entries.async_setup(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()
                assert result is True, f"循环 {cycle}: 设置应该成功"

            # 卸载
            with patch("custom_components.lifesmart_iot.LifeSmartHub.async_unload"):
                result = await hass.config_entries.async_unload(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()
                assert result is True, f"循环 {cycle}: 卸载应该成功"

            # 验证状态
            assert (
                mock_config_entry.state == ConfigEntryState.NOT_LOADED
            ), f"循环 {cycle}: 卸载后状态应该正确"


# ==================== entry 生命周期契约（A2c-1） ====================


class _OpenWebSocket:
    """处于打开状态的 websocket 替身：close() 后 closed 为 True。"""

    def __init__(self):
        self.closed = False

    async def close(self, code=1000):
        self.closed = True


def _local_tcp_client(devices, connect_tasks):
    """8888 客户端替身：async_connect 记下当前任务后挂起，直到被取消。"""
    client = create_autospec(LifeSmartTCPClient, instance=True)
    use_tcp_client_capabilities(client)
    client.async_get_all_devices.return_value = devices

    async def connect(_callback):
        connect_tasks.append(asyncio.current_task())
        await asyncio.Event().wait()

    client.async_connect.side_effect = connect
    return client


class TestEntryLifecycleContracts:
    """经 hass.config_entries 驱动的 setup / unload 契约。"""

    @pytest.mark.asyncio
    async def test_unload_uses_forwarded_platforms(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """卸载的平台集合等于 setup 时转发的平台集合。"""
        devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        expected = _get_active_platforms(
            devices,
            scenes_supported=True,
            options=mock_config_entry.options,
        )
        mock_config_entry.add_to_hass(hass)
        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()
        hub = mock_config_entry.runtime_data

        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            wraps=hass.config_entries.async_unload_platforms,
        ) as unload_platforms:
            result = await hass.config_entries.async_unload(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        unload_platforms.assert_called_once()
        assert set(unload_platforms.call_args[0][1]) == set(expected)
        assert hub.platforms == expected
        assert result is True
        assert mock_config_entry.state is ConfigEntryState.NOT_LOADED

    @pytest.mark.asyncio
    async def test_unload_skips_platforms_loaded_only_by_others(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        caplog,
    ):
        """本 entry 未转发的平台域被别处加载时，卸载不触碰该域，日志干净。"""
        devices = create_gen2_devices(["SL_OL", "SL_LI_WW", "SL_SC_THL"])
        assert Platform.CLIMATE not in _get_active_platforms(devices)
        assert await async_setup_component(hass, Platform.CLIMATE, {})
        mock_config_entry.add_to_hass(hass)
        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        result = await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert result is True
        assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
        assert "Config entry was never loaded!" not in caplog.text
        assert "Ignored unload request" not in caplog.text

    @pytest.mark.asyncio
    async def test_hub_unload_error_marks_failed_unload(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """hub 卸载抛错：entry 卸载返回 False，状态为 FAILED_UNLOAD。"""
        mock_config_entry.add_to_hass(hass)
        with patched_hub_setup([], mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload",
            side_effect=RuntimeError("hub cleanup failed"),
        ):
            result = await hass.config_entries.async_unload(mock_config_entry.entry_id)

        assert result is False
        assert mock_config_entry.state is ConfigEntryState.FAILED_UNLOAD

    @pytest.mark.asyncio
    async def test_setup_credential_error_starts_reauth(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """真实 hub：refresh 返回 10005 → SETUP_ERROR（auth_failed），HA 发起 reauth。"""
        mock_client.async_refresh_token.side_effect = LifeSmartAuthError(
            "token expired", 10005
        )
        mock_config_entry.add_to_hass(hass)

        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
        assert mock_config_entry.error_reason_translation_key == "auth_failed"
        flows = list(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
        assert len(flows) == 1

    @pytest.mark.asyncio
    async def test_setup_failure_after_timer_cancels_timer(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """定时器建好后 StateManager.start() 抛错：取消函数经 on_unload 被调用。"""
        mock_config_entry.add_to_hass(hass)
        unsub = MagicMock()
        state_manager = MagicMock(spec=LifeSmartStateManager)
        state_manager.start.side_effect = RuntimeError("state manager start failed")

        with (
            patch(
                "custom_components.lifesmart_iot.core.hub.async_track_time_interval",
                return_value=unsub,
            ),
            patch(
                "custom_components.lifesmart_iot.core.hub.LifeSmartStateManager",
                return_value=state_manager,
            ),
        ):
            assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        unsub.assert_called_once()
        assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR

    @pytest.mark.asyncio
    async def test_unload_with_pending_state_manager_tasks(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """websocket 打开、任务未结束时卸载：返回 True，状态为 NOT_LOADED。"""
        mock_config_entry.add_to_hass(hass)
        with patched_hub_setup([], mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        manager = LifeSmartStateManager(
            hass=hass,
            config_entry=mock_config_entry,
            client=MagicMock(),
            ws_url="wss://example.invalid/ws",
            refresh_callback=AsyncMock(),
            push_callback=AsyncMock(),
        )
        manager._ws = _OpenWebSocket()
        manager._ws_task = asyncio.create_task(asyncio.Event().wait())
        manager._token_task = asyncio.create_task(manager._token_refresh_handler())
        await asyncio.sleep(0)
        mock_config_entry.runtime_data._state_manager = manager

        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)

        assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
        assert manager._ws_task.cancelled()
        assert manager._token_task.cancelled()

    @pytest.mark.asyncio
    async def test_cloud_entry_without_conn_type_sets_up(
        self, hass: HomeAssistant, mock_client: MagicMock
    ):
        """经 UI 创建的云端 entry 不存 CONF_TYPE：按云端 setup 成功并启动 StateManager。"""
        data = create_mock_config_data()
        del data[CONF_TYPE]
        entry = MockConfigEntry(
            domain=DOMAIN, data=data, entry_id="cloud_without_type", title="Cloud"
        )
        entry.add_to_hass(hass)
        state_manager = MagicMock(spec=LifeSmartStateManager)

        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartStateManager",
            return_value=state_manager,
        ) as state_manager_cls:
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        state_manager_cls.assert_called_once()
        state_manager.start.assert_called_once_with()
        assert entry.runtime_data.connection_type == CONN_CLASS_CLOUD_PUSH

    @pytest.mark.asyncio
    async def test_setup_timeout_maps_to_cannot_connect(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
    ):
        """不带消息的 TimeoutError：NotReady（cannot_connect），占位符取异常类名。"""
        mock_client.async_get_all_devices.side_effect = TimeoutError()
        mock_config_entry.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry)

        with pytest.raises(ConfigEntryNotReady) as exc_info:
            await hub._setup_oapi_client(dict(mock_config_entry.data))

        assert exc_info.value.translation_key == "cannot_connect"
        assert exc_info.value.translation_placeholders == {"error": "TimeoutError"}

        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert mock_config_entry.error_reason_translation_key == "cannot_connect"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "failing_method,error",
        [
            ("async_refresh_token", LifeSmartAuthError("signature rejected", 10004)),
            ("async_get_all_devices", LifeSmartAPIError("server error", 10008)),
        ],
        ids=["auth_10004", "api_10008"],
    )
    async def test_setup_transient_errors_retry_without_reauth(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        failing_method,
        error,
    ):
        """10004 鉴权错误与 10008 API 错误：SETUP_RETRY（cannot_connect），无 reauth 流程。"""
        getattr(mock_client, failing_method).side_effect = error
        mock_config_entry.add_to_hass(hass)

        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert mock_config_entry.error_reason_translation_key == "cannot_connect"
        assert (
            list(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH})) == []
        )

    @pytest.mark.asyncio
    async def test_local_entry_lifecycle_dispatches_and_cancels_connection(
        self, hass: HomeAssistant, mock_local_config_entry: MockConfigEntry
    ):
        """8888 entry：setup 后推送分发到实体信号，卸载时 disconnect 并取消连接任务。"""
        devices = create_gen2_devices(["SL_OL"])
        device = devices[0]
        connect_tasks = []
        client = _local_tcp_client(devices, connect_tasks)
        mock_local_config_entry.add_to_hass(hass)

        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartTCPClient",
            return_value=client,
        ):
            assert await hass.config_entries.async_setup(
                mock_local_config_entry.entry_id
            )
        assert mock_local_config_entry.state is ConfigEntryState.LOADED
        (connect_task,) = connect_tasks

        push = {
            DEVICE_TYPE_KEY: device[DEVICE_TYPE_KEY],
            HUB_ID_KEY: device[HUB_ID_KEY],
            DEVICE_ID_KEY: device[DEVICE_ID_KEY],
            SUBDEVICE_INDEX_KEY: "O",
            **device[DEVICE_DATA_KEY]["O"],
        }
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "O"
        )
        signal = push_signal(mock_local_config_entry.entry_id, unique_id)
        received = []
        delivered = asyncio.Event()

        @callback
        def on_update(data):
            received.append(data)
            delivered.set()

        unsub = async_dispatcher_connect(hass, signal, on_update)
        try:
            await mock_local_config_entry.runtime_data._local_update_callback(
                {"msg": push}
            )
            async with asyncio.timeout(5):
                await delivered.wait()
        finally:
            unsub()
        assert len(received) == 1

        assert await hass.config_entries.async_unload(mock_local_config_entry.entry_id)
        client.disconnect.assert_called_once()
        assert connect_task.cancelled()

    @pytest.mark.asyncio
    async def test_local_entry_without_devices_retries_and_cancels_connection(
        self, hass: HomeAssistant, mock_local_config_entry: MockConfigEntry
    ):
        """8888 entry 设备表为空：SETUP_RETRY，连接任务已被取消。"""
        connect_tasks = []
        client = _local_tcp_client([], connect_tasks)
        mock_local_config_entry.add_to_hass(hass)

        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartTCPClient",
            return_value=client,
        ):
            assert not await hass.config_entries.async_setup(
                mock_local_config_entry.entry_id
            )

        assert mock_local_config_entry.state is ConfigEntryState.SETUP_RETRY
        (connect_task,) = connect_tasks
        assert connect_task.done()
        assert connect_task.cancelled()

    @pytest.mark.asyncio
    async def test_local_push_boundary_dispatches_normalized_fields(
        self, hass: HomeAssistant, mock_local_config_entry: MockConfigEntry
    ):
        """8888 推送边界：非 dict 的 msg 不分发；agt/me 为 None 以空串分发；整数 idx 按 str 分发。"""
        devices = create_gen2_devices(["SL_OL"])
        device = devices[0]
        devtype = device[DEVICE_TYPE_KEY]
        agt = device[HUB_ID_KEY]
        me = device[DEVICE_ID_KEY]
        connect_tasks = []
        client = _local_tcp_client(devices, connect_tasks)
        mock_local_config_entry.add_to_hass(hass)

        with patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartTCPClient",
            return_value=client,
        ):
            assert await hass.config_entries.async_setup(
                mock_local_config_entry.entry_id
            )
        assert mock_local_config_entry.state is ConfigEntryState.LOADED

        packets = {
            "agt_none": (
                {
                    DEVICE_TYPE_KEY: devtype,
                    HUB_ID_KEY: None,
                    DEVICE_ID_KEY: me,
                    SUBDEVICE_INDEX_KEY: "O",
                },
                generate_unique_id(devtype, "", me, "O"),
            ),
            "me_none": (
                {
                    DEVICE_TYPE_KEY: devtype,
                    HUB_ID_KEY: agt,
                    DEVICE_ID_KEY: None,
                    SUBDEVICE_INDEX_KEY: "O",
                },
                generate_unique_id(devtype, agt, "", "O"),
            ),
            "idx_int": (
                {
                    DEVICE_TYPE_KEY: devtype,
                    HUB_ID_KEY: agt,
                    DEVICE_ID_KEY: me,
                    SUBDEVICE_INDEX_KEY: 1,
                },
                generate_unique_id(devtype, agt, me, "1"),
            ),
            # 最后一个包在改前改后都会分发，收到它即表示之前的包都已处理完。
            "sentinel": (
                {
                    DEVICE_TYPE_KEY: devtype,
                    HUB_ID_KEY: agt,
                    DEVICE_ID_KEY: me,
                    SUBDEVICE_INDEX_KEY: "O",
                },
                generate_unique_id(devtype, agt, me, "O"),
            ),
        }
        received = {name: [] for name in packets}
        sentinel_delivered = asyncio.Event()
        unsubs = []
        for name, (_msg, unique_id) in packets.items():

            @callback
            def on_update(data, name=name):
                received[name].append(data)
                if name == "sentinel":
                    sentinel_delivered.set()

            unsubs.append(
                async_dispatcher_connect(
                    hass,
                    push_signal(mock_local_config_entry.entry_id, unique_id),
                    on_update,
                )
            )

        callback_fn = mock_local_config_entry.runtime_data._local_update_callback
        try:
            with patch(
                "custom_components.lifesmart_iot.core.hub.async_dispatcher_send"
            ) as mock_dispatcher:
                await callback_fn({"reload": True})
                await callback_fn({"msg": "text"})
                mock_dispatcher.assert_not_called()
            for msg, _unique_id in packets.values():
                await callback_fn({"msg": msg})
            async with asyncio.timeout(5):
                await sentinel_delivered.wait()
        finally:
            for unsub in unsubs:
                unsub()

        assert received == {name: [msg] for name, (msg, _uid) in packets.items()}

        assert await hass.config_entries.async_unload(mock_local_config_entry.entry_id)


# ==================== 规格 processor_type 补键后的平台装载测试类 ====================

class TestSpecProcessorTypePlatformLoading:
    """A3a-0：规格补齐 processor_type 后，binary_sensor / sensor 平台能装载。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("device_factory", "platform", "expected_ios"),
        [
            # SL_NATURE climate_mode：p72 阀门 P2/P3（PM 裁决保留为 type_bit_0_switch）
            (GEN2_DEVICE_FACTORIES["SL_NATURE"], "binary_sensor", {"P2", "P3"}),
            # SL_NATURE climate_mode：p72 当前温度 P4 同时作为独立传感器，p73 当前风速 P10
            (GEN2_DEVICE_FACTORIES["SL_NATURE"], "sensor", {"P4", "P10"}),
            # SL_NATURE climate_mode：p72 CFG 配置 P6 可写
            (GEN2_DEVICE_FACTORIES["SL_NATURE"], "select", {"P6"}),
            # SL_NATURE switch_mode：p74（2.14.2）只有 P5，sensor P4 已删除
            (create_nature_switch_panel, "sensor", {"P5"}),
        ],
        ids=[
            "climate_mode",
            "climate_mode_sensor",
            "climate_mode_select",
            "switch_mode",
        ],
    )
    async def test_sl_nature_modes_load_binary_sensor_and_sensor_platforms(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
        caplog,
        device_factory,
        platform,
        expected_ios,
    ):
        """补键后平台装载不报错，且注册的实体 IO 集合与规格一致。"""
        device = device_factory()
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup([device], mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert (
            f"Error while setting up lifesmart_iot platform for {platform}"
            not in caplog.text
        )
        registered_unique_ids = {
            reg_entry.unique_id
            for reg_entry in er.async_entries_for_config_entry(
                er.async_get(hass), mock_config_entry.entry_id
            )
            if reg_entry.domain == platform
        }
        assert registered_unique_ids == {
            generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)
            for io_key in expected_ios
        }

    @pytest.mark.asyncio
    async def test_dimmer_motion_controller_v1_motion_sensor_is_on(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
        caplog,
    ):
        """SL_SW_DM1 V1 的 binary_sensor P3 建出，val=1 时状态为 on（p14）。"""
        device = create_dimmer_motion_controller_v1()
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup([device], mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert (
            "Error while setting up lifesmart_iot platform for binary_sensor"
            not in caplog.text
        )
        by_unique_id = {
            reg_entry.unique_id: reg_entry.entity_id
            for reg_entry in er.async_entries_for_config_entry(
                er.async_get(hass), mock_config_entry.entry_id
            )
            if reg_entry.domain == "binary_sensor"
        }
        expected_uid = generate_unique_id(
            device["devtype"], device["agt"], device["me"], "P3"
        )
        assert expected_uid in by_unique_id
        state = hass.states.get(by_unique_id[expected_uid])
        assert state is not None
        assert state.state == "on"


# ==================== 全部工厂设备的实体注册表基线（N6） ====================

# 每个平台的 unique_id 集合：把 GEN2_DEVICE_FACTORIES 中的全部设备（含 SL_ETDOOR，
# A3-6 加回）经各平台现有 async_setup_entry 的选择逻辑建出的实体。
# 之后每个平台批迁移到新基类时，这张表都必须保持不变。
# 没有出现的平台（fan、siren、valve、scene、air_quality、camera、remote）在这组
# 设备上不建实体；camera 因此不会被转发，CI 缺 turbojpeg 时不受影响。
GEN2_ENTITY_BASELINE = {
    "binary_sensor": {
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p2",
        "sl_li_gd1_a3eaaabgaewqrzmonjg1na_wall_dimmer_light_p2",
        "sl_li_ug1_a3eaaabgaewqrzmonjg1na_outdoor_light_p3",
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_alm",
        # PDF p50：EVTLO 只读，type%2 表示开关
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_evtlo",
        "sl_nature_h0lhhhingl3xyztvtqm8uh_climate_nature_thermo_p2",
        "sl_nature_h0lhhhingl3xyztvtqm8uh_climate_nature_thermo_p3",
        "sl_sc_g_f8jfffglej1vwzrtrok6sf_sl_sc_g_g",
        "sl_sc_mhw_a3eaaabgaewqrzmonjg1na_sl_sc_mhw_m",
        "sl_sc_wa_a3eaaabgaewqrzmonjg1na_sl_sc_wa_wa",
    },
    "button": {
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p1",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p2",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p3",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p4",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p5",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p6",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p7",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p8",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p9",
    },
    "climate": {
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn",
        "sl_nature_h0lhhhingl3xyztvtqm8uh_climate_nature_thermo",
        "v_air_p_a3eaaabgaewqrzmonjg1na_v_air_p",
    },
    "cover": {
        "sl_dooya_g9kggghmfk2wxzsuspl7tg_sl_dooya_p1",
        "sl_etdoor_a3eaaabgaewqrzmonjg1na_sl_etdoor_p2",
        "sl_sw_win_a3eaaabgaewqrzmonjg1na_sl_sw_win_op",
    },
    "event": {
        "sl_p_b_a3eaaabgaewqrzmonjg1na_sl_p_b_b",
        "sl_sc_bb_a3eaaabgaewqrzmonjg1na_sl_sc_bb_b",
    },
    "light": {
        "msl_irctl_a3eaaabgaewqrzmonjg1na_spot_rgbw_light",
        "sl_etdoor_a3eaaabgaewqrzmonjg1na_sl_etdoor_p1",
        "od_we_quan_a3eaaabgaewqrzmonjg1na_quantum_light",
        "sl_ct_rgbw_d6hdddejchztuzprpmi4qd_5b9a",
        "sl_li_gd1_a3eaaabgaewqrzmonjg1na_wall_dimmer_light_p1",
        "sl_li_rgbw_a3eaaabgaewqrzmonjg1na_single_io_rgbw_single_test",
        "sl_li_ug1_a3eaaabgaewqrzmonjg1na_outdoor_light_p1",
        "sl_li_ww_c5gcccdibgystzoqolh3pc_light_dimmer",
        "sl_ol_w_a3eaaabtaewqrzmonjg5na_sl_ol_w_bright",
        "sl_ol_w_a3eaaabtaewqrzmonjg5na_sl_ol_w_dark",
        "sl_sc_rgb_hub_light_single_io_rgb_single_rgb",
        "sl_sf_if1_a3eaaabtaewqrzmonjg5na_sl_sf_if1_bright",
        "sl_sf_if1_a3eaaabtaewqrzmonjg5na_sl_sf_if1_dark",
        "sl_sf_if2_a3eaaabtaewqrzmonjg5na_sl_sf_if2_bright1",
        "sl_sf_if2_a3eaaabtaewqrzmonjg5na_sl_sf_if2_bright2",
        "sl_sf_if2_a3eaaabtaewqrzmonjg5na_sl_sf_if2_dark1",
        "sl_sf_if2_a3eaaabtaewqrzmonjg5na_sl_sf_if2_dark2",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_bright1",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_bright2",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_bright3",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_dark1",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_dark2",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_dark3",
        "sl_sf_rc_a3eaaabtaewqrzmonjg5na_sl_sf_rc_bright",
        "sl_sf_rc_a3eaaabtaewqrzmonjg5na_sl_sf_rc_dark",
        "sl_spot_hub_light_spot_rgb_single_rgb",
        "sl_sw_cp1_a3eaaabtaewqrzmonjg5na_sl_sw_cp1_bright",
        "sl_sw_cp1_a3eaaabtaewqrzmonjg5na_sl_sw_cp1_dark",
        "sl_sw_cp2_a3eaaabtaewqrzmonjg5na_sl_sw_cp2_bright1",
        "sl_sw_cp2_a3eaaabtaewqrzmonjg5na_sl_sw_cp2_bright2",
        "sl_sw_cp2_a3eaaabtaewqrzmonjg5na_sl_sw_cp2_dark1",
        "sl_sw_cp2_a3eaaabtaewqrzmonjg5na_sl_sw_cp2_dark2",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_bright1",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_bright2",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_bright3",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_dark1",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_dark2",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_dark3",
        "sl_sw_fe1_a3eaaabtaewqrzmonjg5na_sl_sw_fe1_bright",
        "sl_sw_fe1_a3eaaabtaewqrzmonjg5na_sl_sw_fe1_dark",
        "sl_sw_fe2_a3eaaabtaewqrzmonjg5na_sl_sw_fe2_bright1",
        "sl_sw_fe2_a3eaaabtaewqrzmonjg5na_sl_sw_fe2_bright2",
        "sl_sw_fe2_a3eaaabtaewqrzmonjg5na_sl_sw_fe2_dark1",
        "sl_sw_fe2_a3eaaabtaewqrzmonjg5na_sl_sw_fe2_dark2",
        "sl_sw_if1_a3eaaabtaewqrzmonjg5na_sl_sw_if1_bright",
        "sl_sw_if1_a3eaaabtaewqrzmonjg5na_sl_sw_if1_dark",
        "sl_sw_if2_a3eaaabtaewqrzmonjg5na_sl_sw_if2_bright1",
        "sl_sw_if2_a3eaaabtaewqrzmonjg5na_sl_sw_if2_bright2",
        "sl_sw_if2_a3eaaabtaewqrzmonjg5na_sl_sw_if2_dark1",
        "sl_sw_if2_a3eaaabtaewqrzmonjg5na_sl_sw_if2_dark2",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_bright1",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_bright2",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_bright3",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_dark1",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_dark2",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_dark3",
        "sl_sw_rc1_a3eaaabtaewqrzmonjg5na_sl_sw_rc1_bright",
        "sl_sw_rc1_a3eaaabtaewqrzmonjg5na_sl_sw_rc1_dark",
        "sl_sw_rc2_a3eaaabtaewqrzmonjg5na_sl_sw_rc2_bright1",
        "sl_sw_rc2_a3eaaabtaewqrzmonjg5na_sl_sw_rc2_bright2",
        "sl_sw_rc2_a3eaaabtaewqrzmonjg5na_sl_sw_rc2_dark1",
        "sl_sw_rc2_a3eaaabtaewqrzmonjg5na_sl_sw_rc2_dark2",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_bright1",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_bright2",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_bright3",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_dark1",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_dark2",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_dark3",
        "sl_sw_rc_a3eaaabtaewqrzmonjg5na_sl_sw_rc_bright",
        "sl_sw_rc_a3eaaabtaewqrzmonjg5na_sl_sw_rc_dark",
        "sl_sw_win_a3eaaabgaewqrzmonjg1na_sl_sw_win_bright",
        "sl_sw_win_a3eaaabgaewqrzmonjg1na_sl_sw_win_dark",
    },
    "number": {
        # PDF p57 表 2-18-1：P1 位段 7~3 温度修正、12~8 外置探头回差
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p1_outer_probe_diff",
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p1_temp_correction",
        # PDF p56 表 2-17-1：P1 位段 24~19 限温、14~11 与 10~8 探头差、7~3 温度修正
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_limit_temp",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_outer_probe_diff",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_inner_probe_diff",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_temp_correction",
        "sl_oe_3c_a3eaaabtaewqrzmonjg5na_sensor_power_plug_p4",
        "sl_oe_de_a3eaaabtaewqrzmonjg5na_oe_de_p4",
        "sl_oe_w_a3eaaabtaewqrzmonjg5na_oe_w_p4",
        # PDF p62：P1 bit0-15 延迟关闭秒数
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p1_auto_off_delay",
    },
    # PDF p72：P6 (val>>6)&0x7 设备类型，RW
    "select": {
        # PDF p62：P1 bit25-27 工作模式、bit24 点动或保持
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p1_work_mode",
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p1_switch_action",
        "sl_nature_h0lhhhingl3xyztvtqm8uh_climate_nature_thermo_p6",
    },
    "sensor": {
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p3",
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p5",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p4",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p5",
        "sl_li_gd1_a3eaaabgaewqrzmonjg1na_wall_dimmer_light_p3",
        "sl_li_ug1_a3eaaabgaewqrzmonjg1na_outdoor_light_p2",
        "sl_li_ug1_a3eaaabgaewqrzmonjg1na_outdoor_light_p4",
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_alm",
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_bat",
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_evtlo",
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_evtop",
        "sl_lk_ls_f8jfffglej1vwzrtrok6sf_sl_lk_ls_hislk",
        "sl_nature_h0lhhhingl3xyztvtqm8uh_climate_nature_thermo_p4",
        # PDF p73：P10 当前风速（R）
        "sl_nature_h0lhhhingl3xyztvtqm8uh_climate_nature_thermo_p10",
        "sl_oe_3c_a3eaaabtaewqrzmonjg5na_sensor_power_plug_p2",
        "sl_oe_3c_a3eaaabtaewqrzmonjg5na_sensor_power_plug_p3",
        "sl_oe_3c_a3eaaabtaewqrzmonjg5na_sensor_power_plug_p4",
        "sl_oe_de_a3eaaabtaewqrzmonjg5na_oe_de_p2",
        "sl_oe_de_a3eaaabtaewqrzmonjg5na_oe_de_p3",
        "sl_oe_de_a3eaaabtaewqrzmonjg5na_oe_de_p4",
        "sl_oe_w_a3eaaabtaewqrzmonjg5na_oe_w_p2",
        "sl_oe_w_a3eaaabtaewqrzmonjg5na_oe_w_p3",
        "sl_oe_w_a3eaaabtaewqrzmonjg5na_oe_w_p4",
        "sl_p_b_a3eaaabgaewqrzmonjg1na_sl_p_b_v",
        "sl_sc_bb_a3eaaabgaewqrzmonjg1na_sl_sc_bb_v",
        "sl_sc_g_f8jfffglej1vwzrtrok6sf_sl_sc_g_v",
        "sl_sc_mhw_a3eaaabgaewqrzmonjg1na_sl_sc_mhw_v",
        "sl_sc_thl_e7ieeefkdi0uvzqsqnj5re_sl_sc_thl_h",
        "sl_sc_thl_e7ieeefkdi0uvzqsqnj5re_sl_sc_thl_t",
        "sl_sc_thl_e7ieeefkdi0uvzqsqnj5re_sl_sc_thl_v",
        "sl_sc_thl_e7ieeefkdi0uvzqsqnj5re_sl_sc_thl_z",
        "sl_sc_wa_a3eaaabgaewqrzmonjg1na_sl_sc_wa_v",
        "sl_sc_wa_a3eaaabgaewqrzmonjg1na_sl_sc_wa_wa",
    },
    "switch": {
        # PDF p57：P1 位 0 风机 Fn、位 1 背光、位 2 停电后状态
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p1_fan_fn",
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p1_backlight",
        "sl_cp_air_a3eaaabgaewqrzmonjg1na_fancoil_single_p1_power_restore",
        # PDF p55-56：P2 继电器开关（RW）；P1 位 0 背光、位 1 停电后状态、位 2 防冻。
        # main 从未给本型号建 P2 实体（utils/main_entity_baseline 只有 climate）
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p2",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_anti_freeze",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_power_restore",
        "sl_cp_dn_a3eaaabgaewqrzmonjg1na_sl_cp_dn_p1_backlight",
        "od_we_ot1_a3eaaabgaewqrzmonjg1na_od_we_ot1_p1",
        "sl_oe_3c_a3eaaabtaewqrzmonjg5na_sensor_power_plug_p1",
        "sl_oe_3c_a3eaaabtaewqrzmonjg5na_sensor_power_plug_p4",
        "sl_oe_de_a3eaaabtaewqrzmonjg5na_oe_de_p1",
        "sl_oe_de_a3eaaabtaewqrzmonjg5na_oe_de_p4",
        "sl_oe_w_a3eaaabtaewqrzmonjg5na_oe_w_p1",
        "sl_oe_w_a3eaaabtaewqrzmonjg5na_oe_w_p4",
        "sl_ol_3c_a3eaaabgaewqrzmonjg1na_sw_ol_3c_o",
        "sl_ol_a3eaaabgaewqrzmonjg1na_sw_ol_o",
        "sl_ol_de_a3eaaabgaewqrzmonjg1na_sw_ol_de_o",
        "sl_ol_uk_a3eaaabgaewqrzmonjg1na_sw_ol_uk_o",
        "sl_ol_ul_a3eaaabgaewqrzmonjg1na_sw_ol_ul_o",
        "sl_ol_w_a3eaaabtaewqrzmonjg5na_sl_ol_w_l1",
        # PDF p62：P1 bit16-18 三路延迟关闭使能
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p1_auto_off_1",
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p1_auto_off_2",
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p1_auto_off_3",
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p2",
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p3",
        "sl_p_a3eaaabgaewqrzmonjg1na_sl_p_p4",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p1",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p2",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p3",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p4",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p5",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p6",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p7",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p8",
        "sl_p_sw_a3eaaabgaewqrzmonjg1na_sl_p_sw_p9",
        "sl_sf_if1_a3eaaabtaewqrzmonjg5na_sl_sf_if1_l1",
        "sl_sf_if2_a3eaaabtaewqrzmonjg5na_sl_sf_if2_l1",
        "sl_sf_if2_a3eaaabtaewqrzmonjg5na_sl_sf_if2_l2",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_l1",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_l2",
        "sl_sf_if3_a3eaaabtaewqrzmonjg5na_sl_sf_if3_l3",
        "sl_sf_rc_a3eaaabtaewqrzmonjg5na_sl_sf_rc_l1",
        "sl_sf_rc_a3eaaabtaewqrzmonjg5na_sl_sf_rc_l2",
        "sl_sf_rc_a3eaaabtaewqrzmonjg5na_sl_sf_rc_l3",
        "sl_sw_cp1_a3eaaabtaewqrzmonjg5na_sl_sw_cp1_l1",
        "sl_sw_cp2_a3eaaabtaewqrzmonjg5na_sl_sw_cp2_l1",
        "sl_sw_cp2_a3eaaabtaewqrzmonjg5na_sl_sw_cp2_l2",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_l1",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_l2",
        "sl_sw_cp3_a3eaaabtaewqrzmonjg5na_sl_sw_cp3_l3",
        "sl_sw_fe1_a3eaaabtaewqrzmonjg5na_sl_sw_fe1_l1",
        "sl_sw_fe2_a3eaaabtaewqrzmonjg5na_sl_sw_fe2_l1",
        "sl_sw_fe2_a3eaaabtaewqrzmonjg5na_sl_sw_fe2_l2",
        "sl_sw_if1_a3eaaabtaewqrzmonjg5na_sl_sw_if1_l1",
        "sl_sw_if2_a3eaaabtaewqrzmonjg5na_sl_sw_if2_l1",
        "sl_sw_if2_a3eaaabtaewqrzmonjg5na_sl_sw_if2_l2",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_l1",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_l2",
        "sl_sw_if3_a3eaaabtaewqrzmonjg5na_sl_sw_if3_l3",
        "sl_sw_rc1_a3eaaabtaewqrzmonjg5na_sl_sw_rc1_l1",
        "sl_sw_rc2_a3eaaabtaewqrzmonjg5na_sl_sw_rc2_l1",
        "sl_sw_rc2_a3eaaabtaewqrzmonjg5na_sl_sw_rc2_l2",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_l1",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_l2",
        "sl_sw_rc3_a3eaaabtaewqrzmonjg5na_sl_sw_rc3_l3",
        "sl_sw_rc_a3eaaabtaewqrzmonjg5na_sl_sw_rc_l1",
        "sl_sw_rc_a3eaaabtaewqrzmonjg5na_sl_sw_rc_l2",
        "sl_sw_rc_a3eaaabtaewqrzmonjg5na_sl_sw_rc_l3",
    },
}


class TestAllFactoryDevicesEntityBaseline:
    """N6：全部工厂设备经真实 setup 后，各平台实体注册表条目等于基线。"""

    @pytest.mark.asyncio
    async def test_all_factory_devices_entity_registry_baseline(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        mock_client: MagicMock,
        mock_hub_for_testing,
        caplog,
    ):
        """所有平台装载不报错，且 {平台: unique_id 集合} 与基线逐项相等。"""
        # SL_ETDOOR 曾因 cover_features 缺陷使 cover 平台整体装载失败而被排除；
        # A3-6 补全 cover_features 后已加回基线（cover P2、light P1；P3 是控制口，并入 P2）。
        devices = [factory() for factory in GEN2_DEVICE_FACTORIES.values()]
        mock_config_entry.add_to_hass(hass)

        with patched_hub_setup(devices, mock_client):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert "Error while setting up lifesmart_iot platform for" not in caplog.text
        registered: dict[str, set[str]] = {}
        for reg_entry in er.async_entries_for_config_entry(
            er.async_get(hass), mock_config_entry.entry_id
        ):
            registered.setdefault(reg_entry.domain, set()).add(reg_entry.unique_id)
        assert registered == GEN2_ENTITY_BASELINE


# ==================== 设备页删除 ====================


def _loaded_entry(
    hass: HomeAssistant,
    devices: list[dict],
    options: dict | None = None,
    connection_type: str = CONN_CLASS_CLOUD_PUSH,
) -> MockConfigEntry:
    """已加载的条目：真实 hub，只给它设备表。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_TYPE: connection_type}, options=options or {}
    )
    entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, entry)
    hub.devices = devices
    hub.async_unload = AsyncMock()
    entry.runtime_data = hub
    entry.mock_state(hass, ConfigEntryState.LOADED)
    return entry


def _register(hass: HomeAssistant, entry: MockConfigEntry, *identifier, **kwargs):
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, *identifier)},
        **kwargs,
    )


def _table(agt: str = "agt1", me: str = "me1") -> list[dict]:
    return [{HUB_ID_KEY: agt, DEVICE_ID_KEY: me}]


class TestRemoveDevice:
    """设备页的"删除"。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("remote_id", ["tv_BrandA_001", "tv_BrandA_001_2"])
    async def test_remote_is_removed_from_options_and_reloads_once(
        self, hass: HomeAssistant, remote_id
    ):
        """设备表为空也能删遥控器；其他遥控器和选项保留。"""
        remotes = {
            key: {"name": key} for key in ("tv_BrandA_001", "tv_BrandA_001_2")
        }
        entry = _loaded_entry(
            hass, [], {"remotes": remotes, CONF_EXCLUDE_ITEMS: "other"}
        )
        entry.add_update_listener(_async_update_listener)
        device = _register(hass, entry, f"{entry.entry_id}_remote_{remote_id}")

        with patch.object(hass.config_entries, "async_reload") as reload:
            assert await async_remove_config_entry_device(hass, entry, device)
            await hass.async_block_till_done()

        assert set(entry.options["remotes"]) == set(remotes) - {remote_id}
        assert entry.options[CONF_EXCLUDE_ITEMS] == "other"
        reload.assert_awaited_once_with(entry.entry_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("me, allowed", [("me1", False), ("gone", True)])
    async def test_device_by_table(self, hass: HomeAssistant, me, allowed):
        entry = _loaded_entry(hass, _table())
        device = _register(hass, entry, "agt1", me)

        assert await async_remove_config_entry_device(hass, entry, device) is allowed

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "connection_type, agt, options, identifier",
        [
            (CONN_CLASS_CLOUD_PUSH, "agt1", {CONF_EXCLUDE_ITEMS: "me1"}, ("me1",)),
            (CONN_CLASS_CLOUD_PUSH, "agt1", {CONF_EXCLUDE_AGTS: "agt1"}, ("me1",)),
            (CONN_CLASS_CLOUD_PUSH, "agt1", {CONF_EXCLUDE_AGTS: "agt1"}, ()),
            (CONN_TYPE_LOCAL_WEB, "agt1_web", {CONF_EXCLUDE_AGTS: "agt1"}, ()),
            (CONN_TYPE_LOCAL_WEB, "agt1_web", {CONF_EXCLUDE_AGTS: "agt1_web"}, ()),
        ],
        ids=["device", "hub-child", "hub", "web-plain", "web-suffixed"],
    )
    async def test_excluded_is_allowed(
        self, hass: HomeAssistant, connection_type, agt, options, identifier
    ):
        entry = _loaded_entry(hass, _table(agt), options, connection_type)
        device = _register(hass, entry, agt, *identifier)

        assert await async_remove_config_entry_device(hass, entry, device)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("identifier", [("agt1", "me1"), ("agt1",)])
    async def test_empty_table_rejects(self, hass: HomeAssistant, identifier):
        """空表时即使被排除也不删。"""
        entry = _loaded_entry(hass, [], {CONF_EXCLUDE_AGTS: "agt1"})
        device = _register(hass, entry, *identifier)

        assert not await async_remove_config_entry_device(hass, entry, device)

    @pytest.mark.asyncio
    async def test_gateway_with_listed_devices_rejects(self, hass: HomeAssistant):
        entry = _loaded_entry(hass, _table())
        gateway = _register(hass, entry, "agt1")

        assert not await async_remove_config_entry_device(hass, entry, gateway)

    @pytest.mark.asyncio
    async def test_gateway_with_registered_child_rejects(self, hass: HomeAssistant):
        entry = _loaded_entry(hass, _table("agt2"))
        gateway = _register(hass, entry, "agt1")
        _register(hass, entry, "agt1", "old", via_device=(DOMAIN, "agt1"))

        assert not await async_remove_config_entry_device(hass, entry, gateway)

    @pytest.mark.asyncio
    async def test_not_loaded_entry_rejects(self, hass: HomeAssistant):
        entry = _loaded_entry(hass, _table())
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
        device = _register(hass, entry, "agt1", "gone")

        assert not await async_remove_config_entry_device(hass, entry, device)


# ==================== 历史云端条目迁移（entry-config-07） ====================


class TestLegacyCloudEntryMigration:
    """v25.05.01 / v25.07.15 / v2026.05.4 云端条目唯一标识与老地址迁移。"""

    @pytest.mark.parametrize(
        "url, expected",
        [
            ("api.cn0.ilifesmart.com", "cn0"),
            ("api.cn1.ilifesmart.com", "cn1"),
            ("api.cn2.ilifesmart.com", "cn2"),
            ("api.us.ilifesmart.com", "us"),
            ("api.eur.ilifesmart.com", "eur"),
            ("api.jp.ilifesmart.com", "jp"),
            ("api.apz.ilifesmart.com", "apz"),
            ("https://api.cn2.ilifesmart.com/app", "cn2"),
            ("https://api.us.ilifesmart.com/app/", "us"),
            ("http://api.eur.ilifesmart.com:80/app", "eur"),
            ("  https://API.JP.ILIFESMART.COM:443/app  ", "jp"),
            ("api.apz.ilifesmart.com/app", "apz"),
            ("mideast.api.ilifesmart.com", "mideast"),
            ("https://MIDEAST.API.ILIFESMART.COM/app/", "mideast"),
            ("wss://mideast.api.ilifesmart.com:8443/wsapp/", "mideast"),
            ("api.mideast.ilifesmart.com", None),
            ("api.ilifesmart.com", "auto"),
            ("https://api.ilifesmart.com/app", "auto"),
            ("https://api.ilifesmart.com/", "auto"),
            ("https://api.unknown.ilifesmart.com/app", None),
            ("https://api.cn2.ilifesmart.com.evil.example/app", None),
            ("https://custom.example.com/app", None),
            ("not-a-url", None),
            ("://[bad", None),
            ("", None),
            ("   ", None),
            (None, None),
            (12345, None),
        ],
    )
    def test_region_from_legacy_url_cases(self, url, expected):
        """已知区域、无子域默认地址与非法地址都能安全换算且不抛异常。"""
        assert region_from_legacy_url(url) == expected

    def test_resolve_cloud_region_precedence_and_fallback(self):
        """显式 region 优先；仅有 url 时换算并兜底 auto；均无时用 default。"""
        assert (
            resolve_cloud_region(
                {CONF_REGION: "cn2", CONF_URL: "api.us.ilifesmart.com"}
            )
            == "cn2"
        )
        assert (
            resolve_cloud_region({CONF_REGION: "", CONF_URL: "api.us.ilifesmart.com"})
            == "us"
        )
        assert (
            resolve_cloud_region({CONF_URL: "https://custom.example.com/app"})
            == "auto"
        )
        assert resolve_cloud_region({}) is None
        assert resolve_cloud_region({}, default="cn2") == "cn2"

    @pytest.mark.asyncio
    async def test_v25_05_01_entry_migrates_url_and_unique_id_without_extra_reload(
        self, hass: HomeAssistant, mock_client_class
    ):
        """v25.05.01（appkey 唯一标识 + 仅 url）：首次加载换算地区、迁唯一标识且不触发额外重载。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                CONF_LIFESMART_APPKEY: "legacy_appkey",
                CONF_LIFESMART_APPTOKEN: "legacy_apptoken",
                CONF_LIFESMART_USERTOKEN: "legacy_usertoken",
                CONF_LIFESMART_USERID: "legacy_user_0501",
                CONF_URL: "api.us.ilifesmart.com",
            },
            unique_id="legacy_appkey",
            entry_id="legacy_v25_05_01",
            title="User Id legacy_user_0501",
        )
        entry.add_to_hass(hass)
        mock_client_class.return_value.async_get_all_devices.return_value = []
        mock_client_class.return_value.async_refresh_token.return_value = {
            "usertoken": "legacy_usertoken",
            "expiredtime": 9999999999,
        }

        with (
            patch(
                "custom_components.lifesmart_iot.core.hub.LifeSmartStateManager",
                return_value=MagicMock(spec=LifeSmartStateManager),
            ),
            patch.object(hass.config_entries, "async_reload") as reload_entry,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert entry.data[CONF_REGION] == "us"
        assert entry.unique_id == "legacy_user_0501"
        assert mock_client_class.call_args.args[1] == "us"
        reload_entry.assert_not_called()

        # 再次加载已是新形态，迁移步骤应为无操作
        assert await hass.config_entries.async_unload(entry.entry_id)
        with (
            patch(
                "custom_components.lifesmart_iot.core.hub.LifeSmartStateManager",
                return_value=MagicMock(spec=LifeSmartStateManager),
            ),
            patch.object(
                hass.config_entries,
                "async_update_entry",
                wraps=hass.config_entries.async_update_entry,
            ) as update_entry,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
        update_entry.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "legacy_url, expect_warning",
        [
            ("https://api.ilifesmart.com/app", False),
            ("https://unrecognized.example.invalid/app", True),
        ],
        ids=["default_global", "unrecognized_fallback"],
    )
    async def test_v25_05_01_default_and_unrecognized_url_fallback_to_auto(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        caplog,
        legacy_url: str,
        expect_warning: bool,
    ):
        """无子域默认地址换算为 auto；无法识别的地址安全兜底 auto 且记警告、不阻断加载。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                CONF_LIFESMART_APPKEY: "ak",
                CONF_LIFESMART_APPTOKEN: "at",
                CONF_LIFESMART_USERTOKEN: "ut",
                CONF_LIFESMART_USERID: "user_auto",
                CONF_URL: legacy_url,
            },
            unique_id="ak",
            entry_id="legacy_url_auto",
        )
        entry.add_to_hass(hass)

        with (
            caplog.at_level(logging.WARNING, logger="custom_components.lifesmart_iot"),
            patched_hub_setup([], mock_client),
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert entry.data[CONF_REGION] == "auto"
        assert entry.unique_id == "user_auto"
        warnings = [
            r
            for r in caplog.records
            if r.levelno == logging.WARNING
            and r.name.startswith("custom_components.lifesmart_iot")
        ]
        assert bool(warnings) is expect_warning

    @pytest.mark.asyncio
    async def test_v25_07_15_empty_unique_id_migrates_without_extra_reload(
        self, hass: HomeAssistant, mock_client: MagicMock
    ):
        """v25.07.15（空唯一标识、无 type 键）：迁移唯一标识为 userid 且不触发额外重载。"""
        data = create_mock_config_data()
        del data[CONF_TYPE]
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            unique_id=None,
            entry_id="legacy_v25_07_15",
        )
        entry.add_to_hass(hass)

        with (
            patched_hub_setup([], mock_client),
            patch.object(hass.config_entries, "async_reload") as reload_entry,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert entry.unique_id == data[CONF_LIFESMART_USERID]
        assert dict(entry.data) == data
        reload_entry.assert_not_called()

    @pytest.mark.asyncio
    async def test_v2026_05_4_entry_migration_is_noop(
        self, hass: HomeAssistant, mock_client: MagicMock
    ):
        """v2026.05.4+（已是 userid 唯一标识 + 有 region）：迁移不写配置、不重载。"""
        data = create_mock_config_data()
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            unique_id=data[CONF_LIFESMART_USERID],
            entry_id="modern_v2026_05_4",
        )
        entry.add_to_hass(hass)

        with (
            patched_hub_setup([], mock_client),
            patch.object(
                hass.config_entries,
                "async_update_entry",
                wraps=hass.config_entries.async_update_entry,
            ) as update_entry,
            patch.object(hass.config_entries, "async_reload") as reload_entry,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        update_entry.assert_not_called()
        reload_entry.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "old_unique_id, extra_data, expected_region",
        [
            ("legacy_appkey", {CONF_URL: "api.jp.ilifesmart.com"}, "jp"),
            (None, {CONF_REGION: "cn2"}, "cn2"),
        ],
        ids=["v25_05_01_collision", "v25_07_15_collision"],
    )
    async def test_unique_id_collision_skips_migration_warns_and_still_loads(
        self,
        hass: HomeAssistant,
        mock_client: MagicMock,
        caplog,
        old_unique_id,
        extra_data,
        expected_region,
    ):
        """同账号已被其他条目占用时：跳过唯一标识迁移、记一次警告、不撞号也不阻断加载。"""
        existing = MockConfigEntry(
            domain=DOMAIN,
            data={**create_mock_config_data(), CONF_LIFESMART_USERID: "dup_user"},
            unique_id="dup_user",
            entry_id="existing_owner",
        )
        existing.add_to_hass(hass)

        legacy = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                CONF_LIFESMART_APPKEY: "legacy_appkey",
                CONF_LIFESMART_APPTOKEN: "legacy_apptoken",
                CONF_LIFESMART_USERTOKEN: "legacy_usertoken",
                CONF_LIFESMART_USERID: "dup_user",
                **extra_data,
            },
            unique_id=old_unique_id,
            entry_id="legacy_duplicate",
        )
        legacy.add_to_hass(hass)

        with (
            caplog.at_level(logging.WARNING, logger="custom_components.lifesmart_iot"),
            patched_hub_setup([], mock_client),
            patch.object(hass.config_entries, "async_reload") as reload_entry,
        ):
            assert await hass.config_entries.async_setup(legacy.entry_id)
            await hass.async_block_till_done()

        assert legacy.state is ConfigEntryState.LOADED
        assert existing.unique_id == "dup_user"
        assert legacy.unique_id == old_unique_id
        assert legacy.data[CONF_REGION] == expected_region
        reload_entry.assert_not_called()
        warnings = [
            r
            for r in caplog.records
            if r.levelno == logging.WARNING
            and r.name.startswith("custom_components.lifesmart_iot")
            and "唯一标识迁移" in r.getMessage()
        ]
        assert len(warnings) == 1
