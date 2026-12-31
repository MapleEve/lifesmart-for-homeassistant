"""
LifeSmart OpenAPI 客户端测试套件。

此测试套件提供对 openapi_client.py 的全面覆盖，包括：
- 客户端初始化和配置管理
- 核心 API 调用机制和签名验证
- 认证流程（登录、刷新令牌）
- WebSocket 连接管理
- 设备控制辅助方法
- 错误处理和边界条件
- 网络异常和恢复机制

测试使用结构化的类组织，每个类专注于特定的功能领域，
并包含详细的中文注释以确保可维护性。
"""

import hashlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientError
from homeassistant.components.climate import (
    HVACMode,
    FAN_LOW,
    FAN_MEDIUM,
    FAN_HIGH,
    FAN_AUTO,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.lifesmart_iot.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_PRESS,
    CMD_TYPE_SET_VAL,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
    CMD_TYPE_SET_TEMP_FCU,
    DOMAIN,
    HTTP_TIMEOUT,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
    LifeSmartCredentialError,
)


# ==================== 测试数据和Fixtures ====================


@pytest.fixture
def client_config():
    """提供标准的客户端配置参数。"""
    return {
        "region": "cn2",
        "appkey": "test_appkey",
        "apptoken": "test_apptoken",
        "usertoken": "test_usertoken",
        "userid": "test_userid",
        "user_password": "test_password",
    }


@pytest.fixture
def client(hass, client_config):
    """提供一个标准的 LifeSmartOpenAPIClient 实例，包含所有必要参数。"""
    return LifeSmartOpenAPIClient(
        hass,
        client_config["region"],
        client_config["appkey"],
        client_config["apptoken"],
        client_config["usertoken"],
        client_config["userid"],
        client_config["user_password"],
    )


@pytest.fixture
def mock_async_call_api():
    """Mock _async_call_api 方法，用于测试上层辅助函数。"""
    with patch(
        "custom_components.lifesmart_iot.core.client.openapi_client."
        "LifeSmartOpenAPIClient._async_call_api",
        new_callable=AsyncMock,
    ) as mock_func:
        mock_func.return_value = {"code": 0, "message": "success"}  # 默认返回成功
        yield mock_func


@pytest.fixture
def mock_post_response():
    """提供标准的HTTP响应模拟。"""
    return {"code": 0, "message": {"data": "test_response"}}


# ==================== 基础功能测试类 ====================


class TestClientInitialization:
    """测试客户端初始化和基础配置功能。"""

    def test_client_initialization_with_all_params(self, hass, client_config):
        """测试使用完整参数初始化客户端。"""
        client = LifeSmartOpenAPIClient(
            hass,
            client_config["region"],
            client_config["appkey"],
            client_config["apptoken"],
            client_config["usertoken"],
            client_config["userid"],
            client_config["user_password"],
        )

        assert client.hass == hass, "Home Assistant实例应该正确设置"
        assert client._region == client_config["region"], "区域应该正确设置"
        assert client._appkey == client_config["appkey"], "AppKey应该正确设置"
        assert client._apptoken == client_config["apptoken"], "AppToken应该正确设置"
        assert client._usertoken == client_config["usertoken"], "UserToken应该正确设置"
        assert client._userid == client_config["userid"], "UserID应该正确设置"
        assert client._apppassword == client_config["user_password"], "密码应该正确设置"

    def test_client_initialization_without_password(self, hass, client_config):
        """测试不提供密码参数的初始化。"""
        client = LifeSmartOpenAPIClient(
            hass,
            client_config["region"],
            client_config["appkey"],
            client_config["apptoken"],
            client_config["usertoken"],
            client_config["userid"],
        )

        assert client._apppassword is None, "未提供密码时应该为None"


class TestURLAndConfiguration:
    """测试URL生成和配置管理功能。"""

    @pytest.mark.parametrize(
        "region, expected_api_url, expected_wss_url",
        [
            (
                "cn2",
                "https://api.cn2.ilifesmart.com/app",
                "wss://api.cn2.ilifesmart.com:8443/wsapp/",
            ),
            (
                "us",
                "https://api.us.ilifesmart.com/app",
                "wss://api.us.ilifesmart.com:8443/wsapp/",
            ),
            (
                # 欧洲区推送地址不带端口（云平台 PDF p117）
                "eur",
                "https://api.eur.ilifesmart.com/app",
                "wss://api.eur.ilifesmart.com/wsapp/",
            ),
            (
                "AUTO",
                "https://api.ilifesmart.com/app",
                "wss://api.ilifesmart.com:8443/wsapp/",
            ),
            (
                "",
                "https://api.ilifesmart.com/app",
                "wss://api.ilifesmart.com:8443/wsapp/",
            ),
            (
                None,
                "https://api.ilifesmart.com/app",
                "wss://api.ilifesmart.com:8443/wsapp/",
            ),
        ],
        ids=[
            "ChinaRegion",
            "USRegion",
            "EuropeRegion",
            "AutoRegion",
            "EmptyRegion",
            "NullRegion",
        ],
    )
    def test_url_generation_for_different_regions(
        self, hass, region, expected_api_url, expected_wss_url
    ):
        """测试不同区域的API和WebSocket URL生成逻辑。"""
        client = LifeSmartOpenAPIClient(hass, region, "k", "t", "ut", "uid")

        assert (
            client._get_api_url() == expected_api_url
        ), f"区域{region}的API URL应该正确"
        assert (
            client.get_wss_url() == expected_wss_url
        ), f"区域{region}的WSS URL应该正确"

    def test_http_header_generation(self, client):
        """测试HTTP请求头的生成。"""
        headers = client._generate_header()
        expected_headers = {"Content-Type": "application/json"}

        assert headers == expected_headers, "HTTP请求头应该正确生成"

    def test_signature_generation(self, client):
        """测试MD5签名生成功能。"""
        test_data = (
            "method:TestMethod,time:1234567890,userid:testuser,"
            "usertoken:testtoken,appkey:testkey,apptoken:testtoken"
        )
        signature = client._get_signature(test_data)

        assert isinstance(signature, str), "签名应该是字符串类型"
        assert len(signature) == 32, "MD5签名应该是32位十六进制字符串"

        # 验证相同输入生成相同签名
        signature2 = client._get_signature(test_data)
        assert signature == signature2, "相同输入应该生成相同签名"


# ==================== 核心API调用测试类 ====================


class TestCoreAPICall:
    """测试核心API调用机制，包括签名生成和错误处理。"""

    @pytest.mark.asyncio
    async def test_async_call_api_with_parameters(self, client):
        """测试带参数的API调用和签名生成。"""
        with (
            patch.object(
                client, "_post_and_parse", return_value={"code": 0}
            ) as mock_post,
            patch(
                "custom_components.lifesmart_iot.core.client.openapi_client."
                "LifeSmartOpenAPIClient._get_signature"
            ) as mock_get_signature,
        ):
            mock_get_signature.return_value = "mocked_signature"

            # 测试带参数的API调用
            await client._async_call_api(
                "TestMethodWithParams", {"z_param": "val_z", "a_param": "val_a"}
            )

            mock_get_signature.assert_called_once()
            signature_raw_string = mock_get_signature.call_args.args[0]
            assert (
                "a_param:val_a,z_param:val_z" in signature_raw_string
            ), "签名字符串应包含按字母序排列的参数"

            sent_payload = mock_post.call_args.args[1]
            assert (
                sent_payload["system"]["sign"] == "mocked_signature"
            ), "发送的负载中应包含正确的签名"
            assert "params" in sent_payload, "带参数的请求应包含params字段"

    @pytest.mark.asyncio
    async def test_async_call_api_without_parameters(self, client):
        """测试无参数的API调用。"""
        with (
            patch.object(
                client, "_post_and_parse", return_value={"code": 0}
            ) as mock_post,
            patch(
                "custom_components.lifesmart_iot.core.client.openapi_client."
                "LifeSmartOpenAPIClient._get_signature"
            ) as mock_get_signature,
        ):
            mock_get_signature.return_value = "mocked_signature"

            await client._async_call_api("TestMethodNoParams")

            mock_get_signature.assert_called_once()
            signature_raw_string = mock_get_signature.call_args.args[0]
            assert (
                "a_param" not in signature_raw_string
            ), "无参数时签名字符串中不应包含参数"

            sent_payload = mock_post.call_args.args[1]
            assert "params" not in sent_payload, "无参数请求中不应包含params字段"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error_code, expected_exception",
        [
            (10004, LifeSmartAuthError),
            (10005, LifeSmartAuthError),
            (10006, LifeSmartAuthError),
            (-1, LifeSmartAPIError),
            (500, LifeSmartAPIError),
        ],
        ids=[
            "AuthError10004",
            "AuthError10005",
            "AuthError10006",
            "GeneralError",
            "ServerError",
        ],
    )
    async def test_async_call_api_error_handling(
        self, client, error_code, expected_exception
    ):
        """测试不同错误码的异常处理。"""
        with patch.object(
            client,
            "_post_and_parse",
            return_value={"code": error_code, "message": "error"},
        ):
            with pytest.raises(expected_exception):
                await client._async_call_api("AnyMethod")

    @pytest.mark.asyncio
    async def test_post_and_parse_network_failure(self, client):
        """测试网络请求失败的处理。"""
        with patch(
            "custom_components.lifesmart_iot.core.client.openapi_client."
            "LifeSmartOpenAPIClient._post_async",
            new_callable=AsyncMock,
        ) as mock_post:
            mock_post.side_effect = ClientError("Connection failed")

            with pytest.raises(LifeSmartAPIError, match="网络请求失败"):
                await client._post_and_parse("http://test.com", {}, {})

    @pytest.mark.asyncio
    async def test_post_and_parse_json_decode_failure(self, client):
        """测试JSON解析失败的处理。"""
        with patch(
            "custom_components.lifesmart_iot.core.client.openapi_client."
            "LifeSmartOpenAPIClient._post_async",
            new_callable=AsyncMock,
        ) as mock_post:
            mock_post.return_value = "invalid json response"

            with pytest.raises(LifeSmartAPIError, match="JSON解析失败"):
                await client._post_and_parse("http://test.com", {}, {})

    @pytest.mark.parametrize(
        "response, expected_code",
        [
            (None, -1),
            ({"message": "no code"}, -1),
            ({"code": "not_an_int"}, -1),
            ({"code": None}, -1),
            ({"code": 0}, 0),
            ({"code": "123"}, 123),
        ],
        ids=[
            "NullResponse",
            "MissingCode",
            "InvalidCode",
            "NullCode",
            "ValidZero",
            "ValidString",
        ],
    )
    def test_get_code_from_response_edge_cases(self, client, response, expected_code):
        """测试响应码提取的各种边界情况。"""
        result = client._get_code_from_response(response, "test_method")
        assert result == expected_code, f"响应 {response} 应该返回 {expected_code}"


# ==================== 认证和WebSocket测试类 ====================


class TestAuthenticationFlow:
    """测试认证流程，包括登录和令牌刷新。"""

    @pytest.mark.asyncio
    async def test_login_async_successful_flow(self, client):
        """测试完整的登录认证成功流程。"""
        # 模拟两步认证响应
        step1_response = {
            "code": "success",
            "token": "temp_token",
            "userid": "new_user_id",
            "rgn": "cn1",
        }
        step2_response = {
            "code": "success",
            "usertoken": "new_user_token",
            "rgn": "cn1",
            "userid": "new_user_id",
        }

        with patch.object(client, "_post_and_parse") as mock_post:
            mock_post.side_effect = [step1_response, step2_response]

            result = await client.login_async()

            assert client._usertoken == "new_user_token", "客户端应更新为新的用户令牌"
            assert client._region == "cn1", "客户端应更新为新的区域"
            assert client._userid == "new_user_id", "客户端应更新为新的用户ID"
            assert result["usertoken"] == "new_user_token", "返回结果应包含新的用户令牌"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "userid, apppassword, expected_error",
        [
            (None, "valid_pass", "用户名或应用密码无效，无法登录。"),
            ("", "valid_pass", "用户名或应用密码无效，无法登录。"),
            ("valid_user", None, "用户名或应用密码无效，无法登录。"),
            ("valid_user", "", "用户名或应用密码无效，无法登录。"),
        ],
        ids=["NullUserid", "EmptyUserid", "NullPassword", "EmptyPassword"],
    )
    async def test_login_async_invalid_credentials(
        self, client, userid, apppassword, expected_error
    ):
        """测试无效凭据时的登录失败。"""
        original_userid = client._userid
        original_apppassword = client._apppassword

        try:
            client._userid = userid
            client._apppassword = apppassword

            with pytest.raises(LifeSmartAuthError, match=expected_error):
                await client.login_async()
        finally:
            # 恢复原始值
            client._userid = original_userid
            client._apppassword = original_apppassword

    @pytest.mark.asyncio
    async def test_refresh_token_successful_flow(self, client):
        """测试令牌刷新成功流程。"""
        mock_response = {"code": 0, "usertoken": "refreshed_token"}

        with patch.object(client, "_post_and_parse") as mock_post:
            mock_post.return_value = mock_response

            result = await client.async_refresh_token()

            assert client._usertoken == "refreshed_token", "客户端令牌应该被刷新"
            assert (
                result["usertoken"] == "refreshed_token"
            ), "返回结果应包含刷新后的令牌"

    @pytest.mark.asyncio
    async def test_refresh_token_failure(self, client):
        """测试令牌刷新失败的处理。"""
        with patch.object(client, "_post_and_parse") as mock_post:
            mock_post.side_effect = LifeSmartAuthError("刷新失败")

            with pytest.raises(LifeSmartAuthError):
                await client.async_refresh_token()


class TestWebSocketManagement:
    """测试WebSocket连接管理功能。"""

    def test_generate_wss_auth_message(self, client):
        """测试WebSocket认证消息的生成。"""
        client._usertoken = "test_wss_token"
        auth_str = client.generate_wss_auth()
        auth_data = json.loads(auth_str)

        assert "system" in auth_data, "WebSocket认证数据应包含system字段"
        assert "sign" in auth_data["system"], "system字段应包含签名"
        assert "userid" in auth_data["system"], "system字段应包含用户ID"
        assert auth_data["method"] == "WbAuth", "认证方法应该是WbAuth"

    @pytest.mark.parametrize(
        "region, expected_wss_url",
        [
            ("cn2", "wss://api.cn2.ilifesmart.com:8443/wsapp/"),
            ("us", "wss://api.us.ilifesmart.com:8443/wsapp/"),
            ("AUTO", "wss://api.ilifesmart.com:8443/wsapp/"),
            (None, "wss://api.ilifesmart.com:8443/wsapp/"),
        ],
        ids=["ChinaRegion", "USRegion", "AutoRegion", "NullRegion"],
    )
    def test_wss_url_generation_for_regions(self, hass, region, expected_wss_url):
        """测试不同区域的WebSocket URL生成。"""
        client = LifeSmartOpenAPIClient(hass, region, "k", "t", "ut", "uid")
        wss_url = client.get_wss_url()

        assert wss_url == expected_wss_url, f"区域{region}的WebSocket URL应该正确"


# ==================== API包装方法测试类 ====================


class TestAPIWrapperMethods:
    """测试所有公共API包装方法的功能。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method_name, api_method, args, expected_params, api_path",
        [
            ("get_agt_list_async", "AgtGetList", (), None, "/api"),
            ("get_agt_details_async", "AgtGet", ("hub1",), {"agt": "hub1"}, "/api"),
            ("async_get_all_devices", "EpGetAll", (), None, "/api"),
            ("get_scene_list_async", "SceneGet", ("hub1",), {"agt": "hub1"}, "/api"),
            ("get_room_list_async", "RoomGet", ("hub1",), {"agt": "hub1"}, "/api"),
            (
                "get_epget_async",
                "EpGet",
                ("hub1", "dev1"),
                {"agt": "hub1", "me": "dev1"},
                "/api",
            ),
            (
                "get_ir_remote_list_async",
                "GetRemoteList",
                ("hub1",),
                {"agt": "hub1"},
                "/irapi",
            ),
            (
                "async_send_ir_key",
                "SendKeys",
                ("hub1", "me1", "cat1", "brand1", "key1", "ai1"),
                {
                    "agt": "hub1",
                    "me": "me1",
                    "category": "cat1",
                    "brand": "brand1",
                    # keys 须为 JSON 列表字符串（超级碗 PDF p20-21）
                    "keys": '["key1"]',
                    "ai": "ai1",
                },
                "/irapi",
            ),
        ],
        ids=[
            "GetAgtList",
            "GetAgtDetails",
            "GetAllDevices",
            "GetSceneList",
            "GetRoomList",
            "GetEpDetails",
            "GetIRRemoteList",
            "SendIRKey",
        ],
    )
    async def test_api_wrapper_methods(
        self,
        mock_async_call_api,
        client,
        method_name,
        api_method,
        args,
        expected_params,
        api_path,
    ):
        """测试所有API包装方法是否正确调用_async_call_api。"""
        method = getattr(client, method_name)
        mock_async_call_api.return_value = {"code": 0, "message": [{"data": "test"}]}

        await method(*args)

        if expected_params is None:
            mock_async_call_api.assert_called_with(api_method, api_path=api_path)
        else:
            mock_async_call_api.assert_called_with(
                api_method, expected_params, api_path=api_path
            )

    @pytest.mark.asyncio
    async def test_set_single_ep_async_direct(self, mock_async_call_api, client):
        """测试单个端点设置方法的直接调用。"""
        await client.set_single_ep_async("agt1", "me1", "L1", "0x81", 1)

        expected_params = {
            "agt": "agt1",
            "me": "me1",
            "idx": "L1",
            "type": "0x81",
            "val": 1,
        }
        mock_async_call_api.assert_called_once_with(
            "EpSet", expected_params, api_path="/api"
        )

    @pytest.mark.asyncio
    async def test_set_single_ep_async_non_volatile_adds_camel_case_param(
        self, mock_async_call_api, client
    ):
        """p16：nonVolatile=1 让 P5/P6 配置掉电保存，参数名为 camelCase。"""
        await client.set_single_ep_async(
            "agt1", "me1", "P5", 129, 12, non_volatile=True
        )

        expected_params = {
            "agt": "agt1",
            "me": "me1",
            "idx": "P5",
            "type": 129,
            "val": 12,
            "nonVolatile": 1,
        }
        mock_async_call_api.assert_called_once_with(
            "EpSet", expected_params, api_path="/api"
        )

    @pytest.mark.asyncio
    async def test_set_single_ep_async_defaults_to_no_non_volatile_param(
        self, mock_async_call_api, client
    ):
        """默认 non_volatile=False 时 EpSet 参数不含 nonVolatile。"""
        await client.set_single_ep_async("agt1", "me1", "P5", 129, 12)
        await client.set_single_ep_async(
            "agt1", "me1", "P5", 129, 12, non_volatile=False
        )

        for call in mock_async_call_api.call_args_list:
            assert "nonVolatile" not in call.args[1]

    @pytest.mark.asyncio
    async def test_async_send_single_command_forwards_non_volatile(
        self, mock_async_call_api, client
    ):
        """基类入口只在 non_volatile=True 时把 nonVolatile=1 带到 EpSet。"""
        await client.async_send_single_command(
            "agt1", "me1", "P6", 129, 60, non_volatile=True
        )
        await client.async_send_single_command("agt1", "me1", "P6", 129, 60)

        with_flag, without_flag = mock_async_call_api.call_args_list
        assert with_flag.args[0] == "EpSet"
        assert with_flag.args[1]["nonVolatile"] == 1
        assert without_flag.args[0] == "EpSet"
        assert "nonVolatile" not in without_flag.args[1]

    @pytest.mark.asyncio
    async def test_set_multi_eps_async_json_serialization(
        self, mock_async_call_api, client
    ):
        """每项带 agt、me，params 只有 JSON 字符串 args（云平台 PDF p43-44）。"""
        io_list = [{"idx": "L1", "val": 1}, {"idx": "L2", "val": 0}]

        await client.set_multi_eps_async("agt1", "me1", io_list)

        mock_async_call_api.assert_called_once()
        assert mock_async_call_api.call_args.args[0] == "EpsSet"
        assert mock_async_call_api.call_args.kwargs == {"api_path": "/api"}
        params = mock_async_call_api.call_args.args[1]
        assert set(params) == {"args"}
        assert json.loads(params["args"]) == [
            {"agt": "agt1", "me": "me1", "idx": "L1", "val": 1},
            {"agt": "agt1", "me": "me1", "idx": "L2", "val": 0},
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "response_message, expected_result",
        [
            ([], []),
            (None, []),
            ([{"data": "valid"}], [{"data": "valid"}]),
            ("not_a_list", []),
        ],
        ids=["EmptyList", "NullMessage", "ValidList", "InvalidType"],
    )
    async def test_list_methods_response_handling(
        self, mock_async_call_api, client, response_message, expected_result
    ):
        """测试返回列表的方法对各种响应的处理。"""
        mock_async_call_api.return_value = {"code": 0, "message": response_message}

        result = await client.get_agt_list_async()
        assert (
            result == expected_result
        ), f"响应 {response_message} 应该返回 {expected_result}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "response_message, expected_result",
        [
            ({}, {}),
            (None, {}),
            ({"valid": "data"}, {"valid": "data"}),
            ("not_a_dict", {}),
            ([], {}),
        ],
        ids=["EmptyDict", "NullMessage", "ValidDict", "InvalidString", "InvalidList"],
    )
    async def test_dict_methods_response_handling(
        self, mock_async_call_api, client, response_message, expected_result
    ):
        """测试返回字典的方法对各种响应的处理。"""
        mock_async_call_api.return_value = {"code": 0, "message": response_message}

        result = await client.get_agt_details_async("hub1")
        assert (
            result == expected_result
        ), f"响应 {response_message} 应该返回 {expected_result}"

    @pytest.mark.asyncio
    async def test_get_epget_async_list_response_handling(
        self, mock_async_call_api, client
    ):
        """测试EpGet方法的特殊列表响应处理逻辑。"""
        # EpGet返回的是列表，但我们取第一个元素
        mock_async_call_api.return_value = {"code": 0, "message": [{"devices": "data"}]}
        result = await client.get_epget_async("hub1", "dev1")
        assert result == {"devices": "data"}, "应该返回列表中的第一个元素"

        # 测试空列表的情况
        mock_async_call_api.return_value = {"code": 0, "message": []}
        result = await client.get_epget_async("hub1", "dev1")
        assert result == {}, "空列表应该返回空字典"

    @pytest.mark.asyncio
    async def test_async_set_scene_method(self, mock_async_call_api, client):
        """按 ID 触发场景：只调一次 SceneSet，不查场景列表（云平台 PDF p47-48）。"""
        result = await client._async_set_scene("test_agt", "scene_003")

        assert result == 0, "场景触发成功应该返回0"
        mock_async_call_api.assert_awaited_once_with(
            "SceneSet", {"agt": "test_agt", "id": "scene_003"}, api_path="/api"
        )

    @pytest.mark.asyncio
    async def test_async_get_scene_id(self, mock_async_call_api, client):
        """按名称从 SceneGet 结果查出 ID（云平台 PDF p45-46）。"""
        mock_async_call_api.return_value = {
            "code": 0,
            "message": [
                {"id": "scene_001", "name": "morning_scene"},
                {"id": "scene_002", "name": "evening_scene"},
                {"id": "scene_003", "name": "test_scene"},
            ],
        }

        assert await client.async_get_scene_id("test_agt", "test_scene") == "scene_003"
        mock_async_call_api.assert_awaited_once_with(
            "SceneGet", {"agt": "test_agt"}, api_path="/api"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("name", "translation_key", "placeholders"),
        [
            ("nonexistent", "scene_not_found", {"name": "nonexistent"}),
            ("Home", "scene_name_ambiguous", {"name": "Home", "ids": "s1, s2"}),
        ],
    )
    async def test_async_get_scene_id_unresolvable(
        self, mock_async_call_api, client, name, translation_key, placeholders
    ):
        """名称不存在或重名时报错，且不触发场景。"""
        mock_async_call_api.return_value = {
            "code": 0,
            "message": [{"id": "s2", "name": "Home"}, {"id": "s1", "name": "Home"}],
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await client.async_get_scene_id("test_agt", name)

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == translation_key
        assert exc_info.value.translation_placeholders == placeholders
        assert [c.args[0] for c in mock_async_call_api.await_args_list] == ["SceneGet"]


# ==================== 请求体与签名原始串（对照官方 PDF 范例） ====================


class TestOfficialRequestShapes:
    """最终请求体与签名原始串对照官方 PDF 范例。

    只替换 HTTP 收发与时间；签名由真实的 _get_signature 计算，
    期望值取自范例签名串（规则见云平台 PDF p16-17）。
    """

    _TICK = 1447640772
    _SUFFIX = (
        ",time:1447640772,userid:1111111,usertoken:USERTOKEN_XXXXXXXX"
        ",appkey:APPKEY_XXXXXXXX,apptoken:APPTOKEN_XXXXXXXX"
    )

    @pytest.fixture
    def sent(self, hass):
        """返回 (客户端, 已发请求列表)，请求为 (url, 解析后的请求体)。"""
        client = LifeSmartOpenAPIClient(
            hass,
            "AUTO",
            "APPKEY_XXXXXXXX",
            "APPTOKEN_XXXXXXXX",
            "USERTOKEN_XXXXXXXX",
            "1111111",
        )
        requests = []

        async def fake_post(url, data, headers):
            requests.append((url, json.loads(data)))
            return '{"id": 191, "code": 0, "message": "success"}'

        with (
            patch.object(client, "_post_async", side_effect=fake_post),
            patch(
                "custom_components.lifesmart_iot.core.client.openapi_client.time.time",
                return_value=self._TICK,
            ),
        ):
            yield client, requests

    def _assert_request(self, requests, url, method, params, signed_params):
        """断言唯一一次请求的地址、请求体，以及签名串为 method+参数+公共后缀。"""
        [(actual_url, body)] = requests
        sdata = f"method:{method},{signed_params}{self._SUFFIX}"
        assert actual_url == url
        assert body == {
            "id": self._TICK,
            "method": method,
            "system": {
                "ver": "1.0",
                "lang": "en",
                "userid": "1111111",
                "appkey": "APPKEY_XXXXXXXX",
                "time": self._TICK,
                "sign": hashlib.md5(sdata.encode()).hexdigest(),
            },
            "params": params,
        }

    @pytest.mark.asyncio
    async def test_eps_set(self, sent):
        """EpsSet（云平台 PDF p43-44）：每项带 agt、me，params 顶层只有 args。"""
        client, requests = sent

        result = await client.async_send_multi_command(
            "_-EAAABuADoYRzUyOTc2Mg",
            "0011",
            [
                {"idx": "RGBW", "type": 255, "val": 65535},
                {"idx": "DYN", "type": 128, "val": 0},
            ],
        )

        assert result == 0
        args = (
            '[{"agt":"_-EAAABuADoYRzUyOTc2Mg","me":"0011",'
            '"idx":"RGBW","type":255,"val":65535},'
            '{"agt":"_-EAAABuADoYRzUyOTc2Mg","me":"0011",'
            '"idx":"DYN","type":128,"val":0}]'
        )
        self._assert_request(
            requests,
            "https://api.ilifesmart.com/app/api.EpsSet",
            "EpsSet",
            {"args": args},
            f"args:{args}",
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("remote", "signed_remote"),
        [
            ({"idx": "005.irxs"}, "brand:tcl,category:tv,idx:005.irxs,"),
            (
                {"ai": "AI_IR_2713_1477029095"},
                "ai:AI_IR_2713_1477029095,brand:tcl,category:tv,",
            ),
        ],
        ids=["idx", "ai"],
    )
    @pytest.mark.parametrize(
        "keys",
        [["POWER", "1", "2", "3"], '["POWER","1","2","3"]'],
        ids=["list", "json_string"],
    )
    async def test_send_keys(self, sent, keys, remote, signed_remote):
        """SendKeys（超级碗 PDF p20-22）：keys 为 JSON 字符串并参加签名。"""
        client, requests = sent

        result = await client.async_send_ir_key(
            "_3MAAG1nYTAwMDA", "2718", "tv", "tcl", keys, **remote
        )

        assert result == 0
        self._assert_request(
            requests,
            "https://api.ilifesmart.com/app/irapi.SendKeys",
            "SendKeys",
            {
                "agt": "_3MAAG1nYTAwMDA",
                "me": "2718",
                "category": "tv",
                "brand": "tcl",
                "keys": '["POWER","1","2","3"]',
                **remote,
            },
            f'agt:_3MAAG1nYTAwMDA,{signed_remote}keys:["POWER","1","2","3"],me:2718',
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("remote", "signed_remote"),
        [
            ({"idx": "33.irxs"}, "brand:aux,category:ac,idx:33.irxs,"),
            (
                {"ai": "AI_IR_2713_1477029095"},
                "ai:AI_IR_2713_1477029095,brand:aux,category:ac,",
            ),
        ],
        ids=["idx", "ai"],
    )
    async def test_send_ac_keys(self, sent, remote, signed_remote):
        """SendACKeys（超级碗 PDF p23-26）范例的请求体与签名串。"""
        client, requests = sent
        params = {
            "agt": "_3MAAG1nYTAwMDA",
            "me": "2718",
            "category": "ac",
            "brand": "aux",
            **remote,
            "key": "power",
            "power": 1,
            "mode": 1,
            "temp": 25,
            "wind": 3,
            "swing": 0,
        }

        result = await client.async_ir_control("2718", dict(params))

        assert result == 0
        self._assert_request(
            requests,
            "https://api.ilifesmart.com/app/irapi.SendACKeys",
            "SendACKeys",
            params,
            f"agt:_3MAAG1nYTAwMDA,{signed_remote}key:power,me:2718,"
            "mode:1,power:1,swing:0,temp:25,wind:3",
        )

    @pytest.mark.asyncio
    async def test_get_remote_feature(self, sent):
        """GetRemoteFeature（超级碗 PDF p42-44）范例：签名用真实的用户身份。"""
        client, requests = sent

        await client.get_ir_remote_feature_async("ac", "DaiKin", idx="10502")

        self._assert_request(
            requests,
            "https://api.ilifesmart.com/app/irapi.GetRemoteFeature",
            "GetRemoteFeature",
            {"category": "ac", "brand": "DaiKin", "idx": "10502"},
            "brand:DaiKin,category:ac,idx:10502",
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("keys", "expected"),
        [
            ("POWER", '["POWER"]'),
            ("1", '["1"]'),
            ('["POWER", "VOL_UP"]', '["POWER", "VOL_UP"]'),
        ],
        ids=["bare_key", "bare_digit_key", "json_string_kept"],
    )
    async def test_send_keys_accepts_existing_string_forms(self, sent, keys, expected):
        """老写法：JSON 字符串原样发送，单个按键名包成列表。"""
        client, requests = sent

        await client.async_send_ir_key("agt", "me", "tv", "tcl", keys, idx="1.irxs")

        assert requests[0][1]["params"]["keys"] == expected

    @pytest.mark.asyncio
    async def test_scene_set(self, sent):
        """SceneSet（云平台 PDF p47-48）：只带 agt 与场景 id。

        p48 的签名范例把 method 印成 SceneGet，与同页请求体的 SceneSet 不符；
        按 p16-17 的签名规则取请求体中的 method。
        """
        client, requests = sent

        assert await client.async_set_scene("AGT_XXXXXXXX", "aaaaaaaa") == 0

        self._assert_request(
            requests,
            "https://api.ilifesmart.com/app/api.SceneSet",
            "SceneSet",
            {"agt": "AGT_XXXXXXXX", "id": "aaaaaaaa"},
            "agt:AGT_XXXXXXXX,id:aaaaaaaa",
        )


# ==================== 设备控制辅助方法测试类 ====================


class TestDeviceControlHelpers:
    """测试设备控制的底层 Gen2-native 分发功能。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "args, expected_set_args",
        [
            (("agt", "me", "idx", CMD_TYPE_ON, 1), ("agt", "me", "idx", CMD_TYPE_ON, 1)),
            (("agt", "me", "idx", CMD_TYPE_OFF, 0), ("agt", "me", "idx", CMD_TYPE_OFF, 0)),
            (("agt", "me", "idx", CMD_TYPE_PRESS, 6), ("agt", "me", "idx", CMD_TYPE_PRESS, 6)),
            (("agt", "me", "idx", CMD_TYPE_PRESS, 1), ("agt", "me", "idx", CMD_TYPE_PRESS, 1)),
        ],
        ids=["TurnOnNative", "TurnOffNative", "LongPressNative", "ShortPressNative"],
    )
    async def test_basic_single_command_dispatch(
        self, client, args, expected_set_args
    ):
        """测试基础单 IO 命令分发；不恢复 generic helper。"""
        with patch.object(client, "set_single_ep_async") as mock_set:
            await client.async_send_single_command(*args)
            mock_set.assert_called_with(*expected_set_args)


class TestCoverControlHelpers:
    """测试窗帘控制辅助方法的功能。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method_name, device_type, expected_calls",
        [
            # 定位窗帘 - GARAGE_DOOR类型
            (
                "open_cover_async",
                "SL_ETDOOR",
                [("P3", CMD_TYPE_SET_VAL, 100)],
            ),
            (
                "close_cover_async",
                "SL_ETDOOR",
                [("P3", CMD_TYPE_SET_VAL, 0)],
            ),
            (
                "stop_cover_async",
                "SL_ETDOOR",
                [("P3", CMD_TYPE_SET_CONFIG, CMD_TYPE_OFF)],
            ),
            # 定位窗帘 - DOOYA类型
            ("open_cover_async", "SL_DOOYA", [("P2", CMD_TYPE_SET_VAL, 100)]),
            ("close_cover_async", "SL_DOOYA", [("P2", CMD_TYPE_SET_VAL, 0)]),
            (
                "stop_cover_async",
                "SL_DOOYA",
                [("P2", CMD_TYPE_SET_CONFIG, CMD_TYPE_OFF)],
            ),
            # 非定位窗帘
            ("open_cover_async", "SL_SW_WIN", [("OP", CMD_TYPE_ON, 1)]),
            ("close_cover_async", "SL_SW_WIN", [("CL", CMD_TYPE_ON, 1)]),
            ("stop_cover_async", "SL_SW_WIN", [("ST", CMD_TYPE_ON, 1)]),
        ],
        ids=[
            "GarageDoorOpen",
            "GarageDoorClose",
            "GarageDoorStop",
            "DooyaOpen",
            "DooyaClose",
            "DooyaStop",
            "NonPositionalOpen",
            "NonPositionalClose",
            "NonPositionalStop",
        ],
    )
    async def test_cover_control_methods(
        self, client, method_name, device_type, expected_calls
    ):
        """测试窗帘控制方法对不同设备类型的处理。"""
        # 创建设备对象
        test_device = {
            "agt": "agt",
            "me": "me",
            "devtype": device_type,
            "name": f"Test {device_type}",
            "data": {"P1": {"type": CMD_TYPE_ON, "val": 0}},
            "stat": 1,
        }

        with patch.object(client, "set_single_ep_async") as mock_set:
            method = getattr(client, method_name)
            await method("agt", "me", test_device)

            for expected_idx, expected_cmd, expected_val in expected_calls:
                mock_set.assert_called_with(
                    "agt", "me", expected_idx, expected_cmd, expected_val
                )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "device_type, position, should_call, expected_args",
        [
            ("SL_DOOYA", 50, True, ("P2", CMD_TYPE_SET_VAL, 50)),
            ("SL_ETDOOR", 80, True, ("P3", CMD_TYPE_SET_VAL, 80)),
            ("SL_SW_WIN", 50, False, None),  # 非定位窗帘不支持位置设置
        ],
        ids=["DooyaPosition", "GarageDoorPosition", "NonPositionalUnsupported"],
    )
    async def test_set_cover_position_method(
        self, client, device_type, position, should_call, expected_args
    ):
        """测试窗帘位置设置方法。"""
        # 创建设备对象
        test_device = {
            "agt": "agt",
            "me": "me",
            "devtype": device_type,
            "name": f"Test {device_type}",
            "data": {"P1": {"type": CMD_TYPE_ON, "val": 0}},
            "stat": 1,
        }

        with patch.object(client, "set_single_ep_async", return_value=0) as mock_set:
            await client.set_cover_position_async("agt", "me", position, test_device)

            if should_call:
                mock_set.assert_called_with("agt", "me", *expected_args)
            else:
                mock_set.assert_not_called()


class TestClimateControlHelpers:
    """测试气候设备控制辅助方法的功能。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "device_type, hvac_mode, current_val, expected_calls_count",
        [
            ("SL_FCU", HVACMode.OFF, 0, 1),  # 关闭只调用一次
            ("V_AIR_P", HVACMode.HEAT, 0, 2),  # 开启和设置模式
            ("SL_CP_AIR", HVACMode.COOL, 0b1010101010101010, 2),  # 位运算模式
        ],
        ids=["TurnOff", "SimpleMode", "BitwiseMode"],
    )
    async def test_climate_hvac_mode_control(
        self, client, device_type, hvac_mode, current_val, expected_calls_count
    ):
        """测试HVAC模式控制方法。"""
        # 使用工厂函数获取正确的设备数据
        from ..utils.typed_factories import create_gen2_devices
        from ..utils.helpers import find_test_device_by_type

        if device_type == "SL_CP_AIR":
            climate_devices = create_gen2_devices(["SL_CP_AIR"])
            test_device = find_test_device_by_type(climate_devices, "SL_CP_AIR")
            assert (
                test_device is not None
            ), f"工厂函数中必须提供{device_type} Gen2气候设备"
        elif device_type == "V_AIR_P":
            climate_devices = create_gen2_devices(["V_AIR_P"])
            test_device = find_test_device_by_type(climate_devices, "V_AIR_P")
            assert (
                test_device is not None
            ), f"工厂函数中必须提供{device_type} Gen2气候设备"
        else:
            # 对于any_type，创建基础设备对象
            test_device = {
                "agt": "agt",
                "me": "me",
                "devtype": device_type,
                "name": f"Test {device_type}",
                "data": {"P1": {"type": CMD_TYPE_ON, "val": 0}},
                "stat": 1,
            }

        with patch.object(client, "set_single_ep_async") as mock_set:
            await client.async_set_climate_hvac_mode(
                "agt", "me", test_device, hvac_mode, current_val
            )
            assert (
                mock_set.call_count == expected_calls_count
            ), f"应该调用{expected_calls_count}次"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "device_type, temperature, expected_conversion",
        [
            (
                "V_AIR_P",
                25.5,
                ("tT", 136, 255),
            ),  # 使用映射配置的type=0x88 (136)
            (
                "SL_CP_DN",
                18.0,
                ("P3", 255, 180),
            ),  # 规格书第 55 页：type 保持当前值，数据里为 0xFF (255)
            (
                "SL_FCU",
                22.0,
                ("P8", CMD_TYPE_SET_TEMP_FCU, 220),
            ),  # 使用映射配置的type=0x89 (137)
            ("UNSUPPORTED", 20.0, None),
        ],
        ids=["DecimalTemp", "RawTemp", "FCUTemp", "UnsupportedDevice"],
    )
    async def test_climate_temperature_control(
        self, client, device_type, temperature, expected_conversion
    ):
        """测试温度控制方法。"""
        # 创建设备对象
        test_device = {
            "agt": "agt",
            "me": "me",
            "devtype": device_type,
            "name": f"Test {device_type}",
            "data": {"P1": {"type": CMD_TYPE_ON, "val": 0}},
            "stat": 1,
        }

        # 为特定设备类型添加所需的IO口
        if device_type == "SL_CP_DN":
            test_device["data"]["P3"] = {
                "type": 0xFF,  # 255
                "val": 0,
            }  # 温度控制端口
        elif device_type == "SL_FCU":
            test_device["data"]["P8"] = {
                "type": 0x89,  # 137
                "val": 0,
            }  # 温度控制端口
        elif device_type == "V_AIR_P":
            test_device["data"]["tT"] = {
                "type": CMD_TYPE_SET_TEMP_DECIMAL,
                "val": 0,
            }  # 温度控制端口

        with patch.object(client, "set_single_ep_async", return_value=0) as mock_set:
            if expected_conversion is None:
                with pytest.raises(HomeAssistantError):
                    await client.async_set_climate_temperature(
                        "agt", "me", test_device, temperature
                    )
                mock_set.assert_not_called()
            else:
                await client.async_set_climate_temperature(
                    "agt", "me", test_device, temperature
                )
                mock_set.assert_called_with("agt", "me", *expected_conversion)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "device_type, fan_mode, current_val, expected_conversion",
        [
            (
                "V_AIR_P",
                FAN_LOW,
                0,
                ("F", 206, 15),
            ),  # 使用映射配置 type=0xCE (206)
            (
                "SL_TR_ACIPM",
                FAN_MEDIUM,
                0,
                ("P2", 0x90, 2),
            ),  # 规格书第 55 页：type 保持当前值，数据里为 0x90
            (
                "SL_NATURE",
                FAN_HIGH,
                0,
                ("P9", 206, 75),
            ),  # 使用映射配置 type=0xCE (206)
            (
                "SL_FCU",
                FAN_AUTO,
                0,
                ("P9", 207, 101),
            ),  # 使用映射配置 type=0xCF (207)
            ("UNSUPPORTED", FAN_LOW, 0, None),
        ],
        ids=[
            "V_AIR_P_Low",
            "TR_ACIPM_Medium",
            "Nature_High",
            "FCU_Auto",
            "UnsupportedDevice",
        ],
    )
    async def test_climate_fan_mode_control(
        self, client, device_type, fan_mode, current_val, expected_conversion
    ):
        """测试风扇模式控制方法。"""
        # 创建设备对象
        test_device = {
            "agt": "agt",
            "me": "me",
            "devtype": device_type,
            "name": f"Test {device_type}",
            "data": {"P1": {"type": CMD_TYPE_ON, "val": 0}},
            "stat": 1,
        }

        # 为特定设备类型添加所需的IO口
        if device_type == "SL_FCU":
            test_device["data"]["P9"] = {
                "type": 0xCF,  # 207
                "val": 0,
            }  # 风扇控制端口
        elif device_type == "SL_NATURE":
            test_device["data"]["P5"] = {
                "type": 1,
                "val": 3,
            }  # P5&0xFF==3 符合climate条件
            test_device["data"]["P9"] = {
                "type": 0xCE,  # 206
                "val": 0,
            }  # 风扇控制端口
        elif device_type == "V_AIR_P":
            test_device["data"]["F"] = {
                "type": 0xCE,  # 206
                "val": 0,
            }  # 风扇控制端口
        elif device_type == "SL_TR_ACIPM":
            test_device["data"]["P2"] = {
                "type": 0x90,  # 原CMD_TYPE_UNKNOWN_144
                "val": 0,
            }  # 风扇控制端口

        with patch.object(client, "set_single_ep_async", return_value=0) as mock_set:
            if expected_conversion is None:
                with pytest.raises(HomeAssistantError):
                    await client.async_set_climate_fan_mode(
                        "agt", "me", test_device, fan_mode, current_val
                    )
                mock_set.assert_not_called()
            else:
                await client.async_set_climate_fan_mode(
                    "agt", "me", test_device, fan_mode, current_val
                )
                mock_set.assert_called_with("agt", "me", *expected_conversion)


# ==================== 错误处理和边界条件测试类 ====================


class TestErrorHandlingAndEdgeCases:
    """测试错误处理和各种边界条件。"""

    @pytest.mark.asyncio
    async def test_unsupported_device_type_handling(self, client, caplog):
        """测试不支持的设备类型处理。"""
        with patch.object(client, "set_single_ep_async") as mock_set:
            # 测试窗帘控制
            unsupported_device = {
                "agt": "agt",
                "me": "me",
                "devtype": "UNSUPPORTED_TYPE",
                "name": "Unsupported Device",
                "data": {},
                "stat": 1,
            }
            result = await client.open_cover_async("agt", "me", unsupported_device)
            assert result == -1, "不支持的设备类型应该返回-1"
            mock_set.assert_not_called()
            assert "UNSUPPORTED_TYPE" in caplog.text, "应该记录不支持的设备类型"

            caplog.clear()
            mock_set.reset_mock()

            # 测试风扇模式控制
            with pytest.raises(HomeAssistantError):
                await client.async_set_climate_fan_mode(
                    "agt", "me", unsupported_device, FAN_LOW
                )
            mock_set.assert_not_called()

    @pytest.mark.asyncio
    async def test_malformed_api_responses(self, mock_async_call_api, client):
        """测试格式错误的API响应处理。"""
        # 测试非预期格式的响应
        test_cases = [
            {"code": 0, "message": "not_expected_format"},
            {"code": 0},  # 缺少message字段
            {"message": []},  # 缺少code字段
        ]

        for bad_response in test_cases:
            mock_async_call_api.return_value = bad_response

            # 测试列表方法
            result = await client.get_agt_list_async()
            assert result == [], f"格式错误的响应 {bad_response} 应该返回空列表"

            # 测试字典方法
            result = await client.get_agt_details_async("hub1")
            assert result == {}, f"格式错误的响应 {bad_response} 应该返回空字典"


# ==================== 兼容性和集成测试类 ====================


class TestCompatibilityAndIntegration:
    """测试与Home Assistant和其他组件的兼容性。"""

    @pytest.mark.asyncio
    async def test_home_assistant_session_integration(self, client):
        """测试与Home Assistant HTTP会话的集成。"""
        with patch(
            "custom_components.lifesmart_iot.core.client.openapi_client."
            "async_get_clientsession"
        ) as mock_get_session:
            mock_session = AsyncMock()
            mock_get_session.return_value = mock_session

            # 直接模拟 _post_async 方法以避免复杂的 aiohttp 模拟
            with patch.object(
                client, "_post_async", return_value='{"code": 0}'
            ) as mock_post:
                result = await client._post_and_parse(
                    "http://test.com",
                    {"test": "data"},
                    {"Content-Type": "application/json"},
                )

                assert result == {"code": 0}, "应该正确解析JSON响应"
                mock_post.assert_called_once()

    def test_static_utility_methods(self, client):
        """测试静态工具方法的功能。"""
        # 测试签名生成
        test_string = "test_signature_data"
        signature1 = client._get_signature(test_string)
        signature2 = client._get_signature(test_string)
        assert signature1 == signature2, "相同输入应该生成相同签名"
        assert len(signature1) == 32, "MD5签名应该是32位"

        # 测试HTTP头生成
        headers = client._generate_header()
        assert (
            headers["Content-Type"] == "application/json"
        ), "应该设置正确的Content-Type"


# ==================== SuperBowl API 测试类 ====================


class TestSuperBowlAPIMethods:
    """测试 SuperBowl API 的各种查询方法。"""

    @pytest.mark.asyncio
    async def test_get_ir_categories_async(self, mock_async_call_api, client):
        """测试获取红外分类 API。"""
        assert not hasattr(client, "get_ir_gen2_keys_async")

        # 设置预期响应
        mock_async_call_api.return_value = {
            "code": 0,
            "message": ["tv", "ac", "stb", "dvd"],
        }

        result = await client.get_ir_categories_async()

        # 验证调用参数
        mock_async_call_api.assert_called_once_with("GetCategory", api_path="/irapi")

        # 验证返回结果
        assert result == ["tv", "ac", "stb", "dvd"], "应该返回分类列表"

    @pytest.mark.asyncio
    async def test_get_ir_brands_async(self, mock_async_call_api, client):
        """测试获取指定分类的品牌列表 API。"""
        # 设置预期响应
        mock_async_call_api.return_value = {
            "code": 0,
            "message": {"data": {"samsung": 1, "lg": 2, "sony": 3}},
        }

        result = await client.get_ir_brands_async("tv")

        # 验证调用参数
        mock_async_call_api.assert_called_once_with(
            "GetBrands", {"category": "tv"}, api_path="/irapi"
        )

        # 验证返回结果
        expected_brands = {"samsung": 1, "lg": 2, "sony": 3}
        assert result == expected_brands, "应该返回品牌字典"

    @pytest.mark.asyncio
    async def test_get_ir_codes_async_with_keys(self, mock_async_call_api, client):
        """测试获取红外码 API（带按键参数）。"""
        # 设置预期响应
        mock_async_call_api.return_value = {
            "code": 0,
            "message": {
                "power": {"param": {"data": "ABC123", "type": 1}},
                "volume_up": {"param": {"data": "DEF456", "type": 1}},
            },
        }

        result = await client.get_ir_codes_async(
            "tv", "samsung", "1", ["power", "volume_up"]
        )

        # 验证调用参数
        expected_params = {
            "category": "tv",
            "brand": "samsung",
            "idx": "1",
            "keys": json.dumps(["power", "volume_up"]),
        }
        mock_async_call_api.assert_called_once_with(
            "GetCodes", expected_params, api_path="/irapi"
        )

        # 验证返回结果
        expected_codes = {
            "power": {"param": {"data": "ABC123", "type": 1}},
            "volume_up": {"param": {"data": "DEF456", "type": 1}},
        }
        assert result == expected_codes, "应该返回红外码字典"

    @pytest.mark.asyncio
    async def test_get_ir_ac_codes_async_default_params(
        self, mock_async_call_api, client
    ):
        """测试获取空调红外码 API（使用默认参数）。"""
        # 设置预期响应
        mock_async_call_api.return_value = {
            "code": 0,
            "message": [{"param": {"data": "AABBCC", "type": 1}}],
        }

        await client.get_ir_ac_codes_async("ac", "daikin", "1")

        # 验证调用参数 - 应该使用默认值
        expected_params = {
            "category": "ac",
            "brand": "daikin",
            "idx": "1",
            "key": "power",
            "power": 1,
            "mode": 1,
            "temp": 25,
            "wind": 0,
            "swing": 0,
        }
        mock_async_call_api.assert_called_once_with(
            "GetACCodes", expected_params, api_path="/irapi"
        )


class TestInfraredControlLogic:
    """测试红外控制逻辑，包括 SendKeys 和 SendACKeys API 调用。"""

    @pytest.mark.asyncio
    async def test_async_ir_control_regular_device(self, mock_async_call_api, client):
        """测试普通设备的红外控制。"""
        # 设置 _send_ir_keys_api 的 mock
        with patch.object(client, "_send_ir_keys_api", return_value=0) as mock_send_ir:
            options = {
                "agt": "hub1",
                "me": "spot1",
                "category": "tv",
                "brand": "samsung",
                "keys": ["power", "volume_up"],
            }

            result = await client._async_ir_control("spot1", options)

            # 验证调用了普通红外 API
            mock_send_ir.assert_called_once_with(options)
            assert result == 0, "应该返回成功码"

    @pytest.mark.asyncio
    async def test_async_ir_control_ac_device(self, mock_async_call_api, client):
        """测试空调设备的红外控制。"""
        # 设置 _send_ac_keys_api 的 mock
        with patch.object(client, "_send_ac_keys_api", return_value=0) as mock_send_ac:
            options = {
                "agt": "hub1",
                "me": "spot1",
                "category": "ac",
                "brand": "daikin",
                "key": "power",
                "power": 1,
                "mode": 1,
                "temp": 26,
            }

            result = await client._async_ir_control("spot1", options)

            # 验证调用了空调红外 API
            mock_send_ac.assert_called_once_with(options)
            assert result == 0, "应该返回成功码"

    @pytest.mark.asyncio
    async def test_send_ir_keys_api_key_formatting(self, mock_async_call_api, client):
        """测试普通红外 API 的按键格式化逻辑。"""
        # 测试字符串按键
        options = {
            "agt": "hub1",
            "me": "spot1",
            "category": "tv",
            "brand": "samsung",
            "keys": "power",
        }

        await client._send_ir_keys_api(options)

        # 验证字符串被转换为 JSON 数组格式
        call_args = mock_async_call_api.call_args[0][1]
        assert call_args["keys"] == '["power"]', "字符串按键应该被转换为 JSON 数组"

        mock_async_call_api.reset_mock()

        # 测试列表按键
        options["keys"] = ["power", "volume_up", "channel_up"]
        await client._send_ir_keys_api(options)

        call_args = mock_async_call_api.call_args[0][1]
        assert (
            call_args["keys"] == '["power","volume_up","channel_up"]'
        ), "列表按键应该被序列化为 JSON"

    @pytest.mark.asyncio
    async def test_send_ac_keys_api_fills_no_defaults(
        self, mock_async_call_api, client
    ):
        """没给出的空调状态不代填，以免改掉用户空调的模式。"""
        options = {
            "agt": "hub1",
            "me": "spot1",
            "category": "ac",
            "brand": "mitsubishi",
        }

        await client._send_ac_keys_api(options)

        assert mock_async_call_api.call_args[0][1] == options


class TestRawInfraredCodeSending:
    """测试原始红外码发送功能。"""

    @pytest.mark.asyncio
    async def test_async_send_ir_code_with_bytes(self, mock_async_call_api, client):
        """测试裸字节红外码缺少 documented agt 时 fail-hard。"""
        ir_data = b"\xab\xcd\xef\x12"

        result = await client._async_send_ir_code("spot1", ir_data)

        assert result == -1, "裸 bytes 无 agt 不能降级构造 SendCodes 请求"
        mock_async_call_api.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_send_ir_code_with_list(self, mock_async_call_api, client):
        """测试裸列表红外码缺少 documented agt 时 fail-hard。"""
        ir_data = [171, 205, 239, 18]  # 对应 0xAB, 0xCD, 0xEF, 0x12

        result = await client._async_send_ir_code("spot1", ir_data)

        assert result == -1, "裸 list 无 agt 不能降级构造 SendCodes 请求"
        mock_async_call_api.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("raw_codes", "message"),
        [
            (b"\xab\xcd\xef\x12", "字节数据应该被转换为大写十六进制"),
            ([171, 205, 239, 18], "列表数据应该被转换为大写十六进制"),
        ],
    )
    async def test_async_send_ir_code_with_agt_dict_binary_codes(
        self, mock_async_call_api, client, raw_codes, message
    ):
        """测试带 documented agt 的 dict payload 可发送二进制红外码。"""
        result = await client._async_send_ir_code(
            "spot1", {"agt": "hub1", "codes": raw_codes}
        )

        assert result == 0
        mock_async_call_api.assert_called_once()
        call_args = mock_async_call_api.call_args
        assert call_args.args[0] == "SendCodes"
        assert call_args.kwargs == {"api_path": "/irapi"}
        params = call_args.args[1]
        assert params["agt"] == "hub1"
        assert params["me"] == "spot1"
        keys_data = json.loads(params["keys"])

        assert keys_data[0]["param"]["data"] == "ABCDEF12", message
        assert keys_data[0]["param"]["type"] == 1, "类型应该设置为 1"


class TestBatch3OpenAPIHighYieldBranches:
    """Batch3: real behavior branches that stay at the API boundary."""

    @pytest.mark.asyncio
    async def test_login_step1_and_step2_failure_paths(self, client):
        """Login should surface both documented failure stages without network."""
        with patch.object(
            client,
            "_post_and_parse",
            return_value={"code": "failed", "message": "bad password"},
        ):
            with pytest.raises(LifeSmartAuthError, match="登录失败") as exc_info:
                await client.login_async()
            assert exc_info.value.code == "failed"

        with patch.object(client, "_post_and_parse") as mock_post:
            mock_post.side_effect = [
                {"code": "success", "token": "tmp", "userid": "uid", "rgn": "cn3"},
                {"code": "denied", "message": "auth denied"},
            ]
            with pytest.raises(LifeSmartAuthError, match="认证失败") as exc_info:
                await client.login_async()
            assert exc_info.value.code == "denied"
            assert mock_post.call_args_list[1].args[1]["rgn"] == "cn3"

    @pytest.mark.asyncio
    async def test_refresh_token_failure_builds_flat_signed_payload(self, client):
        """Refresh-token failure still uses the official flat signed body shape."""
        with (
            patch(
                "custom_components.lifesmart_iot.core.client.openapi_client.time.time",
                return_value=123456,
            ),
            patch.object(client, "_get_signature", return_value="sig") as mock_sign,
            patch.object(
                client,
                "_post_and_parse",
                return_value={"code": 10005, "message": "bad sign"},
            ) as mock_post,
        ):
            with pytest.raises(LifeSmartAuthError, match="刷新令牌失败") as exc_info:
                await client.async_refresh_token()

        assert exc_info.value.code == 10005
        mock_sign.assert_called_once_with(
            "appkey=test_appkey&time=123456&userid=test_userid"
            "&apptoken=test_apptoken&usertoken=test_usertoken"
        )
        assert mock_post.call_args.args[1] == {
            "id": 123456,
            "appkey": "test_appkey",
            "time": 123456,
            "userid": "test_userid",
            "sign": "sig",
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "response",
        [
            {"code": 0},
            {"code": 0, "message": None},
            {"code": 0, "message": ""},
            {"code": 0, "message": {}},
        ],
        ids=["missing", "null", "empty_string", "empty_object"],
    )
    async def test_get_all_devices_blank_message_means_no_devices(
        self, client, response
    ):
        """EpGetAll 的 message 缺失或为空值：按账号下没有设备处理。"""
        with patch.object(client, "_async_call_api", return_value=response):
            assert await client._async_get_all_devices() == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "message",
        ["not-list", {"devices": []}],
        ids=["string", "object"],
    )
    async def test_get_all_devices_non_list_content_fails(self, client, message):
        """EpGetAll 的 message 有内容却不是列表：取数失败。"""
        response = {"code": 0, "message": message}
        with patch.object(client, "_async_call_api", return_value=response):
            with pytest.raises(LifeSmartAPIError):
                await client._async_get_all_devices()

    @pytest.mark.asyncio
    async def test_openapi_wrapper_and_optional_ir_branches(self, client):
        """Exercise wrapper branches with real params and a mocked API edge."""
        with patch.object(client, "_async_call_api") as mock_api:
            mock_api.return_value = {"code": 0, "message": [{"me": "dev"}]}
            assert await client.get_all_device_async() == [{"me": "dev"}]
            assert await client._async_get_all_devices() == [{"me": "dev"}]

            mock_api.return_value = {"code": 0, "message": "not-list"}
            assert await client.get_all_device_async() == []
            # 应答里没有设备表不等于没有设备
            with pytest.raises(LifeSmartAPIError):
                await client._async_get_all_devices()

            mock_api.return_value = {
                "code": 0,
                "message": {"data": {"power": "PWR"}},
            }
            assert await client.get_ir_custom_keys_async(
                "agt", "ai1", "tv", "brand"
            ) == {"power": "PWR"}
            mock_api.assert_called_with(
                "GetCustomKeys",
                {"agt": "agt", "ai": "ai1", "category": "tv", "brand": "brand"},
                api_path="/irapi",
            )

            mock_api.return_value = {"code": 0, "message": "bad"}
            assert (
                await client.get_ir_custom_keys_async("agt", "ai1", "tv", "brand") == {}
            )

            mock_api.return_value = {"code": "0", "message": {"ok": True}}
            assert await client.get_ir_remote_feature_async(
                "tv", "brand", idx="idx1"
            ) == {"ok": True}
            mock_api.assert_called_with(
                "GetRemoteFeature",
                {"category": "tv", "brand": "brand", "idx": "idx1"},
                api_path="/irapi",
            )
            assert await client.get_ir_remote_feature_async(
                "tv", "brand", agt="agt", ai="ai1"
            ) == {"ok": True}
            mock_api.assert_called_with(
                "GetRemoteFeature",
                {"category": "tv", "brand": "brand", "agt": "agt", "ai": "ai1"},
                api_path="/irapi",
            )

        with pytest.raises(ValueError, match=r"idx参数或agt\+ai"):
            await client.get_ir_remote_feature_async("tv", "brand")

    @pytest.mark.asyncio
    async def test_scene_and_optional_mutation_error_branches(self, client):
        """Scene/icon/eeprom/timer helpers propagate their API errors."""
        with patch.object(client, "_async_call_api") as mock_api:
            mock_api.side_effect = LifeSmartAPIError("not supported")
            for method, args in (
                ("_async_add_scene", ("agt", "scene", "[]")),
                ("_async_change_device_icon", ("me", "mdi:lamp")),
                ("_async_set_device_eeprom", ("me", "k", "v")),
                ("_async_add_device_timer", ("me", "* * * * *", "P1")),
            ):
                with pytest.raises(LifeSmartAPIError, match="not supported"):
                    await getattr(client, method)(*args)

        with patch.object(
            client, "_async_get_scene_list", side_effect=RuntimeError("boom")
        ):
            with pytest.raises(RuntimeError, match="boom"):
                await client.async_get_scene_id("agt", "missing")
            with pytest.raises(RuntimeError, match="boom"):
                await client._async_delete_scene("agt", "missing")

        with (
            patch.object(
                client,
                "_async_get_scene_list",
                return_value=[{"id": "s1", "name": "scene"}],
            ),
            patch.object(
                client, "_async_call_api", side_effect=RuntimeError("delete boom")
            ),
        ):
            with pytest.raises(RuntimeError, match="delete boom"):
                await client._async_delete_scene("agt", "scene")

        with (
            patch.object(
                client,
                "_async_get_scene_list",
                return_value=[{"id": "s1", "name": "scene"}],
            ),
            patch.object(
                client, "_async_call_api", return_value={"code": "0"}
            ) as mock_api,
        ):
            assert await client._async_delete_scene("agt", "scene") == 0
            mock_api.assert_called_with(
                "SceneDel", {"agt": "agt", "id": "s1"}, api_path="/api"
            )

    @pytest.mark.asyncio
    async def test_ir_control_and_raw_error_edges(self, client):
        """IR helpers validate params, optional ai/idx, keyDetail, and errors."""
        assert (
            await client._async_ir_control("spot1", {"agt": "agt", "category": "tv"})
            == -1
        )

        with patch.object(
            client, "_async_call_api", return_value={"code": "0"}
        ) as mock_api:
            assert (
                await client._async_send_ir_key(
                    "agt", "me", "tv", "brand", "POWER", ai="ai1"
                )
                == 0
            )
            mock_api.assert_called_with(
                "SendKeys",
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "tv",
                    "brand": "brand",
                    "keys": '["POWER"]',
                    "ai": "ai1",
                },
                api_path="/irapi",
            )
            assert (
                await client._async_send_ir_key(
                    "agt", "me", "tv", "brand", "POWER", idx="idx1"
                )
                == 0
            )
            mock_api.assert_called_with(
                "SendKeys",
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "tv",
                    "brand": "brand",
                    "keys": '["POWER"]',
                    "idx": "idx1",
                },
                api_path="/irapi",
            )
            await client._send_ir_keys_api(
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "tv",
                    "brand": "brand",
                    "idx": "idx1",
                }
            )
            mock_api.assert_called_with(
                "SendKeys",
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "tv",
                    "brand": "brand",
                    "keys": '["POWER"]',
                    "idx": "idx1",
                },
                api_path="/irapi",
            )
            await client._send_ac_keys_api(
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "ac",
                    "brand": "brand",
                    "idx": "idx1",
                    "keyDetail": {"swing": "left"},
                }
            )
            assert mock_api.call_args.args[1]["idx"] == "idx1"
            assert mock_api.call_args.args[1]["keyDetail"] == {"swing": "left"}

        with pytest.raises(ValueError, match="ai和idx"):
            await client._async_send_ir_key("agt", "me", "tv", "brand", "POWER")

        with patch.object(
            client, "_async_call_api", side_effect=LifeSmartAPIError("api")
        ):
            with pytest.raises(LifeSmartAPIError, match="api"):
                await client._async_ir_control(
                    "spot1",
                    {"agt": "agt", "category": "tv", "brand": "brand", "idx": "idx1"},
                )
            assert await client._async_send_ir_code("spot1", "AABB") == -1
            with pytest.raises(LifeSmartAPIError, match="api"):
                await client._async_send_ir_code(
                    "spot1", {"agt": "agt", "codes": "AABB"}
                )
            with pytest.raises(LifeSmartAPIError, match="api"):
                await client._async_ir_raw_control("spot1", "RAW")


# ==================== 授权返回的服务地址、登录失败与超时（B4） ====================


class TestAuthorizedServer:
    """保存并优先使用授权返回的 svrurl、svrrgnid（云平台 PDF p10-13、p117、p141）。"""

    @pytest.mark.parametrize(
        ("svrrgnid", "host", "wss_url"),
        [
            ("GS", "api", "wss://api.ilifesmart.com:8443/wsapp/"),
            ("CN0", "api.cn0", "wss://api.cn0.ilifesmart.com:8443/wsapp/"),
            ("VIP1", "api.cn1", "wss://api.cn1.ilifesmart.com:8443/wsapp/"),
            ("CN2", "api.cn2", "wss://api.cn2.ilifesmart.com:8443/wsapp/"),
            ("AME", "api.us", "wss://api.us.ilifesmart.com:8443/wsapp/"),
            ("EUROPE", "api.eur", "wss://api.eur.ilifesmart.com/wsapp/"),
            ("EUR", "api.eur", "wss://api.eur.ilifesmart.com/wsapp/"),
            ("JAP", "api.jp", "wss://api.jp.ilifesmart.com:8443/wsapp/"),
            ("APZ", "api.apz", "wss://api.apz.ilifesmart.com:8443/wsapp/"),
            ("MIDEAST", "mideast.api", "wss://mideast.api.ilifesmart.com:8443/wsapp/"),
        ],
    )
    def test_urls_follow_authorized_server(self, hass, svrrgnid, host, wss_url):
        """地区代号拼不出域名（如 th）时，仍按授权返回的地址连接。"""
        svrurl = f"https://{host}.ilifesmart.com/app/"
        client = LifeSmartOpenAPIClient(
            hass, "th", "k", "t", "ut", "uid", svrurl=svrurl, svrrgnid=svrrgnid
        )
        assert client._get_api_url() == svrurl.rstrip("/")
        assert client.get_wss_url() == wss_url

        # 代号缺失或不在表中：推送沿用 HTTP 服务地址的主机
        for unknown in (None, "NEW"):
            client._svrrgnid = unknown
            assert client.get_wss_url() == wss_url

    def test_mideast_region_urls_without_svrurl(self, hass):
        """未返回 svrurl 时，mideast 地区直接拼出 mideast.api.ilifesmart.com 地址。"""
        for region in ("mideast", "MIDEAST"):
            client = LifeSmartOpenAPIClient(hass, region, "k", "t", "ut", "uid")
            assert client._get_api_url() == "https://mideast.api.ilifesmart.com/app"
            assert client.get_wss_url() == "wss://mideast.api.ilifesmart.com:8443/wsapp/"

    def test_non_https_address_is_ignored(self, hass):
        """PDF p13 规定 HTTPS；其他协议的地址不使用。"""
        client = LifeSmartOpenAPIClient(
            hass, "cn2", "k", "t", "ut", "uid", svrurl="http://example.invalid/app"
        )
        assert client._get_api_url() == "https://api.cn2.ilifesmart.com/app"

    @pytest.mark.asyncio
    async def test_login_uses_returned_address_afterwards(self, client):
        """登录两步仍发往原服务器；之后的请求改用返回的地址。"""
        responses = [
            {"code": "success", "token": "tmp", "userid": "1", "rgn": "th"},
            {
                "code": "success",
                "usertoken": "ut",
                "userid": "1",
                "rgn": "th",
                "svrurl": "https://api.apz.ilifesmart.com/app",
                "svrrgnid": "APZ",
            },
            {"code": 0, "message": []},
        ]
        with patch.object(client, "_post_and_parse", side_effect=responses) as post:
            await client.login_async()
            await client.async_get_all_devices()

        assert [call.args[0] for call in post.call_args_list] == [
            "https://api.cn2.ilifesmart.com/app/auth.login",
            "https://api.cn2.ilifesmart.com/app/auth.do_auth",
            "https://api.apz.ilifesmart.com/app/api.EpGetAll",
        ]
        assert post.call_args_list[1].args[1]["rgn"] == "th"
        assert client.get_wss_url() == "wss://api.apz.ilifesmart.com:8443/wsapp/"


class TestLoginRejection:
    """登录被拒的分类与错误文本。"""

    @pytest.mark.asyncio
    async def test_wrong_password_is_credential_error(self, client):
        """服务端原文写明 wrong_password 才算密码错误；原文中的账号不带到界面。"""
        response = {
            "message": "failed to login: wrong_password:7654321",
            "code": "error",
        }
        with patch.object(client, "_post_and_parse", return_value=response):
            with pytest.raises(LifeSmartCredentialError) as exc_info:
                await client.login_async()

        assert exc_info.value.code == "error"
        assert "wrong_password" in str(exc_info.value)
        assert "7654321" not in str(exc_info.value)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("message", ["EBA", "system busy", None])
    async def test_other_rejection_is_not_credential_error(self, client, message):
        """含义没有依据的拒绝不当作密码错误，保留服务端原因。"""
        response = {"code": "error", "message": message}
        with patch.object(client, "_post_and_parse", return_value=response):
            with pytest.raises(LifeSmartAuthError, match=str(message)) as exc_info:
                await client.login_async()
        assert not isinstance(exc_info.value, LifeSmartCredentialError)

    @pytest.mark.asyncio
    async def test_error_text_masks_account_and_tokens(self, client, client_config):
        """刷新失败的原文里出现账号或令牌时遮掉。"""
        secrets = [client_config[k] for k in ("userid", "usertoken", "apptoken")]
        response = {"code": 10005, "message": " ".join(["no auth", *secrets])}
        with patch.object(client, "_post_and_parse", return_value=response):
            with pytest.raises(LifeSmartAuthError, match="no auth") as exc_info:
                await client.async_refresh_token()
        assert not any(secret in str(exc_info.value) for secret in secrets)


@pytest.mark.asyncio
async def test_http_timeout_is_applied_and_reported(client):
    """HTTP_TIMEOUT 用作每个请求的总超时；超时报 LifeSmartAPIError 并写明原因。"""
    session = MagicMock()
    session.post.return_value.__aenter__ = AsyncMock(side_effect=TimeoutError)
    with patch(
        "custom_components.lifesmart_iot.core.client.openapi_client."
        "async_get_clientsession",
        return_value=session,
    ):
        with pytest.raises(LifeSmartAPIError, match=f"超时.*{HTTP_TIMEOUT}"):
            await client.async_get_all_devices()

    assert session.post.call_args.kwargs["timeout"].total == HTTP_TIMEOUT
