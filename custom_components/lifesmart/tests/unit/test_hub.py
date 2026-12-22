"""
测试 Hub 模块的核心功能。

此测试文件专门测试 hub.py 中的 LifeSmartHub 类，包括：
- Hub 的创建和初始化
- 客户端管理（OAPI 和本地 TCP）
- 设备数据管理
- 实时状态更新处理
- WebSocket 状态管理器
- 生命周期管理（设置和卸载）
"""

import asyncio
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import aiohttp
import pytest
from homeassistant.config_entries import CONN_CLASS_CLOUD_PUSH, ConfigEntryState
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_TYPE,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.const import (
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERTOKEN,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
    SUBDEVICE_INDEX_KEY,
    CONF_EXCLUDE_ITEMS,
    CONF_EXCLUDE_AGTS,
    CONF_AI_INCLUDE_ITEMS,
    CONF_AI_INCLUDE_AGTS,
    WS_RECONNECT_CONFIG,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.client import LifeSmartTCPClient
from custom_components.lifesmart.core.concurrency_manager import ConcurrencyManager
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart.core.hub import (
    LifeSmartHub,
    LifeSmartStateManager,
    resolve_device_table,
)
from custom_components.lifesmart.core.resolver import get_device_resolver
from ..utils.constants import (
    HUB_BUSINESS_LOGIC_TEST_VALUES,
    HUB_BUSINESS_LOGIC_EXTENDED,
)
from ..utils.typed_factories import create_gen2_devices, create_mock_oapi_client


@pytest.fixture
def mock_config_entry_oapi():
    """提供 OAPI 模式的配置条目。"""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
            CONF_LIFESMART_APPKEY: HUB_BUSINESS_LOGIC_TEST_VALUES["test_appkey_oapi"],
            CONF_LIFESMART_APPTOKEN: HUB_BUSINESS_LOGIC_TEST_VALUES[
                "test_apptoken_oapi"
            ],
            CONF_LIFESMART_USERID: HUB_BUSINESS_LOGIC_TEST_VALUES["test_userid_oapi"],
            CONF_LIFESMART_USERTOKEN: HUB_BUSINESS_LOGIC_TEST_VALUES[
                "test_usertoken_oapi"
            ],
            CONF_LIFESMART_AUTH_METHOD: "token",
        },
        entry_id=HUB_BUSINESS_LOGIC_TEST_VALUES["test_entry_oapi_id"],
    )


@pytest.fixture
def mock_config_entry_local():
    """提供本地模式的配置条目。"""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "local_push",
            CONF_HOST: HUB_BUSINESS_LOGIC_TEST_VALUES["local_test_ip"],
            CONF_PORT: 8080,
            CONF_USERNAME: HUB_BUSINESS_LOGIC_EXTENDED["local_test_user"],
            CONF_PASSWORD: HUB_BUSINESS_LOGIC_EXTENDED["local_test_password"],
        },
        entry_id=HUB_BUSINESS_LOGIC_TEST_VALUES["test_entry_local_id"],
    )


class TestLifeSmartHub:
    """测试 LifeSmartHub 类的核心功能。"""

    @pytest.mark.asyncio
    async def test_setup_client_creation_failure(self, hass: HomeAssistant):
        """测试客户端创建失败的处理。"""
        mock_config_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                CONF_LIFESMART_APPKEY: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_appkey_oapi"
                ],
                CONF_LIFESMART_APPTOKEN: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_apptoken_oapi"
                ],
                CONF_LIFESMART_USERID: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_userid_oapi"
                ],
                CONF_LIFESMART_USERTOKEN: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_usertoken_oapi"
                ],
            },
        )

        hub = LifeSmartHub(hass, mock_config_entry)

        # 模拟OAPI客户端创建失败
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient",
            side_effect=RuntimeError("客户端创建失败"),
        ):
            with pytest.raises(RuntimeError, match="客户端创建失败"):
                await hub.async_setup()

    @pytest.mark.asyncio
    async def test_get_devices_failure(self, hass: HomeAssistant):
        """测试获取设备失败的处理。"""
        mock_config_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
                CONF_LIFESMART_APPKEY: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_appkey_oapi"
                ],
                CONF_LIFESMART_APPTOKEN: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_apptoken_oapi"
                ],
                CONF_LIFESMART_USERID: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_userid_oapi"
                ],
                CONF_LIFESMART_USERTOKEN: HUB_BUSINESS_LOGIC_TEST_VALUES[
                    "test_usertoken_oapi"
                ],
            },
        )
        mock_config_entry.add_to_hass(hass)

        hub = LifeSmartHub(hass, mock_config_entry)

        # 模拟客户端正常创建但获取设备失败
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = create_mock_oapi_client()
            mock_client_cls.return_value = mock_client
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["test_usertoken_oapi"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            mock_client.async_get_all_devices.side_effect = RuntimeError("获取设备失败")

            with pytest.raises(RuntimeError, match="获取设备失败"):
                await hub.async_setup()

    @pytest.mark.asyncio
    async def test_register_device_registry_failure(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试设备注册失败的处理。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        # 模拟设备注册失败
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = create_mock_oapi_client()
            mock_client_cls.return_value = mock_client
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["test_usertoken_oapi"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            mock_client.async_get_all_devices.return_value = [
                {
                    HUB_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["test_hub_primary"],
                    DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES[
                        "test_device_primary"
                    ],
                    DEVICE_TYPE_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["test_device_type"],
                    "name": HUB_BUSINESS_LOGIC_TEST_VALUES["test_device_name"],
                }
            ]

            with patch(
                "homeassistant.helpers.device_registry.async_get"
            ) as mock_get_registry:
                mock_registry = MagicMock()
                mock_get_registry.return_value = mock_registry
                mock_registry.async_get_or_create.side_effect = RuntimeError(
                    "设备注册失败"
                )

                # 设备注册失败会导致整体设置失败
                with pytest.raises(RuntimeError, match="设备注册失败"):
                    await hub.async_setup()

    @pytest.mark.asyncio
    async def test_state_manager_start_failure(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试状态管理器启动失败。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = create_mock_oapi_client()
            mock_client_cls.return_value = mock_client
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["test_usertoken_oapi"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            mock_client.async_get_all_devices.return_value = []
            # get_wss_url is already properly mocked in create_mock_oapi_client()

            with patch(
                "custom_components.lifesmart.core.hub.LifeSmartStateManager"
            ) as mock_state_mgr_cls:
                mock_state_mgr = MagicMock()
                mock_state_mgr_cls.return_value = mock_state_mgr
                mock_state_mgr.start.side_effect = RuntimeError("状态管理器启动失败")

                # 状态管理器启动失败会导致整体设置失败
                with pytest.raises(RuntimeError, match="状态管理器启动失败"):
                    await hub.async_setup()

                # 清理可能创建的资源
                if hub._refresh_task_unsub is not None:
                    hub._refresh_task_unsub()
                    hub._refresh_task_unsub = None

    @pytest.mark.asyncio
    async def test_local_tcp_connection_failure(self, hass: HomeAssistant):
        """测试本地TCP连接失败。"""
        mock_config_entry_local = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: "local_push",
                CONF_HOST: HUB_BUSINESS_LOGIC_TEST_VALUES["local_test_ip"],
                CONF_PORT: HUB_BUSINESS_LOGIC_TEST_VALUES["local_test_port"],
                CONF_USERNAME: HUB_BUSINESS_LOGIC_TEST_VALUES["local_admin_user"],
                CONF_PASSWORD: HUB_BUSINESS_LOGIC_TEST_VALUES["local_admin_pass"],
            },
        )
        mock_config_entry_local.add_to_hass(hass)

        hub = LifeSmartHub(hass, mock_config_entry_local)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartTCPClient"
        ) as mock_client_cls:
            mock_client = create_autospec(LifeSmartTCPClient, instance=True)
            mock_client_cls.return_value = mock_client
            mock_client.async_get_all_devices.return_value = []

            with pytest.raises(ConfigEntryNotReady, match="从本地网关获取设备列表失败"):
                await hub.async_setup()

        # 设备为空时先清理一次，随后 8888 路径的捕获再清理一次
        assert mock_client.disconnect.call_count == 2

    @pytest.mark.asyncio
    async def test_token_refresh_task_creation(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试令牌刷新任务创建。"""
        # 创建密码认证的配置条目
        password_config_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **mock_config_entry_oapi.data,
                CONF_LIFESMART_AUTH_METHOD: "password",
            },
        )
        password_config_entry.add_to_hass(hass)

        hub = LifeSmartHub(hass, password_config_entry)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = create_mock_oapi_client()
            mock_client_cls.return_value = mock_client
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["test_usertoken_oapi"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            mock_client.async_get_all_devices.return_value = []

            with (
                patch(
                    "custom_components.lifesmart.core.hub.async_track_time_interval"
                ) as mock_track,
                patch(
                    "custom_components.lifesmart.core.hub.LifeSmartStateManager"
                ) as mock_state_mgr_cls,
            ):
                mock_state_mgr = MagicMock()
                mock_state_mgr.stop = AsyncMock()
                mock_state_mgr_cls.return_value = mock_state_mgr
                result = await hub.async_setup()
                assert result is True, "设置应该成功"
                # 验证刷新任务被创建
                mock_track.assert_called()

                await hub.async_unload()

    @pytest.mark.asyncio
    async def test_periodic_refresh_execution(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试定时刷新执行逻辑。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = create_mock_oapi_client()
            mock_client_cls.return_value = mock_client
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["test_usertoken_oapi"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            mock_client.async_get_all_devices.return_value = [
                {
                    "agt": HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                    "me": HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                }
            ]

            # 设置client实例
            hub.client = mock_client

            # 直接调用定时刷新方法
            await hub._async_periodic_refresh()

            # 验证async_get_all_devices被调用
            mock_client.async_get_all_devices.assert_called_once()

    @pytest.mark.asyncio
    async def test_ws_timeout_configuration(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试WebSocket超时配置。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = create_mock_oapi_client()
            mock_client_cls.return_value = mock_client
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["test_usertoken_oapi"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            mock_client.async_get_all_devices.return_value = []
            # get_wss_url is already properly mocked in create_mock_oapi_client()

            # Verify the state manager is created from native hub setup.
            with patch(
                "custom_components.lifesmart.core.hub.LifeSmartStateManager"
            ) as mock_state_mgr_cls:
                mock_state_mgr = MagicMock()
                mock_state_mgr.stop = AsyncMock()  # Make stop method async
                mock_state_mgr_cls.return_value = mock_state_mgr

                result = await hub.async_setup()
                assert result is True, "设置应该成功"

                # 验证状态管理器被创建
                mock_state_mgr_cls.assert_called_once()
                # 验证状态管理器被启动
                mock_state_mgr.start.assert_called_once()

                # 清理资源
                await hub.async_unload()

    @pytest.mark.asyncio
    async def test_hub_initialization(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试 Hub 的基本初始化。"""
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        assert hub.hass == hass, "Hub的hass实例应该正确"
        assert hub.config_entry == mock_config_entry_oapi, "Hub的配置条目应该正确"
        assert hub.client is None, "初始化时客户端应该为None"
        assert hub.devices == [], "初始化时设备列表应该为空"
        assert hub._state_manager is None, "初始化时状态管理器应该为None"
        assert hub._local_task is None, "初始化时本地任务应该为None"
        assert hub._refresh_task_unsub is None, "初始化时刷新任务取消器应该为None"

    @pytest.mark.asyncio
    async def test_hub_setup_oapi_success(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试 OAPI 模式下 Hub 的成功设置。"""
        # 将配置条目添加到 hass
        mock_config_entry_oapi.add_to_hass(hass)

        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        mock_devices = [
            {
                "agt": HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                "me": HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                "devtype": HUB_BUSINESS_LOGIC_EXTENDED["device_type_switch"],
            }
        ]

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_class:
            mock_client = create_mock_oapi_client()
            mock_client_class.return_value = mock_client
            mock_client.async_get_all_devices.return_value = mock_devices
            mock_client.async_refresh_token.return_value = {
                "usertoken": HUB_BUSINESS_LOGIC_TEST_VALUES["new_token_refresh"],
                "expiredtime": HUB_BUSINESS_LOGIC_TEST_VALUES["token_expiry_time"],
            }
            # get_wss_url is already properly mocked in create_mock_oapi_client()

            with patch(
                "custom_components.lifesmart.core.hub.LifeSmartStateManager"
            ) as mock_state_manager_class:
                # 创建正确的mock实例，区分同步和异步方法
                mock_state_manager_instance = MagicMock()
                mock_state_manager_instance.set_token_expiry = MagicMock()  # 同步方法
                mock_state_manager_instance.start = MagicMock()  # 同步方法
                mock_state_manager_instance.stop = AsyncMock()  # 异步方法
                mock_state_manager_class.return_value = mock_state_manager_instance

                result = await hub.async_setup()

                assert result is True, "云端模式设置应该成功"
                assert hub.client == mock_client, "Hub的客户端应该被正确设置"
                assert hub.devices == mock_devices, "Hub的设备列表应该被正确设置"
                assert hub._state_manager is not None, "状态管理器应该被创建"
                mock_state_manager_instance.start.assert_called_once()

                # 清理资源
                await hub.async_unload()

    @pytest.mark.asyncio
    async def test_hub_setup_local_success(
        self, hass: HomeAssistant, mock_config_entry_local
    ):
        """测试本地模式下 Hub 的成功设置。"""
        # 将配置条目添加到 hass
        mock_config_entry_local.add_to_hass(hass)

        hub = LifeSmartHub(hass, mock_config_entry_local)
        mock_devices = [
            {
                "agt": HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                "me": HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                "devtype": HUB_BUSINESS_LOGIC_EXTENDED["device_type_switch"],
            }
        ]

        with (
            patch(
                "custom_components.lifesmart.core.hub.LifeSmartTCPClient"
            ) as mock_client_class,
            patch(
                "custom_components.lifesmart.core.hub.LifeSmartStateManager"
            ) as mock_state_mgr_cls,
        ):
            mock_state_mgr = MagicMock()
            mock_state_mgr.stop = AsyncMock()
            mock_state_mgr_cls.return_value = mock_state_mgr
            mock_client = mock_client_class.return_value
            mock_client.async_get_all_devices = AsyncMock(return_value=mock_devices)

            # 模拟异步连接任务 - 创建一个真正的 asyncio Task
            async def dummy_task():
                await asyncio.sleep(100)  # 永不结束的任务

            real_task = asyncio.create_task(dummy_task())
            with patch.object(
                mock_config_entry_local,
                "async_create_background_task",
                return_value=real_task,
            ):
                result = await hub.async_setup()

                assert result is True, "本地模式设置应该成功"
                assert hub.client == mock_client, "Hub的客户端应该被正确设置"
                assert hub.devices == mock_devices, "Hub的设备列表应该被正确设置"
                assert hub._local_task == real_task, "本地任务应该被正确设置"

                # 清理资源
                await hub.async_unload()

    @pytest.mark.asyncio
    async def test_hub_setup_auth_error(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试 Hub 设置时的认证错误。"""
        # 确保配置条目被添加到 hass 中，这样重新认证流程才能找到它
        mock_config_entry_oapi.add_to_hass(hass)

        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as mock_client_class:
            mock_client = create_mock_oapi_client()
            mock_client_class.return_value = mock_client
            mock_client.async_refresh_token.side_effect = LifeSmartAuthError(
                "Auth failed"
            )

            with pytest.raises(ConfigEntryNotReady) as exc_info:
                await hub.async_setup()

        assert exc_info.value.translation_key == "cannot_connect"

    @pytest.mark.asyncio
    async def test_hub_get_methods(self, hass: HomeAssistant, mock_config_entry_oapi):
        """测试 Hub 的便利方法。"""
        # 添加配置条目到 hass
        mock_config_entry_oapi.add_to_hass(hass)

        # 使用 async_update_entry 来正确设置选项（hub 在构造时解析选项）
        hass.config_entries.async_update_entry(
            mock_config_entry_oapi,
            options={
                "exclude": HUB_BUSINESS_LOGIC_EXTENDED["exclude_devices_list"],
                "exclude_agt": HUB_BUSINESS_LOGIC_EXTENDED["exclude_hubs_list"],
            },
        )

        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        mock_client = MagicMock()
        mock_devices = [
            {
                "agt": HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                "me": HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
            }
        ]

        hub.client = mock_client
        hub.devices = mock_devices

        # 测试 get_client
        assert hub.get_client() == mock_client, "get_client应该返回正确的客户端"

        # 测试 get_devices
        assert hub.get_devices() == mock_devices, "get_devices应该返回正确的设备列表"

        # 测试 get_exclude_config
        exclude_devices, exclude_hubs = hub.get_exclude_config()
        assert exclude_devices == {
            HUB_BUSINESS_LOGIC_EXTENDED["exclude_device_1"],
            HUB_BUSINESS_LOGIC_EXTENDED["exclude_device_2"],
        }, "排除设备列表应该正确解析"
        assert exclude_hubs == {
            HUB_BUSINESS_LOGIC_EXTENDED["exclude_hub_2"]
        }, "排除Hub列表应该正确解析"

    @pytest.mark.asyncio
    async def test_data_update_handler(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试数据更新处理器。"""
        # 添加配置条目到 hass
        mock_config_entry_oapi.add_to_hass(hass)

        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        # 测试正常的数据更新
        raw_data = {
            "msg": {
                DEVICE_TYPE_KEY: "SL_SW",
                HUB_ID_KEY: "hub1",
                DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                SUBDEVICE_INDEX_KEY: "L1",
            }
        }

        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            await hub.data_update_handler(raw_data)
            mock_dispatcher.assert_called_once()

        # 测试空数据包
        await hub.data_update_handler({"msg": {}})

        # 测试 AI 事件
        ai_data = {
            "msg": {
                DEVICE_TYPE_KEY: "SL_SCENE",
                HUB_ID_KEY: "hub1",
                DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                SUBDEVICE_INDEX_KEY: "s",
            }
        }

        with patch.object(hub, "_handle_ai_event") as mock_ai_handler:
            await hub.data_update_handler(ai_data)
            mock_ai_handler.assert_called_once()

    @pytest.mark.asyncio
    async def test_hub_unload(self, hass: HomeAssistant, mock_config_entry_oapi):
        """测试 Hub 的卸载功能。"""
        import asyncio

        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        # 模拟已设置的状态
        mock_refresh_unsub = MagicMock()
        mock_state_manager = AsyncMock()
        mock_client = MagicMock()

        # 创建一个真正的任务用于测试
        async def dummy_task():
            await asyncio.sleep(100)  # 永不结束的任务

        real_task = asyncio.create_task(dummy_task())

        hub._refresh_task_unsub = mock_refresh_unsub
        hub._state_manager = mock_state_manager
        hub.client = mock_client
        hub._local_task = real_task

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartTCPClient"
        ) as mock_local_client:
            # 设置 client 为本地客户端类型
            hub.client = mock_local_client.return_value

            await hub.async_unload()

            # 验证清理调用
            mock_refresh_unsub.assert_called_once()
            mock_state_manager.stop.assert_called_once()
            mock_local_client.return_value.disconnect.assert_called_once()

            # 验证任务被取消
            assert real_task.cancelled(), "任务应该被取消"


class TestLifeSmartStateManager:
    """测试 LifeSmartStateManager 的功能。"""

    @pytest.fixture
    def mock_oapi_client(self):
        """提供模拟的 OAPI 客户端。"""
        client = create_mock_oapi_client()
        client.generate_wss_auth.return_value = '{"auth": "test"}'
        return client

    @pytest.fixture
    def mock_config_entry(self):
        """提供模拟的配置条目。"""
        return MockConfigEntry(
            domain=DOMAIN,
            data={CONF_LIFESMART_USERTOKEN: "test_token"},
            entry_id="test_entry",
        )

    @pytest.mark.asyncio
    async def test_state_manager_initialization(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试状态管理器的初始化。"""
        refresh_callback = AsyncMock()
        push_callback = AsyncMock()

        manager = _make_state_manager(
            hass,
            mock_config_entry,
            mock_oapi_client,
            refresh_callback=refresh_callback,
            push_callback=push_callback,
        )

        assert manager.ws_url == "wss://test.com/ws"
        assert manager._ws is None
        assert manager._ws_task is None
        assert manager._token_task is None
        assert manager._retry_count == 0
        assert manager.push_callback is push_callback
        assert manager.refresh_callback is refresh_callback

    @pytest.mark.asyncio
    async def test_state_manager_token_expiry(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试状态管理器的令牌过期时间设置。"""
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)

        expiry_time = 9999999999
        manager.set_token_expiry(expiry_time)

        assert manager._token_expiry_time == expiry_time

    @pytest.mark.asyncio
    async def test_state_manager_start_stop(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试状态管理器的启动和停止。"""
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)
        created = []
        real_create_background_task = mock_config_entry.async_create_background_task

        def create_background_task(hass_arg, target, name, eager_start=True):
            task = real_create_background_task(hass_arg, target, name, eager_start)
            created.append(task)
            return task

        with (
            patch.object(LifeSmartStateManager, "_create_websocket", _hang_websocket),
            patch.object(
                mock_config_entry,
                "async_create_background_task",
                side_effect=create_background_task,
            ),
        ):
            manager.start()
            assert created == [manager._ws_task, manager._token_task]

            await manager.stop()

        assert manager._ws_task.done()
        assert manager._token_task.done()

    @pytest.mark.asyncio
    async def test_state_manager_create_websocket_ssl_error(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试WebSocket创建时的错误处理。"""
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)

        class CertSession:
            async def ws_connect(self, *args, **kwargs):
                conn_key = SimpleNamespace(host="test.com", port=443, is_ssl=True)
                raise aiohttp.ClientConnectorCertificateError(
                    conn_key, RuntimeError("cert")
                )

        with patch(
            "custom_components.lifesmart.core.hub.async_get_clientsession",
            return_value=CertSession(),
        ):
            with pytest.raises(aiohttp.ClientConnectorCertificateError):
                await manager._create_websocket()

    @pytest.mark.asyncio
    async def test_state_manager_perform_auth_failure(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试WebSocket认证失败的处理。"""
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)

        manager._ws = _AuthWebSocket(
            SimpleNamespace(
                type=aiohttp.WSMsgType.TEXT,
                data=json.dumps({"code": 1, "message": "denied"}),
            )
        )
        with pytest.raises(PermissionError, match="认证被服务器拒绝"):
            await manager._perform_auth()

        manager._ws = _AuthWebSocket(
            SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=b"")
        )
        with pytest.raises(PermissionError, match="非预期的响应类型"):
            await manager._perform_auth()

    @pytest.mark.asyncio
    async def test_state_manager_message_consumer_error(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试消息消费循环中的错误处理。"""
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)

        class BrokenWebSocket:
            def __aiter__(self):
                return self

            async def __anext__(self):
                raise RuntimeError("stream broken")

        manager._ws = BrokenWebSocket()

        with pytest.raises(RuntimeError, match="stream broken"):
            await manager._message_consumer()

    @pytest.mark.asyncio
    async def test_state_manager_process_text_message(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        caplog,
    ):
        """测试文本消息处理。"""
        push_callback = AsyncMock()
        manager = _make_state_manager(
            hass, mock_config_entry, mock_oapi_client, push_callback=push_callback
        )

        # 测试有效的io消息
        valid_message = '{"type": "io", "msg": {"test": "data"}}'
        await manager._process_text_message(valid_message)
        push_callback.assert_awaited_once_with({"type": "io", "msg": {"test": "data"}})

        # 测试无效JSON
        invalid_json = "invalid json"
        await manager._process_text_message(invalid_json)
        assert "无法解析收到的 WebSocket 消息" in caplog.text
        assert push_callback.await_count == 1

        # 测试非io类型消息
        non_io_message = '{"type": "other", "data": "test"}'
        await manager._process_text_message(non_io_message)
        assert push_callback.await_count == 1

    @pytest.mark.asyncio
    async def test_state_manager_schedule_retry(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        caplog,
    ):
        """测试重试调度逻辑。"""
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)
        delays = []

        async def record_sleep(delay):
            delays.append(delay)

        with patch("custom_components.lifesmart.core.hub.asyncio.sleep", record_sleep):
            # 第一次重试
            await manager._schedule_retry()
            assert manager._retry_count == 1
            assert manager._last_disconnect_time is not None
            assert len(delays) == 1

            # 超过最大重试次数后仍等待有界延迟并记 warning，不停止重连
            max_attempts = manager._get_max_reconnect_attempts()
            manager._retry_count = max_attempts
            with caplog.at_level(logging.WARNING):
                await manager._schedule_retry()
            assert manager._retry_count == max_attempts + 1
            assert len(delays) == 2
            assert 1.0 <= delays[1] <= WS_RECONNECT_CONFIG["max_backoff_seconds"] * 1.6
            assert "持续重试" in caplog.text

            # 极大的重试次数不会因指数退避溢出
            manager._retry_count = 5000
            await manager._schedule_retry()
            assert manager._retry_count == 5001
            assert len(delays) == 3
            assert 1.0 <= delays[2] <= WS_RECONNECT_CONFIG["max_backoff_seconds"] * 1.6

    @pytest.mark.asyncio
    async def test_state_manager_token_refresh_handler(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试令牌刷新处理器。"""
        mock_config_entry.add_to_hass(hass)
        manager = _make_state_manager(hass, mock_config_entry, mock_oapi_client)

        import time

        current_time = int(time.time())
        new_expiry = current_time + 10000
        mock_oapi_client.async_refresh_token = AsyncMock(
            return_value={"usertoken": "new_token", "expiredtime": new_expiry}
        )
        # 设在刷新阈值内，第一轮循环即刷新
        manager._token_expiry_time = current_time + 60
        sleeps = []

        async def sleep_then_cancel(delay):
            sleeps.append(delay)
            if len(sleeps) >= 2:
                raise asyncio.CancelledError

        with patch(
            "custom_components.lifesmart.core.hub.asyncio.sleep", sleep_then_cancel
        ):
            await manager._token_refresh_handler()

        mock_oapi_client.async_refresh_token.assert_awaited_once()
        assert manager._token_expiry_time == new_expiry
        assert mock_config_entry.data[CONF_LIFESMART_USERTOKEN] == "new_token"

    @pytest.mark.asyncio
    async def test_state_manager_auth_with_disconnect_recovery(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """测试认证成功后的断线恢复逻辑。"""
        refresh_callback = AsyncMock()
        manager = _make_state_manager(
            hass,
            mock_config_entry,
            mock_oapi_client,
            refresh_callback=refresh_callback,
        )
        success = SimpleNamespace(
            type=aiohttp.WSMsgType.TEXT,
            data=json.dumps({"code": 0, "message": "success"}),
        )
        created = []
        real_create_background_task = mock_config_entry.async_create_background_task

        def create_background_task(hass_arg, target, name, eager_start=True):
            task = real_create_background_task(hass_arg, target, name, eager_start)
            created.append((name, task))
            return task

        with patch.object(
            mock_config_entry,
            "async_create_background_task",
            side_effect=create_background_task,
        ):
            # 首次连接（无断线记录）：不调度刷新
            manager._ws = _AuthWebSocket(success)
            assert manager._last_disconnect_time is None
            await manager._perform_auth()
            assert created == []
            refresh_callback.assert_not_called()

            # 短断线（5 分钟）：同样立即调度全量刷新并重置状态
            manager._ws = _AuthWebSocket(success)
            manager._last_disconnect_time = datetime.now() - timedelta(minutes=5)
            manager._retry_count = 3
            manager._unknown_error_count = 2
            await manager._perform_auth()

            assert [name for name, _task in created] == [
                f"lifesmart_reconnect_refresh_{mock_config_entry.entry_id}"
            ]
            await created[0][1]
            refresh_callback.assert_awaited_once()
            assert manager._last_disconnect_time is None
            assert manager._retry_count == 0
            assert manager._unknown_error_count == 0

            # 长断线（31 分钟）：同样调度全量刷新
            manager._ws = _AuthWebSocket(success)
            manager._last_disconnect_time = datetime.now() - timedelta(minutes=31)
            await manager._perform_auth()

            assert [name for name, _task in created] == [
                f"lifesmart_reconnect_refresh_{mock_config_entry.entry_id}"
            ] * 2
            await created[1][1]
            assert refresh_callback.await_count == 2
            assert manager._last_disconnect_time is None

    @pytest.mark.asyncio
    async def test_state_manager_closed_message_sets_disconnect_and_triggers_refresh_on_reconnect(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """WSMsgType.CLOSED 正常退出后记录断线、退避等待，重连认证时调度全量刷新。"""
        refresh_callback = AsyncMock()
        manager = _make_state_manager(
            hass,
            mock_config_entry,
            mock_oapi_client,
            refresh_callback=refresh_callback,
        )
        created = []
        real_create_background_task = mock_config_entry.async_create_background_task

        def create_background_task(hass_arg, target, name, eager_start=True):
            task = real_create_background_task(hass_arg, target, name, eager_start)
            created.append((name, task))
            return task

        delays = []

        async def record_sleep(delay):
            delays.append(delay)

        def stop_manager():
            manager._should_stop = True

        websockets = iter(
            [
                _ScriptedWebSocket(
                    [SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=None)]
                ),
                _ScriptedWebSocket([], on_exhausted=stop_manager),
            ]
        )
        snapshots = []

        async def create_websocket(_manager):
            snapshots.append(
                (
                    len(created),
                    manager._last_disconnect_time is not None,
                    manager._retry_count,
                    len(delays),
                )
            )
            return next(websockets)

        with (
            patch.object(LifeSmartStateManager, "_create_websocket", create_websocket),
            patch.object(
                mock_config_entry,
                "async_create_background_task",
                side_effect=create_background_task,
            ),
            patch("custom_components.lifesmart.core.hub.asyncio.sleep", record_sleep),
        ):
            await manager._connection_handler()

        # 首次连接：无断线记录、未调度刷新；CLOSED 退出后记录断线并等待退避后再连
        assert snapshots == [(0, False, 0, 0), (0, True, 1, 1)]
        assert len(delays) == 1
        # 重连认证成功：调度全量刷新并重置状态
        assert [name for name, _task in created] == [
            f"lifesmart_reconnect_refresh_{mock_config_entry.entry_id}"
        ]
        await created[0][1]
        refresh_callback.assert_awaited_once()
        assert manager._last_disconnect_time is None
        assert manager._retry_count == 0
        assert manager._should_stop is True

    @pytest.mark.asyncio
    async def test_state_manager_retries_past_max_retries_and_recovers(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
    ):
        """瞬时网络错误超过 max_retries 与 max_attempts 后仍持续重试并恢复。"""
        refresh_callback = AsyncMock()
        manager = _make_state_manager(
            hass,
            mock_config_entry,
            mock_oapi_client,
            refresh_callback=refresh_callback,
        )
        failures = max(manager.max_retries, manager._get_max_reconnect_attempts()) + 3
        created = []
        real_create_background_task = mock_config_entry.async_create_background_task

        def create_background_task(hass_arg, target, name, eager_start=True):
            task = real_create_background_task(hass_arg, target, name, eager_start)
            created.append((name, task))
            return task

        delays = []

        async def record_sleep(delay):
            delays.append(delay)

        def stop_manager():
            manager._should_stop = True

        attempts = 0

        async def create_websocket(_manager):
            nonlocal attempts
            attempts += 1
            if attempts <= failures:
                raise ConnectionError("transient network failure")
            return _ScriptedWebSocket([], on_exhausted=stop_manager)

        with (
            patch.object(LifeSmartStateManager, "_create_websocket", create_websocket),
            patch.object(
                mock_config_entry,
                "async_create_background_task",
                side_effect=create_background_task,
            ),
            patch("custom_components.lifesmart.core.hub.asyncio.sleep", record_sleep),
        ):
            await manager._connection_handler()

        assert attempts == failures + 1
        assert len(delays) == failures
        assert all(delay >= 1.0 for delay in delays)
        assert [name for name, _task in created] == [
            f"lifesmart_reconnect_refresh_{mock_config_entry.entry_id}"
        ]
        await created[0][1]
        refresh_callback.assert_awaited_once()
        assert manager._retry_count == 0
        assert manager._last_disconnect_time is None

    @pytest.mark.asyncio
    async def test_periodic_refresh(self, hass: HomeAssistant, mock_config_entry_oapi):
        """测试定时刷新：设备表更新并分发全局刷新信号。"""
        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        mock_client = create_mock_oapi_client()
        mock_devices = [
            {
                "agt": HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                "me": HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
            }
        ]
        mock_client.async_get_all_devices.return_value = mock_devices
        hub.client = mock_client

        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            await hub._async_periodic_refresh()

        assert hub.devices == mock_devices
        mock_dispatcher.assert_called_once_with(
            hass, refresh_signal(mock_config_entry_oapi.entry_id)
        )

    @pytest.mark.asyncio
    async def test_periodic_refresh_with_error(
        self, hass: HomeAssistant, mock_config_entry_oapi, caplog
    ):
        """测试定时刷新遇到 API 错误：设备表不变，记 warning，不分发。"""
        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        mock_client = create_mock_oapi_client()
        mock_client.async_get_all_devices.side_effect = LifeSmartAPIError("API Error")
        hub.client = mock_client
        original_devices = [{"agt": "hub1", "me": "dev1"}]
        hub.devices = original_devices

        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            await hub._async_periodic_refresh()

        assert hub.devices is original_devices
        mock_dispatcher.assert_not_called()
        assert "定时刷新失败: API Error" in caplog.text

    @pytest.mark.asyncio
    async def test_hub_setup_local_connection_failure(
        self, hass: HomeAssistant, mock_config_entry_local
    ):
        """测试本地模式设备表为空：NotReady，连接任务已结束，disconnect 被调用。"""
        client = _hanging_tcp_client(devices=[])
        hub = LifeSmartHub(hass, mock_config_entry_local)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartTCPClient",
            return_value=client,
        ):
            with pytest.raises(ConfigEntryNotReady):
                await hub.async_setup()

        assert hub._local_task.done()
        client.disconnect.assert_called()

    @pytest.mark.asyncio
    async def test_hub_setup_local_exception(
        self, hass: HomeAssistant, mock_config_entry_local
    ):
        """测试本地模式取设备表抛错：NotReady，连接任务已结束。"""
        client = _hanging_tcp_client(devices=[])
        client.async_get_all_devices.side_effect = OSError("gateway unreachable")
        hub = LifeSmartHub(hass, mock_config_entry_local)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartTCPClient",
            return_value=client,
        ):
            with pytest.raises(ConfigEntryNotReady):
                await hub.async_setup()

        assert hub._local_task.done()

    @pytest.mark.asyncio
    async def test_hub_setup_oapi_auth_error_password_login(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试密码登录时凭据错误（10005）：ConfigEntryAuthFailed。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            mock_config_entry_oapi,
            data={
                **mock_config_entry_oapi.data,
                CONF_LIFESMART_AUTH_METHOD: "password",
            },
        )
        mock_client = create_mock_oapi_client()
        mock_client.login_async.side_effect = LifeSmartAuthError(
            "用户凭据已失效", 10005
        )
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient",
            return_value=mock_client,
        ):
            with pytest.raises(ConfigEntryAuthFailed) as exc_info:
                await hub.async_setup()

        assert exc_info.value.translation_key == "auth_failed"

    @pytest.mark.asyncio
    async def test_hub_setup_api_error(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试取设备表时 API 错误（10008）：NotReady（cannot_connect）。"""
        mock_config_entry_oapi.add_to_hass(hass)
        mock_client = create_mock_oapi_client()
        mock_client.async_get_all_devices.side_effect = LifeSmartAPIError(
            "服务器内部错误", 10008
        )
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient",
            return_value=mock_client,
        ):
            with pytest.raises(ConfigEntryNotReady) as exc_info:
                await hub.async_setup()

        assert exc_info.value.translation_key == "cannot_connect"

    @pytest.mark.asyncio
    async def test_data_update_handler_filtered_device(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试被过滤设备的数据更新不分发。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            mock_config_entry_oapi,
            options={
                CONF_EXCLUDE_ITEMS: "filtered_device",
                CONF_EXCLUDE_AGTS: "filtered_hub",
            },
        )
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        filtered_by_hub = {
            "msg": {
                DEVICE_TYPE_KEY: "SL_SW",
                HUB_ID_KEY: "filtered_hub",
                DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                SUBDEVICE_INDEX_KEY: "L1",
            }
        }
        filtered_by_device = {
            "msg": {
                DEVICE_TYPE_KEY: "SL_SW",
                HUB_ID_KEY: "hub1",
                DEVICE_ID_KEY: "filtered_device",
                SUBDEVICE_INDEX_KEY: "L1",
            }
        }

        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            await hub.data_update_handler(filtered_by_hub)
            await hub.data_update_handler(filtered_by_device)

        mock_dispatcher.assert_not_called()

    @pytest.mark.asyncio
    async def test_data_update_handler_error_handling(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试 agt 为 None 的推送：以空串 agt 分发一次，不抛异常。"""
        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        device_id = HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"]
        msg = {
            DEVICE_TYPE_KEY: "SL_SW",
            HUB_ID_KEY: None,
            DEVICE_ID_KEY: device_id,
            SUBDEVICE_INDEX_KEY: "L1",
        }

        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            await hub.data_update_handler({"msg": msg})

        unique_id = generate_unique_id("SL_SW", "", device_id, "L1")
        mock_dispatcher.assert_called_once_with(
            hass, push_signal(mock_config_entry_oapi.entry_id, unique_id), msg
        )

    @pytest.mark.asyncio
    async def test_handle_ai_event(
        self, hass: HomeAssistant, mock_config_entry_oapi, caplog
    ):
        """测试 AI 事件处理：设备与网关都在 AI 名单中时记 info。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            mock_config_entry_oapi,
            options={
                CONF_AI_INCLUDE_ITEMS: "ai_device",
                CONF_AI_INCLUDE_AGTS: "ai_hub",
            },
        )
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        ai_event_data = {
            DEVICE_TYPE_KEY: "SL_SCENE",
            HUB_ID_KEY: "ai_hub",
            DEVICE_ID_KEY: "ai_device",
        }

        with caplog.at_level(
            logging.INFO, logger="custom_components.lifesmart.core.hub"
        ):
            hub._handle_ai_event(ai_event_data, "ai_device", "ai_hub")
        assert "触发AI事件" in caplog.text

    @pytest.mark.asyncio
    async def test_async_register_hubs(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试中枢设备注册：每个网关注册一个设备，没有 agt 的设备不注册。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        hub_identifier = HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"]
        hub.devices = [
            {
                HUB_ID_KEY: hub_identifier,
                DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
            },
            {HUB_ID_KEY: "hub2", DEVICE_ID_KEY: "dev2"},
            {"invalid": "devices"},  # 没有hub_id的设备
        ]

        await hub._async_register_hubs()

        registry = dr.async_get(hass)
        registered = dr.async_entries_for_config_entry(
            registry, mock_config_entry_oapi.entry_id
        )
        assert {
            identifier for device in registered for identifier in device.identifiers
        } == {(DOMAIN, hub_identifier), (DOMAIN, "hub2")}

    @pytest.mark.asyncio
    async def test_get_device_follows_table_replacement(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """N12：get_device 在定时刷新整表替换后返回新表中的设备，不存在时返回 None。"""
        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        old = {HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev1", "name": "old"}
        hub.devices = [old]
        assert hub.get_device("hub1", "dev1") is old

        new = {HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev1", "name": "new"}
        hub.client = create_mock_oapi_client()
        hub.client.async_get_all_devices.return_value = [new]
        await hub._async_periodic_refresh()

        assert hub.get_device("hub1", "dev1") is new
        assert hub.get_device("hub1", "gone") is None
        assert hub.get_device("hub2", "dev1") is None

    @pytest.mark.asyncio
    async def test_gateway_device_id_matches_device_registry(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """N27：gateway_device_id 等于注册表中网关设备的 id；未注册的 agt 返回 None。"""
        mock_config_entry_oapi.add_to_hass(hass)
        hub = LifeSmartHub(hass, mock_config_entry_oapi)
        hub.devices = [
            {HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev1"},
            {HUB_ID_KEY: "hub2", DEVICE_ID_KEY: "dev2"},
        ]

        await hub._async_register_hubs()

        registry = dr.async_get(hass)
        for agt in ("hub1", "hub2"):
            device_entry = registry.async_get_device(identifiers={(DOMAIN, agt)})
            assert device_entry is not None
            assert hub.gateway_device_id(agt) == device_entry.id
        assert hub.gateway_device_id("unregistered") is None

    @pytest.mark.asyncio
    async def test_cleanup_local_task(
        self, hass: HomeAssistant, mock_config_entry_local
    ):
        """测试本地任务清理：断开客户端，挂起的连接任务被取消。"""
        hub = LifeSmartHub(hass, mock_config_entry_local)
        hub.client = create_autospec(LifeSmartTCPClient, instance=True)
        hub._local_task = asyncio.create_task(asyncio.Event().wait())

        await hub._cleanup_local_task()

        assert hub._local_task.cancelled()
        hub.client.disconnect.assert_called_once()

    @pytest.mark.asyncio
    async def test_hub_setup_token_update(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """测试设置过程中的令牌更新：refresh 返回新令牌后写回 entry。"""
        mock_config_entry_oapi.add_to_hass(hass)
        mock_client = create_mock_oapi_client()
        mock_client.async_refresh_token.return_value = {
            "usertoken": "refreshed_token",
            "expiredtime": 9999999999,
        }
        hub = LifeSmartHub(hass, mock_config_entry_oapi)

        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient",
            return_value=mock_client,
        ):
            await hub._setup_oapi_client(dict(mock_config_entry_oapi.data))

        assert mock_config_entry_oapi.data[CONF_LIFESMART_USERTOKEN] == (
            "refreshed_token"
        )

    @pytest.mark.asyncio
    async def test_local_update_callback(
        self, hass: HomeAssistant, mock_config_entry_local
    ):
        """测试本地更新回调：推送经 data_update_handler 分发到实体信号。"""
        hub = LifeSmartHub(hass, mock_config_entry_local)
        msg = {
            DEVICE_TYPE_KEY: "SL_SW",
            HUB_ID_KEY: "hub1",
            DEVICE_ID_KEY: "dev1",
            SUBDEVICE_INDEX_KEY: "L1",
        }

        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            await hub._local_update_callback({"msg": msg})

        unique_id = generate_unique_id("SL_SW", "hub1", "dev1", "L1")
        mock_dispatcher.assert_called_once_with(
            hass, push_signal(mock_config_entry_local.entry_id, unique_id), msg
        )

    @pytest.mark.asyncio
    async def test_local_update_callback_refresh_updates_devices_and_dispatches(
        self, hass: HomeAssistant, mock_config_entry_local
    ):
        """本地重连 refresh：替换设备表并发全局刷新信号，不走 data_update_handler。"""
        hub = LifeSmartHub(hass, mock_config_entry_local)
        hub.devices = [{HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev1", "data": {}}]
        refreshed = [
            {HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev1", "data": {"L1": {"val": 1}}}
        ]

        with (
            patch(
                "custom_components.lifesmart.core.hub.async_dispatcher_send"
            ) as mock_dispatcher,
            patch.object(
                hub, "data_update_handler", new_callable=AsyncMock
            ) as mock_handler,
        ):
            await hub._local_update_callback({"type": "refresh", "devices": refreshed})

        assert hub.devices is refreshed
        mock_dispatcher.assert_called_once_with(
            hass, refresh_signal(mock_config_entry_local.entry_id)
        )
        mock_handler.assert_not_awaited()


@pytest.mark.parametrize(
    "excluded_devices,excluded_hubs,expected_resolved",
    [
        pytest.param(set(), set(), ["plug_a", "plug_c", "plug_d"], id="no_exclusion"),
        pytest.param({"plug_d"}, {"hub_b"}, ["plug_a"], id="excluded"),
    ],
)
def test_resolve_device_table_filters_collects_and_stays_silent(
    caplog, excluded_devices, excluded_hubs, expected_resolved
):
    """N13：排除项不进任何一组；无法解析的 devtype 进失败组；成功组保持表序；不记日志。"""
    plug_a, plug_c, plug_d = create_gen2_devices(["SL_OL", "SL_OL", "SL_OL"])
    plug_a.update({HUB_ID_KEY: "hub_a", DEVICE_ID_KEY: "plug_a"})
    plug_c.update({HUB_ID_KEY: "hub_b", DEVICE_ID_KEY: "plug_c"})
    plug_d.update({HUB_ID_KEY: "hub_a", DEVICE_ID_KEY: "plug_d"})
    unknown = {
        HUB_ID_KEY: "hub_a",
        DEVICE_ID_KEY: "unknown_dev",
        DEVICE_TYPE_KEY: "NOT_A_REAL_DEVTYPE",
        "data": {},
    }
    table = [plug_a, unknown, plug_c, plug_d]
    resolver = get_device_resolver()
    caplog.clear()

    with caplog.at_level(logging.DEBUG):
        resolved, failed = resolve_device_table(
            table, excluded_devices, excluded_hubs, resolver
        )

    assert [device[DEVICE_ID_KEY] for device, _ in resolved] == expected_resolved
    assert all(config.device_type == "SL_OL" for _, config in resolved)
    assert len(failed) == 1
    assert failed[0][0] is unknown
    assert "NOT_A_REAL_DEVTYPE" in failed[0][1]
    assert caplog.records == []


def test_hub_resolve_devices_populates_and_warns_once_per_failure(
    hass: HomeAssistant, caplog
):
    """resolve_devices：按表序填充 resolved_devices，每台失败设备恰一条 WARNING。"""
    plug_a, plug_c, plug_d = create_gen2_devices(["SL_OL", "SL_OL", "SL_OL"])
    plug_a.update({HUB_ID_KEY: "hub_a", DEVICE_ID_KEY: "plug_a"})
    plug_c.update({HUB_ID_KEY: "hub_b", DEVICE_ID_KEY: "plug_c"})
    plug_d.update({HUB_ID_KEY: "hub_a", DEVICE_ID_KEY: "plug_d"})
    unknown = {
        HUB_ID_KEY: "hub_a",
        DEVICE_ID_KEY: "unknown_dev",
        DEVICE_TYPE_KEY: "NOT_A_REAL_DEVTYPE",
        "data": {},
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={CONF_EXCLUDE_ITEMS: "plug_d", CONF_EXCLUDE_AGTS: "hub_b"},
    )
    hub = LifeSmartHub(hass, entry)
    hub.devices = [plug_a, unknown, plug_c, plug_d]
    assert hub.resolved_devices == ()

    with caplog.at_level(logging.DEBUG):
        hub.resolve_devices()

    assert [device[DEVICE_ID_KEY] for device, _ in hub.resolved_devices] == ["plug_a"]
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "agt=hub_a" in message
    assert "me=unknown_dev" in message
    assert "devtype=NOT_A_REAL_DEVTYPE" in message
    assert "NOT_A_REAL_DEVTYPE" in message.split("): ", 1)[1]


class _AuthWebSocket:
    """WebSocket 认证用替身：send_str 记录载荷，receive 返回给定的帧。"""

    def __init__(self, response):
        self.response = response
        self.sent = []

    async def send_str(self, payload):
        self.sent.append(payload)

    async def receive(self, timeout=None):
        return self.response


class _ScriptedWebSocket(_AuthWebSocket):
    """认证成功并按脚本依次交出消息的 WebSocket 替身，消息耗尽后调用 on_exhausted。"""

    def __init__(self, messages, on_exhausted=None):
        super().__init__(
            SimpleNamespace(
                type=aiohttp.WSMsgType.TEXT,
                data=json.dumps({"code": 0, "message": "success"}),
            )
        )
        self._messages = messages
        self._on_exhausted = on_exhausted

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for message in self._messages:
            yield message
        if self._on_exhausted:
            self._on_exhausted()


def _make_state_manager(
    hass, config_entry, client, *, refresh_callback=None, push_callback=None
):
    """构造真实的 LifeSmartStateManager（构造方式同 test_hub_batch2 的 make_manager）。"""
    return LifeSmartStateManager(
        hass=hass,
        config_entry=config_entry,
        client=client,
        ws_url="wss://test.com/ws",
        refresh_callback=refresh_callback or AsyncMock(),
        push_callback=push_callback or AsyncMock(),
        concurrency_manager=ConcurrencyManager(),
    )


def _hanging_tcp_client(devices):
    """8888 客户端替身：async_connect 挂起直到被取消，disconnect 为同步方法。"""
    client = create_autospec(LifeSmartTCPClient, instance=True)
    client.async_get_all_devices.return_value = devices

    async def connect(_callback):
        await asyncio.Event().wait()

    client.async_connect.side_effect = connect
    return client


async def _hang_websocket(_manager):
    """替换 LifeSmartStateManager._create_websocket：挂起直到被取消，不建连接。"""
    await asyncio.Event().wait()


@contextmanager
def _real_state_manager_runtime(managers, **timer_patch_kwargs):
    """真实 hub 与真实 StateManager：只替换云端客户端、建连与定时器。

    StateManager.start 用 autospec 包住，记录实例后调用原方法。
    """
    original_start = LifeSmartStateManager.start

    def start(manager):
        managers.append(manager)
        original_start(manager)

    client = create_mock_oapi_client()
    client.async_get_all_devices.return_value = create_gen2_devices(["SL_OL"])
    with (
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient",
            return_value=client,
        ),
        patch.object(LifeSmartStateManager, "_create_websocket", _hang_websocket),
        patch.object(LifeSmartStateManager, "start", autospec=True, side_effect=start),
        patch(
            "custom_components.lifesmart.core.hub.async_track_time_interval",
            **timer_patch_kwargs,
        ),
    ):
        yield


class TestHubEntryLifecycle:
    """经 hass.config_entries 驱动真实 hub 与 StateManager 的生命周期。"""

    @pytest.mark.asyncio
    async def test_setup_forward_failure_cancels_timer_and_state_manager_tasks(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """平台转发失败：SETUP_ERROR，定时器取消函数被调用，StateManager 任务被取消。"""
        mock_config_entry_oapi.add_to_hass(hass)
        managers = []
        unsub = MagicMock()

        with (
            _real_state_manager_runtime(managers, return_value=unsub),
            patch.object(
                hass.config_entries,
                "async_forward_entry_setups",
                side_effect=RuntimeError("forward"),
            ),
        ):
            assert not await hass.config_entries.async_setup(
                mock_config_entry_oapi.entry_id
            )
            await hass.async_block_till_done()

        assert mock_config_entry_oapi.state is ConfigEntryState.SETUP_ERROR
        unsub.assert_called_once()
        (manager,) = managers
        assert manager._ws_task.cancelled()
        assert manager._token_task.cancelled()

    @pytest.mark.asyncio
    async def test_setup_retry_and_reload_do_not_accumulate_timers(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """两次 SETUP_RETRY：每次建的定时器都被取消一次，取消次数等于创建次数。"""
        mock_config_entry_oapi.add_to_hass(hass)
        managers = []
        unsubs = []

        def track_time_interval(*_args):
            unsub = MagicMock()
            unsubs.append(unsub)
            return unsub

        with (
            _real_state_manager_runtime(managers, side_effect=track_time_interval),
            patch.object(
                hass.config_entries,
                "async_forward_entry_setups",
                side_effect=ConfigEntryNotReady("retry"),
            ),
        ):
            await hass.config_entries.async_setup(mock_config_entry_oapi.entry_id)
            assert mock_config_entry_oapi.state is ConfigEntryState.SETUP_RETRY
            await hass.config_entries.async_reload(mock_config_entry_oapi.entry_id)
            assert mock_config_entry_oapi.state is ConfigEntryState.SETUP_RETRY
            await hass.async_block_till_done()

        assert len(unsubs) == 2
        for unsub in unsubs:
            unsub.assert_called_once()

    @pytest.mark.asyncio
    async def test_unload_cancels_timer_before_stopping_state_manager(
        self, hass: HomeAssistant, mock_config_entry_oapi
    ):
        """卸载：先取消定时器再停 StateManager；HA 再处理 on_unload 时不重复取消。"""
        mock_config_entry_oapi.add_to_hass(hass)
        managers = []
        calls = []
        unsub = MagicMock(side_effect=lambda: calls.append("timer"))
        original_stop = LifeSmartStateManager.stop

        async def stop(manager):
            calls.append("stop")
            await original_stop(manager)

        with (
            _real_state_manager_runtime(managers, return_value=unsub),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", return_value=None
            ),
            patch.object(
                hass.config_entries, "async_unload_platforms", return_value=True
            ),
            patch.object(
                LifeSmartStateManager, "stop", autospec=True, side_effect=stop
            ),
        ):
            assert await hass.config_entries.async_setup(
                mock_config_entry_oapi.entry_id
            )
            assert mock_config_entry_oapi.state is ConfigEntryState.LOADED
            assert await hass.config_entries.async_unload(
                mock_config_entry_oapi.entry_id
            )
            assert mock_config_entry_oapi.state is ConfigEntryState.NOT_LOADED

        assert calls == ["timer", "stop"]
        assert unsub.call_count == 1
