"""ZigBeeCtl F2c-2 service integration tests."""

import json
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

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
    LOCAL_WEB_GATEWAY_SUFFIX,
)
from ._services_helpers import (
    _assert_translated,
    _assert_no_secret_in_invalid_chain,
    _attach_entry,
    _attach_cloud_entry,
)


class TestF2c2ZigBeeServices:
    """F2c-2 ZigBeeCtl 与 EpAdd/EpRemove optarg 服务注册、schema、双通道与错误映射。"""

    @pytest.fixture
    def cloud_client(self, hass: HomeAssistant):
        client = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "success"}
        )
        return client

    @pytest.fixture
    def cloud_entry(self, hass: HomeAssistant, setup_services, cloud_client):
        return _attach_cloud_entry(hass, 0, cloud_client)

    @pytest.fixture
    def local_web_client(self, hass: HomeAssistant):
        client = LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
        client._gateways = {"HUB1"}
        client._request = AsyncMock(return_value="success")
        return client

    @pytest.fixture
    def local_web_entry(self, hass: HomeAssistant, setup_services, local_web_client):
        return _attach_entry(hass, 1, local_web_client)

    async def test_cloud_zigbee_services_end_to_end(
        self, hass: HomeAssistant, cloud_entry, cloud_client
    ):
        """云端条目调通 4 个 ZigBeeCtl 服务与 remove_device/add_device ZigBee optarg。"""
        lock_reply = {
            "cmd": 6,
            "data_len": 9,
            "data": [5, 0, 1, 0, 4, 255, 255, 255, 255],
        }
        cloud_client._post_and_parse.return_value = {
            "code": 0,
            "message": {**lock_reply, "pin": "123456", "password": "secret"},
        }
        resp = await hass.services.async_call(
            DOMAIN,
            "zigbee_door_lock_command",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "6e04",
                "zcl": "0x0101",
                "endpoint": 1.0,
                "command": "0x06",
                "command_data": ["0x29", 0, 5],
            },
            blocking=True,
            return_response=True,
        )
        assert resp == lock_reply
        sent = cloud_client._post_and_parse.await_args.args[1]
        assert sent["method"] == "ZigBeeCtl"
        assert sent["params"]["act"] == "ExecuteDoorLockCommand"
        assert json.loads(sent["params"]["actargs"]) == {
            "me": "6e04",
            "zcl": 257,
            "endpoint": 1,
            "command": 6,
            "command_data": [41, 0, 5],
        }

        cloud_client._post_and_parse.return_value = {"code": 0, "message": "success"}
        await hass.services.async_call(
            DOMAIN,
            "zigbee_set_command",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "59ff",
                "zcl": "0xef00",
                "endpoint": 1,
                "command_data": "[33, 0, 0, 33, 1, 107]",
            },
            blocking=True,
        )
        set_sent = cloud_client._post_and_parse.await_args.args[1]
        assert set_sent["params"]["act"] == "SetCommand"
        assert json.loads(set_sent["params"]["actargs"]) == {
            "me": "59ff",
            "zcl": 61184,
            "endpoint": 1,
            "commandData": [33, 0, 0, 33, 1, 107],
        }

        await hass.services.async_call(
            DOMAIN,
            "zigbee_cancel_command",
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, HUB_ID_KEY: "AGT1"},
            blocking=True,
        )
        assert cloud_client._post_and_parse.await_args.args[1]["params"] == {
            "agt": "AGT1",
            "act": "CancelCommand",
        }

        await hass.services.async_call(
            DOMAIN,
            "zigbee_refresh_node_info",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "idx": 14537.0,
            },
            blocking=True,
        )
        refresh_sent = cloud_client._post_and_parse.await_args.args[1]
        assert refresh_sent["params"] == {
            "agt": "AGT1",
            "act": "RefreshNodeInfo",
            "actargs": '{"idx":14537}',
        }

        # remove_device 支持可选 optarg；空串视同未传
        await hass.services.async_call(
            DOMAIN,
            "remove_device",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "6df0",
                "optarg": {"cls": "ZG", "exarg": {"period": 60}},
            },
            blocking=True,
        )
        rm_sent = cloud_client._post_and_parse.await_args.args[1]
        assert rm_sent["method"] == "EpRemove"
        assert rm_sent["params"] == {
            "agt": "AGT1",
            "me": "6df0",
            "optarg": '{"cls":"ZG","exarg":{"period":60}}',
        }

        await hass.services.async_call(
            DOMAIN,
            "remove_device",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "6df0",
                "optarg": "   ",
            },
            blocking=True,
        )
        rm_blank = cloud_client._post_and_parse.await_args.args[1]
        assert rm_blank["params"] == {"agt": "AGT1", "me": "6df0"}

        # zigbee_door_lock_command 接受显式 command_data=None 并归一化为 []
        cloud_client._post_and_parse.return_value = {"code": 0, "message": lock_reply}
        resp_none = await hass.services.async_call(
            DOMAIN,
            "zigbee_door_lock_command",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "idx": 0,
                "zcl": "0x0fa0",
                "endpoint": 1,
                "command": "0x6071",
                "command_data": None,
            },
            blocking=True,
            return_response=True,
        )
        assert resp_none == lock_reply
        none_sent = cloud_client._post_and_parse.await_args.args[1]
        assert json.loads(none_sent["params"]["actargs"]) == {
            "idx": 0,
            "zcl": 4000,
            "endpoint": 1,
            "command": 24689,
            "command_data": [],
        }

        # idx 上界 65535 (0xFFFF) 合法
        cloud_client._post_and_parse.return_value = {"code": 0, "message": "success"}
        await hass.services.async_call(
            DOMAIN,
            "zigbee_refresh_node_info",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "idx": 65535,
            },
            blocking=True,
        )
        max_idx_sent = cloud_client._post_and_parse.await_args.args[1]
        assert max_idx_sent["params"]["actargs"] == '{"idx":65535}'

    async def test_local_web_zigbee_services_and_set_command_unsupported(
        self, hass: HomeAssistant, local_web_entry, local_web_client
    ):
        """本地 Web 支持门锁/取消/刷新三项服务，调用 zigbee_set_command 抛不支持。"""
        local_agt = f"HUB1{LOCAL_WEB_GATEWAY_SUFFIX}"
        lock_reply = {"cmd": 0x6090, "data_len": 2, "data": [2, 2]}
        local_web_client._request.return_value = lock_reply
        resp = await hass.services.async_call(
            DOMAIN,
            "zigbee_door_lock_command",
            {
                ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                HUB_ID_KEY: local_agt,
                DEVICE_ID_KEY: "6e04",
                "zcl": "0x0fa0",
                "endpoint": 1,
                "command": "0x6091",
            },
            blocking=True,
            return_response=True,
        )
        assert resp == lock_reply
        local_web_client._request.assert_awaited_with(
            "ZigBeeCtl",
            {
                "act": "ExecuteDoorLockCommand",
                "actargs": (
                    '{"me":"6e04","zcl":4000,"endpoint":1,'
                    '"command":24721,"command_data":[]}'
                ),
            },
        )

        local_web_client._request.return_value = "success"
        await hass.services.async_call(
            DOMAIN,
            "zigbee_cancel_command",
            {
                ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                HUB_ID_KEY: local_agt,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            "zigbee_refresh_node_info",
            {
                ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                HUB_ID_KEY: local_agt,
                DEVICE_ID_KEY: "all",
            },
            blocking=True,
        )

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "zigbee_set_command",
                {
                    ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                    HUB_ID_KEY: local_agt,
                    DEVICE_ID_KEY: "59ff",
                    "zcl": "0xef00",
                    "endpoint": 1,
                    "command_data": [0x21],
                },
                blocking=True,
            )
        _assert_translated(
            exc_info.value,
            "capability_unsupported",
            {"capability": "zigbee_set_command"},
        )

    async def test_tcp_entry_rejects_all_zigbee_services(
        self, hass: HomeAssistant, setup_services
    ):
        """8888 条目调用全部 ZigBeeCtl 服务均抛 capability_unsupported。"""
        tcp_entry = _attach_entry(
            hass, 2, LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        calls = (
            (
                "zigbee_door_lock_command",
                {
                    HUB_ID_KEY: "A",
                    DEVICE_ID_KEY: "m",
                    "zcl": 257,
                    "endpoint": 1,
                    "command": 6,
                },
                "zigbee_door_lock_command",
            ),
            (
                "zigbee_set_command",
                {
                    HUB_ID_KEY: "A",
                    DEVICE_ID_KEY: "m",
                    "zcl": 0xEF00,
                    "endpoint": 1,
                    "command_data": [1],
                },
                "zigbee_set_command",
            ),
            ("zigbee_cancel_command", {HUB_ID_KEY: "A"}, "zigbee_cancel_command"),
            (
                "zigbee_refresh_node_info",
                {HUB_ID_KEY: "A", DEVICE_ID_KEY: "all"},
                "zigbee_refresh_node_info",
            ),
        )
        for svc, data, cap in calls:
            with pytest.raises(HomeAssistantError) as exc_info:
                await hass.services.async_call(
                    DOMAIN,
                    svc,
                    {ATTR_CONFIG_ENTRY_ID: tcp_entry.entry_id, **data},
                    blocking=True,
                )
            _assert_translated(
                exc_info.value, "capability_unsupported", {"capability": cap}
            )

    @pytest.mark.parametrize(
        ("svc", "bad_data"),
        [
            (
                "zigbee_door_lock_command",
                {HUB_ID_KEY: "AGT1", "zcl": 257, "endpoint": 1, "command": 5},
            ),
            (
                "zigbee_door_lock_command",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "6e04",
                    "zcl": 257,
                    "endpoint": 1,
                    "command": 5,
                    "command_data": ["SECRET_PIN_XYZ"],
                },
            ),
            (
                "zigbee_set_command",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "59ff",
                    "zcl": "0xef00",
                    "endpoint": 1,
                    "command_data": [],
                },
            ),
            (
                "zigbee_set_command",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "59ff",
                    "zcl": "0xef00",
                    "endpoint": 1,
                    "command_data": None,
                },
            ),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1"}),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1", "idx": -1}),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1", "idx": 65536}),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1", "idx": 70000}),
            (
                "remove_device",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "6df0",
                    "optarg": "not-json",
                },
            ),
        ],
        ids=[
            "door_lock_missing_target",
            "door_lock_bad_command_data_no_echo",
            "set_command_empty_data",
            "set_command_none_data",
            "refresh_missing_target",
            "refresh_negative_idx",
            "refresh_idx_65536_overflow",
            "refresh_idx_70000_overflow",
            "remove_device_bad_optarg",
        ],
    )
    async def test_zigbee_service_schemas_reject_invalid_inputs_without_echoing_secret(
        self, hass: HomeAssistant, cloud_entry, cloud_client, svc, bad_data
    ):
        """非法入参由 schema 拦截且错误文案不回显门锁密码原文。"""
        with pytest.raises(vol.Invalid) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **bad_data},
                blocking=True,
            )
        assert "SECRET_PIN_XYZ" not in str(exc_info.value)
        assert "SECRET_PIN_XYZ" not in repr(exc_info.value.__cause__)
        if svc == "zigbee_door_lock_command" and "command_data" in bad_data:
            _assert_no_secret_in_invalid_chain(
                exc_info.value, "SECRET_PIN_XYZ"
            )
        cloud_client._post_and_parse.assert_not_awaited()
