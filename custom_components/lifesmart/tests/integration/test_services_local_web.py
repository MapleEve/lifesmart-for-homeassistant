"""Local Web F2d-1 core, AIAPI, FavAPI and custom IR learning service integration tests."""

from unittest.mock import (
    AsyncMock,
    MagicMock,
)

import pytest
import voluptuous as vol
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    HomeAssistant,
    SupportsResponse,
)
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
)

from custom_components.lifesmart.core.client.local_tcp_client import LifeSmartTCPClient
from custom_components.lifesmart.core.client.local_web_client import (
    LifeSmartLocalWebClient,
)
from custom_components.lifesmart.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart.core.const import (
    DEVICE_ID_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from ._services_helpers import (
    _assert_translated,
    _attach_entry,
    _attach_local_web_entry,
    _reauth_flows,
    setup_services,  # noqa: F401
)


LOCAL_WEB_F2D1_RESPONSE_MODES = {
    "get_device": SupportsResponse.ONLY,
    "get_device_dd": SupportsResponse.ONLY,
    "get_all_ais": SupportsResponse.ONLY,
    "get_ai": SupportsResponse.ONLY,
    "create_ai": SupportsResponse.OPTIONAL,
    "modify_ai": SupportsResponse.NONE,
    "delete_ai": SupportsResponse.NONE,
    "control_ai": SupportsResponse.NONE,
    "get_all_favorites": SupportsResponse.ONLY,
    "get_favorite": SupportsResponse.ONLY,
    "create_favorite": SupportsResponse.OPTIONAL,
    "modify_favorite": SupportsResponse.NONE,
    "delete_favorite": SupportsResponse.NONE,
    "get_custom_ir_keys": SupportsResponse.ONLY,
    "get_ir_remote_feature": SupportsResponse.ONLY,
    "send_ir_codes": SupportsResponse.NONE,
    "learn_ir_code": SupportsResponse.ONLY,
    "add_custom_ir_remote": SupportsResponse.OPTIONAL,
    "set_ir_remote_codes": SupportsResponse.NONE,
}


class TestF2d1LocalWebServices:
    """F2d-1 本地 Web 核心、AIAPI、FavAPI 与超级碗学习管理服务路由与错误映射。"""

    _GW = "LOCAL_GW"
    _PUBLIC_GW = "LOCAL_GW_web"

    @pytest.fixture
    def local_client(self, hass: HomeAssistant):
        client = LifeSmartLocalWebClient(
            hass, "192.0.2.2", 8008, "admin", "local-secret-password"
        )
        client._gateways = {self._GW}
        client._request = AsyncMock(return_value="success")
        return client

    @pytest.fixture
    def local_entry(self, hass: HomeAssistant, setup_services, local_client):
        return _attach_local_web_entry(hass, 0, local_client)

    async def test_f2d1_services_registered_with_expected_response_modes(
        self, hass: HomeAssistant, setup_services
    ):
        """全部 19 项 F2d-1 新增服务均已注册且 SupportsResponse 模式符合契约。"""
        for svc, expected in LOCAL_WEB_F2D1_RESPONSE_MODES.items():
            assert hass.services.has_service(DOMAIN, svc), svc
            assert hass.services.supports_response(DOMAIN, svc) is expected, svc

    @pytest.mark.parametrize(
        ("svc", "data", "server_msg", "expected_resp", "expected_method"),
        [
            (
                "get_device",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2711"},
                [{"agt": "LOCAL_GW", "me": "2711", "devtype": "SL_SW_IF2"}],
                {"agt": "LOCAL_GW_web", "me": "2711", "devtype": "SL_SW_IF2"},
                "EpGet",
            ),
            (
                "get_device_dd",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "0001", "idx": "4"},
                [{"key": "P4", "idx": 4, "val": 212, "type": 9}],
                {"ios": [{"key": "P4", "idx": 4, "val": 212, "type": 9}]},
                "EpGetDD",
            ),
            (
                "get_all_ais",
                {HUB_ID_KEY: "LOCAL_GW_web"},
                [{"id": "AI1", "cls": "scene", "agt": "LOCAL_GW", "name": "S1"}],
                {
                    "ais": [
                        {
                            "id": "AI1",
                            "cls": "scene",
                            "agt": "LOCAL_GW_web",
                            "name": "S1",
                        }
                    ]
                },
                "GetAllAIs",
            ),
            (
                "get_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "lang": "zh"},
                {
                    "id": "AI1",
                    "cls": "scene",
                    "config": {"items": [{"act": "SET", "agt": "LOCAL_GW"}]},
                },
                {
                    "id": "AI1",
                    "cls": "scene",
                    "config": {"items": [{"act": "SET", "agt": "LOCAL_GW_web"}]},
                },
                "GetAI",
            ),
            (
                "create_ai",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "ai": {"name": "S2", "cls": "scene", "config": {"items": []}},
                },
                {"id": "AI_NEW_1"},
                {"id": "AI_NEW_1"},
                "CreateAI",
            ),
            (
                "get_all_favorites",
                {HUB_ID_KEY: "LOCAL_GW_web", "degree": "2"},
                {
                    "favIds": ["home"],
                    "favConfigs": {
                        "home": {
                            "key": "home",
                            "name": "Home",
                            "items": [{"cgy": "ep", "agt": "LOCAL_GW", "me": "2f2a"}],
                        }
                    },
                },
                {
                    "favIds": ["home"],
                    "favConfigs": {
                        "home": {
                            "key": "home",
                            "name": "Home",
                            "items": [
                                {"cgy": "ep", "agt": "LOCAL_GW_web", "me": "2f2a"}
                            ],
                        }
                    },
                },
                "FavGetAll",
            ),
            (
                "get_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp1"},
                {
                    "key": "ugrp1",
                    "name": "客厅",
                    "items": [{"cgy": "ep", "agt": "LOCAL_GW", "me": "2f2a"}],
                },
                {
                    "key": "ugrp1",
                    "name": "客厅",
                    "items": [{"cgy": "ep", "agt": "LOCAL_GW_web", "me": "2f2a"}],
                },
                "FavGetOne",
            ),
            (
                "create_favorite",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "name": "客厅",
                    "loc": "living_room",
                    "index": 10.0,
                    "items": [{"cgy": "ep", "agt": "LOCAL_GW_web", "me": "2f2a"}],
                },
                {"favId": "ugrp7"},
                {"favId": "ugrp7"},
                "FavAddOne",
            ),
            (
                "get_custom_ir_keys",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": "AI_IR_1"},
                {"params": {"ai": "AI_IR_1"}, "data": {"gh": "CS_3"}},
                {"keys": {"gh": "CS_3"}},
                "GetCustomKeys",
            ),
            (
                "get_ir_remote_feature",
                {HUB_ID_KEY: "LOCAL_GW_web", "category": "tv", "ai": "AI_IR_1"},
                {"keys": ["POWER", "MUTE"]},
                {"keys": ["POWER", "MUTE"]},
                "GetRemoteFeature",
            ),
            (
                "learn_ir_code",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2711"},
                {"type": 1, "data": "LEARNED_HEX", "duty": 3},
                {"type": 1, "data": "LEARNED_HEX", "duty": 3},
                "LearnCode",
            ),
            (
                "add_custom_ir_remote",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "name": "custom remote",
                    "keys": {"POWER": {"data": "HEX1", "type": 1, "duty": 3}},
                },
                "AI_IR_NEW_1",
                {"ai": "AI_IR_NEW_1"},
                "AddCustomRemote",
            ),
            # 复用 F2b 服务的本地 Web 路由
            (
                "get_gateway_state",
                {HUB_ID_KEY: "LOCAL_GW_web"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                "EpGetAgtState",
            ),
            (
                "add_smart_device",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "lsid": "L1",
                    "ip": "192.168.1.5",
                    "name": "Spot",
                    "user": "cam",
                    "pwd": "secret",
                },
                "2d3a",
                {"me": "2d3a"},
                "EpAddSmart",
            ),
        ],
    )
    async def test_local_web_response_services_end_to_end(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        svc,
        data,
        server_msg,
        expected_resp,
        expected_method,
    ):
        """带返回载荷的本地 Web 服务与复用 F2b 服务正确路由并返回 dict。"""
        local_client._request.return_value = server_msg
        resp = await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
            return_response=True,
        )
        assert resp == expected_resp
        assert local_client._request.await_args.args[0] == expected_method

    @pytest.mark.parametrize(
        ("svc", "data", "expected_method"),
        [
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "name": "NewName"},
                "ModifyAI",
            ),
            (
                "delete_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1"},
                "DeleteAI",
            ),
            (
                "control_ai",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "id": "AI1",
                    "control": {"command": "resume"},
                    "non_resp": True,
                },
                "ControlAI",
            ),
            (
                "modify_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp7", "index": 0},
                "FavSetOne",
            ),
            (
                "delete_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp7"},
                "FavRemoveOne",
            ),
            (
                "send_ir_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2718",
                    "keys": [{"data": "018B4F", "type": 1, "duty": 3}],
                },
                "SendCodes",
            ),
            (
                "set_ir_remote_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "ai": "AI_IR_1",
                    "codes": {"UP": "NULL"},
                },
                "SetRemoteCodes",
            ),
            # 复用 send_multi_ir_keys：本地 Web 不需要提供 brand
            (
                "send_multi_ir_keys",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2735",
                    "keys": [
                        {
                            "category": "tv",
                            "ai": "AI_IR_1",
                            "delay": 1,
                            "keys": ["POWER"],
                        }
                    ],
                },
                "SendRemotesKeys",
            ),
        ],
    )
    async def test_local_web_command_services_end_to_end(
        self, hass: HomeAssistant, local_entry, local_client, svc, data, expected_method
    ):
        """纯写类本地 Web 服务与无 brand 的 send_multi_ir_keys 正常下发。"""
        await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
        )
        assert local_client._request.await_args.args[0] == expected_method

    async def test_local_web_foreign_gateway_and_auth_error_mapping(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """跨网关调用报 foreign_hub_device；10005 触发 reauth；10009 报 api_error。"""
        with pytest.raises(HomeAssistantError) as foreign_exc:
            await hass.services.async_call(
                DOMAIN,
                "get_all_ais",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: "OTHER_GW_web",
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            foreign_exc.value, "foreign_hub_device", {"agt": "OTHER_GW_web"}
        )
        local_client._request.assert_not_awaited()

        local_client._request.side_effect = LifeSmartAPIError("failed 10009", 10009)
        with pytest.raises(HomeAssistantError) as api_exc:
            await hass.services.async_call(
                DOMAIN,
                "delete_ai",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                    "id": "AI1",
                },
                blocking=True,
            )
        _assert_translated(api_exc.value, "api_error", {"error": "failed 10009"})
        await hass.async_block_till_done()
        assert _reauth_flows(hass, local_entry) == []

        local_client._request.side_effect = LifeSmartAuthError("rejected 10005", 10005)
        with pytest.raises(HomeAssistantError) as auth_exc:
            await hass.services.async_call(
                DOMAIN,
                "get_all_favorites",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(auth_exc.value, "auth_error", {"error": "rejected 10005"})
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, local_entry)) == 1

    @pytest.mark.parametrize("client_kind", ["cloud", "tcp"])
    async def test_cloud_and_tcp_entries_reject_local_web_only_service(
        self, hass: HomeAssistant, setup_services, client_kind
    ):
        """云端与 8888 条目调用本地 Web 专有服务报 capability_unsupported。"""
        client = (
            LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
            if client_kind == "cloud"
            else LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        entry = _attach_entry(hass, 0, client)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "get_all_ais",
                {ATTR_CONFIG_ENTRY_ID: entry.entry_id, HUB_ID_KEY: "AGT1"},
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value, "capability_unsupported", {"capability": "get_all_ais"}
        )

    @pytest.mark.parametrize(
        ("svc", "bad_data"),
        [
            (
                "get_device_dd",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "0001", "idx": True},
            ),
            (
                "create_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": {}},
            ),
            (
                "create_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": "{}"},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "name": "   "},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "config": {}},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "config": "{}"},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "config": " { } "},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "ext_loc": {}},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "ext_loc": "{}"},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "ext_loc": " { } "},
            ),
            (
                "control_ai",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "id": "AI1",
                    "control": {"param": 1},
                },
            ),
            (
                "get_all_favorites",
                {HUB_ID_KEY: "LOCAL_GW_web", "degree": 3},
            ),
            (
                "modify_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp7"},
            ),
            (
                "send_ir_codes",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2718", "keys": []},
            ),
            (
                "send_ir_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2718",
                    "keys": [{"data": 123}],
                },
            ),
            (
                "send_ir_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2718",
                    "keys": [{"param": {"data": 123}}],
                },
            ),
            (
                "add_custom_ir_remote",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "name": "custom",
                    "keys": {},
                },
            ),
            (
                "add_custom_ir_remote",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "name": "custom",
                    "keys": {"POWER": {"data": 123, "type": 1}},
                },
            ),
            (
                "set_ir_remote_codes",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": "AI_IR_1", "codes": {}},
            ),
            (
                "set_ir_remote_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "ai": "AI_IR_1",
                    "codes": {"POWER": {"data": 123, "type": 1}},
                },
            ),
        ],
    )
    async def test_f2d1_schema_rejects_invalid_inputs(
        self, hass: HomeAssistant, local_entry, local_client, svc, bad_data
    ):
        """非法入参在进入客户端前被 schema 拦截。"""
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **bad_data},
                blocking=True,
                return_response=LOCAL_WEB_F2D1_RESPONSE_MODES[svc]
                is SupportsResponse.ONLY,
            )
        local_client._request.assert_not_awaited()

    async def test_modify_ai_drops_empty_dict_fields_and_preserves_fav_empty_items(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """modify_ai 忽略空 config/ext_loc，不清空网关配置；FavSetOne 仍允许 items=[]。"""
        await hass.services.async_call(
            DOMAIN,
            "modify_ai",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "id": "AI1",
                "name": "New",
                "config": {},
                "ext_loc": " { } ",
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "ModifyAI",
            {"id": "AI1", "name": "New"},
        )

        await hass.services.async_call(
            DOMAIN,
            "modify_favorite",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "fav_id": "ugrp7",
                "index": 0,
                "items": [],
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "FavSetOne",
            {"favId": "ugrp7", "index": 0, "items": "[]"},
        )

    async def test_send_ir_codes_cross_channel_compact_json_and_tcp_blocked(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """send_ir_codes：自动补 type=1、紧凑 JSON 下发云端/本地，8888 连断均拒绝。"""
        expected_keys = '[{"param":{"data":"018B4F","type":1}}]'

        # 本地 Web
        await hass.services.async_call(
            DOMAIN,
            "send_ir_codes",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "2718",
                "keys": [{"data": "018B4F"}],
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "SendCodes",
            {"me": "2718", "keys": expected_keys},
        )

        # 云端
        cloud_client = LifeSmartOpenAPIClient(
            hass, "cn2", "app", "apptok", "usertok", "uid"
        )
        cloud_client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "ok"}
        )
        cloud_entry = _attach_entry(hass, 1, cloud_client)
        await hass.services.async_call(
            DOMAIN,
            "send_ir_codes",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "2718",
                "keys": [{"data": "018B4F"}],
            },
            blocking=True,
        )
        sent_cloud = cloud_client._post_and_parse.await_args.args[1]
        assert sent_cloud["method"] == "SendCodes"
        assert sent_cloud["params"] == {
            "agt": "AGT1",
            "me": "2718",
            "keys": expected_keys,
        }

        # 8888 未连接与已连接均抛 capability_unsupported("send_ir_code")
        for idx, connected in ((2, False), (3, True)):
            tcp_client = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
            if connected:
                tcp_client.writer = MagicMock()
                tcp_client.writer.is_closing.return_value = False
                tcp_client._factory = MagicMock()
            tcp_entry = _attach_entry(hass, idx, tcp_client)
            with pytest.raises(HomeAssistantError) as exc_info:
                await hass.services.async_call(
                    DOMAIN,
                    "send_ir_codes",
                    {
                        ATTR_CONFIG_ENTRY_ID: tcp_entry.entry_id,
                        HUB_ID_KEY: "AGT1",
                        DEVICE_ID_KEY: "2718",
                        "keys": [{"data": "018B4F"}],
                    },
                    blocking=True,
                )
            _assert_translated(
                exc_info.value,
                "capability_unsupported",
                {"capability": "send_ir_code"},
            )
            if connected:
                tcp_client.writer.write.assert_not_called()

    async def test_send_multi_ir_keys_cloud_requires_brand_tcp_unsupported_first(
        self, hass: HomeAssistant, setup_services
    ):
        """send_multi_ir_keys：云端缺 brand 报 ServiceValidationError，8888 先报不支持。"""
        no_brand_call = {
            HUB_ID_KEY: "AGT1",
            DEVICE_ID_KEY: "2735",
            "keys": [{"category": "tv", "ai": "AI_IR_1", "keys": ["POWER"]}],
        }
        cloud_client = LifeSmartOpenAPIClient(
            hass, "cn2", "app", "apptok", "usertok", "uid"
        )
        cloud_client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "ok"}
        )
        cloud_entry = _attach_entry(hass, 4, cloud_client)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "send_multi_ir_keys",
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **no_brand_call},
                blocking=True,
            )
        cloud_client._post_and_parse.assert_not_awaited()

        tcp_client = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        tcp_entry = _attach_entry(hass, 5, tcp_client)
        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "send_multi_ir_keys",
                {ATTR_CONFIG_ENTRY_ID: tcp_entry.entry_id, **no_brand_call},
                blocking=True,
            )
        _assert_translated(
            exc_info.value,
            "capability_unsupported",
            {"capability": "send_remotes_keys"},
        )

    async def test_add_smart_device_blank_creds_on_cloud_and_empty_pwd_on_local(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """add_smart_device：云端双空凭据放行，非空 user 拒绝；本地支持非空 user+空密码。"""
        cloud_client = LifeSmartOpenAPIClient(
            hass, "cn2", "app", "apptok", "usertok", "uid"
        )
        cloud_client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "2d3a"}
        )
        cloud_entry = _attach_entry(hass, 6, cloud_client)

        resp = await hass.services.async_call(
            DOMAIN,
            "add_smart_device",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "lsid": "L1",
                "ip": "192.168.1.5",
                "name": "Spot",
                "user": "",
                "pwd": "   ",
            },
            blocking=True,
            return_response=True,
        )
        assert resp == {"me": "2d3a"}
        sent_cloud = cloud_client._post_and_parse.await_args.args[1]
        assert sent_cloud["method"] == "EpAddSmart"
        assert "user" not in sent_cloud["params"]
        assert "pwd" not in sent_cloud["params"]

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "add_smart_device",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "lsid": "L1",
                    "ip": "192.168.1.5",
                    "name": "Spot",
                    "user": "admin",
                    "pwd": "",
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value, "capability_unsupported", {"capability": "add_smart"}
        )

        local_client._request.return_value = "2d3b"
        local_resp = await hass.services.async_call(
            DOMAIN,
            "add_smart_device",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "lsid": "L1",
                "ip": "192.168.1.5",
                "name": "Spot",
                "user": "admin",
                "pwd": "",
            },
            blocking=True,
            return_response=True,
        )
        assert local_resp == {"me": "2d3b"}
        assert local_client._request.await_args.args == (
            "EpAddSmart",
            {
                "lsid": "L1",
                "ip": "192.168.1.5",
                "name": "Spot",
                "user": "admin",
                "pwd": "",
            },
        )
