"""F2c-2 云端与本地 Web ZigBeeCtl 及 EpAdd/EpRemove optarg 单元测试。

核对标准：
- 《LifeSmart 云平台服务接口 - ZigBeeAPI.pdf》（v2.4）：
  - p9-12（ZigBeeCtl 请求格式、签名规则与动作表）
  - p11、p15（CancelCommand）
  - p12、p18（RefreshNodeInfo，含 me="all"）
  - p18-22（ExecuteDoorLockCommand 标准 ZCL 0x0101 密码/门卡用户设置、查询、删除）
  - p24-26（SetCommand，仅云端 v2.4 新增，使用 camelCase commandData）
  - p30-35（EpAdd / EpRemove ZigBee optarg 扩展参数与签名串）
  - p42-50（FUKI IO Smart DoorLock 0x0fa0 全部子命令）
- 《LifeSmart 智慧中心本地web服务接口 - ZigBeeAPI.pdf》（v1.0）：
  - p9-11（本地 Web ZigBeeCtl 请求格式与动作表，不含 SetCommand）
  - p14（CancelCommand）、p17（RefreshNodeInfo）
  - p17-21、p34-42（ExecuteDoorLockCommand 标准与 FUKI 门锁）
  - p26-28（EpAdd / EpRemove ZigBee optarg，由 F2d-1 接入本地核心接口）
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp import ClientTimeout
import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.lifesmart_iot.core.client.local_tcp_client import (
    LifeSmartTCPClient,
)
from custom_components.lifesmart_iot.core.client.local_web_client import (
    LifeSmartLocalWebClient,
)
from custom_components.lifesmart_iot.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart_iot.core.client_base import ClientCapability
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
    HTTP_TIMEOUT,
    LOCAL_WEB_GATEWAY_SUFFIX,
)
from custom_components.lifesmart_iot.core.exceptions import LifeSmartAPIError
from custom_components.lifesmart_iot.core.log_redaction import (
    REDACTED,
    VENDOR_DEFAULT_PASSWORD,
    redact_text,
    redact_value,
)

PACKAGE_ROOT = Path(__file__).resolve().parents[2]

_TICK = 1541398596
_USER_SUFFIX = (
    f",time:{_TICK},userid:1111111,usertoken:USERTOKEN_XXXXXXXX"
    ",appkey:APPKEY_XXXXXXXX,apptoken:APPTOKEN_XXXXXXXX"
)

ZIGBEE_CAPABILITIES = (
    ClientCapability.ZIGBEE_DOOR_LOCK_COMMAND,
    ClientCapability.ZIGBEE_SET_COMMAND,
    ClientCapability.ZIGBEE_CANCEL_COMMAND,
    ClientCapability.ZIGBEE_REFRESH_NODE_INFO,
)

LOCAL_ZIGBEE_CAPABILITIES = (
    ClientCapability.ZIGBEE_DOOR_LOCK_COMMAND,
    ClientCapability.ZIGBEE_CANCEL_COMMAND,
    ClientCapability.ZIGBEE_REFRESH_NODE_INFO,
)

# report.md §7.2 严禁实现的全部 ZigBee 运维/诊断/危险动作
FORBIDDEN_ZIGBEE_ACTS = (
    "ListNodes",
    "GetNodeInfo",
    "SoftReboot",
    "Reset",
    "GetNodeRSSI",
    "GetNodeTopology",
    "IsFailedNode",
    "Diagnostics",
    "RequestValue",
    "UpdateNetworkChannel",
    "SetValue",
    "StartOta",
    "UpgradeModuleFW",
    "Native",
)


def _make_cloud_client(hass) -> LifeSmartOpenAPIClient:
    return LifeSmartOpenAPIClient(
        hass,
        "AUTO",
        "APPKEY_XXXXXXXX",
        "APPTOKEN_XXXXXXXX",
        "USERTOKEN_XXXXXXXX",
        "1111111",
    )


def _make_local_web_client(
    hass, gateways: set[str] | None = None
) -> LifeSmartLocalWebClient:
    client = LifeSmartLocalWebClient(
        hass, "192.0.2.10", 8008, "admin", "FAKE-Local-Pass"
    )
    client._gateways = gateways
    return client


def _patch_cloud_wire(
    client: LifeSmartOpenAPIClient,
    response_message,
    *,
    code: int = 0,
    tick: int = _TICK,
):
    requests: list[tuple[str, dict]] = []

    async def fake_post(
        url: str,
        data: str,
        headers: dict,
        *,
        timeout: float = HTTP_TIMEOUT,
    ) -> str:
        requests.append((url, json.loads(data)))
        return json.dumps({"id": tick, "code": code, "message": response_message})

    return (
        requests,
        patch.object(client, "_post_async", side_effect=fake_post),
        patch(
            "custom_components.lifesmart_iot.core.client.openapi_client.time.time",
            return_value=tick,
        ),
    )


def _assert_cloud_request(
    requests: list[tuple[str, dict]],
    *,
    url: str,
    method: str,
    expected_sdata: str,
    params: dict,
    tick: int = _TICK,
) -> None:
    assert len(requests) == 1
    actual_url, body = requests[0]
    assert actual_url == url
    assert body == {
        "id": tick,
        "method": method,
        "system": {
            "ver": "1.0",
            "lang": "en",
            "userid": "1111111",
            "appkey": "APPKEY_XXXXXXXX",
            "time": tick,
            "sign": hashlib.md5(expected_sdata.encode("utf-8")).hexdigest(),
        },
        "params": params,
    }


def _patch_local_http(response_message, *, code: int = 0):
    """替换本地 Web 客户端的 aiohttp session.post，记录 (url, json_body)。"""
    sent: list[tuple[str, dict]] = []

    class _FakeResponse:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def text(self, errors: str = "replace") -> str:
            req_id = sent[-1][1]["id"]
            return json.dumps(
                {"id": req_id, "code": code, "message": response_message}
            )

    class _FakeSession:
        def post(self, url, *, json=None, timeout=None, allow_redirects=False):
            sent.append((url, json))
            return _FakeResponse()

    return (
        sent,
        patch(
            "custom_components.lifesmart_iot.core.client.local_web_client."
            "async_get_clientsession",
            return_value=_FakeSession(),
        ),
    )


class TestCloudZigBeeCtl:
    """云端 ZigBeeCtl 全部用户态动作：URL、请求体 JSON、签名串与返回值。"""

    @pytest.mark.asyncio
    async def test_execute_door_lock_set_pin_standard_zcl(self, hass):
        """ExecuteDoorLockCommand（云端 ZigBee PDF p18-19）：设置门锁密码用户。"""
        client = _make_cloud_client(hass)
        cmd_bytes = [
            0x29, 0, 5, 0x28, 1, 0x30, 0, 0x10, 4,
            0x10, 0x32, 0x10, 0x32, 0x10, 0x32, 0x10, 0x34,
        ]
        reply = {"cmd": 5, "data_len": 1, "data": [0]}
        requests, p_post, p_time = _patch_cloud_wire(client, reply)

        with p_post, p_time:
            result = await client.async_zigbee_door_lock_command(
                "A3MAAABPADIQRzUwNTE5Mw",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=5,
                command_data=cmd_bytes,
            )

        assert result == reply
        expected_actargs = (
            '{"me":"6e04","zcl":257,"endpoint":1,"command":5,'
            '"command_data":[41,0,5,40,1,48,0,16,4,16,50,16,50,16,50,16,52]}'
        )
        expected_sdata = (
            "method:ZigBeeCtl,act:ExecuteDoorLockCommand,"
            f"actargs:{expected_actargs},agt:A3MAAABPADIQRzUwNTE5Mw" + _USER_SUFFIX
        )
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.ZigBeeCtl",
            method="ZigBeeCtl",
            params={
                "agt": "A3MAAABPADIQRzUwNTE5Mw",
                "act": "ExecuteDoorLockCommand",
                "actargs": expected_actargs,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_execute_door_lock_get_and_delete_rfid_by_idx(self, hass):
        """ExecuteDoorLockCommand（云端 ZigBee PDF p20-22）：按 idx 查/删门卡用户。"""
        client = _make_cloud_client(hass)
        reply = {
            "cmd": 0x17,
            "data_len": 9,
            "data": [0xF4, 0, 1, 0, 4, 255, 255, 255, 255],
        }
        requests, p_post, p_time = _patch_cloud_wire(client, reply)

        with p_post, p_time:
            result = await client.async_zigbee_door_lock_command(
                "AGT_1",
                idx=14537,
                zcl=0x0101,
                endpoint=1,
                command=0x17,
                command_data=[0x29, 0, 0xF4],
            )

        assert result == reply
        expected_actargs = (
            '{"idx":14537,"zcl":257,"endpoint":1,"command":23,'
            '"command_data":[41,0,244]}'
        )
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.ZigBeeCtl",
            method="ZigBeeCtl",
            params={
                "agt": "AGT_1",
                "act": "ExecuteDoorLockCommand",
                "actargs": expected_actargs,
            },
            expected_sdata=(
                "method:ZigBeeCtl,act:ExecuteDoorLockCommand,"
                f"actargs:{expected_actargs},agt:AGT_1" + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    async def test_execute_door_lock_fuki_query_info_empty_data(self, hass):
        """ExecuteDoorLockCommand（云端 ZigBee PDF p45-46）：FUKI 查询允许空 command_data。"""
        client = _make_cloud_client(hass)
        reply = {"cmd": 0x6070, "data_len": 2, "data": [1, 2]}
        requests, p_post, p_time = _patch_cloud_wire(client, reply)

        with p_post, p_time:
            result = await client.async_zigbee_door_lock_command(
                "AGT_FUKI",
                me="6e04",
                zcl=0x0FA0,
                endpoint=1,
                command=0x6071,
                command_data=[],
            )

        assert result == reply
        expected_actargs = (
            '{"me":"6e04","zcl":4000,"endpoint":1,"command":24689,"command_data":[]}'
        )
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.ZigBeeCtl",
            method="ZigBeeCtl",
            params={
                "agt": "AGT_FUKI",
                "act": "ExecuteDoorLockCommand",
                "actargs": expected_actargs,
            },
            expected_sdata=(
                "method:ZigBeeCtl,act:ExecuteDoorLockCommand,"
                f"actargs:{expected_actargs},agt:AGT_FUKI" + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    async def test_set_command_uses_camelcase_commandData(self, hass):
        """SetCommand（云端 ZigBee PDF v2.4 p24-26）：使用 commandData 且完整参与签名。"""
        client = _make_cloud_client(hass)
        payload_bytes = [
            0x21, 0x00, 0x00, 0x21, 0x01, 0x6B, 0x21, 0x01, 0x00, 0x20, 0x01
        ]
        requests, p_post, p_time = _patch_cloud_wire(client, "success")

        with p_post, p_time:
            result = await client.async_zigbee_set_command(
                "AGT_1",
                me="59ff",
                zcl=0xEF00,
                endpoint=1,
                command_data=payload_bytes,
            )

        assert result == 0
        expected_actargs = (
            '{"me":"59ff","zcl":61184,"endpoint":1,'
            '"commandData":[33,0,0,33,1,107,33,1,0,32,1]}'
        )
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.ZigBeeCtl",
            method="ZigBeeCtl",
            params={
                "agt": "AGT_1",
                "act": "SetCommand",
                "actargs": expected_actargs,
            },
            expected_sdata=(
                "method:ZigBeeCtl,act:SetCommand,"
                f"actargs:{expected_actargs},agt:AGT_1" + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    async def test_cancel_command_omits_actargs(self, hass):
        """CancelCommand（云端 ZigBee PDF p11、p15）：不发送 actargs。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_cloud_wire(client, "success")

        with p_post, p_time:
            result = await client.async_zigbee_cancel_command("A3MAAABPADIQRzUwNTE5Mw")

        assert result == 0
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.ZigBeeCtl",
            method="ZigBeeCtl",
            params={
                "agt": "A3MAAABPADIQRzUwNTE5Mw",
                "act": "CancelCommand",
            },
            expected_sdata=(
                "method:ZigBeeCtl,act:CancelCommand,agt:A3MAAABPADIQRzUwNTE5Mw"
                + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("target_kwargs", "expected_actargs"),
        [
            ({"me": "6e04"}, '{"me":"6e04"}'),
            ({"me": "all"}, '{"me":"all"}'),
            ({"idx": 14537}, '{"idx":14537}'),
        ],
        ids=["single_me", "all_devices", "node_idx"],
    )
    async def test_refresh_node_info(self, hass, target_kwargs, expected_actargs):
        """RefreshNodeInfo（云端 ZigBee PDF p12、p18）：支持 me、me='all' 与 idx。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_cloud_wire(client, "success")

        with p_post, p_time:
            result = await client.async_zigbee_refresh_node_info(
                "AGT_1", **target_kwargs
            )

        assert result == 0
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.ZigBeeCtl",
            method="ZigBeeCtl",
            params={
                "agt": "AGT_1",
                "act": "RefreshNodeInfo",
                "actargs": expected_actargs,
            },
            expected_sdata=(
                "method:ZigBeeCtl,act:RefreshNodeInfo,"
                f"actargs:{expected_actargs},agt:AGT_1" + _USER_SUFFIX
            ),
        )


class TestCloudEpAddEpRemoveZigBeeOptarg:
    """云端 EpAdd / EpRemove ZigBee optarg 扩展参数与向后兼容性。"""

    @pytest.mark.asyncio
    async def test_ep_add_zigbee_optarg_matches_pdf_p30_32(self, hass):
        """EpAdd（云端 ZigBee PDF p30-32）：optarg 序列化参与签名并返回 me + zg_nodeid。"""
        client = _make_cloud_client(hass)
        optarg = {"cls": "ZG", "exarg": {"period": 60}}
        optarg_str = '{"cls":"ZG","exarg":{"period":60}}'
        requests, p_post, p_time = _patch_cloud_wire(
            client, {"me": "6df0", "zg_nodeid": 14537}
        )

        with p_post, p_time:
            result = await client.async_add_device("A3MAAABPADIQRzUwNTE5Mw", optarg)

        assert result == {"me": "6df0", "zg_nodeid": 14537}
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpAdd",
            method="EpAdd",
            params={
                "agt": "A3MAAABPADIQRzUwNTE5Mw",
                "optarg": optarg_str,
            },
            expected_sdata=(
                f"method:EpAdd,agt:A3MAAABPADIQRzUwNTE5Mw,optarg:{optarg_str}"
                + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    async def test_ep_remove_without_optarg_is_byte_identical(self, hass):
        """EpRemove（云平台 PDF p32-33）：不传 optarg 或传空串时与旧请求逐字节一致。"""
        client = _make_cloud_client(hass)
        for optarg in (None, "", "   "):
            requests, p_post, p_time = _patch_cloud_wire(client, "success")
            with p_post, p_time:
                if optarg is None:
                    result = await client.async_remove_device(
                        "A3EAAABdADQQXXXXXXXXXX", "2832"
                    )
                else:
                    result = await client.async_remove_device(
                        "A3EAAABdADQQXXXXXXXXXX", "2832", optarg
                    )
            assert result == 0
            _assert_cloud_request(
                requests,
                url="https://api.ilifesmart.com/app/api.EpRemove",
                method="EpRemove",
                params={"agt": "A3EAAABdADQQXXXXXXXXXX", "me": "2832"},
                expected_sdata=(
                    "method:EpRemove,agt:A3EAAABdADQQXXXXXXXXXX,me:2832"
                    + _USER_SUFFIX
                ),
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("optarg", "expected_str"),
        [
            (
                {"cls": "ZG", "exarg": {"period": 60}},
                '{"cls":"ZG","exarg":{"period":60}}',
            ),
            (
                {"cls": "ZG", "exarg": {"period": 30, "idx": 14537}},
                '{"cls":"ZG","exarg":{"period":30,"idx":14537}}',
            ),
            (
                '{"cls":"ZG","exarg":{"period":60}}',
                '{"cls":"ZG","exarg":{"period":60}}',
            ),
        ],
        ids=["dict_period", "dict_period_and_idx", "json_string"],
    )
    async def test_ep_remove_zigbee_optarg_matches_pdf_p33_35(
        self, hass, optarg, expected_str
    ):
        """EpRemove（云端 ZigBee PDF p33-35）：带 ZigBee optarg 正确序列化并签名。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_cloud_wire(client, "success")

        with p_post, p_time:
            result = await client.async_remove_device(
                "A3MAAABPADIQRzUwNTE5Mw", "6df0", optarg
            )

        assert result == 0
        _assert_cloud_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpRemove",
            method="EpRemove",
            params={
                "agt": "A3MAAABPADIQRzUwNTE5Mw",
                "me": "6df0",
                "optarg": expected_str,
            },
            expected_sdata=(
                "method:EpRemove,agt:A3MAAABPADIQRzUwNTE5Mw,me:6df0,"
                f"optarg:{expected_str}" + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("optarg", "expected_timeout"),
        [
            ({"cls": "ZG"}, 75),
            ({"cls": "ZG", "exarg": {"period": 60}}, 75),
            ({"cls": "ZG", "exarg": {"period": 254}}, 269),
            ({"cls": "ZG", "exarg": {"period": 9999}}, 269),
            ('{"cls":"zg","exarg":{"period":0}}', 75),
            ({"cls": "SL_SC_BM", "exarg": {"warning_duration": 60}}, HTTP_TIMEOUT),
            (None, HTTP_TIMEOUT),
        ],
        ids=[
            "zg_default_60",
            "zg_period_60",
            "zg_period_254",
            "zg_period_clamped_254",
            "zg_json_str_non_positive",
            "non_zigbee_cls",
            "no_optarg",
        ],
    )
    async def test_ep_add_http_timeout_matches_zigbee_pdf_p31(
        self, hass, optarg, expected_timeout
    ):
        """EpAdd 按 ZigBeeAPI PDF v2.4 p31 放宽 ClientTimeout，非 ZigBee 维持默认。"""
        client = _make_cloud_client(hass)
        captured_timeouts: list[ClientTimeout] = []

        class _FakeResponse:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def raise_for_status(self) -> None:
                return None

            async def text(self) -> str:
                return json.dumps({"code": 0, "message": {"me": "6df0"}})

        class _FakeSession:
            def post(self, url, *, data=None, headers=None, timeout=None):
                captured_timeouts.append(timeout)
                return _FakeResponse()

        with patch(
            "custom_components.lifesmart_iot.core.client.openapi_client."
            "async_get_clientsession",
            return_value=_FakeSession(),
        ):
            result = await client.async_add_device("AGT_1", optarg)

        assert result == {"me": "6df0"}
        assert captured_timeouts == [ClientTimeout(total=expected_timeout)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("optarg", "expected_timeout"),
        [
            ({"cls": "ZG"}, 45),
            ({"cls": "ZG", "exarg": {"period": 60}}, 75),
            ({"cls": "ZG", "exarg": {"period": 999}}, 75),
            ('{"cls":"ZG","exarg":{"period":5}}', HTTP_TIMEOUT),
            (None, HTTP_TIMEOUT),
        ],
        ids=[
            "zg_default_30",
            "zg_period_60",
            "zg_period_clamped_60",
            "zg_short_period_floor_http_timeout",
            "no_optarg",
        ],
    )
    async def test_ep_remove_http_timeout_matches_zigbee_pdf_p34(
        self, hass, optarg, expected_timeout
    ):
        """EpRemove 按 ZigBeeAPI PDF v2.4 p34 放宽 ClientTimeout，无 optarg 维持默认。"""
        client = _make_cloud_client(hass)
        captured_timeouts: list[ClientTimeout] = []

        class _FakeResponse:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def raise_for_status(self) -> None:
                return None

            async def text(self) -> str:
                return json.dumps({"code": 0, "message": "success"})

        class _FakeSession:
            def post(self, url, *, data=None, headers=None, timeout=None):
                captured_timeouts.append(timeout)
                return _FakeResponse()

        with patch(
            "custom_components.lifesmart_iot.core.client.openapi_client."
            "async_get_clientsession",
            return_value=_FakeSession(),
        ):
            if optarg is None:
                result = await client.async_remove_device("AGT_1", "6df0")
            else:
                result = await client.async_remove_device("AGT_1", "6df0", optarg)

        assert result == 0
        assert captured_timeouts == [ClientTimeout(total=expected_timeout)]

    @pytest.mark.asyncio
    async def test_ep_add_zigbee_timeout_error_reports_actual_timeout(self, hass):
        """ZigBee EpAdd 发生 TimeoutError 时，错误提示输出实际超时秒数而非固定 30 秒。"""
        client = _make_cloud_client(hass)

        class _TimeoutSession:
            def post(self, url, *, data=None, headers=None, timeout=None):
                raise TimeoutError

        with (
            patch(
                "custom_components.lifesmart_iot.core.client.openapi_client."
                "async_get_clientsession",
                return_value=_TimeoutSession(),
            ),
            pytest.raises(LifeSmartAPIError, match="75 秒"),
        ):
            await client.async_add_device(
                "AGT_1", {"cls": "ZG", "exarg": {"period": 60}}
            )


class TestLocalWebZigBeeCtl:
    """本地 Web ZigBeeCtl（本地 ZigBeeAPI PDF v1.0 p9-42）。"""

    @pytest.mark.asyncio
    async def test_local_execute_door_lock_command(self, hass):
        """ExecuteDoorLockCommand（本地 ZigBee PDF p17-21、p34-42）：params 不含 agt。"""
        client = _make_local_web_client(hass, gateways={"HUB_LOCAL"})
        reply = {"cmd": 6, "data_len": 9, "data": [5, 0, 1, 0, 4, 255, 255, 255, 255]}
        sent, p_http = _patch_local_http(reply)

        with p_http:
            result = await client.async_zigbee_door_lock_command(
                f"HUB_LOCAL{LOCAL_WEB_GATEWAY_SUFFIX}",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=6,
                command_data=[0x29, 0, 5],
            )

        assert result == reply
        assert len(sent) == 1
        url, body = sent[0]
        assert url == "http://192.0.2.10:8008/mgaweb/api.ZigBeeCtl"
        assert body["method"] == "ZigBeeCtl"
        assert body["params"] == {
            "act": "ExecuteDoorLockCommand",
            "actargs": (
                '{"me":"6e04","zcl":257,"endpoint":1,"command":6,'
                '"command_data":[41,0,5]}'
            ),
        }
        assert "agt" not in body["params"]

    @pytest.mark.asyncio
    async def test_local_cancel_command(self, hass):
        """CancelCommand（本地 ZigBee PDF p14）：仅发 act，不含 actargs 与 agt。"""
        client = _make_local_web_client(hass, gateways={"HUB_LOCAL"})
        sent, p_http = _patch_local_http("success")

        with p_http:
            result = await client.async_zigbee_cancel_command(
                f"HUB_LOCAL{LOCAL_WEB_GATEWAY_SUFFIX}"
            )

        assert result == 0
        url, body = sent[0]
        assert url == "http://192.0.2.10:8008/mgaweb/api.ZigBeeCtl"
        assert body["method"] == "ZigBeeCtl"
        assert body["params"] == {"act": "CancelCommand"}

    @pytest.mark.asyncio
    async def test_local_refresh_node_info(self, hass):
        """RefreshNodeInfo（本地 ZigBee PDF p17）：支持 me='all' 与 idx。"""
        client = _make_local_web_client(hass, gateways={"HUB_LOCAL"})
        sent, p_http = _patch_local_http("success")

        with p_http:
            res1 = await client.async_zigbee_refresh_node_info(
                f"HUB_LOCAL{LOCAL_WEB_GATEWAY_SUFFIX}", me="all"
            )
            res2 = await client.async_zigbee_refresh_node_info(
                f"HUB_LOCAL{LOCAL_WEB_GATEWAY_SUFFIX}", idx=14537
            )

        assert res1 == 0
        assert res2 == 0
        assert sent[0][1]["params"] == {
            "act": "RefreshNodeInfo",
            "actargs": '{"me":"all"}',
        }
        assert sent[1][1]["params"] == {
            "act": "RefreshNodeInfo",
            "actargs": '{"idx":14537}',
        }

    @pytest.mark.asyncio
    async def test_local_foreign_gateway_rejected_before_http(self, hass):
        """跨网关 agt 经 _real_gateway 拦截报 foreign_hub_device，绝不发出 HTTP 请求。"""
        client = _make_local_web_client(hass, gateways={"HUB_A"})
        sent, p_http = _patch_local_http("success")

        foreign_agt = f"HUB_B{LOCAL_WEB_GATEWAY_SUFFIX}"
        invocations = (
            lambda: client.async_zigbee_cancel_command(foreign_agt),
            lambda: client.async_zigbee_refresh_node_info(foreign_agt, me="6e04"),
            lambda: client.async_zigbee_door_lock_command(
                foreign_agt,
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=6,
                command_data=[0x29, 0, 5],
            ),
        )
        with p_http:
            for invoke in invocations:
                with pytest.raises(HomeAssistantError) as exc_info:
                    await invoke()
                assert exc_info.value.translation_domain == DOMAIN
                assert exc_info.value.translation_key == "foreign_hub_device"
                assert exc_info.value.translation_placeholders == {"agt": foreign_agt}

        assert sent == []

    @pytest.mark.asyncio
    async def test_local_set_command_unsupported_per_pdf_v1_0(self, hass):
        """本地 Web ZigBeeAPI PDF v1.0 未定义 SetCommand，调用须抛 capability_unsupported。"""
        client = _make_local_web_client(hass, gateways={"HUB_LOCAL"})
        assert not client.supports(ClientCapability.ZIGBEE_SET_COMMAND)

        with pytest.raises(HomeAssistantError) as exc_info:
            await client.async_zigbee_set_command(
                f"HUB_LOCAL{LOCAL_WEB_GATEWAY_SUFFIX}",
                me="59ff",
                zcl=0xEF00,
                endpoint=1,
                command_data=[0x21, 0x00],
            )
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "capability_unsupported"
        assert exc_info.value.translation_placeholders == {
            "capability": ClientCapability.ZIGBEE_SET_COMMAND.value
        }


class TestZigBeeCapabilitiesAndWhitelistGuards:
    """三通道能力矩阵、§7.2 白名单拦截与源码守卫。"""

    def test_capability_matrix_across_three_channels(self, hass):
        """云端支持 4 项、本地 Web 支持 3 项（无 SetCommand）、8888 全不支持。"""
        cloud = _make_cloud_client(hass)
        local_web = _make_local_web_client(hass)
        tcp = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")

        for cap in ZIGBEE_CAPABILITIES:
            assert cloud.supports(cap), f"云端应支持 {cap}"
            assert not tcp.supports(cap), f"8888 不应支持 {cap}"
        for cap in LOCAL_ZIGBEE_CAPABILITIES:
            assert local_web.supports(cap), f"本地 Web 应支持 {cap}"
        assert not local_web.supports(ClientCapability.ZIGBEE_SET_COMMAND)
        # F2d-1 已接通本地 Web 的 EpAdd / EpRemove（含 ZigBee optarg）
        assert local_web.supports(ClientCapability.ADD_DEVICE)
        assert local_web.supports(ClientCapability.REMOVE_DEVICE)

    @pytest.mark.asyncio
    async def test_tcp_client_raises_capability_unsupported_for_all_zigbee_ops(self):
        """8888 客户端调用全部 ZigBeeCtl 能力时统一抛 capability_unsupported。"""
        tcp = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        invocations = (
            (
                ClientCapability.ZIGBEE_DOOR_LOCK_COMMAND,
                lambda: tcp.async_zigbee_door_lock_command(
                    "agt", me="6e04", zcl=0x0101, endpoint=1, command=6
                ),
            ),
            (
                ClientCapability.ZIGBEE_SET_COMMAND,
                lambda: tcp.async_zigbee_set_command(
                    "agt",
                    me="59ff",
                    zcl=0xEF00,
                    endpoint=1,
                    command_data=[0x21],
                ),
            ),
            (
                ClientCapability.ZIGBEE_CANCEL_COMMAND,
                lambda: tcp.async_zigbee_cancel_command("agt"),
            ),
            (
                ClientCapability.ZIGBEE_REFRESH_NODE_INFO,
                lambda: tcp.async_zigbee_refresh_node_info("agt", me="6e04"),
            ),
        )
        for cap, invoke in invocations:
            with pytest.raises(HomeAssistantError) as exc_info:
                await invoke()
            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == "capability_unsupported"
            assert exc_info.value.translation_placeholders == {
                "capability": cap.value
            }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "forbidden_act", [*FORBIDDEN_ZIGBEE_ACTS, "", "UnknownAction"]
    )
    async def test_cloud_and_local_whitelists_reject_forbidden_acts(
        self, hass, forbidden_act
    ):
        """云端与本地 ZigBeeCtl 内部调度均显式白名单拒绝全部 §7.2 禁止动作。"""
        cloud = _make_cloud_client(hass)
        local_web = _make_local_web_client(hass, gateways={"HUB"})
        cloud._post_async = AsyncMock()
        local_web._request = AsyncMock()

        with pytest.raises(ValueError, match="不允许"):
            await cloud._async_zigbee_ctl("AGT", forbidden_act)
        with pytest.raises(ValueError, match="不允许"):
            await local_web._async_zigbee_ctl("HUB", forbidden_act)

        cloud._post_async.assert_not_awaited()
        local_web._request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_local_whitelist_also_rejects_set_command(self, hass):
        """本地 Web 白名单显式拒绝 SetCommand。"""
        local_web = _make_local_web_client(hass, gateways={"HUB"})
        local_web._request = AsyncMock()

        with pytest.raises(ValueError, match="不允许"):
            await local_web._async_zigbee_ctl(
                "HUB",
                "SetCommand",
                {"me": "59ff", "zcl": 0xEF00, "endpoint": 1, "commandData": [1]},
            )
        local_web._request.assert_not_awaited()

    def test_no_public_passthrough_and_forbidden_acts_absent_from_source(self, hass):
        """绝不暴露任意 act 透传公开方法，且 §7.2 禁止动作名不出现在生产源码中。"""
        cloud = _make_cloud_client(hass)
        local_web = _make_local_web_client(hass)
        assert not hasattr(cloud, "async_zigbee_ctl")
        assert not hasattr(local_web, "async_zigbee_ctl")

        checked_files = (
            *sorted((PACKAGE_ROOT / "core" / "client").rglob("*.py")),
            PACKAGE_ROOT / "core" / "client_base.py",
            PACKAGE_ROOT / "core" / "client_capabilities.py",
            PACKAGE_ROOT / "core" / "client_device_commands.py",
            PACKAGE_ROOT / "core" / "client_optional_capabilities.py",
            *sorted((PACKAGE_ROOT / "services").rglob("*.py")),
            PACKAGE_ROOT / "services.yaml",
        )
        for path in checked_files:
            content = path.read_text(encoding="utf-8")
            # Python 标准库异常名 ConnectionResetError 含 Reset 子串，剔除后仍严格拦截 Reset
            scan_content = content.replace("ConnectionResetError", "")
            for forbidden in FORBIDDEN_ZIGBEE_ACTS:
                assert (
                    forbidden not in scan_content
                ), f"禁止动作 {forbidden} 不得出现在 {path.name}"


class TestDoorLockCredentialSecurity:
    """门锁密码 / PIN / IC 凭据安全红线与日志脱敏校验。"""

    @pytest.mark.asyncio
    async def test_cloud_door_lock_request_and_fuki_query_response_never_logged(
        self, hass, caplog
    ):
        """云端门锁设置与 FUKI 0x6061 查询返回中的明文 PIN 字节绝不进入日志。"""
        client = _make_cloud_client(hass)
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        # 含虚构 PIN '7391' (ASCII 55, 51, 57, 49) 的设置载荷
        set_bytes = [
            0x29, 0, 5, 0x28, 1, 0x30, 0, 0x10, 4,
            0x10, 55, 0x10, 51, 0x10, 57, 0x10, 49,
        ]
        requests1, p_post1, p_time1 = _patch_cloud_wire(
            client, {"cmd": 5, "data_len": 1, "data": [0]}
        )
        with p_post1, p_time1:
            await client.async_zigbee_door_lock_command(
                "AGT_LOCK",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=5,
                command_data=set_bytes,
            )
        assert len(requests1) == 1
        assert "55,16,51,16,57,16,49" not in caplog.text
        assert "55, 16, 51" not in caplog.text
        assert REDACTED in caplog.text

        # FUKI 0x6061 查询响应（云端 ZigBee PDF p44）：data 尾部含明文 ASCII PIN
        caplog.clear()
        fuki_reply = {
            "cmd": 0x6060,
            "data_len": 19,
            "data": [1, 0, 11, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5, 4, 55, 51, 57, 49],
        }
        requests2, p_post2, p_time2 = _patch_cloud_wire(client, fuki_reply)
        with p_post2, p_time2:
            result = await client.async_zigbee_door_lock_command(
                "AGT_LOCK",
                me="6e04",
                zcl=0x0FA0,
                endpoint=1,
                command=0x6061,
                command_data=[0x29, 0x00, 0x0B],
            )
        assert len(requests2) == 1
        assert result == fuki_reply
        assert "55, 51, 57, 49" not in caplog.text
        assert "55,51,57,49" not in caplog.text
        assert REDACTED in caplog.text

    @pytest.mark.asyncio
    async def test_sensitive_payload_redacts_all_params_not_only_actargs(
        self, hass, caplog
    ):
        """_async_call_api(sensitive_payload=True) 统一遮蔽全部 params 敏感载荷。"""
        client = _make_cloud_client(hass)
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        requests, p_post, p_time = _patch_cloud_wire(client, {"secret": "RESP_999"})
        with p_post, p_time:
            await client._async_call_api(
                "CustomSecretOp",
                {"custom_secret": "TOP_SECRET_999", "extra": "PLAIN_LEAK_888"},
                sensitive_payload=True,
            )

        assert len(requests) == 1
        assert "TOP_SECRET_999" not in caplog.text
        assert "PLAIN_LEAK_888" not in caplog.text
        assert "RESP_999" not in caplog.text
        assert REDACTED in caplog.text

    @pytest.mark.asyncio
    async def test_cloud_and_local_door_lock_errors_never_echo_pin(
        self, hass, caplog
    ):
        """门锁请求失败时，服务端原始消息中的 PIN 不进日志也不进异常文案。"""
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        cloud = _make_cloud_client(hass)
        _, p_post, p_time = _patch_cloud_wire(
            cloud, "duplicate pin SECRET_7391", code=10009
        )
        with p_post, p_time, pytest.raises(LifeSmartAPIError) as cloud_err:
            await cloud.async_zigbee_door_lock_command(
                "AGT_LOCK",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=5,
                command_data=[0x29, 0, 5, 55, 51, 57, 49],
            )
        assert "SECRET_7391" not in str(cloud_err.value)
        assert "SECRET_7391" not in caplog.text

        caplog.clear()
        local_web = _make_local_web_client(hass, gateways={"HUB_LOCAL"})
        _, p_http = _patch_local_http("duplicate pin SECRET_7391", code=10009)
        with p_http, pytest.raises(LifeSmartAPIError) as local_err:
            await local_web.async_zigbee_door_lock_command(
                f"HUB_LOCAL{LOCAL_WEB_GATEWAY_SUFFIX}",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=5,
                command_data=[0x29, 0, 5, 55, 51, 57, 49],
            )
        assert "SECRET_7391" not in str(local_err.value)
        assert "SECRET_7391" not in caplog.text

    @pytest.mark.asyncio
    async def test_invalid_command_data_error_does_not_echo_secret(self, hass):
        """非法 command_data 校验报错不回显用户输入内容。"""
        cloud = _make_cloud_client(hass)
        with pytest.raises(ValueError) as exc_info:
            await cloud.async_zigbee_door_lock_command(
                "AGT_LOCK",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=5,
                command_data="SECRET_PIN_9876",  # type: ignore[arg-type]
            )
        assert "SECRET_PIN_9876" not in str(exc_info.value)

        with pytest.raises(ValueError) as exc_info2:
            await cloud.async_zigbee_door_lock_command(
                "AGT_LOCK",
                me="6e04",
                zcl=0x0101,
                endpoint=1,
                command=5,
                command_data=[999999],
            )
        assert "999999" not in str(exc_info2.value)

    def test_log_redaction_covers_door_lock_pin_keys_without_false_positives(self):
        """新增门锁凭据键脱敏生效，且绝不误脱敏 code/data/设备ID/UUID/admin/defPwd。"""
        for key in ("command_data", "pin", "pin_code", "pincode", "passcode"):
            assert redact_value({key: "FAKE-7391"}) == {key: REDACTED}
            assert redact_text(f'{{"{key}": "FAKE-7391", "code": 0}}') == (
                f'{{"{key}": "{REDACTED}", "code": 0}}'
            )

        actargs_text = (
            '{"me":"6e04","zcl":257,"endpoint":1,"command":5,'
            '"command_data":[41,0,5,16,55,16,51]}'
        )
        redacted = redact_text(actargs_text)
        assert "41,0,5" not in redacted
        assert REDACTED in redacted
        assert '"me":"6e04"' in redacted

        # 绝不误脱敏通用 code、device data、UUID、defPwd 与厂商默认密码 admin
        safe_payload = {
            "code": 0,
            "me": "6e04",
            "agt": "AGT_1",
            "uuid": "00000000-fake-0000-0000-000000000001",
            "defPwd": "FAKE-default",
            "pwd": VENDOR_DEFAULT_PASSWORD,
            "data": {"L1": {"type": 129, "val": 1}},
        }
        assert redact_value(safe_payload) is safe_payload
        safe_json = json.dumps(safe_payload)
        assert redact_text(safe_json) == safe_json


class TestZigBeeValidationEdgeCases:
    """ZigBeeCtl 参数边界与异常输入校验。"""

    @pytest.mark.asyncio
    async def test_missing_target_or_invalid_types_rejected(self, hass):
        cloud = _make_cloud_client(hass)
        cloud._post_async = AsyncMock()

        with pytest.raises(ValueError, match="me 和 idx"):
            await cloud.async_zigbee_refresh_node_info("AGT_1")
        with pytest.raises(ValueError, match="idx"):
            await cloud.async_zigbee_refresh_node_info("AGT_1", idx=-1)
        with pytest.raises(ValueError, match="idx"):
            await cloud.async_zigbee_refresh_node_info("AGT_1", idx=65536)
        with pytest.raises(ValueError, match="idx"):
            await cloud.async_zigbee_refresh_node_info("AGT_1", idx=70000)
        with pytest.raises(ValueError, match="idx"):
            await cloud.async_zigbee_refresh_node_info("AGT_1", idx=True)
        with pytest.raises(ValueError, match="command_data 不能为空"):
            await cloud.async_zigbee_set_command(
                "AGT_1", me="59ff", zcl=0xEF00, endpoint=1, command_data=[]
            )
        with pytest.raises(ValueError, match="zcl"):
            await cloud.async_zigbee_set_command(
                "AGT_1", me="59ff", zcl=0x10000, endpoint=1, command_data=[1]
            )
        with pytest.raises(ValueError, match="endpoint"):
            await cloud.async_zigbee_door_lock_command(
                "AGT_1", me="6e04", zcl=0x0101, endpoint=256, command=5
            )
        cloud._post_async.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_idx_16bit_boundaries_accepted(self, hass):
        """16 位 ZigBee 短地址边界 0 与 65535（0xFFFF）均应放行。"""
        cloud = _make_cloud_client(hass)
        for boundary_idx in (0, 0xFFFF):
            requests, p_post, p_time = _patch_cloud_wire(cloud, "success")
            with p_post, p_time:
                res = await cloud.async_zigbee_refresh_node_info(
                    "AGT_1", idx=boundary_idx
                )
            assert res == 0
            assert len(requests) == 1
            assert json.loads(requests[0][1]["params"]["actargs"]) == {
                "idx": boundary_idx
            }
