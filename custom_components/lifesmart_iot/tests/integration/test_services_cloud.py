"""Cloud F2b service integration tests (device, gateway, IR, automation)."""

import json
from unittest.mock import AsyncMock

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

from custom_components.lifesmart_iot.core.client.local_tcp_client import LifeSmartTCPClient
from custom_components.lifesmart_iot.core.client.local_web_client import (
    LifeSmartLocalWebClient,
)
from custom_components.lifesmart_iot.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart_iot.core.const import (
    DEVICE_ID_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.services import _coerce_int_or_hex
from ._services_helpers import (
    SERVICES,
    _assert_translated,
    _attach_entry,
    _attach_cloud_entry,
    _reauth_flows,
)


class TestF2bCloudServices:
    """F2b 新增云端服务：SupportsResponse、真实云端客户端出站、非云端不支持与鉴权。"""

    @pytest.fixture
    def client(self, hass: HomeAssistant):
        client = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        client._post_and_parse = AsyncMock(return_value={"code": 0, "message": "ok"})
        return client

    @pytest.fixture
    def cloud_entry(self, hass: HomeAssistant, setup_services, client):
        return _attach_cloud_entry(hass, 0, client)

    async def test_supports_response_modes_registered(
        self, hass: HomeAssistant, setup_services
    ):
        """查询服务为 ONLY，带返回载荷的写服务为 OPTIONAL，纯写服务为 NONE。"""
        expected_modes = {
            "send_ir_keys": SupportsResponse.NONE,
            "send_ackeys": SupportsResponse.NONE,
            "trigger_scene": SupportsResponse.NONE,
            "press_switch": SupportsResponse.NONE,
            "ep_cmd": SupportsResponse.OPTIONAL,
            "ep_set_var": SupportsResponse.OPTIONAL,
            "query_hub_config": SupportsResponse.ONLY,
            "remove_device": SupportsResponse.NONE,
            "delete_ir_remote": SupportsResponse.NONE,
            "rename_ir_remote": SupportsResponse.NONE,
            "send_multi_ir_keys": SupportsResponse.NONE,
            "batch_set": SupportsResponse.OPTIONAL,
            "nature_control": SupportsResponse.OPTIONAL,
            "add_gateway": SupportsResponse.OPTIONAL,
            "add_device": SupportsResponse.OPTIONAL,
            "add_smart_device": SupportsResponse.OPTIONAL,
            "add_idev": SupportsResponse.OPTIONAL,
            "add_ir_remote": SupportsResponse.OPTIONAL,
            "get_device_attrs": SupportsResponse.ONLY,
            "get_gateways": SupportsResponse.ONLY,
            "get_gateway_state": SupportsResponse.ONLY,
            "search_smart_devices": SupportsResponse.ONLY,
            "search_idev": SupportsResponse.ONLY,
            "get_ir_remote": SupportsResponse.ONLY,
            "get_ac_remote_state": SupportsResponse.ONLY,
            # --- ZigBeeCtl ---
            "zigbee_door_lock_command": SupportsResponse.OPTIONAL,
            "zigbee_set_command": SupportsResponse.NONE,
            "zigbee_cancel_command": SupportsResponse.NONE,
            "zigbee_refresh_node_info": SupportsResponse.NONE,
        }
        assert set(expected_modes) == set(SERVICES)
        for svc, expected in expected_modes.items():
            assert hass.services.supports_response(DOMAIN, svc) is expected, svc

    async def test_query_service_requires_return_response_and_returns_data(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """SupportsResponse.ONLY 服务不带 return_response 被拒，带时返回 dict 载荷。"""
        gateways = [{"agt": "A1", "name": "Hub1", "stat": 1}]
        client._post_and_parse.return_value = {"code": 0, "message": gateways}

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "get_gateways",
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id},
                blocking=True,
                return_response=False,
            )

        response = await hass.services.async_call(
            DOMAIN,
            "get_gateways",
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id},
            blocking=True,
            return_response=True,
        )
        assert response == {"gateways": gateways}
        assert client._post_and_parse.await_args.args[1]["method"] == "EpGetAllAgts"

    async def test_optional_response_service_works_with_and_without_response(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """SupportsResponse.OPTIONAL 服务两种调用模式均可成功。"""
        payload = {"failedIoItems": []}
        client._post_and_parse.return_value = {"code": 0, "message": payload}
        call_data = {
            ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
            HUB_ID_KEY: "AGT1",
            "io_items": [{"me": "2f14", "idx": "L1", "type": "0x81", "val": 1}],
            "speed": "1",
            "retry": 2,
            "check_io_stat": "1",
            "uid": "batch-1",
        }

        no_resp = await hass.services.async_call(
            DOMAIN, "batch_set", call_data, blocking=True, return_response=False
        )
        assert no_resp is None

        with_resp = await hass.services.async_call(
            DOMAIN, "batch_set", call_data, blocking=True, return_response=True
        )
        assert with_resp == payload
        sent = client._post_and_parse.await_args.args[1]
        assert sent["method"] == "EpBatchSet"
        assert sent["params"]["speed"] == 1
        assert sent["params"]["checkIoStat"] == 1
        assert json.loads(sent["params"]["ioItems"]) == [
            {"me": "2f14", "idx": "L1", "type": 129, "val": 1}
        ]

    async def test_trigger_scene_with_type_and_rgbw(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """trigger_scene 支持可选 type 与 rgbw（含十六进制字符串）并透传 SceneSet。"""
        client._post_and_parse.side_effect = [
            {"code": 0, "message": [{"id": "s1", "name": "RGB"}]},
            {"code": 0, "message": "success"},
        ]

        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "id": "s1",
                "type": "0xff",
                "rgbw": "0x00FF0000",
            },
            blocking=True,
        )

        sent = client._post_and_parse.await_args_list[1].args[1]
        assert sent["method"] == "SceneSet"
        assert sent["params"] == {
            "agt": "AGT1",
            "id": "s1",
            "type": 255,
            "RGBW": 16711680,
        }

    @pytest.mark.parametrize(
        ("svc", "data", "server_msg", "expected_resp", "expected_method"),
        [
            (
                "get_gateway_state",
                {HUB_ID_KEY: "AGT1"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                "EpGetAgtState",
            ),
            (
                "add_gateway",
                {"sn": "SN123", "name": "MyHub"},
                [{"agt": "AGT1", "name": "MyHub"}],
                {"gateways": [{"agt": "AGT1", "name": "MyHub"}]},
                "EpAddAgt",
            ),
            (
                "add_device",
                {HUB_ID_KEY: "AGT1", "optarg": {"cls": "SL_SW_ND1"}},
                {"me": "271c"},
                {"me": "271c"},
                "EpAdd",
            ),
            (
                "search_smart_devices",
                {HUB_ID_KEY: "AGT1", "mode": "auto"},
                [{"lsid": "L1", "ip": "192.168.1.5"}],
                {"devices": [{"lsid": "L1", "ip": "192.168.1.5"}]},
                "EpSearchSmart",
            ),
            (
                "add_smart_device",
                {
                    HUB_ID_KEY: "AGT1",
                    "lsid": "L1",
                    "ip": "192.168.1.5",
                    "name": "Spot",
                },
                "2d3a",
                {"me": "2d3a"},
                "EpAddSmart",
            ),
            (
                "search_idev",
                {HUB_ID_KEY: "AGT1"},
                [{"uuid": "u1", "devType": "iControl:iCamera2"}],
                {"devices": [{"uuid": "u1", "devType": "iControl:iCamera2"}]},
                "EpSearchIDev",
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "iControl:iCamera2",
                    "host": "192.168.1.222",
                    "port": 443,
                    "name": "Cam",
                    "user": "admin",
                    "pwd": "secret",
                },
                "2d3b",
                {"me": "2d3b"},
                "EpAddIDev",
            ),
            (
                "get_device_attrs",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "attr_names": ["PairCfg"],
                    "attr_metas": {"PairCfg": "serialize"},
                },
                {"PairCfg": {"warning_duration": 62}},
                {"attrs": {"PairCfg": {"warning_duration": 62}}},
                "EpGetAttrs",
            ),
            (
                "ep_cmd",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "cmd": "ctrl",
                    "cmdargs": {"proc": "init", "addr": 1, "add": True, "x": 1, "y": 1},
                    "need_detailed": True,
                },
                {"message": {"ready": True, "unit": {"1_4@1": {"link": True}}}},
                {
                    "result": {
                        "message": {"ready": True, "unit": {"1_4@1": {"link": True}}}
                    }
                },
                "EpCmd",
            ),
            (
                "ep_set_var",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "idx": 193,
                    "cmd": 60,
                    "cmddata": [5, 1, 16],
                    "need_detailed": 1,
                },
                [193, 1, 170],
                {"result": [193, 1, 170]},
                "EpSetVar",
            ),
            (
                "query_hub_config",
                {
                    HUB_ID_KEY: "AGT1",
                    "act": "queryNifCfg",
                    "actargs": {"ifn": "ra0", "verbose": 1},
                },
                {"ra0": {"enable": True}},
                {"result": {"ra0": {"enable": True}}},
                "EpConfigAgt",
            ),
            (
                "nature_control",
                {HUB_ID_KEY: "AGT1", "act": "QueryFavs"},
                {"NM_HOME": {"FAV_theme": "black"}},
                {"result": {"NM_HOME": {"FAV_theme": "black"}}},
                "NatureCtl",
            ),
            (
                "add_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2718",
                    "category": "tv",
                    "brand": "tcl",
                    "idx": "005.irxs",
                    "name": "TV",
                },
                "AI_IR_2718_1",
                {"ai": "AI_IR_2718_1"},
                "AddRemote",
            ),
            (
                "get_ir_remote",
                {HUB_ID_KEY: "AGT1", "ai": "AI_IR_1", "need_keys": "2"},
                {"name": "TV", "keys": ["POWER"]},
                {"name": "TV", "keys": ["POWER"]},
                "GetRemote",
            ),
            (
                "get_ac_remote_state",
                {HUB_ID_KEY: "AGT1", "ai": "AI_IR_AC"},
                {"power": 1, "mode": 1, "temp": 25},
                {"power": 1, "mode": 1, "temp": 25},
                "GetACRemoteState",
            ),
        ],
    )
    async def test_f2b_response_services_end_to_end(
        self,
        hass: HomeAssistant,
        cloud_entry,
        client,
        svc,
        data,
        server_msg,
        expected_resp,
        expected_method,
    ):
        """所有带返回载荷的新服务都经真实云端客户端返回 dict。"""
        client._post_and_parse.return_value = {"code": 0, "message": server_msg}
        resp = await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **data},
            blocking=True,
            return_response=True,
        )
        assert resp == expected_resp
        assert client._post_and_parse.await_args.args[1]["method"] == expected_method

    @pytest.mark.parametrize(
        ("svc", "data", "expected_method"),
        [
            (
                "ep_cmd",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "cmd": "audio",
                    "cmdargs": {"adcmd": "stop"},
                },
                "EpCmd",
            ),
            (
                "remove_device",
                {HUB_ID_KEY: "AGT1", DEVICE_ID_KEY: "2832"},
                "EpRemove",
            ),
            (
                "delete_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_IR_1"},
                "DelRemote",
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_IR_1", "name": "LivingTV"},
                "SetRemoteName",
            ),
            (
                "send_multi_ir_keys",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2735",
                    "keys": [
                        {
                            "category": "tv",
                            "brand": "tcl",
                            "ai": "AI_IR_1",
                            "keys": ["POWER"],
                        },
                        {
                            "category": "ac",
                            "brand": "daikin",
                            "ai": "AI_IR_2",
                            "delay": 1.2,
                            "key": "power",
                            "power": 1,
                            "mode": 1,
                            "temp": 26,
                            "wind": 2,
                            "swing": 0,
                        },
                    ],
                },
                "SendRemotesKeys",
            ),
        ],
    )
    async def test_f2b_command_services_end_to_end(
        self, hass: HomeAssistant, cloud_entry, client, svc, data, expected_method
    ):
        """纯控制类新服务经真实云端客户端下发对应接口。"""
        await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **data},
            blocking=True,
        )
        assert client._post_and_parse.await_args.args[1]["method"] == expected_method

    @pytest.mark.parametrize("client_kind", ["tcp", "local_web"])
    async def test_non_cloud_entry_raises_capability_unsupported(
        self, hass: HomeAssistant, setup_services, client_kind
    ):
        """非云端条目（8888 / 本地 Web）调用 F2b 服务抛出 capability_unsupported。"""
        non_cloud_client = (
            LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
            if client_kind == "tcp"
            else LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
        )
        entry = _attach_entry(hass, 0, non_cloud_client)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "get_gateways",
                {ATTR_CONFIG_ENTRY_ID: entry.entry_id},
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value, "capability_unsupported", {"capability": "get_all_agts"}
        )

    @pytest.mark.parametrize(
        ("code", "expected_key", "expect_reauth"),
        [
            (10005, "auth_error", True),
            (10006, "auth_error", True),
            (10004, "api_error", False),
        ],
        ids=["10005_reauth", "10006_reauth", "10004_no_reauth"],
    )
    async def test_query_service_auth_error_reauth_policy(
        self,
        hass: HomeAssistant,
        cloud_entry,
        client,
        code,
        expected_key,
        expect_reauth,
    ):
        """查询服务遵循既定鉴权策略：10005/10006 发起 reauth，10004 不发起 reauth。"""
        client._post_and_parse.return_value = {"code": code, "message": "rejected"}

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "get_gateways",
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id},
                blocking=True,
                return_response=True,
            )
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == expected_key
        await hass.async_block_till_done()
        assert bool(_reauth_flows(hass, cloud_entry)) is expect_reauth

    @pytest.mark.parametrize(
        ("svc", "bad_data"),
        [
            ("batch_set", {HUB_ID_KEY: "AGT1", "io_items": []}),
            (
                "batch_set",
                {
                    HUB_ID_KEY: "AGT1",
                    "io_items": [{"me": "m1", "idx": "L1", "type": 129, "val": 1}],
                    "speed": 9,
                },
            ),
            (
                "ep_cmd",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "m1",
                    "cmd": "audio",
                    "cmdargs": "not-json",
                },
            ),
            ("rename_ir_remote", {HUB_ID_KEY: "AGT1", "id": "AI_1"}),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "name": "   "},
            ),
            (
                "rename_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    "id": "AI_1",
                    "name": "   ",
                    "ext_loc": "   ",
                },
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": {}},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": "{}"},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": " { } "},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": "not-json"},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": "[1, 2]"},
            ),
            (
                "add_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2718",
                    "category": "tv",
                    "brand": "tcl",
                    "idx": "005.irxs",
                    "name": "TV",
                    "ext_loc": "not-json",
                },
            ),
            (
                "add_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2718",
                    "category": "tv",
                    "brand": "tcl",
                    "idx": "005.irxs",
                    "name": "TV",
                    "ext_loc": "[1, 2]",
                },
            ),
            (
                "send_multi_ir_keys",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2735",
                    "keys": [
                        {
                            "category": "ac",
                            "brand": "daikin",
                            "ai": "AI_1",
                            "keys": ["POWER"],
                        }
                    ],
                },
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "cam",
                    "host": "192.168.1.2",
                    "port": 70000,
                    "name": "Cam",
                },
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "cam",
                    "host": "192.168.1.2",
                    "port": 2.5,
                    "name": "Cam",
                },
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "cam",
                    "host": "192.168.1.2",
                    "port": True,
                    "name": "Cam",
                },
            ),
        ],
        ids=[
            "empty_io_items",
            "bad_speed",
            "bad_cmdargs_json",
            "rename_missing_name_and_ext_loc",
            "rename_blank_name_only",
            "rename_blank_name_and_ext_loc",
            "rename_empty_dict_ext_loc",
            "rename_empty_json_str_ext_loc",
            "rename_spaced_empty_json_str_ext_loc",
            "rename_invalid_ext_loc_json",
            "rename_non_object_ext_loc_json",
            "add_ir_remote_invalid_ext_loc_json",
            "add_ir_remote_non_object_ext_loc_json",
            "multi_ir_ac_missing_state_fields",
            "add_idev_invalid_port",
            "add_idev_non_integer_float_port",
            "add_idev_bool_port",
        ],
    )
    async def test_f2b_schema_rejects_invalid_inputs(
        self, hass: HomeAssistant, cloud_entry, client, svc, bad_data
    ):
        """非法入参由 schema 在下发前拦截。"""
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **bad_data},
                blocking=True,
                return_response=hass.services.supports_response(DOMAIN, svc)
                is SupportsResponse.ONLY,
            )
        client._post_and_parse.assert_not_awaited()

    async def test_rename_ir_remote_omits_empty_name_or_ext_loc_from_params(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """rename_ir_remote 空串/纯空白字段不写入 SetRemoteName 出站 params。"""
        await hass.services.async_call(
            DOMAIN,
            "rename_ir_remote",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "id": "AI_IR_1",
                "name": "",
                "ext_loc": {"key": "LS", "location": "HangZhou"},
            },
            blocking=True,
        )
        sent_ext_only = client._post_and_parse.await_args.args[1]
        assert sent_ext_only["method"] == "SetRemoteName"
        assert sent_ext_only["params"] == {
            "agt": "AGT1",
            "id": "AI_IR_1",
            "ext_loc": '{"key":"LS","location":"HangZhou"}',
        }
        assert "name" not in sent_ext_only["params"]

        for empty_ext in ("", {}, "{}", " { } "):
            await hass.services.async_call(
                DOMAIN,
                "rename_ir_remote",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "id": "AI_IR_1",
                    "name": "LivingTV",
                    "ext_loc": empty_ext,
                },
                blocking=True,
            )
            sent_name_only = client._post_and_parse.await_args.args[1]
            assert sent_name_only["method"] == "SetRemoteName"
            assert sent_name_only["params"] == {
                "agt": "AGT1",
                "id": "AI_IR_1",
                "name": "LivingTV",
            }
            assert "ext_loc" not in sent_name_only["params"]

    async def test_add_ir_remote_ext_loc_normalization_and_serialization(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """add_ir_remote 空串/{}/'{}' ext_loc 不下发，非空 dict 与 JSON 串正常序列化。"""
        client._post_and_parse.return_value = {"code": 0, "message": "AI_IR_2718_1"}
        base_data = {
            ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
            HUB_ID_KEY: "AGT1",
            DEVICE_ID_KEY: "2718",
            "category": "tv",
            "brand": "tcl",
            "idx": "005.irxs",
            "name": "TV",
        }

        for empty_ext in ("", "   ", {}, "{}", " { } "):
            await hass.services.async_call(
                DOMAIN,
                "add_ir_remote",
                {**base_data, "ext_loc": empty_ext},
                blocking=True,
                return_response=True,
            )
            sent_empty = client._post_and_parse.await_args.args[1]
            assert sent_empty["method"] == "AddRemote"
            assert "ext_loc" not in sent_empty["params"]

        ext_json = '{"key":"LS","location":"HangZhou"}'
        await hass.services.async_call(
            DOMAIN,
            "add_ir_remote",
            {**base_data, "ext_loc": ext_json},
            blocking=True,
            return_response=True,
        )
        sent_str = client._post_and_parse.await_args.args[1]
        assert sent_str["params"]["ext_loc"] == ext_json

        await hass.services.async_call(
            DOMAIN,
            "add_ir_remote",
            {**base_data, "ext_loc": {"key": "LS", "location": "HangZhou"}},
            blocking=True,
            return_response=True,
        )
        sent_dict = client._post_and_parse.await_args.args[1]
        assert sent_dict["params"]["ext_loc"] == ext_json

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(443.0, 443), (2.0, 2), (129.0, 129), (0.0, 0)],
    )
    def test_coerce_int_or_hex_accepts_whole_floats(self, raw, expected):
        """_coerce_int_or_hex 接受整值 float 并转为 int。"""
        coerced = _coerce_int_or_hex(raw)
        assert coerced == expected
        assert type(coerced) is int

    @pytest.mark.parametrize(
        "bad_value",
        [2.5, float("inf"), float("-inf"), float("nan"), True, False],
    )
    def test_coerce_int_or_hex_rejects_non_integer_floats_and_bools(self, bad_value):
        """_coerce_int_or_hex 拒绝非整浮点、inf/nan 与 bool。"""
        with pytest.raises(vol.Invalid):
            _coerce_int_or_hex(bad_value)

    async def test_f2b_services_coerce_whole_float_fields_to_int(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """HA input_number/模板输出的整值 float（443.0/2.0/129.0）在服务入参中转为 int。"""
        client._post_and_parse.return_value = {"code": 0, "message": "2d3b"}
        await hass.services.async_call(
            DOMAIN,
            "add_idev",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "uuid": "u1",
                "dev_type": "iControl:iCamera2",
                "host": "192.168.1.222",
                "port": 443.0,
                "name": "Cam",
            },
            blocking=True,
            return_response=True,
        )
        add_idev_params = client._post_and_parse.await_args.args[1]["params"]
        assert add_idev_params["port"] == 443
        assert type(add_idev_params["port"]) is int

        client._post_and_parse.return_value = {
            "code": 0,
            "message": {"name": "TV", "keys": ["POWER"]},
        }
        await hass.services.async_call(
            DOMAIN,
            "get_ir_remote",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "ai": "AI_IR_1",
                "need_keys": 2.0,
            },
            blocking=True,
            return_response=True,
        )
        get_remote_params = client._post_and_parse.await_args.args[1]["params"]
        assert get_remote_params["needKeys"] == 2
        assert type(get_remote_params["needKeys"]) is int

        client._post_and_parse.return_value = {
            "code": 0,
            "message": {"failedIoItems": []},
        }
        await hass.services.async_call(
            DOMAIN,
            "batch_set",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "io_items": [
                    {"me": "2f14", "idx": "L1", "type": 129.0, "val": 1}
                ],
                "speed": 2.0,
            },
            blocking=True,
            return_response=True,
        )
        batch_params = client._post_and_parse.await_args.args[1]["params"]
        assert batch_params["speed"] == 2
        assert type(batch_params["speed"]) is int
        io_items = json.loads(batch_params["ioItems"])
        assert io_items == [{"me": "2f14", "idx": "L1", "type": 129, "val": 1}]
        assert type(io_items[0]["type"]) is int

    async def test_set_device_attrs_cloud_with_and_without_attr_metas(
        self, hass: HomeAssistant, setup_services
    ):
        """云端 set_device_attrs 支持可选 attr_metas，空白省略且拒绝非法模式。"""
        client = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        client._post_and_parse = AsyncMock(return_value={"code": 0, "message": "success"})
        cloud_entry = _attach_entry(hass, 0, client)

        await hass.services.async_call(
            DOMAIN,
            "set_device_attrs",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "2711",
                "attrs": {"P_tHT": 240},
            },
            blocking=True,
        )
        assert client._post_and_parse.await_args.args[1]["params"] == {
            "agt": "AGT1",
            "me": "2711",
            "attrs": '{"P_tHT":240}',
        }

        await hass.services.async_call(
            DOMAIN,
            "set_device_attrs",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "2711",
                "attrs": {"P_XX": "encoded"},
                "attr_metas": "   ",
            },
            blocking=True,
        )
        assert "attrMetas" not in client._post_and_parse.await_args.args[1]["params"]

        await hass.services.async_call(
            DOMAIN,
            "set_device_attrs",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "2711",
                "attrs": {"P_XX": "encoded", "P_YY": "blob"},
                "attr_metas": {"P_XX": "serialize", "P_YY": "base64"},
            },
            blocking=True,
        )
        assert client._post_and_parse.await_args.args[1]["params"] == {
            "agt": "AGT1",
            "me": "2711",
            "attrs": '{"P_XX":"encoded","P_YY":"blob"}',
            "attrMetas": '{"P_XX":"serialize","P_YY":"base64"}',
        }

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "set_device_attrs",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2711",
                    "attrs": {"P_XX": "encoded"},
                    "attr_metas": {"P_XX": "invalid"},
                },
                blocking=True,
            )

    async def test_v140_ep_set_var_and_query_hub_config_guards(
        self, hass: HomeAssistant, setup_services
    ):
        """ep_set_var/query_hub_config：响应模式、写动作拦截与非云端拒绝。"""
        cloud = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        cloud._post_and_parse = AsyncMock(return_value={"code": 0, "message": "success"})
        cloud_entry = _attach_entry(hass, 0, cloud)

        # ep_set_var 默认不带 need_detailed 时支持不返回响应
        await hass.services.async_call(
            DOMAIN,
            "ep_set_var",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "2e97",
                "idx": 129,
                "cmd": 0,
                "cmddata": [0, 0, 0],
            },
            blocking=True,
        )
        assert cloud._post_and_parse.await_args.args[1]["params"] == {
            "agt": "AGT1",
            "me": "2e97",
            "idx": 129,
            "cmd": 0,
            "cmddata": "[0,0,0]",
        }

        # 非法字节与写动作在 schema 层拒绝
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "ep_set_var",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "idx": 129,
                    "cmd": 0,
                    "cmddata": [999],
                },
                blocking=True,
            )
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "query_hub_config",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "act": "setLocalPwd",
                },
                blocking=True,
                return_response=True,
            )
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "query_hub_config",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "act": "querySys",
                    "actargs": {"unexpected": 1},
                },
                blocking=True,
                return_response=True,
            )

        # 非云端通道（本地 Web）拒绝 ep_set_var 与 query_hub_config
        local_web = LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
        local_entry = _attach_entry(hass, 1, local_web)
        with pytest.raises(HomeAssistantError) as exc1:
            await hass.services.async_call(
                DOMAIN,
                "ep_set_var",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "idx": 129,
                    "cmd": 0,
                    "cmddata": [0, 0, 0],
                },
                blocking=True,
            )
        assert exc1.value.translation_key == "capability_unsupported"
        with pytest.raises(HomeAssistantError) as exc2:
            await hass.services.async_call(
                DOMAIN,
                "query_hub_config",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "act": "querySys",
                },
                blocking=True,
                return_response=True,
            )
        assert exc2.value.translation_key == "capability_unsupported"
