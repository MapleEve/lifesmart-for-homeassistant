"""F2b 云端 OpenAPI 与云端超级碗补齐接口单元测试。

核对标准：
- 《LifeSmart 云平台服务接口.pdf》：p16-18（签名与错误码）、p22-23（EpAddAgt）、
  p26-27（EpGetAllAgts）、p28-31（EpAdd）、p32-33（EpRemove）、p47-49（SceneSet）、
  p57-61（EpSearchSmart / EpAddSmart）、p62-63（EpGetAgtState）、p64-66（EpCmd）、
  p70-71（EpGetAttrs）、p74-78（EpBatchSet）、p79-84（EpSearchIDev / EpAddIDev）、
  p108-114（NatureCtl）；
- 《LifeSmart 云平台服务接口 - 超级碗.pdf》：p3（10001 固定身份范围）、
  p14-15（AddRemote）、p16-17（DelRemote）、p18-19（SetRemoteName）、
  p29-31（SendRemotesKeys 与二级表不参与签名）、p38-40（GetRemote）、
  p41-42（GetACRemoteState）。
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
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
from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.log_redaction import REDACTED

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
TRANSLATIONS_DIR = PACKAGE_ROOT / "translations"

_TICK = 1447641115
_USER_SUFFIX = (
    f",time:{_TICK},userid:1111111,usertoken:USERTOKEN_XXXXXXXX"
    ",appkey:APPKEY_XXXXXXXX,apptoken:APPTOKEN_XXXXXXXX"
)
_CATALOG_SUFFIX = (
    f",time:{_TICK},userid:10001,usertoken:10001"
    ",appkey:APPKEY_XXXXXXXX,apptoken:APPTOKEN_XXXXXXXX"
)

F2B_CAPABILITIES = (
    ClientCapability.SCENE_SET_ARGS,
    ClientCapability.GET_ALL_AGTS,
    ClientCapability.GET_AGT_STATE,
    ClientCapability.ADD_AGT,
    ClientCapability.ADD_DEVICE,
    ClientCapability.REMOVE_DEVICE,
    ClientCapability.SEARCH_SMART,
    ClientCapability.ADD_SMART,
    ClientCapability.SEARCH_IDEV,
    ClientCapability.ADD_IDEV,
    ClientCapability.EP_CMD,
    ClientCapability.EP_SET_VAR,
    ClientCapability.QUERY_HUB_CONFIG,
    ClientCapability.GET_DEVICE_ATTRS,
    ClientCapability.SET_DEVICE_ATTRS,
    ClientCapability.BATCH_SET,
    ClientCapability.NATURE_CTL,
    ClientCapability.ADD_IR_REMOTE,
    ClientCapability.DEL_IR_REMOTE,
    ClientCapability.SET_IR_REMOTE_NAME,
    ClientCapability.SEND_REMOTES_KEYS,
    ClientCapability.GET_IR_REMOTE,
    ClientCapability.GET_AC_REMOTE_STATE,
)

# report.md §7.2 严禁实现的云端运维/危险与账号注册注销接口
# （PM 2026-12-30 显式豁免解禁：云端 EpSetVar 与云端只读 EpConfigAgt 白名单）
FORBIDDEN_CLOUD_METHODS = (
    "RegisterUser",
    "UnregisterUser",
    "EpDeleteAgt",
    "EpUpgradeAgt",
    "EpRebootAgt",
    "EpGetAgtLatestVersion",
    "EpMaintAgtRM",
    "EpMaintOtaFiles",
    "EpMaintOtaTasks",
    "EpMaintCartFiles",
    "EpTestRssi",
    "RmAuth",
)

# EpConfigAgt 全部 10 个写/复位动作严禁出现在生产代码
FORBIDDEN_EP_CONFIG_AGT_ACTS = (
    "setLocalPermission",
    "setLocalPwd",
    "setTimezone",
    "setLoc",
    "setExSv",
    "operExSv",
    "setNifCfg",
    "setLsiWhitelist",
    "setLsiPolicy",
    "resetRfModule",
)


def _make_cloud_client(hass) -> LifeSmartOpenAPIClient:
    """构造与官方文档范例凭据一致的真实云端客户端。"""
    return LifeSmartOpenAPIClient(
        hass,
        "AUTO",
        "APPKEY_XXXXXXXX",
        "APPTOKEN_XXXXXXXX",
        "USERTOKEN_XXXXXXXX",
        "1111111",
    )


def _patch_wire(client: LifeSmartOpenAPIClient, response_message, *, tick=_TICK):
    """替换最底层 HTTP 发送与时间戳，记录发出的 (url, body_dict)。"""
    requests: list[tuple[str, dict]] = []

    async def fake_post(url: str, data: str, headers: dict) -> str:
        requests.append((url, json.loads(data)))
        return json.dumps({"id": tick, "code": 0, "message": response_message})

    return (
        requests,
        patch.object(client, "_post_async", side_effect=fake_post),
        patch(
            "custom_components.lifesmart_iot.core.client.openapi_client.time.time",
            return_value=tick,
        ),
    )


def _assert_wire_request(
    requests: list[tuple[str, dict]],
    *,
    url: str,
    method: str,
    expected_sdata: str,
    params: dict | None = None,
    userid: str = "1111111",
    tick: int = _TICK,
) -> None:
    """断言唯一一次 HTTP 请求的完整 URL、请求体 JSON 与精确签名串。"""
    assert len(requests) == 1
    actual_url, body = requests[0]
    assert actual_url == url
    expected_body: dict = {
        "id": tick,
        "method": method,
        "system": {
            "ver": "1.0",
            "lang": "en",
            "userid": userid,
            "appkey": "APPKEY_XXXXXXXX",
            "time": tick,
            "sign": hashlib.md5(expected_sdata.encode("utf-8")).hexdigest(),
        },
    }
    if params is not None:
        expected_body["params"] = params
    assert body == expected_body


def _flat_keys(node: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in node.items():
        if isinstance(value, dict):
            keys |= _flat_keys(value, f"{prefix}{key}.")
        else:
            keys.add(f"{prefix}{key}")
    return keys


class TestSignatureExcludeKeys:
    """cloud-fit-11：_async_call_api 签名排除字段机制。"""

    @pytest.mark.asyncio
    async def test_exclude_sign_keys_skips_sdata_but_keeps_params(self, hass):
        """排除字段不进 sdata，剩余参数仍按字母升序拼接，请求体 params 完整保留。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "ok")
        nested = [{"category": "tv", "keys": ["POWER"]}]

        with p_post, p_time:
            await client._async_call_api(
                "SendRemotesKeys",
                {"me": "2735", "keys": nested, "agt": "_3MAAG1nYTAwMDA"},
                api_path="/irapi",
                exclude_sign_keys=("keys",),
            )

        expected_sdata = (
            "method:SendRemotesKeys,agt:_3MAAG1nYTAwMDA,me:2735" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.SendRemotesKeys",
            method="SendRemotesKeys",
            params={"me": "2735", "keys": nested, "agt": "_3MAAG1nYTAwMDA"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_exclude_all_params_leaves_clean_sdata(self, hass):
        """若 params 中的全部键都被排除，sdata 无多余逗号且 params 仍原样发送。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "ok")

        with p_post, p_time:
            await client._async_call_api(
                "CustomMethod",
                {"payload": [{"a": 1}]},
                api_path="/api",
                exclude_sign_keys={"payload"},
            )

        expected_sdata = "method:CustomMethod" + _USER_SUFFIX
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.CustomMethod",
            method="CustomMethod",
            params={"payload": [{"a": 1}]},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_default_exclude_sign_keys_keeps_existing_signature_unchanged(
        self, hass
    ):
        """不传 exclude_sign_keys 或传空集合时，签名串与请求体逐字节不变。"""
        client = _make_cloud_client(hass)
        requests1, p_post1, p_time1 = _patch_wire(client, "ok")
        with p_post1, p_time1:
            await client._async_call_api("EpGet", {"me": "2e97", "agt": "AGT_X"})

        requests2, p_post2, p_time2 = _patch_wire(client, "ok")
        with p_post2, p_time2:
            await client._async_call_api(
                "EpGet",
                {"me": "2e97", "agt": "AGT_X"},
                exclude_sign_keys=(),
            )

        assert requests1 == requests2
        expected_sdata = "method:EpGet,agt:AGT_X,me:2e97" + _USER_SUFFIX
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/api.EpGet",
            method="EpGet",
            params={"me": "2e97", "agt": "AGT_X"},
            expected_sdata=expected_sdata,
        )


class TestCloudPlatformF2bAPIs:
    """云平台服务接口补齐：逐项核对 URL、请求体、签名原始串与返回值。"""

    @pytest.mark.asyncio
    async def test_scene_set_with_type_and_rgbw(self, hass):
        """SceneSet（云平台 PDF p47-49）：兼容可选 type 与 RGBW。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "success")

        with p_post, p_time:
            result = await client.async_set_scene(
                "AGT_XXXXXXXX",
                "aaaaaaaa",
                scene_type=0xFF,
                rgbw=0x00FF0000,
            )

        assert result == 0
        # ASCII 升序：RGBW (0x52) < agt (0x61) < id (0x69) < type (0x74)
        expected_sdata = (
            "method:SceneSet,RGBW:16711680,agt:AGT_XXXXXXXX,id:aaaaaaaa,type:255"
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.SceneSet",
            method="SceneSet",
            params={
                "agt": "AGT_XXXXXXXX",
                "id": "aaaaaaaa",
                "type": 255,
                "RGBW": 16711680,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_scene_set_without_extra_args_unchanged(self, hass):
        """SceneSet（云平台 PDF p47-48）：不传 type/rgbw 时请求体完全不变。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "success")

        with p_post, p_time:
            result = await client.async_set_scene("AGT_XXXXXXXX", "aaaaaaaa")

        assert result == 0
        expected_sdata = "method:SceneSet,agt:AGT_XXXXXXXX,id:aaaaaaaa" + _USER_SUFFIX
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.SceneSet",
            method="SceneSet",
            params={"agt": "AGT_XXXXXXXX", "id": "aaaaaaaa"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_get_all_agts(self, hass):
        """EpGetAllAgts（云平台 PDF p26-27）：无 params，返回中枢列表。"""
        client = _make_cloud_client(hass)
        payload = [
            {
                "agt": "A3EAAABdADQQXXXXXXXXXXX",
                "name": "我的智慧中心",
                "agt_ver": "1.0.33p1",
                "stat": 1,
                "tmzone": 8,
            }
        ]
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_get_all_agts()

        assert result == payload
        expected_sdata = "method:EpGetAllAgts" + _USER_SUFFIX
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpGetAllAgts",
            method="EpGetAllAgts",
            params=None,
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_get_agt_state(self, hass):
        """EpGetAgtState（云平台 PDF p62-63）：查询智慧中心在线状态与版本。"""
        client = _make_cloud_client(hass)
        payload = {"state": 2, "agt_ver": "1.0.68p8", "name": "智慧中心MINIV2"}
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_get_agt_state("AGT_XXXXXXXX")

        assert result == payload
        expected_sdata = "method:EpGetAgtState,agt:AGT_XXXXXXXX" + _USER_SUFFIX
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpGetAgtState",
            method="EpGetAgtState",
            params={"agt": "AGT_XXXXXXXX"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_add_agt(self, hass):
        """EpAddAgt（云平台 PDF p22-23）：按 sn 与 name 增加智慧中心。"""
        client = _make_cloud_client(hass)
        payload = [{"agt": "A3EAAABdADQQXXXXXXXXXXX", "name": "我的智慧中心"}]
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_add_agt("xxxxxxxx", "xxx")

        assert result == payload
        expected_sdata = "method:EpAddAgt,name:xxx,sn:xxxxxxxx" + _USER_SUFFIX
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpAddAgt",
            method="EpAddAgt",
            params={"sn": "xxxxxxxx", "name": "xxx"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_add_without_and_with_optarg(self, hass):
        """EpAdd（云平台 PDF p28-31）：基础添加与带 optarg JSON 序列化字符串。"""
        client = _make_cloud_client(hass)
        requests1, p_post1, p_time1 = _patch_wire(client, {"me": "271c"})
        with p_post1, p_time1:
            res1 = await client.async_add_device("A3EAAABdADQQXXXXXXXXXX")

        assert res1 == {"me": "271c"}
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/api.EpAdd",
            method="EpAdd",
            params={"agt": "A3EAAABdADQQXXXXXXXXXX"},
            expected_sdata="method:EpAdd,agt:A3EAAABdADQQXXXXXXXXXX" + _USER_SUFFIX,
        )

        optarg = {"cls": "SL_SC_BM", "exarg": {"warning_duration": 60}}
        optarg_str = '{"cls":"SL_SC_BM","exarg":{"warning_duration":60}}'
        requests2, p_post2, p_time2 = _patch_wire(client, {"me": "271d"})
        with p_post2, p_time2:
            res2 = await client.async_add_device("A3EAAABdADQQXXXXXXXXXX", optarg)

        assert res2 == {"me": "271d"}
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/api.EpAdd",
            method="EpAdd",
            params={"agt": "A3EAAABdADQQXXXXXXXXXX", "optarg": optarg_str},
            expected_sdata=(
                f"method:EpAdd,agt:A3EAAABdADQQXXXXXXXXXX,optarg:{optarg_str}"
                + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    async def test_ep_remove(self, hass):
        """EpRemove（云平台 PDF p32-33）：删除子设备。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "success")

        with p_post, p_time:
            result = await client.async_remove_device(
                "A3EAAABdADQQXXXXXXXXXX", "2832"
            )

        assert result == 0
        expected_sdata = (
            "method:EpRemove,agt:A3EAAABdADQQXXXXXXXXXX,me:2832" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpRemove",
            method="EpRemove",
            params={"agt": "A3EAAABdADQQXXXXXXXXXX", "me": "2832"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_search_smart(self, hass):
        """EpSearchSmart（云平台 PDF p57-59）：搜索附近智慧设备。"""
        client = _make_cloud_client(hass)
        payload = [
            {
                "lsid": "_wQBANxPIiTZEAAAAAAAAA",
                "name": "SPOT",
                "ip": "192.168.1.56",
                "ttl": 1,
                "sn": "dc:4f:22:24:d9:10",
            }
        ]
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_search_smart("AGT_XXXXXXXX", "notexist")

        assert result == payload
        expected_sdata = (
            "method:EpSearchSmart,agt:AGT_XXXXXXXX,mode:notexist" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpSearchSmart",
            method="EpSearchSmart",
            params={"agt": "AGT_XXXXXXXX", "mode": "notexist"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_add_smart(self, hass):
        """EpAddSmart（云平台 PDF p60-61）：添加搜索到的智慧设备。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "2d3a")

        with p_post, p_time:
            result = await client.async_add_smart(
                "AGT_XXXXXXXX",
                "A9IAAEJDMzQwMDJGMUY3QQ",
                "192.168.1.145",
                "CameraByOpenApi",
            )

        assert result == "2d3a"
        expected_sdata = (
            "method:EpAddSmart,agt:AGT_XXXXXXXX,ip:192.168.1.145,"
            "lsid:A9IAAEJDMzQwMDJGMUY3QQ,name:CameraByOpenApi" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpAddSmart",
            method="EpAddSmart",
            params={
                "agt": "AGT_XXXXXXXX",
                "lsid": "A9IAAEJDMzQwMDJGMUY3QQ",
                "ip": "192.168.1.145",
                "name": "CameraByOpenApi",
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_search_idev(self, hass):
        """EpSearchIDev（云平台 PDF p79-81）：搜索附近 IP 网络设备。"""
        client = _make_cloud_client(hass)
        payload = [
            {
                "uuid": "4d756c74-694d-xxxx-xxxx-xxxxxxxxxxxx",
                "devid": "4d756c74-694d-xxxx-xxxx-xxxxxxxxxxxx",
                "devType": "iControl:iCamera2",
                "name": "iCamera2",
                "host": "192.168.1.222",
                "port": 443,
                "ttl": 0,
                "defUser": "administrator",
                "defPwd": "",
            }
        ]
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_search_idev("AGT_XXXXXXXX", "notexist")

        assert result == payload
        expected_sdata = (
            "method:EpSearchIDev,agt:AGT_XXXXXXXX,mode:notexist" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpSearchIDev",
            method="EpSearchIDev",
            params={"agt": "AGT_XXXXXXXX", "mode": "notexist"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_add_idev_with_and_without_credentials_and_redaction(
        self, hass, caplog
    ):
        """EpAddIDev（云平台 PDF p81-84）：完整签名串、可选 user/pwd 与密码脱敏。"""
        client = _make_cloud_client(hass)
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        requests1, p_post1, p_time1 = _patch_wire(client, "2d3a")
        with p_post1, p_time1:
            res1 = await client.async_add_idev(
                "AGT_XXXXXXXX",
                "4d756c74-694d-xxxx-xxxx-xxxxxxxxxxxx",
                "iControl:iCamera2",
                "192.168.1.222",
                443,
                "iCamera2BB",
                user="administrator",
                pwd="SecretCameraPwd!99",
            )

        assert res1 == "2d3a"
        expected_sdata1 = (
            "method:EpAddIDev,agt:AGT_XXXXXXXX,devType:iControl:iCamera2,"
            "host:192.168.1.222,name:iCamera2BB,port:443,pwd:SecretCameraPwd!99,"
            "user:administrator,uuid:4d756c74-694d-xxxx-xxxx-xxxxxxxxxxxx"
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/api.EpAddIDev",
            method="EpAddIDev",
            params={
                "agt": "AGT_XXXXXXXX",
                "uuid": "4d756c74-694d-xxxx-xxxx-xxxxxxxxxxxx",
                "devType": "iControl:iCamera2",
                "host": "192.168.1.222",
                "port": 443,
                "name": "iCamera2BB",
                "user": "administrator",
                "pwd": "SecretCameraPwd!99",
            },
            expected_sdata=expected_sdata1,
        )
        # 密码绝不进明文日志，设备 uuid/host/agt 保留用于排障
        assert "SecretCameraPwd!99" not in caplog.text
        assert REDACTED in caplog.text
        assert "4d756c74-694d-xxxx-xxxx-xxxxxxxxxxxx" in caplog.text

        # 不传 user/pwd 时不包含在 params 和签名串中
        requests2, p_post2, p_time2 = _patch_wire(client, "2d3b")
        with p_post2, p_time2:
            res2 = await client.async_add_idev(
                "AGT_XXXXXXXX",
                "uuid-2",
                "iControl:iCamera2",
                "192.168.1.223",
                443,
                "Cam2",
            )
        assert res2 == "2d3b"
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/api.EpAddIDev",
            method="EpAddIDev",
            params={
                "agt": "AGT_XXXXXXXX",
                "uuid": "uuid-2",
                "devType": "iControl:iCamera2",
                "host": "192.168.1.223",
                "port": 443,
                "name": "Cam2",
            },
            expected_sdata=(
                "method:EpAddIDev,agt:AGT_XXXXXXXX,devType:iControl:iCamera2,"
                "host:192.168.1.223,name:Cam2,port:443,uuid:uuid-2" + _USER_SUFFIX
            ),
        )

    @pytest.mark.asyncio
    async def test_ep_cmd(self, hass):
        """EpCmd（云平台 PDF p64-66）：复合高级指令与 JSON 序列化 cmdargs。"""
        client = _make_cloud_client(hass)
        cmdargs = {
            "adcmd": "play",
            "id": 5,
            "opt": {"vol": 95, "loop": 2, "clear": True},
        }
        cmdargs_str = (
            '{"adcmd":"play","id":5,"opt":{"vol":95,"loop":2,"clear":true}}'
        )
        requests, p_post, p_time = _patch_wire(client, "success")

        with p_post, p_time:
            result = await client.async_ep_cmd("AGT_XXXXXXXX", "2e97", "audio", cmdargs)

        assert result == 0
        expected_sdata = (
            f"method:EpCmd,agt:AGT_XXXXXXXX,cmd:audio,cmdargs:{cmdargs_str},me:2e97"
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpCmd",
            method="EpCmd",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "2e97",
                "cmd": "audio",
                "cmdargs": cmdargs_str,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_cmd_need_detailed_central_ac_discovery(self, hass):
        """EpCmd（PDF v1.40 p66, p68）：中央空调子面板检索携带 needDetailed=1 并返回详情。"""
        client = _make_cloud_client(hass)
        cmdargs = {"proc": "init", "addr": 1, "add": True, "x": 1, "y": 1}
        cmdargs_str = '{"proc":"init","addr":1,"add":true,"x":1,"y":1}'
        server_msg = {"message": {"ready": True, "unit": {"1_4@1": {"link": True}}}}
        requests, p_post, p_time = _patch_wire(client, server_msg)

        with p_post, p_time:
            result = await client.async_ep_cmd(
                "AGT_XXXXXXXX", "2e97", "ctrl", cmdargs, need_detailed=1
            )

        assert result == server_msg
        expected_sdata = (
            f"method:EpCmd,agt:AGT_XXXXXXXX,cmd:ctrl,cmdargs:{cmdargs_str},"
            "me:2e97,needDetailed:1" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpCmd",
            method="EpCmd",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "2e97",
                "cmd": "ctrl",
                "cmdargs": cmdargs_str,
                "needDetailed": 1,
            },
            expected_sdata=expected_sdata,
        )

        with pytest.raises(ValueError):
            await client.async_ep_cmd(
                "AGT_XXXXXXXX", "2e97", "ctrl", cmdargs, need_detailed=2
            )

    @pytest.mark.asyncio
    async def test_ep_get_attrs(self, hass):
        """EpGetAttrs（云平台 PDF p70-71）：attrNames JSON 数组序列化并参加签名。"""
        client = _make_cloud_client(hass)
        payload = {"PairCfg": {"warning_duration": 62}}
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_get_device_attrs(
                "AGT_XXXXXXXX", "2e97", ["PairCfg"]
            )

        assert result == payload
        expected_sdata = (
            'method:EpGetAttrs,agt:AGT_XXXXXXXX,attrNames:["PairCfg"],me:2e97'
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpGetAttrs",
            method="EpGetAttrs",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "2e97",
                "attrNames": '["PairCfg"]',
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_ep_get_attrs_with_attr_metas_and_redaction(self, hass, caplog):
        """EpGetAttrs（PDF v1.40 p73-75）：attrMetas 序列化参加签名且响应日志脱敏。"""
        client = _make_cloud_client(hass)
        payload = {"P_XX": "SENSITIVE_EXT_ATTR_VALUE"}
        requests, p_post, p_time = _patch_wire(client, payload)

        with (
            caplog.at_level(
                logging.DEBUG, logger="custom_components.lifesmart_iot.core.client"
            ),
            p_post,
            p_time,
        ):
            result = await client.async_get_device_attrs(
                "AGT_XXXXXXXX",
                "2e97",
                ["P_XX"],
                attr_metas={"P_XX": "serialize", "P_YY": "base64"},
            )

        assert result == payload
        expected_sdata = (
            'method:EpGetAttrs,agt:AGT_XXXXXXXX,attrMetas:'
            '{"P_XX":"serialize","P_YY":"base64"},attrNames:["P_XX"],me:2e97'
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpGetAttrs",
            method="EpGetAttrs",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "2e97",
                "attrNames": '["P_XX"]',
                "attrMetas": '{"P_XX":"serialize","P_YY":"base64"}',
            },
            expected_sdata=expected_sdata,
        )
        logs = "\n".join(
            rec.getMessage()
            for rec in caplog.records
            if rec.name.startswith("custom_components.lifesmart_iot")
        )
        assert "SENSITIVE_EXT_ATTR_VALUE" not in logs
        assert REDACTED in logs

        with pytest.raises(ValueError):
            await client.async_get_device_attrs(
                "AGT_XXXXXXXX", "2e97", ["P_XX"], attr_metas={"P_XX": "bad"}
            )

    @pytest.mark.asyncio
    async def test_ep_set_var_meter_reset_and_rs485_passthrough(self, hass, caplog):
        """EpSetVar（PDF v1.40 p69-71）：计量清零、485 透传与全量脱敏。"""
        client = _make_cloud_client(hass)
        requests1, p_post1, p_time1 = _patch_wire(client, "success")
        with p_post1, p_time1:
            result1 = await client.async_ep_set_var(
                "AGT_XXXXXXXX", "2e97", 129, 0, [0, 0, 0]
            )
        assert result1 == 0
        expected_sdata1 = (
            "method:EpSetVar,agt:AGT_XXXXXXXX,cmd:0,cmddata:[0,0,0],idx:129,me:2e97"
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/api.EpSetVar",
            method="EpSetVar",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "2e97",
                "idx": 129,
                "cmd": 0,
                "cmddata": "[0,0,0]",
            },
            expected_sdata=expected_sdata1,
        )

        secret_payload = [5, 3, 17, 34, 51]
        reply_bytes = [193, 2, 170, 187]
        requests2, p_post2, p_time2 = _patch_wire(client, reply_bytes)
        with (
            caplog.at_level(
                logging.DEBUG, logger="custom_components.lifesmart_iot.core.client"
            ),
            p_post2,
            p_time2,
        ):
            result2 = await client.async_ep_set_var(
                "AGT_XXXXXXXX",
                "2e97",
                193,
                60,
                secret_payload,
                need_detailed=1,
            )
        assert result2 == reply_bytes
        expected_sdata2 = (
            "method:EpSetVar,agt:AGT_XXXXXXXX,cmd:60,cmddata:[5,3,17,34,51],"
            "idx:193,me:2e97,needDetailed:1" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/api.EpSetVar",
            method="EpSetVar",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "2e97",
                "idx": 193,
                "cmd": 60,
                "cmddata": "[5,3,17,34,51]",
                "needDetailed": 1,
            },
            expected_sdata=expected_sdata2,
        )
        logs = "\n".join(
            rec.getMessage()
            for rec in caplog.records
            if rec.name.startswith("custom_components.lifesmart_iot")
        )
        assert "[5,3,17,34,51]" not in logs
        assert "[193, 2, 170, 187]" not in logs
        assert REDACTED in logs

        for bad_args in (
            ("", "2e97", 129, 0, [0]),
            ("AGT", "", 129, 0, [0]),
            ("AGT", "2e97", True, 0, [0]),
            ("AGT", "2e97", 129, 2**31, [0]),
            ("AGT", "2e97", 129, 0, []),
            ("AGT", "2e97", 129, 0, [256]),
            ("AGT", "2e97", 129, 0, "BAD_RAW_SECRET"),
        ):
            with pytest.raises(ValueError) as exc_info:
                await client.async_ep_set_var(*bad_args)
            assert "BAD_RAW_SECRET" not in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_query_hub_config_readonly_acts_and_redaction(self, hass, caplog):
        """EpConfigAgt（PDF v1.40 p107-115）：仅放行 9 项只读查询且严禁敏感信息落日志。"""
        client = _make_cloud_client(hass)
        cases = [
            ("queryLocalPermission", None, {"stat": "normal", "policy": ""}),
            ("queryTimezone", None, {"tmzone": 8}),
            ("queryLoc", None, {"lnglat": "120.15507,30.274084"}),
            ("querySys", None, {"mac": "aa:bb:cc:dd:ee:ff", "ip": "192.0.2.10"}),
            (
                "queryExSvs",
                {"verbose": 1},
                {"weather": {"state": "OK", "appkey": "SECRET_WEATHER_APPKEY"}},
            ),
            ("netInfo", None, {"gateway": ["? (192.0.2.1) at aa:bb:cc:dd:ee:01"]}),
            (
                "queryNifCfg",
                {"ifn": "wlan0", "verbose": 1},
                {"wlan0": {"C_WPAPSK": "SECRET_WIFI_PSK", "C_password": "SECRET_APN"}},
            ),
            ("queryNifCfg", {"ifn": "ra0"}, {"ra0": {"enable": True}}),
            (
                "queryLsiWhitelist",
                None,
                [{"lsid": "A1", "user": "admin", "pwd": "SECRET_LSI_PASSWORD"}],
            ),
            ("queryLsiPolicy", None, {"policy": "whitelist"}),
        ]
        with caplog.at_level(
            logging.DEBUG, logger="custom_components.lifesmart_iot.core.client"
        ):
            for act, actargs, server_msg in cases:
                requests, p_post, p_time = _patch_wire(client, server_msg)
                with p_post, p_time:
                    result = await client.async_query_hub_config(
                        "AGT_XXXXXXXX", act, actargs
                    )
                assert result == server_msg
                expected_params = {"agt": "AGT_XXXXXXXX", "act": act}
                if actargs is not None:
                    args_str = json.dumps(
                        actargs, separators=(",", ":"), ensure_ascii=False
                    )
                    expected_params["actargs"] = args_str
                    expected_sdata = (
                        f"method:EpConfigAgt,act:{act},actargs:{args_str},"
                        "agt:AGT_XXXXXXXX" + _USER_SUFFIX
                    )
                else:
                    expected_sdata = (
                        f"method:EpConfigAgt,act:{act},agt:AGT_XXXXXXXX" + _USER_SUFFIX
                    )
                _assert_wire_request(
                    requests,
                    url="https://api.ilifesmart.com/app/api.EpConfigAgt",
                    method="EpConfigAgt",
                    params=expected_params,
                    expected_sdata=expected_sdata,
                )

        logs = "\n".join(
            rec.getMessage()
            for rec in caplog.records
            if rec.name.startswith("custom_components.lifesmart_iot")
        )
        for secret in (
            "SECRET_WEATHER_APPKEY",
            "SECRET_WIFI_PSK",
            "SECRET_APN",
            "SECRET_LSI_PASSWORD",
        ):
            assert secret not in logs
        assert REDACTED in logs

        for forbidden_act in FORBIDDEN_EP_CONFIG_AGT_ACTS:
            with pytest.raises(ValueError):
                await client.async_query_hub_config("AGT_XXXXXXXX", forbidden_act)

    @pytest.mark.asyncio
    async def test_ep_set_attrs_with_attr_metas_and_validation(self, hass):
        """EpSetAttrs（云平台 PDF v1.40 p76-79）：attrs、NULL 删除、attrMetas 与校验。"""
        client = _make_cloud_client(hass)

        requests1, p_post1, p_time1 = _patch_wire(client, "success")
        with p_post1, p_time1:
            assert (
                await client.async_set_device_attrs(
                    "AGT_XXXXXXXX", "ME_XXXXXXXX", {"P_tHT": 240, "P_tHC": 31}
                )
                == 0
            )
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/api.EpSetAttrs",
            method="EpSetAttrs",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "ME_XXXXXXXX",
                "attrs": '{"P_tHT":240,"P_tHC":31}',
            },
            expected_sdata=(
                "method:EpSetAttrs,agt:AGT_XXXXXXXX,"
                'attrs:{"P_tHT":240,"P_tHC":31},me:ME_XXXXXXXX' + _USER_SUFFIX
            ),
        )

        requests2, p_post2, p_time2 = _patch_wire(client, "success")
        with p_post2, p_time2:
            assert (
                await client.async_set_device_attrs(
                    "AGT_XXXXXXXX",
                    "ME_XXXXXXXX",
                    '{"P_tHT":"NULL"}',
                    attr_metas={"P_XX": "serialize", "P_YY": "base64"},
                )
                == 0
            )
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/api.EpSetAttrs",
            method="EpSetAttrs",
            params={
                "agt": "AGT_XXXXXXXX",
                "me": "ME_XXXXXXXX",
                "attrs": '{"P_tHT":"NULL"}',
                "attrMetas": '{"P_XX":"serialize","P_YY":"base64"}',
            },
            expected_sdata=(
                "method:EpSetAttrs,agt:AGT_XXXXXXXX,"
                'attrMetas:{"P_XX":"serialize","P_YY":"base64"},'
                'attrs:{"P_tHT":"NULL"},me:ME_XXXXXXXX' + _USER_SUFFIX
            ),
        )

        for bad_agt in ("", "   "):
            with pytest.raises(ValueError, match="agt"):
                await client.async_set_device_attrs(bad_agt, "ME_1", {"P_tHT": 1})
        for bad_me in ("", "   "):
            with pytest.raises(ValueError, match="me"):
                await client.async_set_device_attrs("AGT_1", bad_me, {"P_tHT": 1})
        for bad_attrs in ({}, "{}", "[]"):
            with pytest.raises(ValueError):
                await client.async_set_device_attrs("AGT_1", "ME_1", bad_attrs)
        for bad_metas in (
            {},
            "{}",
            {"": "serialize"},
            {"P_XX": "hex"},
            {"P_XX": 123},
        ):
            with pytest.raises(ValueError):
                await client.async_set_device_attrs(
                    "AGT_1", "ME_1", {"P_XX": "v"}, attr_metas=bad_metas
                )

    @pytest.mark.asyncio
    async def test_ep_batch_set(self, hass):
        """EpBatchSet（云平台 PDF p74-78）：ioItems JSON 序列化及可选控制项。"""
        client = _make_cloud_client(hass)
        items = [
            {"me": "2f14", "idx": "L2", "type": 129, "val": 1},
            {"me": "2f14", "idx": "L1", "type": 129, "val": 1},
        ]
        items_str = (
            '[{"me":"2f14","idx":"L2","type":129,"val":1},'
            '{"me":"2f14","idx":"L1","type":129,"val":1}]'
        )
        payload = {
            "failedIoItems": [
                {
                    "me": "2f14",
                    "idx": "L1",
                    "val": 1,
                    "type": 129,
                    "ret": 10013,
                    "retMsg": "ENR",
                }
            ]
        }
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_batch_set(
                "AGT_XXXXXXXX",
                items,
                speed=1,
                retry=3,
                check_io_stat=1,
                uid="TEST",
            )

        assert result == payload
        expected_sdata = (
            f"method:EpBatchSet,agt:AGT_XXXXXXXX,checkIoStat:1,ioItems:{items_str},"
            "retry:3,speed:1,uid:TEST" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/api.EpBatchSet",
            method="EpBatchSet",
            params={
                "agt": "AGT_XXXXXXXX",
                "ioItems": items_str,
                "speed": 1,
                "retry": 3,
                "checkIoStat": 1,
                "uid": "TEST",
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_nature_ctl_query_and_set_favs(self, hass):
        """NatureCtl（云平台 PDF p108-114）：QueryFavs 返回字典，SetFavs 返回 success。"""
        client = _make_cloud_client(hass)
        favs = {"NM_HOME": {"FAV_theme": "black", "FAV_b1": "A3EA/me/ep/0021"}}
        requests1, p_post1, p_time1 = _patch_wire(client, favs)
        with p_post1, p_time1:
            res1 = await client.async_nature_ctl("AGT_XXXXXXXX", "QueryFavs")

        assert res1 == favs
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/api.NatureCtl",
            method="NatureCtl",
            params={"agt": "AGT_XXXXXXXX", "act": "QueryFavs"},
            expected_sdata="method:NatureCtl,act:QueryFavs,agt:AGT_XXXXXXXX"
            + _USER_SUFFIX,
        )

        actargs = {
            "favId": "NM_HOME",
            "items": {
                "FAV_b3": "A3EAxxxxxxxxxxxxxxxx/me/ep/6431",
                "FAV_b2": "NULL",
                "FAV_theme": "black",
            },
        }
        actargs_str = (
            '{"favId":"NM_HOME","items":{'
            '"FAV_b3":"A3EAxxxxxxxxxxxxxxxx/me/ep/6431",'
            '"FAV_b2":"NULL","FAV_theme":"black"}}'
        )
        requests2, p_post2, p_time2 = _patch_wire(client, "success")
        with p_post2, p_time2:
            res2 = await client.async_nature_ctl("AGT_XXXXXXXX", "SetFavs", actargs)

        assert res2 == "success"
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/api.NatureCtl",
            method="NatureCtl",
            params={
                "agt": "AGT_XXXXXXXX",
                "act": "SetFavs",
                "actargs": actargs_str,
            },
            expected_sdata=(
                f"method:NatureCtl,act:SetFavs,actargs:{actargs_str},agt:AGT_XXXXXXXX"
                + _USER_SUFFIX
            ),
        )


class TestCloudSuperBowlF2bAPIs:
    """云端超级碗补齐接口：全部使用真实用户身份（非 10001）。"""

    @pytest.mark.asyncio
    async def test_add_remote(self, hass):
        """AddRemote（超级碗 PDF p14-15）：添加遥控器并返回新建 ai。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "AI_IR_2718_1470028017")

        with p_post, p_time:
            result = await client.async_add_ir_remote(
                "_3MAAG1nYTAwMDA",
                "2718",
                "tv",
                "tcl",
                "005.irxs",
                "TCLRemote",
                ext_loc={"key": "LS", "location": "HangZhou"},
            )

        assert result == "AI_IR_2718_1470028017"
        ext_str = '{"key":"LS","location":"HangZhou"}'
        expected_sdata = (
            "method:AddRemote,agt:_3MAAG1nYTAwMDA,brand:tcl,category:tv,"
            f"ext_loc:{ext_str},idx:005.irxs,me:2718,name:TCLRemote" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.AddRemote",
            method="AddRemote",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "me": "2718",
                "category": "tv",
                "brand": "tcl",
                "idx": "005.irxs",
                "name": "TCLRemote",
                "ext_loc": ext_str,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("empty_ext_loc", ["", "   ", {}, "{}", " { } "])
    async def test_add_remote_omits_blank_ext_loc(self, hass, empty_ext_loc):
        """AddRemote：ext_loc 为空串、空白、{} 或 '{}' 时视同未提供，不写入 params。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "AI_IR_2718_1470028017")

        with p_post, p_time:
            result = await client.async_add_ir_remote(
                "_3MAAG1nYTAwMDA",
                "2718",
                "tv",
                "tcl",
                "005.irxs",
                "TCLRemote",
                ext_loc=empty_ext_loc,
            )

        assert result == "AI_IR_2718_1470028017"
        expected_sdata = (
            "method:AddRemote,agt:_3MAAG1nYTAwMDA,brand:tcl,category:tv,"
            "idx:005.irxs,me:2718,name:TCLRemote" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.AddRemote",
            method="AddRemote",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "me": "2718",
                "category": "tv",
                "brand": "tcl",
                "idx": "005.irxs",
                "name": "TCLRemote",
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_add_remote_accepts_json_string_ext_loc(self, hass):
        """AddRemote：ext_loc 为合法 JSON 对象字符串时原样下发。"""
        client = _make_cloud_client(hass)
        ext_str = '{"key":"LS","location":"HangZhou"}'
        requests, p_post, p_time = _patch_wire(client, "AI_IR_2718_1470028017")

        with p_post, p_time:
            result = await client.async_add_ir_remote(
                "_3MAAG1nYTAwMDA",
                "2718",
                "tv",
                "tcl",
                "005.irxs",
                "TCLRemote",
                ext_loc=ext_str,
            )

        assert result == "AI_IR_2718_1470028017"
        expected_sdata = (
            "method:AddRemote,agt:_3MAAG1nYTAwMDA,brand:tcl,category:tv,"
            f"ext_loc:{ext_str},idx:005.irxs,me:2718,name:TCLRemote" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.AddRemote",
            method="AddRemote",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "me": "2718",
                "category": "tv",
                "brand": "tcl",
                "idx": "005.irxs",
                "name": "TCLRemote",
                "ext_loc": ext_str,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_del_remote(self, hass):
        """DelRemote（超级碗 PDF p16-17）：按 agt 与 id 删除遥控器。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "ok")

        with p_post, p_time:
            result = await client.async_del_ir_remote(
                "_3MAAG1nYTAwMDA", "AI_IR_2718_1470028017"
            )

        assert result == 0
        expected_sdata = (
            "method:DelRemote,agt:_3MAAG1nYTAwMDA,id:AI_IR_2718_1470028017"
            + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.DelRemote",
            method="DelRemote",
            params={"agt": "_3MAAG1nYTAwMDA", "id": "AI_IR_2718_1470028017"},
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_set_remote_name_and_ext_loc(self, hass):
        """SetRemoteName（超级碗 PDF p18-19）：支持改名、改 ext_loc 或同时修改。"""
        client = _make_cloud_client(hass)
        requests1, p_post1, p_time1 = _patch_wire(client, "success")
        with p_post1, p_time1:
            res1 = await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA", "AI_IR_2718_1470028017", "REMOTE_CONTROLLER"
            )
        assert res1 == 0
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
            method="SetRemoteName",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "id": "AI_IR_2718_1470028017",
                "name": "REMOTE_CONTROLLER",
            },
            expected_sdata=(
                "method:SetRemoteName,agt:_3MAAG1nYTAwMDA,"
                "id:AI_IR_2718_1470028017,name:REMOTE_CONTROLLER" + _USER_SUFFIX
            ),
        )

        requests2, p_post2, p_time2 = _patch_wire(client, "success")
        ext_str = '{"key":"LS","location":"HangZhou"}'
        with p_post2, p_time2:
            res2 = await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA",
                "AI_IR_2718_1470028017",
                ext_loc={"key": "LS", "location": "HangZhou"},
            )
        assert res2 == 0
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
            method="SetRemoteName",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "id": "AI_IR_2718_1470028017",
                "ext_loc": ext_str,
            },
            expected_sdata=(
                f"method:SetRemoteName,agt:_3MAAG1nYTAwMDA,ext_loc:{ext_str},"
                "id:AI_IR_2718_1470028017" + _USER_SUFFIX
            ),
        )

        with pytest.raises(ValueError, match="name 或 ext_loc"):
            await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA", "AI_IR_2718_1470028017"
            )

    @pytest.mark.asyncio
    async def test_set_remote_name_normalizes_blank_name_and_ext_loc(self, hass):
        """SetRemoteName：空串/纯空白 name 或 ext_loc 视同未给，不下发空字段。"""
        client = _make_cloud_client(hass)
        ext_str = '{"key":"LS","location":"HangZhou"}'

        requests1, p_post1, p_time1 = _patch_wire(client, "success")
        with p_post1, p_time1:
            res1 = await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA",
                "AI_IR_2718_1470028017",
                "",
                ext_loc={"key": "LS", "location": "HangZhou"},
            )
        assert res1 == 0
        _assert_wire_request(
            requests1,
            url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
            method="SetRemoteName",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "id": "AI_IR_2718_1470028017",
                "ext_loc": ext_str,
            },
            expected_sdata=(
                f"method:SetRemoteName,agt:_3MAAG1nYTAwMDA,ext_loc:{ext_str},"
                "id:AI_IR_2718_1470028017" + _USER_SUFFIX
            ),
        )

        requests2, p_post2, p_time2 = _patch_wire(client, "success")
        with p_post2, p_time2:
            res2 = await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA",
                "AI_IR_2718_1470028017",
                "   ",
                ext_loc=ext_str,
            )
        assert res2 == 0
        _assert_wire_request(
            requests2,
            url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
            method="SetRemoteName",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "id": "AI_IR_2718_1470028017",
                "ext_loc": ext_str,
            },
            expected_sdata=(
                f"method:SetRemoteName,agt:_3MAAG1nYTAwMDA,ext_loc:{ext_str},"
                "id:AI_IR_2718_1470028017" + _USER_SUFFIX
            ),
        )

        requests3, p_post3, p_time3 = _patch_wire(client, "success")
        with p_post3, p_time3:
            res3 = await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA",
                "AI_IR_2718_1470028017",
                "REMOTE_CONTROLLER",
                ext_loc="",
            )
        assert res3 == 0
        _assert_wire_request(
            requests3,
            url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
            method="SetRemoteName",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "id": "AI_IR_2718_1470028017",
                "name": "REMOTE_CONTROLLER",
            },
            expected_sdata=(
                "method:SetRemoteName,agt:_3MAAG1nYTAwMDA,"
                "id:AI_IR_2718_1470028017,name:REMOTE_CONTROLLER" + _USER_SUFFIX
            ),
        )

        requests4, p_post4, p_time4 = _patch_wire(client, "success")
        with p_post4, p_time4:
            res4 = await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA",
                "AI_IR_2718_1470028017",
                "REMOTE_CONTROLLER",
                ext_loc="   ",
            )
        assert res4 == 0
        _assert_wire_request(
            requests4,
            url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
            method="SetRemoteName",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "id": "AI_IR_2718_1470028017",
                "name": "REMOTE_CONTROLLER",
            },
            expected_sdata=(
                "method:SetRemoteName,agt:_3MAAG1nYTAwMDA,"
                "id:AI_IR_2718_1470028017,name:REMOTE_CONTROLLER" + _USER_SUFFIX
            ),
        )

        for empty_ext in ({}, "{}", " { } "):
            reqs, p_post, p_time = _patch_wire(client, "success")
            with p_post, p_time:
                res = await client.async_set_ir_remote_name(
                    "_3MAAG1nYTAwMDA",
                    "AI_IR_2718_1470028017",
                    "REMOTE_CONTROLLER",
                    ext_loc=empty_ext,
                )
            assert res == 0
            _assert_wire_request(
                reqs,
                url="https://api.ilifesmart.com/app/irapi.SetRemoteName",
                method="SetRemoteName",
                params={
                    "agt": "_3MAAG1nYTAwMDA",
                    "id": "AI_IR_2718_1470028017",
                    "name": "REMOTE_CONTROLLER",
                },
                expected_sdata=(
                    "method:SetRemoteName,agt:_3MAAG1nYTAwMDA,"
                    "id:AI_IR_2718_1470028017,name:REMOTE_CONTROLLER" + _USER_SUFFIX
                ),
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("name", "ext_loc"),
        [
            ("", None),
            ("   ", None),
            (None, ""),
            (None, "   "),
            ("", ""),
            ("   ", "   "),
            (None, {}),
            (None, "{}"),
            (None, " { } "),
            ("   ", {}),
            ("   ", "{}"),
        ],
    )
    async def test_set_remote_name_rejects_both_blank(self, hass, name, ext_loc):
        """SetRemoteName：规范化后 name 与 ext_loc 均为空时抛 ValueError 且不发请求。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, "success")

        with p_post, p_time, pytest.raises(ValueError, match="name 或 ext_loc"):
            await client.async_set_ir_remote_name(
                "_3MAAG1nYTAwMDA",
                "AI_IR_2718_1470028017",
                name,
                ext_loc=ext_loc,
            )

        assert requests == []

    @pytest.mark.asyncio
    async def test_send_remotes_keys_excludes_keys_from_signature(self, hass):
        """SendRemotesKeys（超级碗 PDF p29-31）：keys 二级表不参与签名但完整发送。"""
        client = _make_cloud_client(hass)
        multi_keys = [
            {
                "category": "tv",
                "brand": "changhong",
                "ai": "AI_IR_2735_1503631196",
                "delay": 1,
                "keys": ["POWER", "MENU"],
            },
            {
                "category": "ac",
                "brand": "daikin",
                "ai": "AI_IR_2735_1503631219",
                "delay": 1.2,
                "key": "power",
                "power": 1,
                "mode": 0,
                "temp": 27,
                "wind": 2,
                "swing": 0,
            },
            {
                "category": "fan",
                "brand": "灿坤",
                "ai": "AI_IR_2735_1503631206",
                "delay": 1,
                "keys": ["POWER", "WIND"],
            },
        ]
        requests, p_post, p_time = _patch_wire(client, "ok")

        with p_post, p_time:
            result = await client.async_send_remotes_keys(
                "_3MAAG1nYTAwMDA", "2735", multi_keys
            )

        assert result == 0
        expected_sdata = (
            "method:SendRemotesKeys,agt:_3MAAG1nYTAwMDA,me:2735" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.SendRemotesKeys",
            method="SendRemotesKeys",
            params={
                "agt": "_3MAAG1nYTAwMDA",
                "me": "2735",
                "keys": multi_keys,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_get_remote(self, hass):
        """GetRemote（超级碗 PDF p38-40）：查询遥控器详情及键值。"""
        client = _make_cloud_client(hass)
        payload = {
            "name": "电视遥控器",
            "category": "tv",
            "brand": "LG",
            "ts": 1537175081,
            "keys": ["POWER", "MUTE"],
            "codes": {
                "POWER": {"type": 1, "duty": 3, "data": "7F5F_IR_DATA", "name": "NAME"}
            },
        }
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_get_ir_remote(
                "A3EAAABtAEwQRzXXXXXXXX", "AI_IR_2d14_1537154656", need_keys=2
            )

        assert result == payload
        expected_sdata = (
            "method:GetRemote,agt:A3EAAABtAEwQRzXXXXXXXX,"
            "ai:AI_IR_2d14_1537154656,needKeys:2" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.GetRemote",
            method="GetRemote",
            params={
                "agt": "A3EAAABtAEwQRzXXXXXXXX",
                "ai": "AI_IR_2d14_1537154656",
                "needKeys": 2,
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_get_ac_remote_state(self, hass):
        """GetACRemoteState（超级碗 PDF p41-42）：查询空调遥控器当前设置。"""
        client = _make_cloud_client(hass)
        payload = {
            "wind": 1,
            "swing": 0,
            "temp": 25,
            "mode": 1,
            "key": "temp",
            "power": 0,
            "keyDetail": "TEMP_DOWN",
        }
        requests, p_post, p_time = _patch_wire(client, payload)

        with p_post, p_time:
            result = await client.async_get_ac_remote_state(
                "A3EAAABtAEwQRzXXXXXXXX", "AI_IR_2d14_1537154656"
            )

        assert result == payload
        expected_sdata = (
            "method:GetACRemoteState,agt:A3EAAABtAEwQRzXXXXXXXX,"
            "ai:AI_IR_2d14_1537154656" + _USER_SUFFIX
        )
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.GetACRemoteState",
            method="GetACRemoteState",
            params={
                "agt": "A3EAAABtAEwQRzXXXXXXXX",
                "ai": "AI_IR_2d14_1537154656",
            },
            expected_sdata=expected_sdata,
        )

    @pytest.mark.asyncio
    async def test_existing_catalog_method_still_uses_10001_identity(self, hass):
        """回归保护：既有码库目录接口（如 GetCategory，超级碗 PDF p3/p6-7）仍用 10001。"""
        client = _make_cloud_client(hass)
        requests, p_post, p_time = _patch_wire(client, ["ac", "tv"])

        with p_post, p_time:
            result = await client.get_ir_categories_async()

        assert result == ["ac", "tv"]
        _assert_wire_request(
            requests,
            url="https://api.ilifesmart.com/app/irapi.GetCategory",
            method="GetCategory",
            params=None,
            userid="10001",
            expected_sdata="method:GetCategory" + _CATALOG_SUFFIX,
        )


# F2b 与本地 Web 跨通道共享的 13 项能力（含云平台 v1.40 EpSetAttrs）
F2B_CLOUD_AND_LOCAL_WEB_CAPABILITIES = (
    ClientCapability.GET_AGT_STATE,
    ClientCapability.ADD_DEVICE,
    ClientCapability.REMOVE_DEVICE,
    ClientCapability.SEARCH_SMART,
    ClientCapability.ADD_SMART,
    ClientCapability.GET_DEVICE_ATTRS,
    ClientCapability.SET_DEVICE_ATTRS,
    ClientCapability.BATCH_SET,
    ClientCapability.DEL_IR_REMOTE,
    ClientCapability.SET_IR_REMOTE_NAME,
    ClientCapability.SEND_REMOTES_KEYS,
    ClientCapability.GET_IR_REMOTE,
    ClientCapability.GET_AC_REMOTE_STATE,
)

# 仅云端支持的 10 项 F2b 能力（本地 Web 与 8888 均不支持）
F2B_CLOUD_ONLY_CAPABILITIES = (
    ClientCapability.SCENE_SET_ARGS,
    ClientCapability.GET_ALL_AGTS,
    ClientCapability.ADD_AGT,
    ClientCapability.SEARCH_IDEV,
    ClientCapability.ADD_IDEV,
    ClientCapability.EP_CMD,
    ClientCapability.EP_SET_VAR,
    ClientCapability.QUERY_HUB_CONFIG,
    ClientCapability.NATURE_CTL,
    ClientCapability.ADD_IR_REMOTE,
)


class TestF2bCapabilitiesAndGuards:
    """能力声明隔离与 §7.2 禁用接口守卫。"""

    def test_f2b_capabilities_split_between_cloud_local_web_and_tcp(self, hass):
        """云端支持全部 23 项，本地 Web 支持 13 项共享能力，8888 全部不支持。"""
        assert set(F2B_CLOUD_AND_LOCAL_WEB_CAPABILITIES).isdisjoint(
            F2B_CLOUD_ONLY_CAPABILITIES
        )
        assert (
            set(F2B_CLOUD_AND_LOCAL_WEB_CAPABILITIES)
            | set(F2B_CLOUD_ONLY_CAPABILITIES)
        ) == set(F2B_CAPABILITIES)

        cloud = _make_cloud_client(hass)
        tcp = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        local_web = LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")

        for cap in F2B_CAPABILITIES:
            assert cloud.supports(cap), f"云端应支持 {cap}"
            assert not tcp.supports(cap), f"8888 不应支持 {cap}"
        for cap in F2B_CLOUD_AND_LOCAL_WEB_CAPABILITIES:
            assert local_web.supports(cap), f"本地 Web 应支持共享能力 {cap}"
        for cap in F2B_CLOUD_ONLY_CAPABILITIES:
            assert not local_web.supports(cap), f"本地 Web 不应支持云端独有能力 {cap}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("client_kind", ["tcp", "local_web"])
    async def test_non_cloud_clients_raise_capability_unsupported(
        self, hass, client_kind
    ):
        """8888 拒绝全部 23 项，本地 Web 拒绝 10 项云端独有能力并抛 capability_unsupported。"""
        client = (
            LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
            if client_kind == "tcp"
            else LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
        )
        invocations = (
            (
                ClientCapability.SCENE_SET_ARGS,
                lambda: client.async_set_scene("agt", "s1", scene_type=0x81),
            ),
            (ClientCapability.GET_ALL_AGTS, lambda: client.async_get_all_agts()),
            (
                ClientCapability.GET_AGT_STATE,
                lambda: client.async_get_agt_state("agt"),
            ),
            (ClientCapability.ADD_AGT, lambda: client.async_add_agt("sn", "Hub")),
            (ClientCapability.ADD_DEVICE, lambda: client.async_add_device("agt")),
            (
                ClientCapability.REMOVE_DEVICE,
                lambda: client.async_remove_device("agt", "me"),
            ),
            (ClientCapability.SEARCH_SMART, lambda: client.async_search_smart("agt")),
            (
                ClientCapability.ADD_SMART,
                lambda: client.async_add_smart("agt", "lsid", "1.2.3.4", "Cam"),
            ),
            (ClientCapability.SEARCH_IDEV, lambda: client.async_search_idev("agt")),
            (
                ClientCapability.ADD_IDEV,
                lambda: client.async_add_idev(
                    "agt", "uuid", "iCamera", "1.2.3.4", 443, "Cam"
                ),
            ),
            (ClientCapability.EP_CMD, lambda: client.async_ep_cmd("agt", "me", "audio")),
            (
                ClientCapability.EP_SET_VAR,
                lambda: client.async_ep_set_var("agt", "me", 129, 0, [0, 0, 0]),
            ),
            (
                ClientCapability.QUERY_HUB_CONFIG,
                lambda: client.async_query_hub_config("agt", "querySys"),
            ),
            (
                ClientCapability.GET_DEVICE_ATTRS,
                lambda: client.async_get_device_attrs("agt", "me", ["PairCfg"]),
            ),
            (
                ClientCapability.SET_DEVICE_ATTRS,
                lambda: client.async_set_device_attrs("agt", "me", {"P_tHT": 240}),
            ),
            (
                ClientCapability.BATCH_SET,
                lambda: client.async_batch_set(
                    "agt", [{"me": "m", "idx": "L1", "type": 129, "val": 1}]
                ),
            ),
            (
                ClientCapability.NATURE_CTL,
                lambda: client.async_nature_ctl("agt", "QueryFavs"),
            ),
            (
                ClientCapability.ADD_IR_REMOTE,
                lambda: client.async_add_ir_remote(
                    "agt", "me", "tv", "tcl", "1.irxs", "TV"
                ),
            ),
            (
                ClientCapability.DEL_IR_REMOTE,
                lambda: client.async_del_ir_remote("agt", "ai1"),
            ),
            (
                ClientCapability.SET_IR_REMOTE_NAME,
                lambda: client.async_set_ir_remote_name("agt", "ai1", "New"),
            ),
            (
                ClientCapability.SEND_REMOTES_KEYS,
                lambda: client.async_send_remotes_keys(
                    "agt",
                    "me",
                    [{"category": "tv", "brand": "tcl", "ai": "ai1", "keys": ["POWER"]}],
                ),
            ),
            (
                ClientCapability.GET_IR_REMOTE,
                lambda: client.async_get_ir_remote("agt", "ai1", 0),
            ),
            (
                ClientCapability.GET_AC_REMOTE_STATE,
                lambda: client.async_get_ac_remote_state("agt", "ai1"),
            ),
        )
        assert {cap for cap, _ in invocations} == set(F2B_CAPABILITIES)
        expected_unsupported = (
            set(F2B_CAPABILITIES)
            if client_kind == "tcp"
            else set(F2B_CLOUD_ONLY_CAPABILITIES)
        )
        for cap, invoke in invocations:
            if cap not in expected_unsupported:
                continue
            with pytest.raises(HomeAssistantError) as exc_info:
                await invoke()
            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == "capability_unsupported"
            assert exc_info.value.translation_placeholders == {
                "capability": cap.value
            }

    def test_forbidden_section_7_2_apis_not_implemented(self):
        """report.md §7.2 禁止接口、EpConfigAgt 写动作绝不出现，调用受 AST 守卫锁定。"""
        checked_files = (
            *sorted((PACKAGE_ROOT / "core" / "client").rglob("*.py")),
            PACKAGE_ROOT / "core" / "client_base.py",
            PACKAGE_ROOT / "core" / "client_capabilities.py",
            PACKAGE_ROOT / "core" / "client_device_commands.py",
            PACKAGE_ROOT / "core" / "client_optional_capabilities.py",
            PACKAGE_ROOT / "core" / "validation.py",
            *sorted((PACKAGE_ROOT / "services").rglob("*.py")),
            PACKAGE_ROOT / "services.yaml",
        )
        for path in checked_files:
            content = path.read_text(encoding="utf-8")
            for forbidden in FORBIDDEN_CLOUD_METHODS:
                assert (
                    forbidden not in content
                ), f"禁止接口 {forbidden} 不得出现在 {path.name}"
            for forbidden_act in FORBIDDEN_EP_CONFIG_AGT_ACTS:
                assert (
                    forbidden_act not in content
                ), f"禁止 EpConfigAgt 写动作 {forbidden_act} 不得出现在 {path.name}"

        # 翻译文件亦不得出现 EpConfigAgt 写动作名
        for trans_path in sorted(TRANSLATIONS_DIR.glob("*.json")):
            trans_text = trans_path.read_text(encoding="utf-8")
            for forbidden_act in FORBIDDEN_EP_CONFIG_AGT_ACTS:
                assert (
                    forbidden_act not in trans_text
                ), f"禁止 EpConfigAgt 写动作 {forbidden_act} 不得出现在 {trans_path.name}"

        # AST 核实所有 openapi*.py 中的 EpConfigAgt 调用仅限 _async_query_hub_config 且脱敏
        openapi_files = sorted(
            (PACKAGE_ROOT / "core" / "client").glob("openapi*.py")
        )
        openapi_ep_config_calls = []
        for path in openapi_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for sub in ast.walk(node):
                        if (
                            isinstance(sub, ast.Call)
                            and sub.args
                            and isinstance(sub.args[0], ast.Constant)
                            and sub.args[0].value == "EpConfigAgt"
                        ):
                            openapi_ep_config_calls.append((path.name, node.name, sub))
        assert len(openapi_ep_config_calls) == 1
        fname, fn_name, call_node = openapi_ep_config_calls[0]
        assert fname == "openapi_devices.py"
        assert fn_name == "_async_query_hub_config"
        assert any(
            kw.arg == "sensitive_payload"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is True
            for kw in call_node.keywords
        )

        # AST 核实所有 local_web*.py 中 EpConfigAgt 仍仅限 notifyTcpCfg
        local_web_calls = []
        for path in sorted((PACKAGE_ROOT / "core" / "client").glob("local_web*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == "EpConfigAgt"
                ):
                    local_web_calls.append(node)
        assert len(local_web_calls) == 1
        assert isinstance(local_web_calls[0].args[1], ast.Dict)
        assert [
            k.value for k in local_web_calls[0].args[1].keys if isinstance(k, ast.Constant)
        ] == ["act"]
        assert [
            v.value
            for v in local_web_calls[0].args[1].values
            if isinstance(v, ast.Constant)
        ] == ["notifyTcpCfg"]


class TestF2bServicesMetadataAndTranslations:
    """services.yaml 与中英 translations 的 services 段一致性检查。"""

    def test_services_yaml_and_translations_complete_and_synced(self):
        """所有服务在 services.yaml 与全部 7 语种翻译完整登记且键集完全一致。"""
        yaml_services = yaml.safe_load(
            (PACKAGE_ROOT / "services.yaml").read_text(encoding="utf-8")
        )
        translation_files = sorted(TRANSLATIONS_DIR.glob("*.json"))
        assert len(translation_files) == 7
        all_services = {
            path.name: json.loads(path.read_text(encoding="utf-8"))["services"]
            for path in translation_files
        }
        en_flat = _flat_keys(all_services["en.json"])

        expected_services = {
            "send_ir_keys",
            "send_ackeys",
            "trigger_scene",
            "press_switch",
            "batch_set",
            "ep_cmd",
            "ep_set_var",
            "query_hub_config",
            "get_device_attrs",
            "nature_control",
            "get_gateways",
            "get_gateway_state",
            "add_gateway",
            "add_device",
            "remove_device",
            "search_smart_devices",
            "add_smart_device",
            "search_idev",
            "add_idev",
            "add_ir_remote",
            "delete_ir_remote",
            "rename_ir_remote",
            "send_multi_ir_keys",
            "get_ir_remote",
            "get_ac_remote_state",
        }
        assert expected_services <= set(yaml_services)
        for filename, lang_services in all_services.items():
            assert set(yaml_services) == set(lang_services), filename
            assert _flat_keys(lang_services) == en_flat, filename

        # HassFest 规则：services.yaml 不允许出现顶层 response 键
        for service_name, cfg in yaml_services.items():
            assert "response" not in cfg, f"{service_name} 不应在 services.yaml 写 response"

        # 所有 62 项服务的字段须在 services.yaml 和全部 7 语种翻译完全对齐
        for service_name in set(yaml_services):
            yaml_fields = set(yaml_services[service_name].get("fields", {}))
            for filename, lang_services in all_services.items():
                lang_fields = set(lang_services[service_name].get("fields", {}))
                assert yaml_fields == lang_fields, (service_name, filename)
