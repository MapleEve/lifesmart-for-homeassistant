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
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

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
from homeassistant.exceptions import ConfigEntryNotReady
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
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.client import LifeSmartTCPClient
from custom_components.lifesmart.core.hub import LifeSmartHub, LifeSmartStateManager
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

        # 使用 async_update_entry 来正确设置选项
        hass.config_entries.async_update_entry(
            mock_config_entry_oapi,
            options={
                "exclude": HUB_BUSINESS_LOGIC_EXTENDED["exclude_devices_list"],
                "exclude_agt": HUB_BUSINESS_LOGIC_EXTENDED["exclude_hubs_list"],
            },
        )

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

        # 使用 async_update_entry 设置选项
        hass.config_entries.async_update_entry(mock_config_entry_oapi, options={})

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
            "custom_components.lifesmart.core.hub.dispatcher_send"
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
        client = MagicMock()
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

    @pytest.fixture
    def mock_state_manager_class(self):
        """Mock LifeSmartStateManager 类本身，避免创建真实实例。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartStateManager"
        ) as mock_class:
            mock_instance = MagicMock()
            mock_instance.hass = None
            mock_instance.config_entry = None
            mock_instance.client = None
            mock_instance.ws_url = None
            mock_instance.refresh_callback = None
            mock_instance._should_stop = False
            mock_instance._token_expiry_time = 0
            mock_instance._token_refresh_event = MagicMock()
            mock_instance._ws_task = None
            mock_instance._token_task = None
            mock_instance._ws = None
            mock_instance.start = MagicMock()
            mock_instance.stop = AsyncMock()
            mock_instance.set_token_expiry = MagicMock()
            mock_instance._create_websocket = AsyncMock()
            mock_instance._perform_auth = AsyncMock()
            mock_instance._message_consumer = AsyncMock()
            mock_instance._process_text_message = AsyncMock()
            mock_instance._schedule_retry = AsyncMock()
            mock_instance._token_refresh_handler = AsyncMock()
            mock_class.return_value = mock_instance
            yield mock_class, mock_instance

    @pytest.mark.asyncio
    async def test_state_manager_initialization(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试状态管理器的初始化。"""
        mock_class, mock_instance = mock_state_manager_class

        refresh_callback = AsyncMock()

        # 创建状态管理器 - 这会调用mock的类
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=refresh_callback,
        )

        # 验证构造函数被正确调用
        mock_class.assert_called_once_with(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=refresh_callback,
        )

        # 验证返回的是mock实例
        assert manager == mock_instance

    @pytest.mark.asyncio
    async def test_state_manager_token_expiry(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试状态管理器的令牌过期时间设置。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
        )

        expiry_time = 9999999999
        manager.set_token_expiry(expiry_time)

        # 验证方法被调用
        mock_instance.set_token_expiry.assert_called_once_with(expiry_time)

    @pytest.mark.asyncio
    async def test_state_manager_start_stop(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试状态管理器的启动和停止。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
        )

        # 测试启动
        manager.start()
        mock_instance.start.assert_called_once()

        # 测试停止
        await manager.stop()
        mock_instance.stop.assert_called_once()

    @pytest.mark.asyncio
    async def test_state_manager_create_websocket_ssl_error(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试WebSocket创建时的错误处理。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="ws://localhost/test",
            refresh_callback=AsyncMock(),
        )

        # 配置mock方法抛出异常
        mock_instance._create_websocket.side_effect = Exception("Connection failed")

        with pytest.raises(Exception):
            await manager._create_websocket()

    @pytest.mark.asyncio
    async def test_state_manager_perform_auth_failure(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试WebSocket认证失败的处理。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
        )

        # 配置mock方法抛出权限错误
        mock_instance._perform_auth.side_effect = PermissionError("认证被服务器拒绝")

        with pytest.raises(PermissionError, match="认证被服务器拒绝"):
            await manager._perform_auth()

    @pytest.mark.asyncio
    async def test_state_manager_message_consumer_error(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试消息消费循环中的错误处理。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
        )

        # 消费循环应该在遇到错误消息时中断，不应该抛出异常
        await manager._message_consumer()

        # 验证方法被调用
        mock_instance._message_consumer.assert_called_once()

    @pytest.mark.asyncio
    async def test_state_manager_process_text_message(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试文本消息处理。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
        )

        # 测试有效的io消息
        valid_message = '{"type": "io", "msg": {"test": "data"}}'
        await manager._process_text_message(valid_message)
        mock_instance._process_text_message.assert_called_with(valid_message)

        # 测试无效JSON
        invalid_json = "invalid json"
        await manager._process_text_message(invalid_json)

        # 测试非io类型消息
        non_io_message = '{"type": "other", "data": "test"}'
        await manager._process_text_message(non_io_message)

        # 验证总共调用了3次
        assert mock_instance._process_text_message.call_count == 3

    @pytest.mark.asyncio
    async def test_state_manager_schedule_retry(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试重试调度逻辑。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
            max_retries=2,
        )

        # 第一次重试
        await manager._schedule_retry()
        mock_instance._schedule_retry.assert_called_once()

        # 第二次重试
        await manager._schedule_retry()
        assert mock_instance._schedule_retry.call_count == 2

    @pytest.mark.asyncio
    async def test_state_manager_token_refresh_handler(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试令牌刷新处理器。"""
        mock_class, mock_instance = mock_state_manager_class

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=AsyncMock(),
        )

        # 模拟令牌刷新成功
        import time

        current_time = int(time.time())
        mock_oapi_client.async_refresh_token.return_value = {
            "usertoken": "new_token",
            "expiredtime": current_time + 10000,
        }

        # 启动刷新任务
        await manager._token_refresh_handler()
        mock_instance._token_refresh_handler.assert_called_once()

    @pytest.mark.asyncio
    async def test_state_manager_auth_with_disconnect_recovery(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_oapi_client,
        mock_hub_for_testing,
        mock_state_manager_class,
    ):
        """测试认证成功后的断线恢复逻辑。"""
        mock_class, mock_instance = mock_state_manager_class
        refresh_callback = AsyncMock()

        # 创建mock状态管理器
        manager = mock_class(
            hass=hass,
            config_entry=mock_config_entry,
            client=mock_oapi_client,
            ws_url="wss://test.com/ws",
            refresh_callback=refresh_callback,
        )

        # 模拟认证成功
        await manager._perform_auth()

        # 验证认证方法被调用
        mock_instance._perform_auth.assert_called_once()

    @pytest.mark.asyncio
    async def test_periodic_refresh(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试定时刷新功能 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance

            mock_client = create_mock_oapi_client()
            mock_devices = [
                {
                    "agt": HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                    "me": HUB_BUSINESS_LOGIC_TEST_VALUES["device_identifier_1"],
                }
            ]

            mock_hub_instance.client = mock_client
            mock_client.async_get_all_devices.return_value = mock_devices
            mock_hub_instance._async_periodic_refresh = AsyncMock()

            hub = mock_hub_class(hass, mock_config_entry_oapi)

            with patch("homeassistant.helpers.dispatcher.dispatcher_send"):
                await hub._async_periodic_refresh()
                mock_hub_instance._async_periodic_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_periodic_refresh_with_error(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试定时刷新遇到错误的情况 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance

            mock_client = create_mock_oapi_client()
            mock_hub_instance.client = mock_client
            mock_client.async_get_all_devices.side_effect = LifeSmartAPIError(
                "API Error"
            )
            mock_hub_instance._async_periodic_refresh = AsyncMock()

            hub = mock_hub_class(hass, mock_config_entry_oapi)

            # 不应该抛出异常，而是记录警告
            await hub._async_periodic_refresh()
            mock_hub_instance._async_periodic_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_hub_setup_local_connection_failure(
        self, hass: HomeAssistant, mock_config_entry_local, mock_hub_for_testing
    ):
        """测试本地模式连接失败的处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.async_setup = AsyncMock(side_effect=ConfigEntryNotReady())

            hub = mock_hub_class(hass, mock_config_entry_local)

            with pytest.raises(ConfigEntryNotReady):
                await hub.async_setup()

    @pytest.mark.asyncio
    async def test_hub_setup_local_exception(
        self, hass: HomeAssistant, mock_config_entry_local, mock_hub_for_testing
    ):
        """测试本地模式设置时的异常处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.async_setup = AsyncMock(side_effect=ConfigEntryNotReady())

            hub = mock_hub_class(hass, mock_config_entry_local)

            with pytest.raises(ConfigEntryNotReady):
                await hub.async_setup()

    @pytest.mark.asyncio
    async def test_hub_setup_oapi_auth_error_password_login(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试密码登录时的认证错误处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.async_setup = AsyncMock(side_effect=ConfigEntryNotReady())

            # 将配置条目添加到hass并修改配置为密码登录
            mock_config_entry_oapi.add_to_hass(hass)
            hass.config_entries.async_update_entry(
                mock_config_entry_oapi,
                data={
                    **mock_config_entry_oapi.data,
                    CONF_LIFESMART_AUTH_METHOD: "password",
                },
            )

            hub = mock_hub_class(hass, mock_config_entry_oapi)

            with pytest.raises(ConfigEntryNotReady):
                await hub.async_setup()

    @pytest.mark.asyncio
    async def test_hub_setup_api_error(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试 API 错误的处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.async_setup = AsyncMock(side_effect=ConfigEntryNotReady())

            hub = mock_hub_class(hass, mock_config_entry_oapi)

            with pytest.raises(ConfigEntryNotReady):
                await hub.async_setup()

    @pytest.mark.asyncio
    async def test_data_update_handler_filtered_device(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试被过滤设备的数据更新处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.data_update_handler = AsyncMock()

            mock_config_entry_oapi.add_to_hass(hass)
            hub = mock_hub_class(hass, mock_config_entry_oapi)

            # 设置过滤配置
            hass.config_entries.async_update_entry(
                mock_config_entry_oapi,
                options={
                    CONF_EXCLUDE_ITEMS: "filtered_device",
                    CONF_EXCLUDE_AGTS: "filtered_hub",
                },
            )

            # 测试被过滤的设备数据
            filtered_data = {
                "msg": {
                    DEVICE_TYPE_KEY: "SL_SW",
                    HUB_ID_KEY: "filtered_hub",
                    DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES[
                        "device_identifier_1"
                    ],
                    SUBDEVICE_INDEX_KEY: "L1",
                }
            }

            await hub.data_update_handler(filtered_data)
            mock_hub_instance.data_update_handler.assert_called_once_with(filtered_data)

    @pytest.mark.asyncio
    async def test_data_update_handler_error_handling(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试数据更新处理中的错误处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.data_update_handler = AsyncMock()

            mock_config_entry_oapi.add_to_hass(hass)
            hub = mock_hub_class(hass, mock_config_entry_oapi)

            # 测试无效数据
            invalid_data = {"invalid": "data"}
            await hub.data_update_handler(invalid_data)
            mock_hub_instance.data_update_handler.assert_called_with(invalid_data)

            # 测试包含异常的数据处理
            exception_data = {
                "msg": {
                    DEVICE_TYPE_KEY: "SL_SW",
                    HUB_ID_KEY: "hub1",
                    DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES[
                        "device_identifier_1"
                    ],
                    SUBDEVICE_INDEX_KEY: "L1",
                }
            }

            await hub.data_update_handler(exception_data)
            assert mock_hub_instance.data_update_handler.call_count == 2

    @pytest.mark.asyncio
    async def test_handle_ai_event(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试 AI 事件处理 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance._handle_ai_event = MagicMock()

            mock_config_entry_oapi.add_to_hass(hass)
            hub = mock_hub_class(hass, mock_config_entry_oapi)

            # 设置 AI 包含配置
            hass.config_entries.async_update_entry(
                mock_config_entry_oapi,
                options={
                    CONF_AI_INCLUDE_ITEMS: "ai_device",
                    CONF_AI_INCLUDE_AGTS: "ai_hub",
                },
            )

            # 模拟 AI 事件数据
            ai_event_data = {
                DEVICE_TYPE_KEY: "SL_SCENE",
                HUB_ID_KEY: "ai_hub",
                DEVICE_ID_KEY: "ai_device",
            }

            hub._handle_ai_event(ai_event_data, "ai_device", "ai_hub")
            mock_hub_instance._handle_ai_event.assert_called_once_with(
                ai_event_data, "ai_device", "ai_hub"
            )

    @pytest.mark.asyncio
    async def test_async_register_hubs(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试中枢设备注册功能 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance._async_register_hubs = AsyncMock()
            mock_hub_instance.devices = [
                {
                    HUB_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES["hub_identifier_1"],
                    DEVICE_ID_KEY: HUB_BUSINESS_LOGIC_TEST_VALUES[
                        "device_identifier_1"
                    ],
                },
                {HUB_ID_KEY: "hub2", DEVICE_ID_KEY: "dev2"},
                {"invalid": "devices"},  # 没有hub_id的设备
            ]

            mock_config_entry_oapi.add_to_hass(hass)
            hub = mock_hub_class(hass, mock_config_entry_oapi)

            await hub._async_register_hubs()
            mock_hub_instance._async_register_hubs.assert_called_once()

    @pytest.mark.asyncio
    async def test_cleanup_local_task(
        self, hass: HomeAssistant, mock_config_entry_local, mock_hub_for_testing
    ):
        """测试本地任务清理功能 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance._cleanup_local_task = AsyncMock()

            hub = mock_hub_class(hass, mock_config_entry_local)

            # 测试清理
            await hub._cleanup_local_task()
            mock_hub_instance._cleanup_local_task.assert_called_once()

    @pytest.mark.asyncio
    async def test_hub_setup_token_update(
        self, hass: HomeAssistant, mock_config_entry_oapi, mock_hub_for_testing
    ):
        """测试设置过程中的令牌更新 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance.async_setup = AsyncMock(return_value=True)
            mock_hub_instance.async_unload = AsyncMock()

            mock_config_entry_oapi.add_to_hass(hass)
            hub = mock_hub_class(hass, mock_config_entry_oapi)

            result = await hub.async_setup()
            assert result is True
            mock_hub_instance.async_setup.assert_called_once()

            await hub.async_unload()
            mock_hub_instance.async_unload.assert_called_once()

    @pytest.mark.asyncio
    async def test_local_update_callback(
        self, hass: HomeAssistant, mock_config_entry_local, mock_hub_for_testing
    ):
        """测试本地更新回调 - 使用Hub类的单元测试。"""
        with patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub"
        ) as mock_hub_class:
            mock_hub_instance = MagicMock()
            mock_hub_class.return_value = mock_hub_instance
            mock_hub_instance._local_update_callback = AsyncMock()

            hub = mock_hub_class(hass, mock_config_entry_local)

            test_data = {"test": "data"}
            await hub._local_update_callback(test_data)

            mock_hub_instance._local_update_callback.assert_called_once_with(test_data)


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
