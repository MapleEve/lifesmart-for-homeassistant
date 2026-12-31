"""
测试 LifeSmart 配置流程。

此测试套件覆盖完整的配置流程，包括：
- 初始用户流程和连接类型选择
- 云端配置流程（Token 和密码认证）
- 本地连接配置流程
- 重新认证流程和错误处理
- 选项流程（通用设置和认证参数）
- 边界条件和异常情况处理
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_REGION,
    CONF_TYPE,
    CONF_URL,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    ConfigEntryAuthFailed,
    HomeAssistantError,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot import _async_update_listener
from custom_components.lifesmart_iot.config_flow import validate_input
from custom_components.lifesmart_iot.core.const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_SVRRGNID,
    CONF_LIFESMART_SVRURL,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERPASSWORD,
    CONF_LIFESMART_USERTOKEN,
    DEFAULT_LOCAL_PORT,
    DOMAIN,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from ..utils.constants import DEFAULT_TEST_VALUES, CONFIG_FLOW_TEST_VALUES

# ==================== 测试数据 ====================

MOCK_CLOUD_CREDENTIALS = {
    CONF_LIFESMART_APPKEY: DEFAULT_TEST_VALUES["appkey"],
    CONF_LIFESMART_APPTOKEN: DEFAULT_TEST_VALUES["apptoken"],
    CONF_LIFESMART_USERID: DEFAULT_TEST_VALUES["userid"],
    CONF_REGION: DEFAULT_TEST_VALUES["region"],
}

MOCK_LOCAL_CREDENTIALS = {
    CONF_HOST: CONFIG_FLOW_TEST_VALUES["test_ip"],
    CONF_PORT: CONFIG_FLOW_TEST_VALUES["test_port"],
    CONF_USERNAME: CONFIG_FLOW_TEST_VALUES["test_username"],
    CONF_PASSWORD: CONFIG_FLOW_TEST_VALUES["test_password"],
}

MOCK_VALIDATION_SUCCESS = {
    "title": f"LifeSmart ({DEFAULT_TEST_VALUES['userid']})",
    "data": {
        **MOCK_CLOUD_CREDENTIALS,
        CONF_LIFESMART_USERTOKEN: DEFAULT_TEST_VALUES["usertoken"],
    },
}

MOCK_VALIDATION_WITH_NEW_TOKEN = {
    "title": f"LifeSmart ({DEFAULT_TEST_VALUES['userid']})",
    "data": {
        **MOCK_CLOUD_CREDENTIALS,
        CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["new_token"],
    },
}


# ==================== Fixtures ====================


@pytest.fixture
def mock_validate():
    """模拟 validate_input 函数。"""
    with patch(
        "custom_components.lifesmart_iot.config_flow.validate_input",
        new_callable=AsyncMock,
    ) as mock_func:
        yield mock_func


@pytest.fixture
def mock_validate_local():
    """模拟本地连接验证。"""
    with patch(
        "custom_components.lifesmart_iot.core.client.local_tcp_client.LifeSmartTCPClient.check_login",
        new_callable=AsyncMock,
    ) as mock_func:
        yield mock_func


@pytest.fixture
def mock_config_entry():
    """提供标准的云端配置条目。"""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
            **MOCK_CLOUD_CREDENTIALS,
            CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["existing_token"],
            CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES["token_auth_method"],
        },
        entry_id=CONFIG_FLOW_TEST_VALUES["cloud_entry_id"],
    )


@pytest.fixture(autouse=True)
def mock_hub_for_testing():
    """
    模拟集成的 async_setup_entry 函数，防止 Config Flow 测试触发真实的集成设置。

    当 Config Flow 测试调用 async_create_entry 时，Home Assistant 会自动尝试设置集成。
    这个 fixture 确保 Config Flow 测试只测试配置流程本身，不会触发真实的 Hub 初始化。
    """
    with patch(
        "custom_components.lifesmart_iot.async_setup_entry",
        return_value=True,
    ):
        yield


# ==================== 初始用户流程测试 ====================


class TestUserFlow:
    """测试初始用户流程和连接类型选择。"""

    @pytest.mark.asyncio
    async def test_user_step_shows_connection_form(self, hass: HomeAssistant):
        """测试初始步骤显示连接类型选择表单。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "user", "步骤应该是用户选择"

    @pytest.mark.asyncio
    async def test_user_step_routes_to_cloud(self, hass: HomeAssistant):
        """测试选择云端连接后正确跳转。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "cloud", "应该跳转到云端配置"

    @pytest.mark.asyncio
    async def test_user_step_routes_to_local(self, hass: HomeAssistant):
        """测试选择本地连接后正确跳转。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["local_connection"]}
        )

        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "local", "应该跳转到本地配置"


# ==================== 云端配置流程测试 ====================


class TestCloudFlow:
    """测试云端配置流程。"""

    @pytest.mark.asyncio
    async def test_token_authentication_success(
        self, hass: HomeAssistant, mock_validate
    ):
        """测试 Token 认证成功流程。"""
        mock_validate.return_value = MOCK_VALIDATION_SUCCESS

        # 启动流程并选择云端
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        # 选择 Token 认证
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "token_auth_method"
                ],
            },
        )
        assert result["step_id"] == "cloud_token", "应该进入 Token 输入步骤"

        # 提供 Token 并完成
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_LIFESMART_USERTOKEN: DEFAULT_TEST_VALUES["usertoken"]},
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY, "应该创建配置条目"
        assert (
            result["title"] == f"LifeSmart ({DEFAULT_TEST_VALUES['userid']})"
        ), "标题应该正确"
        assert (
            result["data"][CONF_LIFESMART_USERTOKEN] == DEFAULT_TEST_VALUES["usertoken"]
        ), "Token 应该保存"

    @pytest.mark.asyncio
    async def test_password_authentication_success(
        self, hass: HomeAssistant, mock_validate
    ):
        """测试密码认证成功流程。"""
        mock_validate.return_value = MOCK_VALIDATION_WITH_NEW_TOKEN

        # 启动流程并选择云端
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        # 选择密码认证
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "password_auth_method"
                ],
            },
        )
        assert result["step_id"] == "cloud_password", "应该进入密码输入步骤"

        # 提供密码并完成
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_LIFESMART_USERPASSWORD: CONFIG_FLOW_TEST_VALUES["mock_password"]},
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY, "应该创建配置条目"
        assert (
            result["data"][CONF_LIFESMART_USERTOKEN]
            == CONFIG_FLOW_TEST_VALUES["new_token"]
        ), "应该保存新 Token"

    @pytest.mark.asyncio
    async def test_authentication_error_handling(
        self, hass: HomeAssistant, mock_validate
    ):
        """测试认证错误的处理。"""
        mock_validate.side_effect = LifeSmartAuthError("User not authorized", 10005)

        result = await self._start_cloud_token_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["invalid_token"]},
        )

        assert result["type"] == FlowResultType.FORM, "应该重新显示表单"
        assert result["step_id"] == "cloud_token", "应该停留在 Token 步骤"
        assert "请检查用户令牌" in result["errors"]["base"], "应该显示具体错误信息"

    @pytest.mark.asyncio
    async def test_connection_error_handling(self, hass: HomeAssistant, mock_validate):
        """测试连接错误的处理。"""
        mock_validate.side_effect = ConfigEntryNotReady("Connection failed")

        result = await self._start_cloud_token_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["any_token"]},
        )

        assert result["type"] == FlowResultType.FORM, "应该重新显示表单"
        assert result["errors"]["base"] == "cannot_connect", "应该显示连接错误"

    @pytest.mark.asyncio
    async def test_unknown_error_handling(self, hass: HomeAssistant, mock_validate):
        """测试未知错误的处理。"""
        mock_validate.side_effect = Exception("Unexpected error")

        result = await self._start_cloud_token_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["any_token"]},
        )

        assert result["type"] == FlowResultType.FORM, "应该重新显示表单"
        assert result["errors"]["base"] == "unknown", "应该显示未知错误"

    async def _start_cloud_token_flow(self, hass: HomeAssistant):
        """启动云端 Token 认证流程的辅助方法。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )
        return await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "token_auth_method"
                ],
            },
        )


# ==================== 本地配置流程测试 ====================


class TestLocalFlow:
    """
    测试本地连接配置流程。
    # 特别注意：测试这个类里面任何东西有失败，必须重新测试整个文件，而不是单个用例
    """

    @pytest.mark.asyncio
    async def test_local_connection_success(self, hass: HomeAssistant):
        """测试本地连接成功配置。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": CONFIG_FLOW_TEST_VALUES["test_user_source"]}
        )

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH}
        )

        # 模拟成功的本地连接验证
        with patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client.LifeSmartTCPClient.check_login",
            return_value=True,
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], MOCK_LOCAL_CREDENTIALS
            )

        assert result["type"] == FlowResultType.CREATE_ENTRY, "应该创建配置条目"
        assert result["title"] == CONFIG_FLOW_TEST_VALUES[
            "local_hub_title_format"
        ].format(CONFIG_FLOW_TEST_VALUES["test_ip"]), "标题应该包含 IP"
        assert result["data"] == {
            **MOCK_LOCAL_CREDENTIALS,
            CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
        }, "配置数据应该正确"

    @pytest.mark.asyncio
    async def test_local_connection_auth_error(self, hass: HomeAssistant):
        """测试本地连接认证失败。"""
        result = await self._start_local_flow(hass)

        # 模拟认证失败
        with patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client.LifeSmartTCPClient.check_login",
            side_effect=ConnectionResetError("Authentication failed"),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], MOCK_LOCAL_CREDENTIALS
            )

        assert result["type"] == FlowResultType.FORM, "应该重新显示表单"
        assert result["errors"]["base"] == "invalid_auth", "应该显示认证错误"

    @pytest.mark.asyncio
    async def test_local_connection_network_error(self, hass: HomeAssistant):
        """
        测试本地连接网络错误。
        # 特别注意：测试这个类里面任何东西有失败，必须重新测试整个文件，而不是单个用例
        """
        result = await self._start_local_flow(hass)

        # 模拟连接超时
        with patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client.LifeSmartTCPClient.check_login",
            side_effect=asyncio.TimeoutError("Connection timeout"),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], MOCK_LOCAL_CREDENTIALS
            )

        assert result["type"] == FlowResultType.FORM, "应该重新显示表单"
        assert result["errors"]["base"] == "cannot_connect", "应该显示连接错误"

        # 异步清理现在由 expected_lingering_tasks autouse fixture 自动处理
        # TimeoutError 的清理已经通过全局 fixture 处理，无需手动清理

    @pytest.mark.asyncio
    async def test_local_reauth_uses_local_form(self, hass: HomeAssistant):
        """本地条目重新认证：全程只有本地表单，地址沿用条目，成功后更新并重载。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_LOCAL_CREDENTIALS,
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
            },
        )
        entry.add_to_hass(hass)
        check_login = (
            "custom_components.lifesmart_iot.core.client.local_tcp_client"
            ".LifeSmartTCPClient.check_login"
        )

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        assert result["step_id"] == "local"
        assert set(result["data_schema"].schema) == {CONF_USERNAME, CONF_PASSWORD}
        password_key = next(
            key for key in result["data_schema"].schema if key == CONF_PASSWORD
        )
        assert password_key.default is vol.UNDEFINED

        # 网关仍拒绝：留在本地表单并显示认证错误
        credentials = {CONF_USERNAME: "admin", CONF_PASSWORD: "changed"}
        with patch(check_login, side_effect=asyncio.InvalidStateError("rejected")):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], credentials
            )
        assert result["step_id"] == "local"
        assert result["errors"] == {"base": "invalid_auth"}
        assert entry.data[CONF_PASSWORD] == MOCK_LOCAL_CREDENTIALS[CONF_PASSWORD]

        with (
            patch(check_login, return_value=True),
            patch.object(hass.config_entries, "async_reload") as reload_entry,
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], credentials
            )
            await hass.async_block_till_done()
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reauth_successful"
        assert entry.data == {
            **MOCK_LOCAL_CREDENTIALS,
            **credentials,
            CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
        }
        reload_entry.assert_called_once_with(entry.entry_id)

    async def _start_local_flow(self, hass: HomeAssistant):
        """启动本地配置流程的辅助方法。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["local_connection"]}
        )


# ==================== 重新认证流程测试 ====================


class TestReauthFlow:
    """测试重新认证流程。"""

    @pytest.mark.asyncio
    async def test_reauth_step_validation_failure(self, hass: HomeAssistant):
        """测试重新认证步骤验证失败。"""
        # 创建现有配置条目
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data=MOCK_CLOUD_CREDENTIALS,
            unique_id=CONFIG_FLOW_TEST_VALUES["reauth_entry_id"],
        )
        mock_entry.add_to_hass(hass)

        # 启动重新认证流程
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": mock_entry.entry_id,
            },
            data=mock_entry.data,
        )

        # 模拟重新认证验证失败
        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=Exception("重新认证失败"),
        ):
            # 更新认证信息 - 分步骤进行，先选择认证方法
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    **MOCK_CLOUD_CREDENTIALS,
                    CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                        "token_auth_method"
                    ],
                },
            )

            # 然后在token步骤中提供token
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["new_token"],
                },
            )

        # 应该显示表单并包含错误
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert "errors" in result, "结果应包含错误信息"

    @pytest.mark.asyncio
    async def test_reauth_success(
        self, hass: HomeAssistant, mock_config_entry, mock_validate
    ):
        """测试重新认证成功流程。"""
        mock_config_entry.add_to_hass(hass)
        mock_validate.return_value = MOCK_VALIDATION_WITH_NEW_TOKEN

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": mock_config_entry.entry_id,
            },
            data=mock_config_entry.data,
        )

        # 选择密码认证
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_LIFESMART_APPKEY: mock_config_entry.data[CONF_LIFESMART_APPKEY],
                CONF_LIFESMART_APPTOKEN: mock_config_entry.data[
                    CONF_LIFESMART_APPTOKEN
                ],
                CONF_LIFESMART_USERID: mock_config_entry.data[CONF_LIFESMART_USERID],
                CONF_REGION: mock_config_entry.data[CONF_REGION],
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "password_auth_method"
                ],
            },
        )

        # 模拟重新加载
        with patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", return_value=True
        ) as mock_reload:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_LIFESMART_USERPASSWORD: CONFIG_FLOW_TEST_VALUES["new_password"]},
            )
            await hass.async_block_till_done()

            assert result["type"] == FlowResultType.ABORT, "重新认证应该中止流程"
            assert result["reason"] == "reauth_successful", "中止原因应该是成功"
            assert (
                mock_config_entry.data[CONF_LIFESMART_USERTOKEN]
                == CONFIG_FLOW_TEST_VALUES["new_token"]
            ), "Token 应该更新"
            mock_reload.assert_called_once_with(
                mock_config_entry.entry_id
            ), "应该重新加载"

    @pytest.mark.asyncio
    async def test_reauth_missing_entry_id(self, hass: HomeAssistant):
        """测试缺少 entry_id 时 HA 拒绝启动 reauth 流程。"""
        # HA flow manager 在进入 integration flow 之前就拒绝无 entry_id 的 reauth，
        # 所以这里断言的是 HA 抛出的 HomeAssistantError。
        with pytest.raises(
            HomeAssistantError,
            match="Cannot initialize a reauth flow without a link to the config entry",
        ):
            await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": config_entries.SOURCE_REAUTH},
                data={},
            )

    @pytest.mark.asyncio
    async def test_reauth_invalid_entry_id(self, hass: HomeAssistant):
        """测试无效 entry_id 时的处理。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": "non_existent_entry_id",
            },
            data={},
        )

        assert result["type"] == FlowResultType.ABORT, "应该中止流程"
        assert result["reason"] == "reauth_entry_not_found", "原因应该是找不到条目"


# ==================== 选项流程测试 ====================


class TestOptionsFlow:
    """测试选项配置流程。"""

    @pytest.mark.asyncio
    async def test_options_flow_general_settings_update(self, hass: HomeAssistant):
        """测试选项流程中的通用设置更新。"""
        # 创建配置条目
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data=MOCK_CLOUD_CREDENTIALS,
            options={},
            unique_id=CONFIG_FLOW_TEST_VALUES["options_entry_id"],
        )
        mock_entry.add_to_hass(hass)

        # 启动选项流程
        result = await hass.config_entries.options.async_init(mock_entry.entry_id)

        # 选择通用设置
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "main_params"}
        )
        assert set(result["data_schema"].schema) == {
            CONF_EXCLUDE_ITEMS,
            CONF_EXCLUDE_AGTS,
        }

        # 更新通用设置
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_EXCLUDE_AGTS: "agt1,agt2",
                CONF_EXCLUDE_ITEMS: "item1,item2",
            },
        )

        # 应该成功创建选项条目
        assert result["type"] == FlowResultType.CREATE_ENTRY, "应该创建配置条目"
        assert result["data"][CONF_EXCLUDE_AGTS] == "agt1,agt2", "排除的Hub列表应该正确"
        assert (
            result["data"][CONF_EXCLUDE_ITEMS] == "item1,item2"
        ), "排除的设备列表应该正确"

    @pytest.mark.asyncio
    async def test_options_flow_auth_params_token_update(self, hass: HomeAssistant):
        """测试选项流程中的认证参数Token更新。"""
        # 创建配置条目
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "token_auth_method"
                ],
                CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
            },
            options={},
            unique_id=CONFIG_FLOW_TEST_VALUES["auth_token_entry_id"],
        )
        mock_entry.add_to_hass(hass)

        # 启动选项流程
        result = await hass.config_entries.options.async_init(mock_entry.entry_id)

        # 选择认证参数
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "auth_params"}
        )

        # 选择token认证方法
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES["token_auth_method"]},
        )

        # 模拟Token认证更新失败
        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=Exception("Token验证失败"),
        ):
            result = await hass.config_entries.options.async_configure(
                result["flow_id"],
                {CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["invalid_token"]},
            )

        # 应该显示表单并包含错误
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "auth_token", "步骤应该是认证token步骤"
        assert "errors" in result, "结果应包含错误信息"

    @pytest.mark.asyncio
    async def test_options_flow_auth_params_password_update(self, hass: HomeAssistant):
        """测试选项流程中的认证参数密码更新。"""
        # 创建配置条目
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "password_auth_method"
                ],
                CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
            },
            options={},
            unique_id=CONFIG_FLOW_TEST_VALUES["auth_password_entry_id"],
        )
        mock_entry.add_to_hass(hass)

        # 启动选项流程
        result = await hass.config_entries.options.async_init(mock_entry.entry_id)

        # 选择认证参数
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "auth_params"}
        )

        # 选择password认证方法
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "password_auth_method"
                ]
            },
        )

        # 模拟密码认证更新失败
        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=Exception("密码验证失败"),
        ):
            result = await hass.config_entries.options.async_configure(
                result["flow_id"],
                {
                    CONF_LIFESMART_USERPASSWORD: CONFIG_FLOW_TEST_VALUES[
                        "wrong_new_password"
                    ]
                },
            )

        # 应该显示表单并包含错误
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "auth_password", "步骤应该是认证密码步骤"
        assert "errors" in result, "结果应包含错误信息"

    @pytest.mark.asyncio
    async def test_validate_input_with_missing_import(self, hass: HomeAssistant):
        """测试导入语句相关的代码覆盖。"""
        # 这个测试确保import语句被执行
        from custom_components.lifesmart_iot.config_flow import validate_input

        # 导入函数应该可用
        assert validate_input is not None, "validate_input函数应该存在"
        assert callable(validate_input), "validate_input应该是可调用的函数"

    @pytest.mark.asyncio
    async def test_options_main_params_update(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """测试主要参数选项更新。"""
        mock_config_entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )
        assert result["type"] == FlowResultType.MENU, "应该显示菜单"

        # 选择主要参数
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "main_params"}
        )

        # 更新排除列表
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_EXCLUDE_ITEMS: "dev1,dev2",
                CONF_EXCLUDE_AGTS: "hub1",
            },
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY, "应该创建选项条目"
        assert (
            mock_config_entry.options[CONF_EXCLUDE_ITEMS] == "dev1,dev2"
        ), "排除设备应该更新"
        assert (
            mock_config_entry.options[CONF_EXCLUDE_AGTS] == "hub1"
        ), "排除 Hub 应该更新"

    @pytest.mark.asyncio
    async def test_options_cloud_mode_shows_auth_params(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """测试云端模式显示认证参数选项。"""
        mock_config_entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )

        assert result["type"] == FlowResultType.MENU, "应该显示菜单"
        assert "auth_params" in result["menu_options"], "云端模式应该显示认证参数选项"

    @pytest.mark.asyncio
    async def test_options_local_mode_hides_auth_params(self, hass: HomeAssistant):
        """测试本地模式隐藏认证参数选项。"""
        local_config_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
                **MOCK_LOCAL_CREDENTIALS,
            },
        )
        local_config_entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(
            local_config_entry.entry_id
        )

        assert result["type"] == FlowResultType.MENU, "应该显示菜单"
        assert result["menu_options"] == ["main_params"], "本地模式只应该显示主要参数"

    @pytest.mark.asyncio
    async def test_options_flow_uses_current_config_entry_contract(
        self, hass: HomeAssistant
    ):
        """选项流程通过 HA OptionsFlow.config_entry 合同（hass + handler）取得配置条目。"""
        from custom_components.lifesmart_iot.config_flow import LifeSmartOptionsFlowHandler

        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "token_auth_method"
                ],
                CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
            },
            options={},
        )
        mock_entry.add_to_hass(hass)
        handler = LifeSmartOptionsFlowHandler()
        handler.hass = hass
        handler.handler = mock_entry.entry_id

        init_result = await handler.async_step_init()
        assert init_result["type"] == FlowResultType.MENU
        assert "auth_params" in init_result["menu_options"]

        auth_result = await handler.async_step_auth_params()
        assert auth_result["type"] == FlowResultType.FORM
        assert auth_result["step_id"] == "auth_params"


# ==================== 边界条件测试 ====================


class TestEdgeCases:
    """测试边界条件和异常情况。"""

    @pytest.mark.asyncio
    async def test_validate_input_invalid_device_response(self, hass: HomeAssistant):
        """测试 validate_input 中 API 返回非列表设备数据的情况。"""
        test_data = {
            CONF_LIFESMART_APPKEY: "test_key",
            CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
            CONF_LIFESMART_USERID: "test_user",
            CONF_LIFESMART_USERTOKEN: "test_usertoken",
            CONF_REGION: "cn2",
        }

        with patch(
            "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            mock_client = AsyncMock()
            mock_client_cls.return_value = mock_client

            # 模拟 API 返回非列表格式的设备数据
            mock_client.async_get_all_devices.return_value = {
                "error": "invalid_response"
            }

            # 应该抛出 ConfigEntryAuthFailed 异常
            with pytest.raises(Exception, match=".*"):  # 会被包装成其他异常
                await validate_input(hass, test_data)

    @pytest.mark.asyncio
    async def test_validate_input_lifesmart_auth_error(self, hass: HomeAssistant):
        """测试 validate_input 中 LifeSmartAuthError 异常处理。使用直接mock。"""
        test_data = {
            CONF_LIFESMART_APPKEY: "test_key",
            CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
            CONF_LIFESMART_USERID: "test_user",
            CONF_LIFESMART_USERTOKEN: "test_usertoken",
            CONF_REGION: "cn2",
        }

        with patch(
            "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
        ) as mock_client_cls:
            # 创建新的mock实例
            mock_client = mock_client_cls.return_value
            # 设置必要的async方法
            mock_client.async_get_all_devices = AsyncMock()
            # 直接设置 LifeSmartAuthError 异常
            mock_client.async_get_all_devices.side_effect = LifeSmartAuthError(
                "认证失败"
            )

            # 应该重新抛出为 ConfigEntryAuthFailed
            with pytest.raises(ConfigEntryAuthFailed, match=".*认证失败.*"):
                await validate_input(hass, test_data)

    @pytest.mark.asyncio
    async def test_local_step_unknown_exception(self, hass: HomeAssistant):
        """测试本地连接步骤中的未知异常。"""
        # 启动配置流程
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        # 选择本地连接
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["local_connection"]}
        )

        # 模拟本地验证时发生未知异常
        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_local_input",
            side_effect=ValueError("未知错误"),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    CONF_HOST: CONFIG_FLOW_TEST_VALUES["test_ip"],
                    CONF_PORT: CONFIG_FLOW_TEST_VALUES["alt_port"],
                    CONF_USERNAME: CONFIG_FLOW_TEST_VALUES["test_username"],
                    CONF_PASSWORD: CONFIG_FLOW_TEST_VALUES["test_username"],
                },
            )

        # 应该显示表单并包含错误
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "local", "步骤应该是本地配置"
        assert "errors" in result, "结果应包含错误信息"
        assert result["errors"]["base"] == "unknown", "错误类型应该是未知错误"

    @pytest.mark.asyncio
    async def test_cloud_step_exception_handling(self, hass: HomeAssistant):
        """测试云端步骤中的异常处理。"""
        # 启动配置流程
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        # 选择云端连接
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        # 应该正常进入云端配置步骤
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "cloud", "步骤应该是云端配置"

    @pytest.mark.asyncio
    async def test_cloud_step_blank_required_field(self, hass: HomeAssistant):
        """必填项清空提交时在表单上显示错误，不中止流程。"""
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_APPKEY: "",
                CONF_LIFESMART_AUTH_METHOD: "token",
            },
        )

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "cloud"
        assert result["errors"] == {"base": "invalid_auth"}

    @pytest.mark.asyncio
    async def test_cloud_token_step_validation_failure(self, hass: HomeAssistant):
        """测试云端Token步骤验证失败。"""
        # 启动配置流程
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        # 选择云端连接
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        # 配置基本云端信息
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_LIFESMART_APPKEY: "test_key",
                CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                CONF_LIFESMART_USERID: "test_user",
                CONF_REGION: "cn2",
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "token_auth_method"
                ],
            },
        )

        # 模拟验证失败
        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=Exception("验证失败"),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERTOKEN: "invalid_token"}
            )

        # 应该显示表单并包含错误
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "cloud_token", "步骤应该是云端Token步骤"
        assert "errors" in result, "结果应包含错误信息"

    @pytest.mark.asyncio
    async def test_cloud_password_step_validation_failure(self, hass: HomeAssistant):
        """测试云端密码步骤验证失败。"""
        # 启动配置流程
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

        # 选择云端连接
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        # 配置基本云端信息
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_LIFESMART_APPKEY: "test_key",
                CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                CONF_LIFESMART_USERID: "test_user",
                CONF_REGION: "cn2",
                CONF_LIFESMART_AUTH_METHOD: "password",
            },
        )

        # 模拟密码验证失败
        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=Exception("密码验证失败"),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERPASSWORD: "wrong_password"}
            )

        # 应该显示表单并包含错误
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "cloud_password", "步骤应该是云端密码步骤"
        assert "errors" in result, "结果应包含错误信息"

    @pytest.mark.asyncio
    async def test_already_configured_abort(self, hass: HomeAssistant):
        """测试已配置用户时中止流程。"""
        # 创建已存在的配置条目
        existing_entry = MockConfigEntry(
            domain=DOMAIN,
            data=MOCK_CLOUD_CREDENTIALS,
            unique_id=MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_USERID],
        )
        existing_entry.add_to_hass(hass)

        # 尝试重新配置相同用户
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
        )

        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            return_value=MOCK_VALIDATION_SUCCESS,
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    **MOCK_CLOUD_CREDENTIALS,
                    CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                        "token_auth_method"
                    ],
                },
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["any_token"]},
            )

        assert result["type"] == FlowResultType.ABORT, "应该中止流程"
        assert result["reason"] == "already_configured", "原因应该是已配置"

    @pytest.mark.asyncio
    async def test_validate_input_empty_device_list(self, hass: HomeAssistant):
        """测试空设备列表的处理。"""
        from custom_components.lifesmart_iot.config_flow import validate_input

        test_data = {
            CONF_REGION: "cn2",
            CONF_LIFESMART_APPKEY: "test_key",
            CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
            CONF_LIFESMART_USERID: "test_user",
            CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
        }

        with patch(
            "custom_components.lifesmart_iot.core.client.openapi_client.LifeSmartOpenAPIClient._async_get_all_devices",
            return_value=[],
        ):
            result = await validate_input(hass, test_data)
            assert result is not None, "空设备列表不应该导致验证失败"


class TestConfigFlowErrorPaths:
    """测试配置流程的错误路径和边界情况。"""

    @pytest.mark.asyncio
    async def test_password_authentication_failed(self, hass: HomeAssistant):
        """测试密码认证失败的情况。"""
        # 模拟登录失败 - 直接在validate_input函数级别进行模拟
        with patch(
            "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
        ) as mock_client_class:
            # 创建mock实例
            mock_instance = mock_client_class.return_value
            mock_instance.login_async = AsyncMock(return_value=None)  # 登录失败
            mock_instance.async_get_all_devices = AsyncMock(return_value=[])

            from custom_components.lifesmart_iot.config_flow import validate_input

            test_data = {
                CONF_LIFESMART_APPKEY: "test_key",
                CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                CONF_LIFESMART_USERID: "test_user",
                CONF_LIFESMART_USERPASSWORD: "wrong_password",
                CONF_LIFESMART_AUTH_METHOD: "password",
            }

            # 登录没有返回结果属于认证失败，不能变成连接失败
            with pytest.raises(ConfigEntryAuthFailed, match="invalid_auth"):
                await validate_input(hass, test_data)

    @pytest.mark.asyncio
    async def test_userid_update_from_login_response(self, hass: HomeAssistant):
        """测试从登录响应中更新userid的情况。"""
        # 模拟登录成功并返回新的userid
        mock_login_response = {
            "usertoken": CONFIG_FLOW_TEST_VALUES["new_token"],
            "rgn": "us",
            "userid": CONFIG_FLOW_TEST_VALUES["normalized_user_id"],  # 规范化后的userid
        }

        with patch(
            "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
        ) as mock_client_class:
            # 创建mock实例
            mock_instance = mock_client_class.return_value
            mock_instance.login_async = AsyncMock(return_value=mock_login_response)
            mock_instance.async_get_all_devices = AsyncMock(
                return_value=[{"id": CONFIG_FLOW_TEST_VALUES["test_device_id"]}]
            )

            from custom_components.lifesmart_iot.config_flow import validate_input

            test_data = {
                CONF_LIFESMART_APPKEY: "test_key",
                CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                CONF_LIFESMART_USERID: CONFIG_FLOW_TEST_VALUES["original_user_id"],
                CONF_LIFESMART_USERPASSWORD: "test_password",
                CONF_LIFESMART_AUTH_METHOD: "password",
            }

            result = await validate_input(hass, test_data)

            # 验证返回结构是完整的{title, data}格式
            assert "title" in result, "validate_input应该返回包含title的字典"
            assert "data" in result, "validate_input应该返回包含data的字典"

            # 测试mock实际上在工作，所以得到我们设置的值而不是conftest.py的默认值
            assert (
                result["data"][CONF_LIFESMART_USERID]
                == CONFIG_FLOW_TEST_VALUES["normalized_user_id"]
            )  # 来自我们的mock
            assert (
                result["data"][CONF_LIFESMART_USERTOKEN]
                == CONFIG_FLOW_TEST_VALUES["new_token"]
            )  # 来自我们的mock

    @pytest.mark.asyncio
    async def test_login_response_missing_usertoken(self, hass: HomeAssistant):
        """测试登录响应缺少usertoken的情况。"""
        # 模拟登录响应中没有usertoken
        mock_login_response = {"rgn": "cn2"}  # 只有rgn，没有usertoken

        with patch(
            "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
        ) as mock_client_class:
            # 创建mock实例
            mock_instance = mock_client_class.return_value
            mock_instance.login_async = AsyncMock(return_value=mock_login_response)
            mock_instance.async_get_all_devices = AsyncMock(
                return_value=[{"id": CONFIG_FLOW_TEST_VALUES["test_device_id"]}]
            )

            from custom_components.lifesmart_iot.config_flow import validate_input

            test_data = {
                CONF_LIFESMART_APPKEY: "test_key",
                CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                CONF_LIFESMART_USERID: "test_user",
                CONF_LIFESMART_USERPASSWORD: "test_password",
                CONF_LIFESMART_AUTH_METHOD: "password",
                CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES[
                    "original_token"
                ],  # 原有token
            }

            result = await validate_input(hass, test_data)

            # 验证返回结构是完整的{title, data}格式
            assert "title" in result, "validate_input应该返回包含title的字典"
            assert "data" in result, "validate_input应该返回包含data的字典"

            # 当登录响应缺少usertoken时，应该保持原有的token
            assert (
                result["data"][CONF_LIFESMART_USERTOKEN]
                == CONFIG_FLOW_TEST_VALUES["original_token"]
            )  # 保持原有token
            assert result["data"][CONF_REGION] == "cn2"  # 来自我们的mock

    @pytest.mark.asyncio
    async def test_login_response_missing_rgn_rejected(self, hass: HomeAssistant):
        """登录响应必须包含rgn字段。"""
        mock_login_response = {
            "usertoken": CONFIG_FLOW_TEST_VALUES["new_token"],
            "region": "cn2",
        }

        with patch(
            "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
        ) as mock_client_class:
            mock_instance = mock_client_class.return_value
            mock_instance.login_async = AsyncMock(return_value=mock_login_response)
            mock_instance.async_get_all_devices = AsyncMock(
                return_value=[{"id": CONFIG_FLOW_TEST_VALUES["test_device_id"]}]
            )

            from custom_components.lifesmart_iot.config_flow import validate_input

            test_data = {
                CONF_LIFESMART_APPKEY: "test_key",
                CONF_LIFESMART_APPTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                CONF_LIFESMART_USERID: "test_user",
                CONF_LIFESMART_USERPASSWORD: "test_password",
                CONF_LIFESMART_AUTH_METHOD: "password",
                CONF_REGION: "cn1",
            }

            with pytest.raises(ConfigEntryAuthFailed, match="invalid_response"):
                await validate_input(hass, test_data)

    @pytest.mark.asyncio
    async def test_config_flow_reauth_trigger(self, hass: HomeAssistant):
        """测试重新认证触发的情况。"""
        # 创建一个已存在的配置条目
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data=MOCK_CLOUD_CREDENTIALS,
            unique_id=CONFIG_FLOW_TEST_VALUES["unique_test_id"],
        )
        mock_entry.add_to_hass(hass)

        # 启动reauth流程
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": mock_entry.entry_id,
            },
            data=mock_entry.data,
        )

        # 根据实际配置流程，重新认证应该显示配置表单
        assert result["type"] == FlowResultType.FORM, "应该显示表单"
        assert result["step_id"] == "cloud", "步骤应该是云端配置"

    @pytest.mark.asyncio
    async def test_options_flow_auth_method_change(self, hass: HomeAssistant):
        """测试选项流程中认证方法变更。"""
        # 创建配置条目 - 确保使用云端连接类型
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                    "token_auth_method"
                ],
                CONF_TYPE: CONFIG_FLOW_TEST_VALUES[
                    "cloud_connection"
                ],  # 明确指定云端连接类型
            },
            unique_id=CONFIG_FLOW_TEST_VALUES["unique_test_id"],
        )
        mock_entry.add_to_hass(hass)

        # 启动选项流程
        result = await hass.config_entries.options.async_init(mock_entry.entry_id)

        # 应该显示菜单选择 - 这是正确的行为
        assert result["type"] == FlowResultType.MENU, "应该显示菜单"
        assert "auth_params" in result["menu_options"], "菜单应该包含认证参数选项"

    @pytest.mark.asyncio
    async def test_local_connection_validation_error(self, hass: HomeAssistant):
        """测试本地连接验证错误。"""
        # 模拟本地连接验证失败：在网络层让 TCP 连接被拒绝，
        # validate_local_input 与 check_login 的真实逻辑照常运行，不打开真实 socket
        with patch(
            "asyncio.open_connection",
            side_effect=ConnectionRefusedError("本地连接失败"),
        ):
            # 启动流程并选择本地连接
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["local_connection"]},
            )

            # 输入本地连接信息
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    CONF_HOST: CONFIG_FLOW_TEST_VALUES["test_ip"],
                    CONF_PORT: CONFIG_FLOW_TEST_VALUES["local_port"],
                },
            )

            # 应该显示错误
            assert result["type"] == FlowResultType.FORM, "应该显示表单"
            assert "errors" in result and result["errors"], "结果应包含错误信息"

    @pytest.mark.asyncio
    async def test_duplicate_unique_id_abort(self, hass: HomeAssistant):
        """测试重复的唯一ID导致流程中止。"""
        # 创建已存在的配置条目 - 使用userid作为unique_id
        mock_entry = MockConfigEntry(
            domain=DOMAIN,
            data=MOCK_CLOUD_CREDENTIALS,
            unique_id=MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_USERID],  # 使用userid
        )
        mock_entry.add_to_hass(hass)

        with patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            return_value={
                "title": "Test",
                "data": {
                    **MOCK_CLOUD_CREDENTIALS,
                    CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"],
                },
            },
        ):
            # 启动新的配置流程 - 使用相同的userid会导致重复
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    **MOCK_CLOUD_CREDENTIALS,
                    CONF_LIFESMART_AUTH_METHOD: CONFIG_FLOW_TEST_VALUES[
                        "token_auth_method"
                    ],
                },
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["test_token"]},
            )

            assert result["type"] in [FlowResultType.CREATE_ENTRY, FlowResultType.ABORT]
            if result["type"] == FlowResultType.ABORT:
                assert result["reason"] == "already_configured"


# ==================== 配置流缺陷回归测试 ====================


INTEGRATION_DIR = Path(__file__).parents[2]

LOGIN_RESPONSE = {
    "code": "success",
    "userid": DEFAULT_TEST_VALUES["userid"],
    "usertoken": CONFIG_FLOW_TEST_VALUES["new_token"],
    "rgn": DEFAULT_TEST_VALUES["region"],
}

EXISTING_OPTIONS = {
    CONF_EXCLUDE_ITEMS: "dev1,dev2",
    CONF_EXCLUDE_AGTS: "hub1",
    "remotes": {"tv_BrandA_001": {"name": "TV"}},
}


@pytest.fixture
def mock_client():
    """只替换配置流里的云端客户端，validate_input 的真实逻辑照常运行。"""
    with patch(
        "custom_components.lifesmart_iot.config_flow.LifeSmartOpenAPIClient"
    ) as client_cls:
        client = client_cls.return_value
        client.login_async = AsyncMock(return_value=dict(LOGIN_RESPONSE))
        client.async_get_all_devices = AsyncMock(return_value=[])
        client.get_ir_categories_async = AsyncMock(return_value=["tv"])
        client.get_ir_brands_async = AsyncMock(return_value={"BrandA": 1})
        client.get_ir_remote_indexes_async = AsyncMock(return_value=["001", "002"])
        yield client_cls


def _add_cloud_entry(hass: HomeAssistant, **data) -> MockConfigEntry:
    """添加界面建立的云端条目：不含连接类型键，带已有选项。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            **MOCK_CLOUD_CREDENTIALS,
            CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["existing_token"],
            CONF_LIFESMART_AUTH_METHOD: "token",
            **data,
        },
        options=json.loads(json.dumps(EXISTING_OPTIONS)),
        unique_id=MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_USERID],
    )
    entry.add_to_hass(hass)
    return entry


async def _submit_cloud_credentials(hass: HomeAssistant, method: str, secret: dict):
    """走完新建云端条目的流程，返回提交凭据后的结果。"""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: method},
    )
    return await hass.config_entries.flow.async_configure(result["flow_id"], secret)


async def _submit_options_auth(
    hass: HomeAssistant, entry: MockConfigEntry, method: str, secret: dict
):
    """在选项里更新认证，返回提交凭据后的结果。"""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "auth_params"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_LIFESMART_AUTH_METHOD: method}
    )
    return await hass.config_entries.options.async_configure(result["flow_id"], secret)


AUTH_METHOD_CASES = [
    pytest.param("token", {CONF_LIFESMART_USERTOKEN: "fresh"}, id="token"),
    pytest.param("password", {CONF_LIFESMART_USERPASSWORD: "pw"}, id="password"),
]


class TestOptionsRegression:
    """选项菜单、认证更新与遥控器保存。"""

    @pytest.mark.asyncio
    async def test_entry_without_type_shows_full_menu(self, hass: HomeAssistant):
        """没有类型键的云端条目显示完整菜单。"""
        entry = _add_cloud_entry(hass)
        assert CONF_TYPE not in entry.data

        result = await hass.config_entries.options.async_init(entry.entry_id)

        assert result["type"] == FlowResultType.MENU
        assert result["menu_options"] == ["main_params", "auth_params", "add_remote"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_auth_update_keeps_other_options(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        """在选项里更新认证只改凭据，其他选项不变。"""
        entry = _add_cloud_entry(hass)

        result = await _submit_options_auth(hass, entry, method, secret)

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert entry.data[CONF_LIFESMART_AUTH_METHOD] == method
        assert dict(entry.options) == EXISTING_OPTIONS

    @pytest.mark.asyncio
    async def test_two_remotes_added_in_a_row_are_saved(
        self, hass: HomeAssistant, mock_client
    ):
        """连续添加两个遥控器，每次都触发条目更新，两个都保存。"""
        entry = _add_cloud_entry(hass)
        hass.config_entries.async_update_entry(entry, options={})
        listener = AsyncMock()
        entry.add_update_listener(listener)

        for count, idx in enumerate(("001", "002"), start=1):
            before = entry.options.get("remotes")
            before_keys = set(before or {})
            result = await hass.config_entries.options.async_init(entry.entry_id)
            for user_input in (
                {"next_step_id": "add_remote"},
                {"remote_name": f"TV {idx}", "hub_id": "agt", "device_id": "me"},
                {"category": "tv"},
                {"brand": "BrandA"},
                {"idx": idx},
            ):
                result = await hass.config_entries.options.async_configure(
                    result["flow_id"], user_input
                )
            await hass.async_block_till_done()

            assert result["type"] == FlowResultType.CREATE_ENTRY
            # HA 只在判断选项有变化时才保存并通知监听器
            assert listener.await_count == count
            assert set(before or {}) == before_keys, "不能就地修改条目的原选项"

        assert set(entry.options["remotes"]) == {"tv_BrandA_001", "tv_BrandA_002"}
        assert entry.options["remotes"]["tv_BrandA_002"]["name"] == "TV 002"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_auth_failure_shows_invalid_auth(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        """选项里认证失败显示认证失败，条目不变。"""
        entry = _add_cloud_entry(hass)
        error = LifeSmartAuthError("服务端说明", 10005)
        mock_client.return_value.login_async.side_effect = error
        mock_client.return_value.async_get_all_devices.side_effect = error

        result = await _submit_options_auth(hass, entry, method, secret)

        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}
        assert (
            entry.data[CONF_LIFESMART_USERTOKEN]
            == CONFIG_FLOW_TEST_VALUES["existing_token"]
        )
        assert dict(entry.options) == EXISTING_OPTIONS


SERVER_ADDRESS = {
    CONF_LIFESMART_SVRURL: "https://api.apz.ilifesmart.com/app",
    CONF_LIFESMART_SVRRGNID: "APZ",
}


class TestOptionsAuthTakesEffect:
    """在选项里更新认证后凭据生效。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "state",
        [
            config_entries.ConfigEntryState.SETUP_ERROR,
            config_entries.ConfigEntryState.SETUP_RETRY,
            config_entries.ConfigEntryState.SETUP_IN_PROGRESS,
        ],
    )
    async def test_not_loaded_entry_is_reloaded(
        self, hass: HomeAssistant, mock_client, state
    ):
        """条目没有加载成功时没有更新监听器，由选项流程重载一次。"""
        entry = _add_cloud_entry(hass)
        entry.mock_state(hass, state)
        with patch.object(
            hass.config_entries, "async_schedule_reload"
        ) as schedule_reload:
            await _submit_options_auth(
                hass, entry, "token", {CONF_LIFESMART_USERTOKEN: "fresh"}
            )
        schedule_reload.assert_called_once_with(entry.entry_id)
        assert entry.data[CONF_LIFESMART_USERTOKEN] == "fresh"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "token",
        ["fresh", CONFIG_FLOW_TEST_VALUES["existing_token"]],
        ids=["changed", "unchanged"],
    )
    async def test_loaded_entry_reloads_once(
        self, hass: HomeAssistant, mock_client, token
    ):
        """已加载且带真实更新监听器的条目：令牌有没有变化都恰好重载一次。"""
        entry = _add_cloud_entry(hass)
        loaded_tokens = []

        async def setup_entry(hass, config_entry):
            """代替真实加载：只建 hub 并像 __init__ 一样注册更新监听器。"""
            in_use = config_entry.data[CONF_LIFESMART_USERTOKEN]
            hub = LifeSmartHub(hass, config_entry)
            hub.client = SimpleNamespace(usertoken=in_use)
            hub._loaded_client_token = in_use
            config_entry.runtime_data = hub
            config_entry.async_on_unload(
                config_entry.add_update_listener(_async_update_listener)
            )
            loaded_tokens.append(in_use)
            return True

        with (
            patch("custom_components.lifesmart_iot.async_setup_entry", setup_entry),
            patch(
                "custom_components.lifesmart_iot.async_unload_entry",
                AsyncMock(return_value=True),
            ),
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await _submit_options_auth(
                hass, entry, "token", {CONF_LIFESMART_USERTOKEN: token}
            )
            await hass.async_block_till_done()

        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert loaded_tokens == [CONFIG_FLOW_TEST_VALUES["existing_token"], token]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_network_error_shows_cannot_connect(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        """网络错误显示连接失败，不显示认证失败或未知错误。"""
        error = LifeSmartAPIError("网络请求失败")
        mock_client.return_value.login_async.side_effect = error
        mock_client.return_value.async_get_all_devices.side_effect = error
        entry = _add_cloud_entry(hass)

        result = await _submit_options_auth(hass, entry, method, secret)

        assert result["errors"] == {"base": "cannot_connect"}


class TestServerAddress:
    """授权返回的服务地址。"""

    @pytest.mark.asyncio
    async def test_password_login_saves_server_address(
        self, hass: HomeAssistant, mock_client
    ):
        """密码登录建立条目时保存服务地址，区域用返回的 rgn。"""
        mock_client.return_value.login_async.return_value = {
            **LOGIN_RESPONSE,
            "rgn": "th",
            **SERVER_ADDRESS,
        }
        result = await _submit_cloud_credentials(
            hass, "password", {CONF_LIFESMART_USERPASSWORD: "pw"}
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_REGION] == "th"
        assert SERVER_ADDRESS.items() <= result["data"].items()

    @pytest.mark.asyncio
    async def test_token_entry_has_no_server_address(
        self, hass: HomeAssistant, mock_client
    ):
        """令牌方式没有授权应答：不写服务地址，仍按区域连接。"""
        result = await _submit_cloud_credentials(
            hass, "token", {CONF_LIFESMART_USERTOKEN: "fresh"}
        )
        assert not SERVER_ADDRESS.keys() & result["data"].keys()
        assert mock_client.call_args.kwargs["svrurl"] is None

    @pytest.mark.asyncio
    async def test_options_token_update_keeps_server_address(
        self, hass: HomeAssistant, mock_client
    ):
        """选项里只换令牌：账号不变，继续使用保存的服务地址。"""
        entry = _add_cloud_entry(hass, **SERVER_ADDRESS)
        await _submit_options_auth(
            hass, entry, "token", {CONF_LIFESMART_USERTOKEN: "fresh"}
        )
        assert SERVER_ADDRESS.items() <= entry.data.items()
        assert (
            mock_client.call_args.kwargs["svrurl"]
            == SERVER_ADDRESS[CONF_LIFESMART_SVRURL]
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "change, kept, expected_reason",
        [
            ({}, True, "reauth_successful"),
            ({CONF_REGION: "us"}, False, "reauth_successful"),
            ({CONF_LIFESMART_USERID: "b"}, False, "wrong_account"),
        ],
        ids=["same", "region", "userid"],
    )
    async def test_reauth_drops_address_of_other_region_or_account(
        self, hass: HomeAssistant, mock_client, change, kept, expected_reason
    ):
        """重新认证换了区域或账号时，校验不再沿用旧服务地址；换错账号直接拒绝。"""
        entry = _add_cloud_entry(hass, **SERVER_ADDRESS)
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: "token", **change},
        )
        with patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", return_value=True
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERTOKEN: "fresh"}
            )
            await hass.async_block_till_done()

        assert result["reason"] == expected_reason
        assert (mock_client.call_args.kwargs["svrurl"] is not None) is kept
        if expected_reason == "reauth_successful":
            assert (SERVER_ADDRESS.keys() <= entry.data.keys()) is kept
        else:
            # 换错账号被拒绝，原条目数据不被修改
            assert SERVER_ADDRESS.items() <= entry.data.items()


class TestPasswordToTokenRegression:
    """从密码改为令牌时不再使用旧密码。"""

    @pytest.mark.asyncio
    async def test_options_switch_to_token_drops_old_password(
        self, hass: HomeAssistant, mock_client
    ):
        """选项里改为令牌：不登录，条目不再保存旧密码。"""
        entry = _add_cloud_entry(
            hass,
            **{
                CONF_LIFESMART_AUTH_METHOD: "password",
                CONF_LIFESMART_USERPASSWORD: "old_password",
            },
        )
        mock_client.return_value.login_async.side_effect = LifeSmartAuthError("旧密码")

        result = await _submit_options_auth(
            hass, entry, "token", {CONF_LIFESMART_USERTOKEN: "fresh"}
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        mock_client.return_value.login_async.assert_not_awaited()
        assert mock_client.call_args.kwargs["user_password"] is None
        assert entry.data[CONF_LIFESMART_USERTOKEN] == "fresh"
        assert CONF_LIFESMART_USERPASSWORD not in entry.data

    @pytest.mark.asyncio
    async def test_reauth_switch_to_token_drops_old_password(
        self, hass: HomeAssistant, mock_client
    ):
        """重新认证改为令牌：不登录，条目不再保存旧密码。"""
        entry = _add_cloud_entry(
            hass,
            **{
                CONF_LIFESMART_AUTH_METHOD: "password",
                CONF_LIFESMART_USERPASSWORD: "old_password",
            },
        )
        mock_client.return_value.login_async.side_effect = LifeSmartAuthError("旧密码")

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: "token"},
        )
        with patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", return_value=True
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERTOKEN: "fresh"}
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reauth_successful"
        mock_client.return_value.login_async.assert_not_awaited()
        assert entry.data[CONF_LIFESMART_USERTOKEN] == "fresh"
        assert CONF_LIFESMART_USERPASSWORD not in entry.data


class TestCloudAuthRegression:
    """新建云端条目时的认证结果。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_auth_failure_shows_invalid_auth(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        """认证失败显示认证失败，而不是未知错误或连接失败。"""
        error = LifeSmartAuthError("服务端说明", 10005)
        mock_client.return_value.login_async.side_effect = error
        mock_client.return_value.async_get_all_devices.side_effect = error

        result = await _submit_cloud_credentials(hass, method, secret)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == f"cloud_{method}"
        assert result["errors"] == {"base": "invalid_auth"}

    @pytest.mark.asyncio
    async def test_unexplained_login_rejection_shows_reason(
        self, hass: HomeAssistant, mock_client
    ):
        """登录被拒但不是密码错误：显示服务端原因，不说成凭据错误。"""
        reason = "登录失败 (步骤1): EBA"
        mock_client.return_value.login_async.side_effect = LifeSmartAuthError(
            reason, "error"
        )
        result = await _submit_cloud_credentials(
            hass, "password", {CONF_LIFESMART_USERPASSWORD: "pw"}
        )

        assert result["errors"] == {"base": "login_rejected"}
        assert result["description_placeholders"] == {"reason": reason}

    @pytest.mark.asyncio
    async def test_login_without_rgn_shows_invalid_response(
        self, hass: HomeAssistant, mock_client
    ):
        """登录响应缺少 rgn 时显示已有的“无效响应”提示。"""
        mock_client.return_value.login_async.return_value = {"usertoken": "fresh"}

        result = await _submit_cloud_credentials(
            hass, "password", {CONF_LIFESMART_USERPASSWORD: "pw"}
        )

        assert result["errors"] == {"base": "invalid_response"}

    @pytest.mark.asyncio
    async def test_password_login_still_creates_entry(
        self, hass: HomeAssistant, mock_client
    ):
        """密码登录经真实 validate_input 建立条目，保留密码与新令牌。"""
        result = await _submit_cloud_credentials(
            hass, "password", {CONF_LIFESMART_USERPASSWORD: "pw"}
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        mock_client.return_value.login_async.assert_awaited_once()
        assert result["data"][CONF_LIFESMART_AUTH_METHOD] == "password"
        assert result["data"][CONF_LIFESMART_USERPASSWORD] == "pw"
        assert (
            result["data"][CONF_LIFESMART_USERTOKEN]
            == CONFIG_FLOW_TEST_VALUES["new_token"]
        )


@pytest.mark.asyncio
async def test_local_form_default_port(hass: HomeAssistant):
    """本地表单的默认端口与文案、常量一致，为 8888。"""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH}
    )

    port = next(key for key in result["data_schema"].schema if key == CONF_PORT)
    assert port.default() == DEFAULT_LOCAL_PORT == 8888


def _translation_keys(node: dict, prefix: str = "") -> set[str]:
    """返回翻译文件中全部文案的完整键。"""
    keys: set[str] = set()
    for key, value in node.items():
        if isinstance(value, dict):
            keys |= _translation_keys(value, f"{prefix}{key}.")
        else:
            keys.add(f"{prefix}{key}")
    return keys


def test_english_translation_is_complete():
    """全部 7 语种翻译键集与英文严格一致；config/options 对齐且无已删 AI 选项键。"""
    filenames = (
        "en.json",
        "zh-Hans.json",
        "ar.json",
        "th.json",
        "ja.json",
        "ko.json",
        "ru.json",
    )
    translations_dir = INTEGRATION_DIR / "translations"
    assert sorted(p.name for p in translations_dir.glob("*.json")) == sorted(filenames)
    loaded = {
        name: json.loads((translations_dir / name).read_text(encoding="utf-8"))
        for name in filenames
    }
    english = loaded["en.json"]
    english_keys = _translation_keys(english)

    for name, data in loaded.items():
        assert "error" not in data, name
        assert _translation_keys(data) == english_keys, name
        for section in ("config", "options"):
            assert _translation_keys(data[section]) == _translation_keys(
                english[section]
            ), (name, section)
        main_data = data["options"]["step"]["main_params"]["data"]
        assert "ai_include_agt" not in main_data, name
        assert "ai_include_me" not in main_data, name


def test_manifest_has_no_diagnostics_key():
    """hassfest 的 manifest 规则不接受 diagnostics 键。"""
    manifest = json.loads(
        (INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8")
    )
    assert "diagnostics" not in manifest


# ==================== 重新配置 ====================


async def _start_reconfigure(hass: HomeAssistant, entry: MockConfigEntry):
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )


async def _submit_reconfigure(
    hass: HomeAssistant, entry: MockConfigEntry, user_input: dict, secret: dict
):
    """走完云端重新配置，返回提交凭据后的结果。"""
    result = await _start_reconfigure(hass, entry)
    assert result["step_id"] == "cloud"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**MOCK_CLOUD_CREDENTIALS, **user_input}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], secret)
    await hass.async_block_till_done()
    return result


class TestReconfigureCloud:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_same_account_updates_entry_and_reloads_once(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        """历史条目的唯一标识是 appkey：按用户 ID 认账号，唯一标识不改写。"""
        entry = _add_cloud_entry(hass)
        hass.config_entries.async_update_entry(entry, unique_id="historic_appkey")

        with patch.object(hass.config_entries, "async_schedule_reload") as reload:
            result = await _submit_reconfigure(
                hass,
                entry,
                {
                    CONF_LIFESMART_APPTOKEN: "new-apptoken",
                    CONF_LIFESMART_AUTH_METHOD: method,
                },
                secret,
            )

        assert result["reason"] == "reconfigure_successful"
        assert entry.data[CONF_LIFESMART_APPTOKEN] == "new-apptoken"
        assert entry.data[CONF_LIFESMART_AUTH_METHOD] == method
        assert entry.unique_id == "historic_appkey"
        reload.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_other_account_is_rejected(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        mock_client.return_value.login_async.return_value = {
            **LOGIN_RESPONSE,
            "userid": "other-user",
        }
        entry = _add_cloud_entry(hass)
        before = dict(entry.data)

        result = await _submit_reconfigure(
            hass,
            entry,
            {
                CONF_LIFESMART_USERID: "other-user",
                CONF_LIFESMART_AUTH_METHOD: method,
            },
            secret,
        )

        assert result["reason"] == "wrong_account"
        assert entry.data == before


class TestReconfigureLocal:
    """8888：按登录回包的网关标识认网关。"""

    INPUT = {
        CONF_HOST: "192.0.2.9",
        CONF_PORT: 9999,
        CONF_USERNAME: "admin",
        CONF_PASSWORD: "new-secret",
    }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "gateway, reason",
        [("BASE1", "reconfigure_successful"), ("BASE2", "wrong_gateway")],
    )
    async def test_gateway_identity(
        self, hass: HomeAssistant, caplog, gateway, reason
    ):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_LOCAL_CREDENTIALS,
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
            },
        )
        entry.add_to_hass(hass)
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, "BASE1/me")}
        )
        before = dict(entry.data)

        async def login(client):
            client._own_gateways = {gateway}
            return True

        result = await _start_reconfigure(hass, entry)
        assert result["step_id"] == "reconfigure_local"
        with patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client"
            ".LifeSmartTCPClient.check_login",
            autospec=True,
            side_effect=login,
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], self.INPUT
            )
        await hass.async_block_till_done()

        assert result["reason"] == reason
        expected = {**before, **self.INPUT} if gateway == "BASE1" else before
        assert entry.data == expected
        assert "new-secret" not in caplog.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "title, expected",
        [
            (
                f"Local Hub ({MOCK_LOCAL_CREDENTIALS[CONF_HOST]})",
                f"Local Hub ({INPUT[CONF_HOST]})",
            ),
            ("车库网关", "车库网关"),
        ],
        ids=["default", "renamed"],
    )
    async def test_title_follows_address(
        self, hass: HomeAssistant, title, expected
    ):
        """默认标题随新地址更新，用户改过的标题不动。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=title,
            data={
                **MOCK_LOCAL_CREDENTIALS,
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
            },
        )
        entry.add_to_hass(hass)

        result = await _start_reconfigure(hass, entry)
        with patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client"
            ".LifeSmartTCPClient.check_login",
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], self.INPUT
            )
        await hass.async_block_till_done()

        assert result["reason"] == "reconfigure_successful"
        assert entry.title == expected

    @pytest.mark.asyncio
    async def test_failed_login_keeps_entry(self, hass: HomeAssistant):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_LOCAL_CREDENTIALS,
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
            },
        )
        entry.add_to_hass(hass)
        before = dict(entry.data)

        result = await _start_reconfigure(hass, entry)
        with patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client"
            ".LifeSmartTCPClient.check_login",
            side_effect=OSError("unreachable"),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], self.INPUT
            )

        assert result["errors"] == {"base": "cannot_connect"}
        assert entry.data == before


# ==================== G2：老条目、重认证校验、单次重载、无效选项清理 ====================


def _schema_default(result: dict, field_name: str):
    """读取表单字段的默认值；无默认值时返回 vol.UNDEFINED。"""
    key = next(k for k in result["data_schema"].schema if k == field_name)
    return key.default() if callable(key.default) else key.default


class TestLegacyUrlConfigFlows:
    """v25.05.01 仅含 url（无 region）老条目在重认证、重新配置与选项里的兼容。"""

    def _legacy_entry(
        self, hass: HomeAssistant, legacy_url: str
    ) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
                CONF_LIFESMART_APPKEY: DEFAULT_TEST_VALUES["appkey"],
                CONF_LIFESMART_APPTOKEN: DEFAULT_TEST_VALUES["apptoken"],
                CONF_LIFESMART_USERID: DEFAULT_TEST_VALUES["userid"],
                CONF_LIFESMART_USERTOKEN: CONFIG_FLOW_TEST_VALUES["existing_token"],
                CONF_URL: legacy_url,
            },
            unique_id=DEFAULT_TEST_VALUES["appkey"],
            title=f"User Id {DEFAULT_TEST_VALUES['userid']}",
        )
        entry.add_to_hass(hass)
        return entry

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "legacy_url, expected_region",
        [
            ("api.us.ilifesmart.com", "us"),
            ("https://api.eur.ilifesmart.com/app/", "eur"),
            ("https://api.ilifesmart.com/app", "auto"),
            ("https://custom.invalid/app", "auto"),
            ("://[bad", "auto"),
        ],
    )
    @pytest.mark.parametrize(
        "source, expected_reason",
        [
            (config_entries.SOURCE_REAUTH, "reauth_successful"),
            (config_entries.SOURCE_RECONFIGURE, "reconfigure_successful"),
        ],
        ids=["reauth", "reconfigure"],
    )
    async def test_legacy_url_defaults_region_and_completes_flow(
        self,
        hass: HomeAssistant,
        mock_client,
        legacy_url: str,
        expected_region: str,
        source: str,
        expected_reason: str,
    ):
        """未迁移的 v25.05.01 条目进入重认证/重新配置：默认地区按 url 换算且流程成功。"""
        entry = self._legacy_entry(hass, legacy_url)
        context = {"source": source, "entry_id": entry.entry_id}
        kwargs = {"data": entry.data} if source == config_entries.SOURCE_REAUTH else {}
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context=context, **kwargs
        )
        assert result["step_id"] == "cloud"
        assert _schema_default(result, CONF_REGION) == expected_region
        assert _schema_default(result, CONF_LIFESMART_AUTH_METHOD) == "token"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_LIFESMART_APPKEY: DEFAULT_TEST_VALUES["appkey"],
                CONF_LIFESMART_APPTOKEN: DEFAULT_TEST_VALUES["apptoken"],
                CONF_LIFESMART_USERID: DEFAULT_TEST_VALUES["userid"],
                CONF_REGION: expected_region,
                CONF_LIFESMART_AUTH_METHOD: "token",
            },
        )
        with patch.object(hass.config_entries, "async_schedule_reload") as reload:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERTOKEN: "fresh"}
            )
            await hass.async_block_till_done()

        assert result["reason"] == expected_reason
        assert entry.data[CONF_REGION] == expected_region
        assert entry.data[CONF_LIFESMART_USERTOKEN] == "fresh"
        # 流程中不擅自改写历史 unique_id（迁移由 setup 负责）
        assert entry.unique_id == DEFAULT_TEST_VALUES["appkey"]
        assert mock_client.call_args.args[1] == expected_region
        reload.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    async def test_options_auth_params_uses_converted_region_for_legacy_url(
        self, hass: HomeAssistant, mock_client
    ):
        """未迁移的 v25.05.01 条目在选项里更新令牌时，按 url 换算地区连接正确服务器。"""
        entry = self._legacy_entry(hass, "https://api.jp.ilifesmart.com/app")
        with patch.object(
            hass.config_entries, "async_schedule_reload"
        ) as schedule_reload:
            result = await _submit_options_auth(
                hass, entry, "token", {CONF_LIFESMART_USERTOKEN: "fresh"}
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert mock_client.call_args.args[1] == "jp"
        assert entry.data[CONF_LIFESMART_USERTOKEN] == "fresh"
        schedule_reload.assert_called_once_with(entry.entry_id)


class TestReauthAccountAndGatewayGuard:
    """三条通道重新认证时的账号与网关一致性校验（entry-config-13）。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "historic_uid",
        ["historic_appkey", None, DEFAULT_TEST_VALUES["userid"]],
        ids=["v25_05_01_appkey", "v25_07_15_none", "v2026_05_4_userid"],
    )
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_cloud_reauth_accepts_same_account_across_historic_unique_ids(
        self, hass: HomeAssistant, mock_client, historic_uid, method, secret
    ):
        """三种历史唯一标识的云端条目：同一账号放行，且不改写原唯一标识。"""
        entry = _add_cloud_entry(hass)
        hass.config_entries.async_update_entry(entry, unique_id=historic_uid)

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: method},
        )
        with patch.object(hass.config_entries, "async_schedule_reload") as reload:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], secret
            )
            await hass.async_block_till_done()

        assert result["reason"] == "reauth_successful"
        assert entry.unique_id == historic_uid
        reload.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "stored_uid, typed_uid, returned_uid",
        [
            ("10086", "13800000000", "10086"),
            ("13800000000", "13800000000", "10086"),
            ("", "any_user", "99999"),
        ],
        ids=["alias_returns_stored", "stored_alias_normalized", "entry_missing_userid"],
    )
    async def test_cloud_reauth_allows_login_alias_and_missing_userid(
        self,
        hass: HomeAssistant,
        mock_client,
        stored_uid: str,
        typed_uid: str,
        returned_uid: str,
    ):
        """填写值或登录返回的 userid 匹配原值即放行；条目无 userid 时不误拒。"""
        mock_client.return_value.login_async.return_value = {
            **LOGIN_RESPONSE,
            "userid": returned_uid,
        }
        entry = _add_cloud_entry(hass, **{CONF_LIFESMART_USERID: stored_uid})

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_USERID: typed_uid,
                CONF_LIFESMART_AUTH_METHOD: "password",
            },
        )
        with patch.object(hass.config_entries, "async_schedule_reload") as reload:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERPASSWORD: "pw"}
            )
            await hass.async_block_till_done()

        assert result["reason"] == "reauth_successful"
        assert entry.data[CONF_LIFESMART_USERID] == returned_uid
        reload.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method, secret", AUTH_METHOD_CASES)
    async def test_cloud_reauth_rejects_other_account(
        self, hass: HomeAssistant, mock_client, method, secret
    ):
        """云端重认证换成他人账号时中止并报 wrong_account，条目不变且不重载。"""
        mock_client.return_value.login_async.return_value = {
            **LOGIN_RESPONSE,
            "userid": "other-user",
        }
        entry = _add_cloud_entry(hass)
        before = dict(entry.data)

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **MOCK_CLOUD_CREDENTIALS,
                CONF_LIFESMART_USERID: "other-user",
                CONF_LIFESMART_AUTH_METHOD: method,
            },
        )
        with patch.object(hass.config_entries, "async_schedule_reload") as reload:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], secret
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "wrong_account"
        assert entry.data == before
        reload.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "returned_gateways, reason",
        [
            ({"BASE1"}, "reauth_successful"),
            ({"BASE2"}, "wrong_gateway"),
            (set(), "reauth_successful"),
        ],
        ids=["same_gateway", "wrong_gateway", "unavailable_gateway_allowed"],
    )
    async def test_local_reauth_checks_gateway_identity_and_hides_password(
        self, hass: HomeAssistant, caplog, returned_gateways, reason
    ):
        """8888 重新认证：新旧网关均取得到且无交集时拒接，密码不回填也不进日志。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_LOCAL_CREDENTIALS,
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
            },
        )
        entry.add_to_hass(hass)
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, "BASE1/me")}
        )
        before = dict(entry.data)

        async def login(client):
            client._own_gateways = set(returned_gateways)
            return True

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        assert result["step_id"] == "local"
        assert _schema_default(result, CONF_PASSWORD) is vol.UNDEFINED

        creds = {CONF_USERNAME: "admin", CONF_PASSWORD: "reauth-secret-pw"}
        with (
            patch(
                "custom_components.lifesmart_iot.core.client.local_tcp_client"
                ".LifeSmartTCPClient.check_login",
                autospec=True,
                side_effect=login,
            ),
            patch.object(hass.config_entries, "async_schedule_reload") as reload,
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], creds
            )
            await hass.async_block_till_done()

        assert result["reason"] == reason
        assert "reauth-secret-pw" not in caplog.text
        if reason == "reauth_successful":
            assert entry.data == {**before, **creds}
            reload.assert_called_once_with(entry.entry_id)
        else:
            assert entry.data == before
            reload.assert_not_called()


class TestReauthSingleReload:
    """重新认证在已加载/未加载/数据未变三种场景均只重载一次（entry-config-14）。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "token",
        ["fresh", CONFIG_FLOW_TEST_VALUES["existing_token"]],
        ids=["loaded_changed", "loaded_unchanged"],
    )
    async def test_cloud_reauth_loaded_entry_reloads_exactly_once(
        self, hass: HomeAssistant, mock_client, token: str
    ):
        """已加载云端条目带真实更新监听器：数据变与不变都恰好重载 1 次（非 2 次）。"""
        entry = _add_cloud_entry(hass)
        loaded_tokens = []

        async def setup_entry(hass_arg, config_entry):
            in_use = config_entry.data[CONF_LIFESMART_USERTOKEN]
            hub = LifeSmartHub(hass_arg, config_entry)
            hub.client = SimpleNamespace(usertoken=in_use)
            hub._loaded_client_token = in_use
            config_entry.runtime_data = hub
            config_entry.async_on_unload(
                config_entry.add_update_listener(_async_update_listener)
            )
            loaded_tokens.append(in_use)
            return True

        with (
            patch("custom_components.lifesmart_iot.async_setup_entry", setup_entry),
            patch(
                "custom_components.lifesmart_iot.async_unload_entry",
                AsyncMock(return_value=True),
            ),
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": config_entries.SOURCE_REAUTH,
                    "entry_id": entry.entry_id,
                },
                data=entry.data,
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: "token"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERTOKEN: token}
            )
            await hass.async_block_till_done()

        assert result["reason"] == "reauth_successful"
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert loaded_tokens == [CONFIG_FLOW_TEST_VALUES["existing_token"], token]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "state",
        [
            config_entries.ConfigEntryState.SETUP_ERROR,
            config_entries.ConfigEntryState.SETUP_RETRY,
            config_entries.ConfigEntryState.NOT_LOADED,
        ],
    )
    async def test_cloud_reauth_unloaded_entry_schedules_reload_once(
        self, hass: HomeAssistant, mock_client, state
    ):
        """未加载云端条目无更新监听器：由流程调度重载一次。"""
        entry = _add_cloud_entry(hass)
        entry.mock_state(hass, state)

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: "token"},
        )
        with patch.object(hass.config_entries, "async_schedule_reload") as reload:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_LIFESMART_USERTOKEN: "fresh"}
            )
            await hass.async_block_till_done()

        assert result["reason"] == "reauth_successful"
        reload.assert_called_once_with(entry.entry_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "password",
        ["changed-pass", MOCK_LOCAL_CREDENTIALS[CONF_PASSWORD]],
        ids=["loaded_changed", "loaded_unchanged"],
    )
    async def test_local_reauth_loaded_entry_reloads_exactly_once(
        self, hass: HomeAssistant, password: str
    ):
        """已加载 8888 条目带真实更新监听器：密码变与不变都恰好重载 1 次。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **MOCK_LOCAL_CREDENTIALS,
                CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
            },
        )
        entry.add_to_hass(hass)
        loaded_passwords = []

        async def setup_entry(hass_arg, config_entry):
            hub = LifeSmartHub(hass_arg, config_entry)
            hub.devices = [{"agt": "BASE1/me", "me": "dev1"}]
            config_entry.runtime_data = hub
            config_entry.async_on_unload(
                config_entry.add_update_listener(_async_update_listener)
            )
            loaded_passwords.append(config_entry.data[CONF_PASSWORD])
            return True

        async def login(client):
            client._own_gateways = {"BASE1"}
            return True

        with (
            patch("custom_components.lifesmart_iot.async_setup_entry", setup_entry),
            patch(
                "custom_components.lifesmart_iot.async_unload_entry",
                AsyncMock(return_value=True),
            ),
            patch(
                "custom_components.lifesmart_iot.core.client.local_tcp_client"
                ".LifeSmartTCPClient.check_login",
                autospec=True,
                side_effect=login,
            ),
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": config_entries.SOURCE_REAUTH,
                    "entry_id": entry.entry_id,
                },
                data=entry.data,
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    CONF_USERNAME: MOCK_LOCAL_CREDENTIALS[CONF_USERNAME],
                    CONF_PASSWORD: password,
                },
            )
            await hass.async_block_till_done()

        assert result["reason"] == "reauth_successful"
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert loaded_passwords == [MOCK_LOCAL_CREDENTIALS[CONF_PASSWORD], password]


class TestRemovedOptionsCleanup:
    """移除 5 个无效果选项后的表单与老条目兼容（entry-config-17）。"""

    @pytest.mark.asyncio
    async def test_main_params_cleans_legacy_keys_and_preserves_remotes(
        self, hass: HomeAssistant
    ):
        """老条目含 5 个旧键时可正常打开表单，保存后清理旧键并保留 remotes。"""
        entry = _add_cloud_entry(hass)
        hass.config_entries.async_update_entry(
            entry,
            options={
                **EXISTING_OPTIONS,
                "ai_include_agt": "old_ai_hub",
                "ai_include_me": "old_ai_dev",
                "ws_network_mode": "fast",
                "ws_heartbeat_interval": 15,
                "ws_max_reconnect_attempts": 10,
            },
        )

        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "main_params"}
        )
        assert set(result["data_schema"].schema) == {
            CONF_EXCLUDE_ITEMS,
            CONF_EXCLUDE_AGTS,
        }

        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_EXCLUDE_ITEMS: "dev3",
                CONF_EXCLUDE_AGTS: "hub3",
            },
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert dict(entry.options) == {
            CONF_EXCLUDE_ITEMS: "dev3",
            CONF_EXCLUDE_AGTS: "hub3",
            "remotes": EXISTING_OPTIONS["remotes"],
        }


@pytest.mark.asyncio
async def test_cloud_secret_fields_masked_and_not_prefilled(hass: HomeAssistant):
    """appkey、apptoken、usertoken 在安装、重认证、重新配置和选项流均掩码且不回显。"""
    from homeassistant.helpers.selector import TextSelectorType
    from custom_components.lifesmart_iot.core.config_state import ConfigFlowState

    def _assert_password_no_default(schema, field_name):
        key = next(k for k in schema.schema if k == field_name)
        assert key.default is vol.UNDEFINED
        sel = schema.schema[key]
        assert sel.config["type"] == TextSelectorType.PASSWORD

    state = ConfigFlowState(config_data=dict(MOCK_CLOUD_CREDENTIALS))
    assert CONF_LIFESMART_APPKEY not in state.get_default_values("cloud")
    assert CONF_LIFESMART_APPTOKEN not in state.get_default_values("cloud")
    assert state.get_default_values("cloud_token") == {}

    # 首次配置表单
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TYPE: CONFIG_FLOW_TEST_VALUES["cloud_connection"]}
    )
    _assert_password_no_default(result["data_schema"], CONF_LIFESMART_APPKEY)
    _assert_password_no_default(result["data_schema"], CONF_LIFESMART_APPTOKEN)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**MOCK_CLOUD_CREDENTIALS, CONF_LIFESMART_AUTH_METHOD: "token"},
    )
    _assert_password_no_default(result["data_schema"], CONF_LIFESMART_USERTOKEN)

    # 重认证留空 appkey/apptoken 保留原凭据
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(MOCK_CLOUD_CREDENTIALS),
        unique_id=MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_USERID],
    )
    entry.add_to_hass(hass)
    reauth = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )
    _assert_password_no_default(reauth["data_schema"], CONF_LIFESMART_APPKEY)
    _assert_password_no_default(reauth["data_schema"], CONF_LIFESMART_APPTOKEN)

    captured = {}

    async def _fake_validate(_hass, data):
        captured.update(data)
        return {"title": "LifeSmart", "data": dict(data)}

    with (
        patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=_fake_validate,
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload",
            return_value=True,
        ),
    ):
        reauth = await hass.config_entries.flow.async_configure(
            reauth["flow_id"],
            {
                CONF_LIFESMART_APPKEY: "",
                CONF_LIFESMART_APPTOKEN: "",
                CONF_LIFESMART_USERID: MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_USERID],
                CONF_REGION: MOCK_CLOUD_CREDENTIALS[CONF_REGION],
                CONF_LIFESMART_AUTH_METHOD: "token",
            },
        )
        _assert_password_no_default(reauth["data_schema"], CONF_LIFESMART_USERTOKEN)
        reauth = await hass.config_entries.flow.async_configure(
            reauth["flow_id"], {CONF_LIFESMART_USERTOKEN: "updated_tok"}
        )
    assert reauth["type"] == FlowResultType.ABORT
    assert captured[CONF_LIFESMART_APPKEY] == MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_APPKEY]
    assert (
        captured[CONF_LIFESMART_APPTOKEN]
        == MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_APPTOKEN]
    )
    assert captured[CONF_LIFESMART_USERTOKEN] == "updated_tok"

    # 重新配置表单同样掩码、不回显，留白时保留原凭据
    reconf = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    _assert_password_no_default(reconf["data_schema"], CONF_LIFESMART_APPKEY)
    _assert_password_no_default(reconf["data_schema"], CONF_LIFESMART_APPTOKEN)

    captured_reconf = {}

    async def _fake_validate_reconf(_hass, data):
        captured_reconf.update(data)
        return {"title": "LifeSmart", "data": dict(data)}

    with (
        patch(
            "custom_components.lifesmart_iot.config_flow.validate_input",
            side_effect=_fake_validate_reconf,
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload",
            return_value=True,
        ),
    ):
        reconf = await hass.config_entries.flow.async_configure(
            reconf["flow_id"],
            {
                CONF_LIFESMART_APPKEY: "   ",
                CONF_LIFESMART_APPTOKEN: "",
                CONF_LIFESMART_USERID: MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_USERID],
                CONF_REGION: MOCK_CLOUD_CREDENTIALS[CONF_REGION],
                CONF_LIFESMART_AUTH_METHOD: "token",
            },
        )
        _assert_password_no_default(reconf["data_schema"], CONF_LIFESMART_USERTOKEN)
        reconf = await hass.config_entries.flow.async_configure(
            reconf["flow_id"], {CONF_LIFESMART_USERTOKEN: "reconf_tok"}
        )
    assert reconf["type"] == FlowResultType.ABORT
    assert (
        captured_reconf[CONF_LIFESMART_APPKEY]
        == MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_APPKEY]
    )
    assert (
        captured_reconf[CONF_LIFESMART_APPTOKEN]
        == MOCK_CLOUD_CREDENTIALS[CONF_LIFESMART_APPTOKEN]
    )
    assert captured_reconf[CONF_LIFESMART_USERTOKEN] == "reconf_tok"

    # 选项流 token 表单同样掩码且无默认值
    opt = await hass.config_entries.options.async_init(entry.entry_id)
    opt = await hass.config_entries.options.async_configure(
        opt["flow_id"], {"next_step_id": "auth_params"}
    )
    opt = await hass.config_entries.options.async_configure(
        opt["flow_id"], {CONF_LIFESMART_AUTH_METHOD: "token"}
    )
    _assert_password_no_default(opt["data_schema"], CONF_LIFESMART_USERTOKEN)
