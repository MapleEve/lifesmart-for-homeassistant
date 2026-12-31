"""F2d-1 本地 Web 核心接口、AIAPI、FavAPI 与超级碗学习管理单元测试。

核对标准：
- 《LifeSmart 智慧中心本地web服务接口.pdf》：p4-7（协议与错误码）、p11-13（EpAdd）、
  p14-15（EpRemove）、p15-16（EpGetAll）、p17-18（EpGet）、p18-19（EpGetDD）、
  p19-20（EpSet）、p22-23（EpsSet）、p23-26（EpBatchSet）、p29-31（EpSearchSmart）、
  p31-32（EpAddSmart）、p32-33（EpGetAgtState）、p35-37（EpGetAttrs）；
- 《LifeSmart 智慧中心本地web服务接口 - AIAPI.pdf》：p4（禁止模板接口）、
  p17-18（GetAllAIs）、p18-21（GetAI）、p21-22（CreateAI）、p22-23（ModifyAI）、
  p23-24（DeleteAI）、p24-25（ControlAI）；
- 《LifeSmart 智慧中心本地web服务接口 - FavAPI.pdf》：p4-6（FavGetAll）、
  p6-7（FavGetOne）、p8-9（FavAddOne）、p10-11（FavSetOne）、p11-12（FavRemoveOne）；
- 《LifeSmart 智慧中心本地web服务接口 - 超级碗.pdf》：p3-4（GetRemoteList）、
  p4-5（DelRemote）、p5-6（SetRemoteName）、p6-7（SendKeys）、p7-8（GetCustomKeys）、
  p8-9（SendRemotesKeys）、p9-10（SendCodes）、p11-12（GetRemote）、
  p12（GetACRemoteState）、p13-16（GetRemoteFeature）、p17（LearnCode）、
  p18-19（AddCustomRemote）、p19-20（SetRemoteCodes）。
"""

from __future__ import annotations

import ast
from contextlib import asynccontextmanager
import copy
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
    HTTP_TIMEOUT,
    LOCAL_WEB_GATEWAY_SUFFIX,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
TRANSLATIONS_DIR = PACKAGE_ROOT / "translations"
WEB_CLIENT_MODULE = "custom_components.lifesmart_iot.core.client.local_web_client"

GATEWAY = "A3EAAABdADQQXXXXXXXXXX"
PUBLIC_GATEWAY = f"{GATEWAY}{LOCAL_WEB_GATEWAY_SUFFIX}"
FOREIGN_GATEWAY = f"OTHER_GW{LOCAL_WEB_GATEWAY_SUFFIX}"
HOST = "192.0.2.2"
PORT = 8008
USER = "localadmin"
PASSWORD = "local-secret-password!"

# F2d-1 新增的 18 项本地 Web 能力（云端与 8888 均不支持）
F2D1_LOCAL_ONLY_CAPABILITIES = (
    ClientCapability.GET_DEVICE,
    ClientCapability.GET_DEVICE_DD,
    ClientCapability.GET_ALL_AIS,
    ClientCapability.GET_AI,
    ClientCapability.CREATE_AI,
    ClientCapability.MODIFY_AI,
    ClientCapability.DELETE_AI,
    ClientCapability.CONTROL_AI,
    ClientCapability.GET_ALL_FAVORITES,
    ClientCapability.GET_FAVORITE,
    ClientCapability.CREATE_FAVORITE,
    ClientCapability.MODIFY_FAVORITE,
    ClientCapability.DELETE_FAVORITE,
    ClientCapability.GET_CUSTOM_IR_KEYS,
    ClientCapability.GET_IR_REMOTE_FEATURE,
    ClientCapability.LEARN_IR_CODE,
    ClientCapability.ADD_CUSTOM_IR_REMOTE,
    ClientCapability.SET_IR_REMOTE_CODES,
)

# F2d-1 在本地 Web 复用的 12 项 F2b 跨通道能力（云端与本地 Web 支持，8888 不支持）
F2D1_SHARED_F2B_CAPABILITIES = (
    ClientCapability.GET_AGT_STATE,
    ClientCapability.ADD_DEVICE,
    ClientCapability.REMOVE_DEVICE,
    ClientCapability.SEARCH_SMART,
    ClientCapability.ADD_SMART,
    ClientCapability.GET_DEVICE_ATTRS,
    ClientCapability.BATCH_SET,
    ClientCapability.DEL_IR_REMOTE,
    ClientCapability.SET_IR_REMOTE_NAME,
    ClientCapability.SEND_REMOTES_KEYS,
    ClientCapability.GET_IR_REMOTE,
    ClientCapability.GET_AC_REMOTE_STATE,
)

F2D1_NEW_SERVICES = {
    "get_device",
    "get_device_dd",
    "get_all_ais",
    "get_ai",
    "create_ai",
    "modify_ai",
    "delete_ai",
    "control_ai",
    "get_all_favorites",
    "get_favorite",
    "create_favorite",
    "modify_favorite",
    "delete_favorite",
    "get_custom_ir_keys",
    "get_ir_remote_feature",
    "send_ir_codes",
    "learn_ir_code",
    "add_custom_ir_remote",
    "set_ir_remote_codes",
}

# report.md §7.2 严禁实现的本地运维/危险与无定义 AI 模板接口
FORBIDDEN_LOCAL_WEB_METHODS = (
    "EpMaintAgtRM",
    "EpMaintOtaFiles",
    "EpMaintOtaTasks",
    "EpMaintCartFiles",
    "EpUpgradeAgt",
    "EpRebootAgt",
    "EpTestRssi",
    "EpSetVar",
    "GetAIBTemplates",
    "GetAIBTemplateInstantiatedRule",
    "QueryEpUsageOnAIs",
)


class _FakeSession:
    """记录经 aiohttp 发送的完整 HTTP URL、JSON 请求体与 timeout。"""

    def __init__(self, reply_message: object = "success", *, code: int = 0) -> None:
        self.reply_message = reply_message
        self.code = code
        self.requests: list[tuple[str, dict, float | None]] = []

    def post(self, url: str, *, json: dict, timeout=None, **_kwargs):
        total = getattr(timeout, "total", None)
        self.requests.append((url, json, total))
        reply = {
            "id": json["id"],
            "code": self.code,
            "message": self.reply_message,
        }

        @asynccontextmanager
        async def _resp():
            resp = MagicMock()
            resp.text = AsyncMock(return_value=_dumps(reply))
            yield resp

        return _resp()


_dumps = json.dumps


def _make_local_client(hass, *, known_gateways: set[str] | None = None):
    client = LifeSmartLocalWebClient(hass, HOST, PORT, USER, PASSWORD)
    client._gateways = {GATEWAY} if known_gateways is None else known_gateways
    return client


def _make_cloud_client(hass) -> LifeSmartOpenAPIClient:
    return LifeSmartOpenAPIClient(
        hass,
        "AUTO",
        "APPKEY_XXXXXXXX",
        "APPTOKEN_XXXXXXXX",
        "USERTOKEN_XXXXXXXX",
        "1111111",
    )


def _patch_session(reply_message: object = "success", *, code: int = 0):
    session = _FakeSession(reply_message, code=code)
    return session, patch(
        f"{WEB_CLIENT_MODULE}.async_get_clientsession", return_value=session
    )


def _assert_local_request(
    session: _FakeSession,
    *,
    method: str,
    params: dict | None,
    index: int = -1,
    expected_timeout: float | None = None,
) -> dict:
    assert session.requests, f"未发出 {method} 请求"
    url, body, total_timeout = session.requests[index]
    assert url == f"http://{HOST}:{PORT}/mgaweb/api.{method}"
    expected: dict = {
        "user": USER,
        "password": PASSWORD,
        "id": body["id"],
        "method": method,
    }
    if params is not None:
        expected["params"] = params
    assert body == expected
    if expected_timeout is not None:
        assert total_timeout == expected_timeout
    # 出站报文不得残留本通道后缀
    assert LOCAL_WEB_GATEWAY_SUFFIX not in json.dumps(body, ensure_ascii=False)
    return body


def _flat_keys(node: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in node.items():
        if isinstance(value, dict):
            keys |= _flat_keys(value, f"{prefix}{key}.")
        else:
            keys.add(f"{prefix}{key}")
    return keys


class TestLocalWebCoreAPIs:
    """主文档《LifeSmart 智慧中心本地web服务接口.pdf》p11-37 全部核心接口。"""

    @pytest.mark.asyncio
    async def test_ep_get(self, hass):
        """EpGet（p17-18）：params 仅含 me，返回设备 dict 且 agt 转为公开标识。"""
        client = _make_local_client(hass)
        device = {
            "agt": GATEWAY,
            "me": "2711",
            "devtype": "SL_SW_IF2",
            "name": "流光开关",
            "stat": 1,
            "data": {"L1": {"type": 129, "val": 1, "name": "客厅"}},
            "lDbm": -35,
            "lHeart": 1539143970,
        }
        session, patched = _patch_session([device])

        with patched:
            result = await client.async_get_device(PUBLIC_GATEWAY, "2711")

        _assert_local_request(session, method="EpGet", params={"me": "2711"})
        assert result == {**device, "agt": PUBLIC_GATEWAY}

    @pytest.mark.asyncio
    async def test_ep_get_empty_list_returns_empty_dict(self, hass):
        """EpGet（p17-18）：设备不存在返回空列表时返回 {}。"""
        client = _make_local_client(hass)
        session, patched = _patch_session([])

        with patched:
            result = await client.async_get_device(PUBLIC_GATEWAY, "9999")

        _assert_local_request(session, method="EpGet", params={"me": "9999"})
        assert result == {}

    @pytest.mark.asyncio
    async def test_ep_get_dd_with_and_without_idx(self, hass):
        """EpGetDD（p18-19）：method 为 EpGetDD，支持可选 idx。"""
        client = _make_local_client(hass)
        payload = [
            {
                "valts": 1719377816907,
                "key": "P4",
                "valtag": "",
                "ionid": f"{GATEWAY}/me/ep/0001/m/P4",
                "ts": 1719377816907,
                "val": 212,
                "type": 9,
                "idx": 4,
            }
        ]
        session, patched = _patch_session(payload)

        with patched:
            res_with_idx = await client.async_get_device_dd(PUBLIC_GATEWAY, "0001", 4)
            res_no_idx = await client.async_get_device_dd(PUBLIC_GATEWAY, "0001")

        _assert_local_request(
            session, method="EpGetDD", params={"me": "0001", "idx": 4}, index=0
        )
        _assert_local_request(
            session, method="EpGetDD", params={"me": "0001"}, index=1
        )
        assert res_with_idx == payload
        assert res_no_idx == payload

    @pytest.mark.asyncio
    async def test_ep_batch_set(self, hass):
        """EpBatchSet（p23-26）：本地不传 agt，ioItems 为 JSON 数组串，返回失败列表。"""
        client = _make_local_client(hass)
        items = [
            {"me": "2f14", "idx": "L2", "type": 129, "val": 1},
            {"me": "2f14", "idx": "L1", "type": 129, "val": 1},
        ]
        reply = {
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
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_batch_set(
                PUBLIC_GATEWAY,
                items,
                speed=1,
                retry=3,
                check_io_stat=1,
                uid="TEST",
            )

        _assert_local_request(
            session,
            method="EpBatchSet",
            params={
                "ioItems": (
                    '[{"me":"2f14","idx":"L2","type":129,"val":1},'
                    '{"me":"2f14","idx":"L1","type":129,"val":1}]'
                ),
                "speed": 1,
                "retry": 3,
                "checkIoStat": 1,
                "uid": "TEST",
            },
        )
        assert result == reply

    @pytest.mark.asyncio
    async def test_ep_add_without_and_with_optarg_and_timeout(self, hass):
        """EpAdd（p11-13）：本地 params 不带 agt；optarg 为序列化串并支持 period 超时。"""
        client = _make_local_client(hass)
        session, patched = _patch_session({"me": "271c"})

        with patched:
            res1 = await client.async_add_device(PUBLIC_GATEWAY)
            res2 = await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "SL_SC_BM", "exarg": {"warning_duration": 60}}
            )
            res3 = await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "ZG", "exarg": {"period": 60}}
            )

        assert res1 == {"me": "271c"}
        assert res2 == {"me": "271c"}
        assert res3 == {"me": "271c"}
        _assert_local_request(
            session,
            method="EpAdd",
            params={},
            index=0,
            expected_timeout=HTTP_TIMEOUT,
        )
        _assert_local_request(
            session,
            method="EpAdd",
            params={"optarg": '{"cls":"SL_SC_BM","exarg":{"warning_duration":60}}'},
            index=1,
            expected_timeout=HTTP_TIMEOUT,
        )
        _assert_local_request(
            session,
            method="EpAdd",
            params={"optarg": '{"cls":"ZG","exarg":{"period":60}}'},
            index=2,
            expected_timeout=75.0,
        )

    @pytest.mark.asyncio
    async def test_ep_add_and_remove_zigbee_timeout_defaults_clamp_and_finite(
        self, hass
    ):
        """ZigBee EpAdd(默认60/上限254)与 EpRemove(默认30/上限60)超时与有限值校验。"""
        client = _make_local_client(hass)
        session, patched = _patch_session({"me": "271c"})

        with patched:
            await client.async_add_device(PUBLIC_GATEWAY, {"cls": "ZG"})
            await client.async_add_device(PUBLIC_GATEWAY, {"cls": "zg"})
            await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "ZG", "exarg": {"period": 254}}
            )
            await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "ZG", "exarg": {"period": 999}}
            )
            await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "SL_SC_BM", "exarg": {"period": 60}}
            )
            await client.async_remove_device(
                PUBLIC_GATEWAY, "6df0", optarg={"cls": "ZG"}
            )
            await client.async_remove_device(
                PUBLIC_GATEWAY,
                "6df0",
                optarg={"cls": "ZG", "exarg": {"period": 120}},
            )

        assert [req[2] for req in session.requests] == [
            75.0,
            75.0,
            269.0,
            269.0,
            HTTP_TIMEOUT,
            45.0,
            75.0,
        ]
        # inf / nan / bool / 非正数回退默认 ZigBee period，绝不产生无限或非法超时
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "ZG", "exarg": {"period": float("inf")}},
                default_zg_period=60,
                max_zg_period=254,
            )
            == 75.0
        )
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "ZG", "exarg": {"period": float("nan")}},
                default_zg_period=60,
                max_zg_period=254,
            )
            == 75.0
        )
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "ZG", "exarg": {"period": True}},
                default_zg_period=30,
                max_zg_period=60,
            )
            == 45.0
        )
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "ZG", "exarg": {"period": -5}},
                default_zg_period=30,
                max_zg_period=60,
            )
            == 45.0
        )

    @pytest.mark.asyncio
    async def test_ep_remove_without_and_with_optarg(self, hass):
        """EpRemove（p14-15）：本地 params 含 me，兼容可选 ZigBee optarg。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            res1 = await client.async_remove_device(PUBLIC_GATEWAY, "2832")
            res2 = await client.async_remove_device(
                PUBLIC_GATEWAY,
                "6df0",
                optarg={"cls": "ZG", "exarg": {"period": 45}},
            )

        assert res1 == 0
        assert res2 == 0
        _assert_local_request(
            session,
            method="EpRemove",
            params={"me": "2832"},
            index=0,
            expected_timeout=HTTP_TIMEOUT,
        )
        _assert_local_request(
            session,
            method="EpRemove",
            params={
                "me": "6df0",
                "optarg": '{"cls":"ZG","exarg":{"period":45}}',
            },
            index=1,
            expected_timeout=60.0,
        )

    @pytest.mark.asyncio
    async def test_ep_search_smart(self, hass):
        """EpSearchSmart（p29-31）：本地 params 仅含 mode（无 agt）。"""
        client = _make_local_client(hass)
        devices = [
            {
                "lsid": "_wQBANxPIiTZEAAAAAAAAA",
                "name": "SPOT",
                "ip": "192.168.1.56",
                "ttl": 1,
                "sn": "dc:4f:22:24:d9:10",
            }
        ]
        session, patched = _patch_session(devices)

        with patched:
            result = await client.async_search_smart(PUBLIC_GATEWAY, "notexist")

        _assert_local_request(
            session, method="EpSearchSmart", params={"mode": "notexist"}
        )
        assert result == devices

    @pytest.mark.asyncio
    async def test_ep_add_smart_with_and_without_credentials(self, hass):
        """EpAddSmart（p31-32）：本地不传 agt，支持可选 user/pwd。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("2d3a")

        with patched:
            res1 = await client.async_add_smart(
                PUBLIC_GATEWAY,
                "A9IAAEJDMzQwMDJGMUY3QQ",
                "192.168.1.145",
                "CameraByOpenApi",
            )
            res2 = await client.async_add_smart(
                PUBLIC_GATEWAY,
                "A9IAAEJDMzQwMDJGMUY3QQ",
                "192.168.1.145",
                "CameraByOpenApi",
                user="camadmin",
                pwd="cam-secret",
            )

        assert res1 == "2d3a"
        assert res2 == "2d3a"
        _assert_local_request(
            session,
            method="EpAddSmart",
            params={
                "lsid": "A9IAAEJDMzQwMDJGMUY3QQ",
                "ip": "192.168.1.145",
                "name": "CameraByOpenApi",
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="EpAddSmart",
            params={
                "lsid": "A9IAAEJDMzQwMDJGMUY3QQ",
                "ip": "192.168.1.145",
                "name": "CameraByOpenApi",
                "user": "camadmin",
                "pwd": "cam-secret",
            },
            index=1,
        )

    @pytest.mark.asyncio
    async def test_ep_add_smart_blank_credentials_and_pwd_no_leak(self, hass, caplog):
        """EpAddSmart：本地支持非空 user+空密码、双空省略；异常与日志均不泄露 pwd。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("2d3a")
        secret_pwd = "TOP-SECRET-SMART-PWD-999!"

        with patched:
            assert (
                await client.async_add_smart(
                    PUBLIC_GATEWAY,
                    "L1",
                    "192.168.1.145",
                    "Cam",
                    user="camadmin",
                    pwd="",
                )
                == "2d3a"
            )
            assert (
                await client.async_add_smart(
                    PUBLIC_GATEWAY,
                    "L1",
                    "192.168.1.145",
                    "Cam",
                    user="",
                    pwd="",
                )
                == "2d3a"
            )

        _assert_local_request(
            session,
            method="EpAddSmart",
            params={
                "lsid": "L1",
                "ip": "192.168.1.145",
                "name": "Cam",
                "user": "camadmin",
                "pwd": "",
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="EpAddSmart",
            params={"lsid": "L1", "ip": "192.168.1.145", "name": "Cam"},
            index=1,
        )

        # 云端传空串/纯空白 user/pwd 视同未给凭据，不误报 capability_unsupported
        cloud = _make_cloud_client(hass)
        with patch.object(
            cloud, "_async_call_api", AsyncMock(return_value={"code": 0, "message": "ok"})
        ) as mock_cloud:
            assert (
                await cloud.async_add_smart(
                    "AGT1", "L1", "192.168.1.145", "Cam", user="", pwd=""
                )
                == "ok"
            )
            assert (
                await cloud.async_add_smart(
                    "AGT1", "L1", "192.168.1.145", "Cam", user="   ", pwd="  "
                )
                == "ok"
            )
        assert mock_cloud.await_count == 2

        # EpAddSmart 错误码回显含密码或底层传输异常时，异常文案与日志绝不含明文 pwd
        err_session, err_patched = _patch_session(
            f"bad pwd {secret_pwd}", code=10009
        )
        with (
            caplog.at_level(logging.DEBUG),
            err_patched,
            pytest.raises(LifeSmartAPIError) as api_exc,
        ):
            await client.async_add_smart(
                PUBLIC_GATEWAY,
                "L1",
                "192.168.1.145",
                "Cam",
                user="camadmin",
                pwd=secret_pwd,
            )
        assert len(err_session.requests) == 1
        assert secret_pwd not in str(api_exc.value)
        assert secret_pwd not in caplog.text

        failing_session = MagicMock()
        failing_session.post.side_effect = OSError(f"boom {secret_pwd}")
        with (
            caplog.at_level(logging.DEBUG),
            patch(
                f"{WEB_CLIENT_MODULE}.async_get_clientsession",
                return_value=failing_session,
            ),
            pytest.raises(LifeSmartAPIError) as net_exc,
        ):
            await client.async_add_smart(
                PUBLIC_GATEWAY,
                "L1",
                "192.168.1.145",
                "Cam",
                user="camadmin",
                pwd=secret_pwd,
            )
        assert secret_pwd not in str(net_exc.value)
        assert secret_pwd not in caplog.text

    @pytest.mark.asyncio
    async def test_ep_get_agt_state(self, hass):
        """EpGetAgtState（p32-33）：本地 params 为 {}。"""
        client = _make_local_client(hass)
        reply = {"state": 2, "agt_ver": "1.0.68p8", "name": "智慧中心MINIV2"}
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_agt_state(PUBLIC_GATEWAY)

        _assert_local_request(session, method="EpGetAgtState", params={})
        assert result == reply

    @pytest.mark.asyncio
    async def test_ep_get_attrs(self, hass):
        """EpGetAttrs（p35-37）：本地 params 含 me 与 attrNames 序列化数组串。"""
        client = _make_local_client(hass)
        reply = {"PairCfg": {"warning_duration": 62}}
        session, patched = _patch_session(reply)

        with patched:
            res_list = await client.async_get_device_attrs(
                PUBLIC_GATEWAY, "2e97", ["PairCfg"]
            )
            res_str = await client.async_get_device_attrs(
                PUBLIC_GATEWAY, "2e97", "PairCfg"
            )

        assert res_list == reply
        assert res_str == reply
        _assert_local_request(
            session,
            method="EpGetAttrs",
            params={"me": "2e97", "attrNames": '["PairCfg"]'},
            index=0,
        )
        _assert_local_request(
            session,
            method="EpGetAttrs",
            params={"me": "2e97", "attrNames": '["PairCfg"]'},
            index=1,
        )

    @pytest.mark.asyncio
    async def test_ep_get_attrs_with_attr_metas(self, hass):
        """EpGetAttrs（云平台 v1.40 p73-75）：本地 Web 支持可选 attrMetas。"""
        client = _make_local_client(hass)
        reply = {"P_XX": "decoded"}
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_device_attrs(
                PUBLIC_GATEWAY,
                "2e97",
                ["P_XX"],
                attr_metas={"P_XX": "serialize", "P_YY": "base64"},
            )

        assert result == reply
        _assert_local_request(
            session,
            method="EpGetAttrs",
            params={
                "me": "2e97",
                "attrNames": '["P_XX"]',
                "attrMetas": '{"P_XX":"serialize","P_YY":"base64"}',
            },
            index=0,
        )
        with pytest.raises(ValueError):
            await client.async_get_device_attrs(
                PUBLIC_GATEWAY, "2e97", ["P_XX"], attr_metas={"P_XX": "invalid"}
            )


class TestLocalWebAIAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - AIAPI.pdf》p17-25 全部 6 个接口。"""

    @pytest.mark.asyncio
    async def test_get_all_ais_returns_all_classes_while_scene_list_filters(self, hass):
        """GetAllAIs（p17-18）：返回全部 AI 且转换 agt；_async_get_scene_list 仅返回 scene。"""
        client = _make_local_client(hass)
        raw_ais = [
            {
                "cls": "scene",
                "agt": GATEWAY,
                "pause": False,
                "state": 3,
                "name": "Scene Test",
                "id": "AI1535517960",
            },
            {
                "cls": "aib",
                "agt": GATEWAY,
                "pause": False,
                "name": "AIB Test",
                "ext_loc": '{"key":"LS","location":"HangZhou"}',
                "id": "AIB_1535627104",
            },
            {
                "cls": "grouprgbw",
                "agt": GATEWAY,
                "pause": False,
                "name": "RGB Group",
                "id": "AI_RGB_1",
            },
        ]
        session, patched = _patch_session(raw_ais)

        with patched:
            all_ais = await client.async_get_all_ais(PUBLIC_GATEWAY)
            scenes = await client.async_get_scene_list(PUBLIC_GATEWAY)

        _assert_local_request(session, method="GetAllAIs", params={}, index=0)
        assert len(all_ais) == 3
        assert all(item["agt"] == PUBLIC_GATEWAY for item in all_ais)
        assert [item["cls"] for item in all_ais] == ["scene", "aib", "grouprgbw"]
        assert len(scenes) == 1
        assert scenes[0]["id"] == "AI1535517960"
        assert scenes[0]["agt"] == PUBLIC_GATEWAY

    @pytest.mark.asyncio
    async def test_get_ai_with_and_without_lang_and_gateway_rewrite(self, hass):
        """GetAI（p18-21）：按 id 与可选 lang 查询，返回中内嵌 agt 转为公开标识。"""
        client = _make_local_client(hass)
        reply = {
            "id": "AI1535517960",
            "name": "Scene Test",
            "cls": "scene",
            "pause": False,
            "state": 1,
            "config": {
                "items": [
                    {
                        "act": "SET",
                        "type": "io",
                        "agt": GATEWAY,
                        "me": "2cd6",
                        "arg": {"L1": "on"},
                    }
                ]
            },
        }
        session, patched = _patch_session(reply)

        with patched:
            res1 = await client.async_get_ai(PUBLIC_GATEWAY, "AI1535517960")
            res2 = await client.async_get_ai(
                PUBLIC_GATEWAY, "AIB_1537842782", lang="zh"
            )

        _assert_local_request(
            session, method="GetAI", params={"id": "AI1535517960"}, index=0
        )
        _assert_local_request(
            session,
            method="GetAI",
            params={"id": "AIB_1537842782", "lang": "zh"},
            index=1,
        )
        assert res1["config"]["items"][0]["agt"] == PUBLIC_GATEWAY
        assert res2["id"] == "AI1535517960"

    @pytest.mark.asyncio
    async def test_create_ai_strips_gateway_suffix_and_serializes(self, hass):
        """CreateAI（p21-22）：ai 序列化为 JSON 串并剥离内嵌 agt 后缀。"""
        client = _make_local_client(hass)
        session, patched = _patch_session({"id": "AI_OI_1535701495"})
        ai_cfg = {
            "name": "Scene Test2",
            "cls": "scene",
            "config": {
                "items": [
                    {
                        "act": "SET",
                        "agt": PUBLIC_GATEWAY,
                        "arg": {"RGBW": "FLIP"},
                        "me": "2d24",
                        "type": "io",
                    }
                ]
            },
        }

        with patched:
            result = await client.async_create_ai(PUBLIC_GATEWAY, ai_cfg)

        assert result == {"id": "AI_OI_1535701495"}
        body = _assert_local_request(
            session,
            method="CreateAI",
            params={
                "ai": (
                    '{"name":"Scene Test2","cls":"scene","config":{"items":'
                    '[{"act":"SET","agt":"' + GATEWAY + '","arg":{"RGBW":"FLIP"},'
                    '"me":"2d24","type":"io"}]}}'
                )
            },
        )
        assert json.loads(body["params"]["ai"])["config"]["items"][0]["agt"] == GATEWAY

    @pytest.mark.asyncio
    async def test_create_modify_get_ai_recursive_nested_gateways_and_immutability(
        self, hass
    ):
        """AIAPI p10/p13-14：schedule.intent.agt 与 CMDS.arg[*].agt 双向递归转换且不可变。"""
        client = _make_local_client(hass)
        schedule_ai = {
            "name": "Morning Schedule",
            "cls": "schedule",
            "config": {
                "items": [
                    {
                        "cron": "0 7 * * *",
                        "intent": {
                            "act": "SET",
                            "type": "io",
                            "agt": PUBLIC_GATEWAY,
                            "me": "2cd6",
                            "arg": {"L1": "on"},
                        },
                    }
                ]
            },
        }
        cmds_config = {
            "items": [
                {
                    "act": "CMDS",
                    "type": "cmds",
                    "arg": [
                        {
                            "agt": PUBLIC_GATEWAY,
                            "me": "2cd6",
                            "idx": "L1",
                            "type": 129,
                            "val": 1,
                        },
                        {
                            "agt": PUBLIC_GATEWAY,
                            "me": "2d24",
                            "idx": "RGBW",
                            "type": 255,
                            "val": 16711680,
                        },
                    ],
                }
            ]
        }
        schedule_snapshot = copy.deepcopy(schedule_ai)
        cmds_snapshot = copy.deepcopy(cmds_config)

        session, patched = _patch_session({"id": "AI_SCH_1"})
        with patched:
            await client.async_create_ai(PUBLIC_GATEWAY, schedule_ai)
            await client.async_modify_ai(
                PUBLIC_GATEWAY, "AI_CMDS_1", config=cmds_config
            )

        # 调用方原始对象保持完全不可变
        assert schedule_ai == schedule_snapshot
        assert cmds_config == cmds_snapshot

        sent_create = json.loads(session.requests[0][1]["params"]["ai"])
        assert sent_create["config"]["items"][0]["intent"]["agt"] == GATEWAY
        sent_modify = json.loads(session.requests[1][1]["params"]["config"])
        assert [a["agt"] for a in sent_modify["items"][0]["arg"]] == [
            GATEWAY,
            GATEWAY,
        ]

        # 入站 GetAI 递归还原为公开标识且不修改服务端应答原对象
        raw_reply = {
            "id": "AI_MIXED",
            "cls": "schedule",
            "agt": GATEWAY,
            "config": {
                "items": [
                    {
                        "cron": "0 7 * * *",
                        "intent": {
                            "act": "CMDS",
                            "agt": GATEWAY,
                            "arg": [{"agt": GATEWAY, "me": "2cd6", "idx": "L1"}],
                        },
                    }
                ]
            },
        }
        get_session, get_patched = _patch_session(raw_reply)
        with get_patched:
            got = await client.async_get_ai(PUBLIC_GATEWAY, "AI_MIXED")
        assert len(get_session.requests) == 1
        assert got["agt"] == PUBLIC_GATEWAY
        assert got["config"]["items"][0]["intent"]["agt"] == PUBLIC_GATEWAY
        assert (
            got["config"]["items"][0]["intent"]["arg"][0]["agt"] == PUBLIC_GATEWAY
        )

        # 出站嵌套跨网关 agt 在发请求前被 _real_gateway 拦截
        bad_session, bad_patched = _patch_session("ok")
        with bad_patched:
            with pytest.raises(HomeAssistantError) as exc1:
                await client.async_create_ai(
                    PUBLIC_GATEWAY,
                    {
                        "name": "Bad",
                        "cls": "schedule",
                        "config": {
                            "items": [{"intent": {"agt": FOREIGN_GATEWAY}}]
                        },
                    },
                )
            with pytest.raises(HomeAssistantError) as exc2:
                await client.async_modify_ai(
                    PUBLIC_GATEWAY,
                    "AI1",
                    config={"items": [{"act": "CMDS", "arg": [{"agt": FOREIGN_GATEWAY}]}]},
                )
        assert exc1.value.translation_key == "foreign_hub_device"
        assert exc2.value.translation_key == "foreign_hub_device"
        assert bad_session.requests == []

    @pytest.mark.asyncio
    async def test_create_ai_rejects_empty_object(self, hass):
        """CreateAI：空字典 {} 或 '{}' 在发请求前抛 ValueError。"""
        client = _make_local_client(hass)
        session, patched = _patch_session({"id": "AI1"})

        with patched:
            for bad in ({}, "{}", " { } "):
                with pytest.raises(ValueError, match="ai"):
                    await client.async_create_ai(PUBLIC_GATEWAY, bad)

        assert session.requests == []

    @pytest.mark.asyncio
    async def test_modify_ai_fields_and_validation(self, hass):
        """ModifyAI（p22-23）：支持改 name / ext_loc / config，全空抛 ValueError。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_modify_ai(
                    PUBLIC_GATEWAY,
                    "AI1535517960",
                    name="New Scene",
                    ext_loc={"key": "LS"},
                    config={
                        "items": [
                            {
                                "act": "SET",
                                "agt": PUBLIC_GATEWAY,
                                "me": "2cd6",
                                "type": "io",
                                "arg": {"L1": "on"},
                            }
                        ]
                    },
                )
                == 0
            )
            with pytest.raises(ValueError, match="name"):
                await client.async_modify_ai(PUBLIC_GATEWAY, "AI1535517960", name="   ")
            for bad_kwargs in (
                {"config": {}},
                {"config": "{}"},
                {"config": " { } "},
                {"ext_loc": {}},
                {"ext_loc": "{}"},
                {"ext_loc": " { } "},
            ):
                with pytest.raises(ValueError, match="name"):
                    await client.async_modify_ai(
                        PUBLIC_GATEWAY, "AI1535517960", **bad_kwargs
                    )
            assert (
                await client.async_modify_ai(
                    PUBLIC_GATEWAY,
                    "AI1535517960",
                    name="OnlyName",
                    config={},
                    ext_loc=" { } ",
                )
                == 0
            )
            assert (
                await client.async_modify_ai(
                    PUBLIC_GATEWAY,
                    "AI1535517960",
                    config={
                        "items": (
                            {
                                "act": "SET",
                                "agt": PUBLIC_GATEWAY,
                                "me": "2cd6",
                                "nested": ({"agt": PUBLIC_GATEWAY},),
                            },
                        )
                    },
                )
                == 0
            )

        assert len(session.requests) == 3
        _assert_local_request(
            session,
            method="ModifyAI",
            params={
                "id": "AI1535517960",
                "name": "New Scene",
                "ext_loc": '{"key":"LS"}',
                "config": (
                    '{"items":[{"act":"SET","agt":"' + GATEWAY + '","me":"2cd6",'
                    '"type":"io","arg":{"L1":"on"}}]}'
                ),
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="ModifyAI",
            params={"id": "AI1535517960", "name": "OnlyName"},
            index=1,
        )
        _assert_local_request(
            session,
            method="ModifyAI",
            params={
                "id": "AI1535517960",
                "config": (
                    '{"items":[{"act":"SET","agt":"'
                    + GATEWAY
                    + '","me":"2cd6","nested":[{"agt":"'
                    + GATEWAY
                    + '"}]}]}'
                ),
            },
            index=2,
        )

    @pytest.mark.asyncio
    async def test_delete_ai(self, hass):
        """DeleteAI（p23-24）：按 id 删除 AI。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            result = await client.async_delete_ai(PUBLIC_GATEWAY, "AI1535517960")

        assert result == 0
        _assert_local_request(
            session, method="DeleteAI", params={"id": "AI1535517960"}
        )

    @pytest.mark.asyncio
    async def test_control_ai_all_commands_and_set_scene_zero_regression(self, hass):
        """ControlAI（p24-25）：支持全部控制指令与 nonResp，并保持 _async_set_scene 不变。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_control_ai(
                    PUBLIC_GATEWAY, "sys_sch_2f09_P1", {"command": "resume"}
                )
                == 0
            )
            assert (
                await client.async_control_ai(
                    PUBLIC_GATEWAY,
                    "AI_RGB_1",
                    {
                        "command": "turn",
                        "param": {"RGBW": {"type": 0xFF, "val": 0x00FF0000}},
                    },
                    non_resp=True,
                )
                == 0
            )
            assert await client.async_set_scene(PUBLIC_GATEWAY, "AI1535517960") == 0

        _assert_local_request(
            session,
            method="ControlAI",
            params={
                "id": "sys_sch_2f09_P1",
                "control": '{"command":"resume"}',
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="ControlAI",
            params={
                "id": "AI_RGB_1",
                "control": (
                    '{"command":"turn","param":{"RGBW":{"type":255,"val":16711680}}}'
                ),
                "nonResp": 1,
            },
            index=1,
        )
        # 既有 _async_set_scene 零回归
        _, scene_body, _ = session.requests[2]
        assert scene_body["method"] == "ControlAI"
        assert scene_body["params"]["id"] == "AI1535517960"
        assert json.loads(scene_body["params"]["control"]) == {"command": "runOnce"}
        assert scene_body["params"]["nonResp"] == 1


class TestLocalWebFavAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - FavAPI.pdf》p4-12 全部 5 个接口。"""

    @pytest.mark.asyncio
    async def test_fav_get_all(self, hass):
        """FavGetAll（p4-6）：传 degree 并转换 favConfigs[*].items[*].agt 为公开标识。"""
        client = _make_local_client(hass)
        reply = {
            "favIds": ["home", "ugrp1"],
            "favConfigs": {
                "home": {
                    "key": "home",
                    "name": "Home",
                    "loc": "Main",
                    "index": 10,
                    "items": [
                        {"cgy": "ep", "agt": GATEWAY, "me": "2f2a", "index": 10},
                        {"cgy": "ai", "agt": GATEWAY, "ai": "AI1", "index": 20},
                    ],
                },
                "ugrp1": {
                    "key": "ugrp1",
                    "name": "客厅",
                    "index": 20,
                    "items": [],
                },
            },
        }
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_all_favorites(PUBLIC_GATEWAY, degree=2)

        _assert_local_request(session, method="FavGetAll", params={"degree": 2})
        items = result["favConfigs"]["home"]["items"]
        assert items[0]["agt"] == PUBLIC_GATEWAY
        assert items[1]["agt"] == PUBLIC_GATEWAY

    @pytest.mark.asyncio
    async def test_fav_get_one(self, hass):
        """FavGetOne（p6-7）：传 favId 并转换 items[*].agt 为公开标识。"""
        client = _make_local_client(hass)
        reply = {
            "key": "ugrp1",
            "name": "客厅",
            "loc": "living_room",
            "items": [{"cgy": "ep", "agt": GATEWAY, "me": "2f2a", "index": 10}],
        }
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_favorite(PUBLIC_GATEWAY, "ugrp1")

        _assert_local_request(session, method="FavGetOne", params={"favId": "ugrp1"})
        assert result["items"][0]["agt"] == PUBLIC_GATEWAY

    @pytest.mark.asyncio
    async def test_fav_add_one(self, hass):
        """FavAddOne（p8-9）：items 剥离网关后缀后序列化为 JSON 数组串，返回 favId。"""
        client = _make_local_client(hass)
        session, patched = _patch_session({"favId": "ugrp7"})

        with patched:
            result = await client.async_create_favorite(
                PUBLIC_GATEWAY,
                "客厅",
                loc="living_room",
                index=0,
                items=[
                    {"cgy": "ep", "agt": PUBLIC_GATEWAY, "me": "2f2a"},
                    {"cgy": "ep", "agt": PUBLIC_GATEWAY, "me": "307e"},
                ],
            )

        assert result == {"favId": "ugrp7"}
        _assert_local_request(
            session,
            method="FavAddOne",
            params={
                "name": "客厅",
                "loc": "living_room",
                "index": 0,
                "items": (
                    '[{"cgy":"ep","agt":"' + GATEWAY + '","me":"2f2a"},'
                    '{"cgy":"ep","agt":"' + GATEWAY + '","me":"307e"}]'
                ),
            },
        )

    @pytest.mark.asyncio
    async def test_fav_set_one(self, hass):
        """FavSetOne（p10-11）：支持 index=0 与 items=[]，全空抛 ValueError。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_modify_favorite(
                    PUBLIC_GATEWAY,
                    "ugrp7",
                    name="客厅2",
                    items=[{"cgy": "ep", "agt": PUBLIC_GATEWAY, "me": "2f2a"}],
                )
                == 0
            )
            assert (
                await client.async_modify_favorite(
                    PUBLIC_GATEWAY, "ugrp7", index=0, items=[]
                )
                == 0
            )
            assert (
                await client.async_modify_favorite(
                    PUBLIC_GATEWAY,
                    "ugrp7",
                    items=(
                        {
                            "cgy": "ep",
                            "agt": PUBLIC_GATEWAY,
                            "children": ({"agt": PUBLIC_GATEWAY, "me": "2f2b"},),
                        },
                    ),
                )
                == 0
            )
            with pytest.raises(ValueError, match="name"):
                await client.async_modify_favorite(PUBLIC_GATEWAY, "ugrp7", name="  ")

        assert len(session.requests) == 3
        _assert_local_request(
            session,
            method="FavSetOne",
            params={
                "favId": "ugrp7",
                "name": "客厅2",
                "items": '[{"cgy":"ep","agt":"' + GATEWAY + '","me":"2f2a"}]',
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="FavSetOne",
            params={"favId": "ugrp7", "index": 0, "items": "[]"},
            index=1,
        )
        _assert_local_request(
            session,
            method="FavSetOne",
            params={
                "favId": "ugrp7",
                "items": (
                    '[{"cgy":"ep","agt":"'
                    + GATEWAY
                    + '","children":[{"agt":"'
                    + GATEWAY
                    + '","me":"2f2b"}]}]'
                ),
            },
            index=2,
        )

    @pytest.mark.asyncio
    async def test_fav_remove_one(self, hass):
        """FavRemoveOne（p11-12）：method 与 URL 均为 FavRemoveOne（修正 p12 印刷笔误）。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            result = await client.async_delete_favorite(PUBLIC_GATEWAY, "ugrp7")

        assert result == 0
        _assert_local_request(
            session, method="FavRemoveOne", params={"favId": "ugrp7"}
        )


class TestLocalWebSuperBowlAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - 超级碗.pdf》p3-20 全部遥控与学习接口。"""

    @pytest.mark.asyncio
    async def test_del_remote(self, hass):
        """DelRemote（p4-5）：本地 params 仅含 id，不传 agt。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("ok")

        with patched:
            result = await client.async_del_ir_remote(
                PUBLIC_GATEWAY, "AI_IR_2718_1470028017"
            )

        assert result == 0
        _assert_local_request(
            session, method="DelRemote", params={"id": "AI_IR_2718_1470028017"}
        )

    @pytest.mark.asyncio
    async def test_set_remote_name_and_ext_loc(self, hass):
        """SetRemoteName（p5-6）：支持改名/改 ext_loc，不传 agt，全空抛 ValueError。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_set_ir_remote_name(
                    PUBLIC_GATEWAY,
                    "AI_IR_2718_1470028017",
                    "REMOTE_CONTROLLER",
                    ext_loc={"key": "LS", "location": "HangZhou"},
                )
                == 0
            )
            with pytest.raises(ValueError, match="name 或 ext_loc"):
                await client.async_set_ir_remote_name(
                    PUBLIC_GATEWAY, "AI_IR_2718_1470028017", "  ", ext_loc="  "
                )
            for empty_ext in ({}, "{}", " { } "):
                with pytest.raises(ValueError, match="name 或 ext_loc"):
                    await client.async_set_ir_remote_name(
                        PUBLIC_GATEWAY,
                        "AI_IR_2718_1470028017",
                        ext_loc=empty_ext,
                    )
            for empty_ext in ({}, "{}", " { } "):
                assert (
                    await client.async_set_ir_remote_name(
                        PUBLIC_GATEWAY,
                        "AI_IR_2718_1470028017",
                        "ONLY_NAME",
                        ext_loc=empty_ext,
                    )
                    == 0
                )

        assert len(session.requests) == 4
        _assert_local_request(
            session,
            method="SetRemoteName",
            params={
                "id": "AI_IR_2718_1470028017",
                "name": "REMOTE_CONTROLLER",
                "ext_loc": '{"key":"LS","location":"HangZhou"}',
            },
            index=0,
        )
        for idx in (1, 2, 3):
            _assert_local_request(
                session,
                method="SetRemoteName",
                params={"id": "AI_IR_2718_1470028017", "name": "ONLY_NAME"},
                index=idx,
            )

    @pytest.mark.asyncio
    async def test_get_custom_keys(self, hass):
        """GetCustomKeys（p7-8）：本地仅传 ai（无需 category/brand），返回 data 字典。"""
        client = _make_local_client(hass)
        reply = {
            "params": {"ai": "AI_IR_2713_1477029095"},
            "data": {"gh": "CS_3", "g": "CS_2"},
        }
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_custom_ir_keys(
                PUBLIC_GATEWAY, "AI_IR_2713_1477029095"
            )

        _assert_local_request(
            session,
            method="GetCustomKeys",
            params={"ai": "AI_IR_2713_1477029095"},
        )
        assert result == {"gh": "CS_3", "g": "CS_2"}

    @pytest.mark.asyncio
    async def test_send_remotes_keys_and_rejects_ac_state_item(self, hass):
        """SendRemotesKeys（p8-9）：本地不传 agt/brand，keys 为对象数组；拒绝空调全态项。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("ok")

        with patched:
            result = await client.async_send_remotes_keys(
                PUBLIC_GATEWAY,
                "2735",
                [
                    {
                        "category": "tv",
                        "brand": "changhong",
                        "ai": "AI_IR_2735_1503631196",
                        "delay": 1,
                        "keys": ["POWER", "MENU"],
                    },
                    {
                        "category": "fan",
                        "ai": "AI_IR_2735_1503631206",
                        "delay": 1,
                        "keys": ["POWER", "WIND"],
                    },
                ],
            )
            with pytest.raises(HomeAssistantError) as exc_info:
                await client.async_send_remotes_keys(
                    PUBLIC_GATEWAY,
                    "2735",
                    [
                        {
                            "category": "ac",
                            "brand": "daikin",
                            "ai": "AI_IR_AC",
                            "key": "power",
                            "power": 1,
                            "mode": 1,
                            "temp": 26,
                            "wind": 0,
                            "swing": 0,
                        }
                    ],
                )

        assert result == 0
        assert exc_info.value.translation_key == "capability_unsupported"
        assert exc_info.value.translation_placeholders == {"capability": "ir_control"}
        assert len(session.requests) == 1
        _assert_local_request(
            session,
            method="SendRemotesKeys",
            params={
                "me": "2735",
                "keys": [
                    {
                        "category": "tv",
                        "ai": "AI_IR_2735_1503631196",
                        "delay": 1,
                        "keys": ["POWER", "MENU"],
                    },
                    {
                        "category": "fan",
                        "ai": "AI_IR_2735_1503631206",
                        "delay": 1,
                        "keys": ["POWER", "WIND"],
                    },
                ],
            },
        )

    @pytest.mark.asyncio
    async def test_send_codes_formats_and_requires_agt(self, hass):
        """SendCodes（p9-10）：params 含 me 与序列化 keys 数组串，无 agt 时拒绝。"""
        client = _make_local_client(hass)
        raw_hex = "018B4F0538016F4F3E57FF57FF7FFDD554FF0001AD8B0360014F6F0340C2"
        session, patched = _patch_session("ok")

        with patched:
            res1 = await client.async_send_ir_code(
                "2718",
                {
                    "agt": PUBLIC_GATEWAY,
                    "me": "2718",
                    "keys": [{"param": {"data": raw_hex, "type": 1}}],
                },
            )
            res2 = await client.async_send_ir_code(
                "2718",
                {
                    "agt": PUBLIC_GATEWAY,
                    "keys": [{"data": raw_hex, "type": 1, "duty": 3}],
                },
            )
            with pytest.raises(ValueError, match="agt"):
                await client.async_send_ir_code("2718", [{"data": raw_hex, "type": 1}])

        assert res1 == 0
        assert res2 == 0
        _assert_local_request(
            session,
            method="SendCodes",
            params={
                "me": "2718",
                "keys": f'[{{"param":{{"data":"{raw_hex}","type":1}}}}]',
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="SendCodes",
            params={
                "me": "2718",
                "keys": f'[{{"param":{{"data":"{raw_hex}","type":1,"duty":3}}}}]',
            },
            index=1,
        )
        # 全数字十六进制原始红外码字符串与缺省 type=1 自动补齐
        assert (
            LifeSmartLocalWebClient._serialize_send_codes("123456")
            == '[{"param":{"data":"123456","type":1}}]'
        )
        assert (
            LifeSmartLocalWebClient._serialize_send_codes([{"data": "018B4F"}])
            == '[{"param":{"data":"018B4F","type":1}}]'
        )

    @pytest.mark.asyncio
    async def test_send_ir_code_cross_channel_tcp_blocked_cloud_and_local_ok(
        self, hass
    ):
        """SendCodes 映射载荷：8888 无论连断均抛 capability_unsupported，云端正常发。"""
        payload = {
            "agt": "AGT1",
            "me": "2718",
            "keys": '[{"param":{"data":"018B4F","type":1}}]',
        }
        tcp_disconnected = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        tcp_connected = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        tcp_connected.writer = MagicMock()
        tcp_connected.writer.is_closing.return_value = False
        tcp_connected._factory = MagicMock()

        for tcp in (tcp_disconnected, tcp_connected):
            with pytest.raises(HomeAssistantError) as exc_info:
                await tcp.async_send_ir_code("2718", payload)
            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == "capability_unsupported"
            assert exc_info.value.translation_placeholders == {
                "capability": ClientCapability.SEND_IR_CODE.value
            }
        tcp_connected.writer.write.assert_not_called()
        tcp_connected._factory.build_send_code_packet.assert_not_called()

        # 8888 原始字节/列表调用保持零回归
        with patch.object(
            tcp_connected, "_async_send_ir_code", AsyncMock(return_value=0)
        ) as mock_raw:
            assert await tcp_connected.async_send_ir_code("2718", b"\x01\x02") == 0
            mock_raw.assert_awaited_once_with("2718", b"\x01\x02")

        # 云端接受映射载荷并下发紧凑 JSON
        cloud = _make_cloud_client(hass)
        with patch.object(
            cloud, "_async_call_api", AsyncMock(return_value={"code": 0})
        ) as mock_cloud:
            assert await cloud.async_send_ir_code("2718", payload) == 0
            mock_cloud.assert_awaited_once_with(
                "SendCodes",
                {
                    "agt": "AGT1",
                    "me": "2718",
                    "keys": '[{"param":{"data":"018B4F","type":1}}]',
                },
                api_path="/irapi",
            )

    @pytest.mark.asyncio
    async def test_send_remotes_keys_brand_enforcement_across_channels(self, hass):
        """SendRemotesKeys：云端缺 brand 抛 ValueError，8888 先抛 capability_unsupported。"""
        no_brand_keys = [
            {"category": "tv", "ai": "AI_IR_1", "keys": ["POWER"]}
        ]
        cloud = _make_cloud_client(hass)
        with patch.object(
            cloud, "_async_call_api", AsyncMock(return_value={"code": 0})
        ) as mock_cloud:
            with pytest.raises(ValueError, match="brand"):
                await cloud.async_send_remotes_keys("AGT1", "2735", no_brand_keys)
            with pytest.raises(ValueError, match="brand"):
                await cloud.async_send_remotes_keys(
                    "AGT1",
                    "2735",
                    [
                        {
                            "category": "tv",
                            "brand": "   ",
                            "ai": "AI_IR_1",
                            "keys": ["POWER"],
                        }
                    ],
                )
        mock_cloud.assert_not_awaited()

        tcp = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        with pytest.raises(HomeAssistantError) as exc_info:
            await tcp.async_send_remotes_keys("AGT1", "2735", no_brand_keys)
        assert exc_info.value.translation_key == "capability_unsupported"
        assert exc_info.value.translation_placeholders == {
            "capability": ClientCapability.SEND_REMOTES_KEYS.value
        }

    @pytest.mark.asyncio
    async def test_get_remote(self, hass):
        """GetRemote（p11-12）：本地 params 含 ai 与 needKeys，无 agt。"""
        client = _make_local_client(hass)
        reply = {
            "name": "电视遥控器",
            "category": "tv",
            "brand": "LG",
            "ts": 1537175081,
            "keys": ["POWER", "MUTE"],
            "codes": {
                "POWER": {"type": 1, "duty": 3, "data": "7F5F_IR_DATA", "name": "NAME"}
            },
        }
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_ir_remote(
                PUBLIC_GATEWAY, "AI_IR_2d14_1537154656", need_keys=2
            )

        _assert_local_request(
            session,
            method="GetRemote",
            params={"ai": "AI_IR_2d14_1537154656", "needKeys": 2},
        )
        assert result == reply

    @pytest.mark.asyncio
    async def test_get_ac_remote_state(self, hass):
        """GetACRemoteState（p12）：本地 params 仅含 ai。"""
        client = _make_local_client(hass)
        reply = {
            "wind": 1,
            "swing": 0,
            "temp": 25,
            "mode": 1,
            "key": "temp",
            "power": 0,
            "keyDetail": "TEMP_DOWN",
        }
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_get_ac_remote_state(
                PUBLIC_GATEWAY, "AI_IR_2d14_1537154656"
            )

        _assert_local_request(
            session,
            method="GetACRemoteState",
            params={"ai": "AI_IR_2d14_1537154656"},
        )
        assert result == reply

    @pytest.mark.asyncio
    async def test_get_remote_feature(self, hass):
        """GetRemoteFeature（p13-16）：本地仅传 category 与 ai，无 brand/idx/agt。"""
        client = _make_local_client(hass)
        ac_reply = {"code_mode": "keys", "keys": ["POWER", "COOL", "TEMPUP"]}
        session, patched = _patch_session(ac_reply)

        with patched:
            result = await client.async_get_ir_remote_feature(
                PUBLIC_GATEWAY, "ac", "AI_IR_2d14_1537154656"
            )

        _assert_local_request(
            session,
            method="GetRemoteFeature",
            params={"category": "ac", "ai": "AI_IR_2d14_1537154656"},
        )
        assert result == ac_reply

    @pytest.mark.asyncio
    async def test_learn_code(self, hass):
        """LearnCode（p17）：本地 params 仅含 me，显式长超时 >= 60s，返回键码。"""
        client = _make_local_client(hass)
        reply = {"type": 1, "data": "REMOTE_KEY_CODE_XXXXX", "duty": 3}
        session, patched = _patch_session(reply)

        with patched:
            result = await client.async_learn_ir_code(PUBLIC_GATEWAY, "2711")

        _assert_local_request(
            session,
            method="LearnCode",
            params={"me": "2711"},
            expected_timeout=max(HTTP_TIMEOUT, 60),
        )
        assert result == reply

    @pytest.mark.asyncio
    async def test_add_custom_remote_sends_nested_keys_object(self, hass):
        """AddCustomRemote（p18-19）：keys 作为二级表嵌套对象直接发送，返回新建 ai。"""
        client = _make_local_client(hass)
        keys_map = {
            "POWER": {"data": "POWER_NEW_CODE_XXXXX", "type": 1, "duty": 3},
            "MUTE": {"data": "MUTE_NEW_CODE_XXXXX", "type": 1, "duty": 3},
        }
        session, patched = _patch_session("AI_IR_2711_1537154656")

        with patched:
            result = await client.async_add_custom_ir_remote(
                PUBLIC_GATEWAY, "2711", "custom remote", keys_map
            )

        assert result == "AI_IR_2711_1537154656"
        _assert_local_request(
            session,
            method="AddCustomRemote",
            params={"me": "2711", "name": "custom remote", "keys": keys_map},
        )

    @pytest.mark.asyncio
    async def test_set_remote_codes_serializes_codes_string(self, hass):
        """SetRemoteCodes（p19-20）：codes 为 JSON 序列化字符串，支持 NULL 删除与键码增改。"""
        client = _make_local_client(hass)
        codes = {
            "UP": "NULL",
            "POWER": {
                "data": "7F6101556C046052",
                "duty": 3,
                "type": 1,
                "name": "ON/OFF",
            },
        }
        session, patched = _patch_session("success")

        with patched:
            result = await client.async_set_ir_remote_codes(
                PUBLIC_GATEWAY, "AI_IR_2d14_1537154656", codes
            )

        assert result == 0
        _assert_local_request(
            session,
            method="SetRemoteCodes",
            params={
                "ai": "AI_IR_2d14_1537154656",
                "codes": (
                    '{"UP":"NULL","POWER":{"data":"7F6101556C046052",'
                    '"duty":3,"type":1,"name":"ON/OFF"}}'
                ),
            },
        )


class TestLocalWebF2d1ErrorsAndCrossGatewayIsolation:
    """错误码映射、凭据不回显与全接口跨网关 _real_gateway 拒绝。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("code", "exc_cls"),
        [
            (10005, LifeSmartAuthError),
            (10006, LifeSmartAuthError),
            (10009, LifeSmartAPIError),
            (10017, LifeSmartAPIError),
        ],
    )
    async def test_error_codes_never_echo_password(self, hass, code, exc_cls):
        """10005/10006 映射为 LifeSmartAuthError，其余为 LifeSmartAPIError，不回显密码。"""
        client = _make_local_client(hass)
        session, patched = _patch_session(f"rejected {PASSWORD}", code=code)

        with patched, pytest.raises(exc_cls) as exc_info:
            await client.async_get_agt_state(PUBLIC_GATEWAY)

        assert len(session.requests) == 1
        assert PASSWORD not in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_all_f2d1_methods_reject_foreign_gateway_before_http(self, hass):
        """全部 F2d-1 接口（31 个）在跨网关调用时在发请求前抛 foreign_hub_device。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")
        calls = (
            lambda: client.async_get_device(FOREIGN_GATEWAY, "2711"),
            lambda: client.async_get_device_dd(FOREIGN_GATEWAY, "0001", 4),
            lambda: client.async_batch_set(
                FOREIGN_GATEWAY, [{"me": "2f14", "idx": "L1", "type": 129, "val": 1}]
            ),
            lambda: client.async_add_device(FOREIGN_GATEWAY),
            lambda: client.async_remove_device(FOREIGN_GATEWAY, "2832"),
            lambda: client.async_search_smart(FOREIGN_GATEWAY),
            lambda: client.async_add_smart(
                FOREIGN_GATEWAY, "lsid", "192.168.1.2", "Cam"
            ),
            lambda: client.async_get_agt_state(FOREIGN_GATEWAY),
            lambda: client.async_get_device_attrs(FOREIGN_GATEWAY, "2e97", ["PairCfg"]),
            lambda: client.async_get_all_ais(FOREIGN_GATEWAY),
            lambda: client.async_get_ai(FOREIGN_GATEWAY, "AI1"),
            lambda: client.async_create_ai(
                FOREIGN_GATEWAY, {"name": "S", "cls": "scene", "config": {"items": []}}
            ),
            lambda: client.async_modify_ai(FOREIGN_GATEWAY, "AI1", name="S2"),
            lambda: client.async_delete_ai(FOREIGN_GATEWAY, "AI1"),
            lambda: client.async_control_ai(
                FOREIGN_GATEWAY, "AI1", {"command": "resume"}
            ),
            lambda: client.async_get_all_favorites(FOREIGN_GATEWAY),
            lambda: client.async_get_favorite(FOREIGN_GATEWAY, "ugrp1"),
            lambda: client.async_create_favorite(FOREIGN_GATEWAY, "客厅"),
            lambda: client.async_modify_favorite(
                FOREIGN_GATEWAY, "ugrp1", name="客厅2"
            ),
            lambda: client.async_delete_favorite(FOREIGN_GATEWAY, "ugrp1"),
            lambda: client.async_del_ir_remote(FOREIGN_GATEWAY, "AI_IR_1"),
            lambda: client.async_set_ir_remote_name(
                FOREIGN_GATEWAY, "AI_IR_1", "NewTV"
            ),
            lambda: client.async_get_custom_ir_keys(FOREIGN_GATEWAY, "AI_IR_1"),
            lambda: client.async_send_remotes_keys(
                FOREIGN_GATEWAY,
                "2735",
                [{"category": "tv", "ai": "AI_IR_1", "keys": ["POWER"]}],
            ),
            lambda: client.async_send_ir_code(
                "2718",
                {
                    "agt": FOREIGN_GATEWAY,
                    "keys": [{"param": {"data": "AABB", "type": 1}}],
                },
            ),
            lambda: client.async_get_ir_remote(FOREIGN_GATEWAY, "AI_IR_1", 0),
            lambda: client.async_get_ac_remote_state(FOREIGN_GATEWAY, "AI_IR_AC"),
            lambda: client.async_get_ir_remote_feature(
                FOREIGN_GATEWAY, "tv", "AI_IR_1"
            ),
            lambda: client.async_learn_ir_code(FOREIGN_GATEWAY, "2711"),
            lambda: client.async_add_custom_ir_remote(
                FOREIGN_GATEWAY,
                "2711",
                "custom",
                {"POWER": {"data": "AABB", "type": 1, "duty": 3}},
            ),
            lambda: client.async_set_ir_remote_codes(
                FOREIGN_GATEWAY, "AI_IR_1", {"UP": "NULL"}
            ),
        )
        assert len(calls) == 31
        with patched:
            for invoke in calls:
                with pytest.raises(HomeAssistantError) as exc_info:
                    await invoke()
                assert exc_info.value.translation_domain == DOMAIN
                assert exc_info.value.translation_key == "foreign_hub_device"
                assert exc_info.value.translation_placeholders == {
                    "agt": FOREIGN_GATEWAY
                }
        assert session.requests == []


class TestLocalWebF2d1CapabilitiesAndGuards:
    """能力边界隔离、§7.2 禁止接口守卫与元数据同步。"""

    def test_capability_matrix(self, hass):
        """本地 Web 支持 18 项新增 + 12 项共享 + SEND_IR_CODE；云端与 8888 严格隔离。"""
        cloud = _make_cloud_client(hass)
        tcp = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        local_web = _make_local_client(hass)

        for cap in F2D1_LOCAL_ONLY_CAPABILITIES:
            assert local_web.supports(cap), f"本地 Web 应支持 {cap}"
            assert not cloud.supports(cap), f"云端不应支持 {cap}"
            assert not tcp.supports(cap), f"8888 不应支持 {cap}"

        for cap in F2D1_SHARED_F2B_CAPABILITIES:
            assert local_web.supports(cap), f"本地 Web 应支持共享能力 {cap}"
            assert cloud.supports(cap), f"云端应支持共享能力 {cap}"
            assert not tcp.supports(cap), f"8888 不应支持 {cap}"

        assert local_web.supports(ClientCapability.SEND_IR_CODE)
        # 本地无云端码库 AddRemote
        assert not local_web.supports(ClientCapability.ADD_IR_REMOTE)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("client_kind", ["cloud", "tcp"])
    async def test_cloud_and_tcp_raise_capability_unsupported_for_local_only(
        self, hass, client_kind
    ):
        """云端与 8888 调用 18 项本地专有能力均抛 capability_unsupported。"""
        client = (
            _make_cloud_client(hass)
            if client_kind == "cloud"
            else LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        invocations = (
            (
                ClientCapability.GET_DEVICE,
                lambda: client.async_get_device("agt", "2711"),
            ),
            (
                ClientCapability.GET_DEVICE_DD,
                lambda: client.async_get_device_dd("agt", "0001", 4),
            ),
            (
                ClientCapability.GET_ALL_AIS,
                lambda: client.async_get_all_ais("agt"),
            ),
            (
                ClientCapability.GET_AI,
                lambda: client.async_get_ai("agt", "AI1"),
            ),
            (
                ClientCapability.CREATE_AI,
                lambda: client.async_create_ai(
                    "agt", {"name": "S", "cls": "scene", "config": {"items": []}}
                ),
            ),
            (
                ClientCapability.MODIFY_AI,
                lambda: client.async_modify_ai("agt", "AI1", name="S2"),
            ),
            (
                ClientCapability.DELETE_AI,
                lambda: client.async_delete_ai("agt", "AI1"),
            ),
            (
                ClientCapability.CONTROL_AI,
                lambda: client.async_control_ai("agt", "AI1", {"command": "resume"}),
            ),
            (
                ClientCapability.GET_ALL_FAVORITES,
                lambda: client.async_get_all_favorites("agt"),
            ),
            (
                ClientCapability.GET_FAVORITE,
                lambda: client.async_get_favorite("agt", "ugrp1"),
            ),
            (
                ClientCapability.CREATE_FAVORITE,
                lambda: client.async_create_favorite("agt", "客厅"),
            ),
            (
                ClientCapability.MODIFY_FAVORITE,
                lambda: client.async_modify_favorite("agt", "ugrp1", name="客厅2"),
            ),
            (
                ClientCapability.DELETE_FAVORITE,
                lambda: client.async_delete_favorite("agt", "ugrp1"),
            ),
            (
                ClientCapability.GET_CUSTOM_IR_KEYS,
                lambda: client.async_get_custom_ir_keys("agt", "AI_IR_1"),
            ),
            (
                ClientCapability.GET_IR_REMOTE_FEATURE,
                lambda: client.async_get_ir_remote_feature("agt", "tv", "AI_IR_1"),
            ),
            (
                ClientCapability.LEARN_IR_CODE,
                lambda: client.async_learn_ir_code("agt", "2711"),
            ),
            (
                ClientCapability.ADD_CUSTOM_IR_REMOTE,
                lambda: client.async_add_custom_ir_remote(
                    "agt",
                    "2711",
                    "custom",
                    {"POWER": {"data": "AABB", "type": 1, "duty": 3}},
                ),
            ),
            (
                ClientCapability.SET_IR_REMOTE_CODES,
                lambda: client.async_set_ir_remote_codes(
                    "agt", "AI_IR_1", {"UP": "NULL"}
                ),
            ),
        )
        assert {cap for cap, _ in invocations} == set(F2D1_LOCAL_ONLY_CAPABILITIES)
        for cap, invoke in invocations:
            with pytest.raises(HomeAssistantError) as exc_info:
                await invoke()
            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == "capability_unsupported"
            assert exc_info.value.translation_placeholders == {
                "capability": cap.value
            }

    @pytest.mark.asyncio
    async def test_local_web_keeps_ir_control_and_add_remote_unsupported(self, hass):
        """本地无 SendACKeys 与云端码库 AddRemote，继续抛 capability_unsupported。"""
        client = _make_local_client(hass)

        with pytest.raises(HomeAssistantError) as exc1:
            await client.async_ir_control("2711", {"category": "ac"})
        assert exc1.value.translation_key == "capability_unsupported"
        assert exc1.value.translation_placeholders == {"capability": "ir_control"}

        with pytest.raises(HomeAssistantError) as exc2:
            await client.async_add_ir_remote(
                PUBLIC_GATEWAY, "2718", "tv", "tcl", "005.irxs", "TV"
            )
        assert exc2.value.translation_key == "capability_unsupported"
        assert exc2.value.translation_placeholders == {
            "capability": ClientCapability.ADD_IR_REMOTE.value
        }

    @pytest.mark.asyncio
    async def test_cloud_optarg_and_smart_credentials_fallback_cleanly(self, hass):
        """8888 不支持 EpRemove optarg、云端不支持 EpAddSmart user/pwd 时报 capability_unsupported。"""
        cloud = _make_cloud_client(hass)
        tcp = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")

        with pytest.raises(HomeAssistantError) as exc1:
            await tcp.async_remove_device("AGT1", "6df0", optarg={"cls": "ZG"})
        assert exc1.value.translation_key == "capability_unsupported"
        assert exc1.value.translation_placeholders == {
            "capability": ClientCapability.REMOVE_DEVICE.value
        }

        with pytest.raises(HomeAssistantError) as exc2:
            await cloud.async_add_smart(
                "AGT1", "lsid", "192.168.1.2", "Cam", user="admin", pwd="pw"
            )
        assert exc2.value.translation_key == "capability_unsupported"
        assert exc2.value.translation_placeholders == {
            "capability": ClientCapability.ADD_SMART.value
        }

    def test_forbidden_section_7_2_local_apis_not_implemented(self, hass):
        """report.md §7.2 禁止的本地接口与未定义 AI 模板绝不出现；EpConfigAgt 本地仅限推送。"""
        local_web_path = PACKAGE_ROOT / "core" / "client" / "local_web_client.py"
        local_web_files = sorted(
            (PACKAGE_ROOT / "core" / "client").glob("local_web*.py")
        )
        assert local_web_path in local_web_files

        # 本地 Web 必须保持不支持 EpSetVar 与只读 EpConfigAgt 云端能力
        local_client = _make_local_client(hass)
        assert not local_client.supports(ClientCapability.EP_SET_VAR)
        assert not local_client.supports(ClientCapability.QUERY_HUB_CONFIG)

        ep_config_allowed_files = {
            local_web_path,
            PACKAGE_ROOT / "core" / "client" / "openapi_devices.py",
            PACKAGE_ROOT / "core" / "client_optional_capabilities.py",
            PACKAGE_ROOT / "services" / "device.py",
            PACKAGE_ROOT / "services.yaml",
        }
        forbidden_ep_config_write_acts = (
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
            for forbidden in FORBIDDEN_LOCAL_WEB_METHODS:
                if forbidden == "EpSetVar" and path not in local_web_files:
                    # PM 2026-12-30 显式豁免云端 EpSetVar；本地 Web 仍严禁实现
                    continue
                assert (
                    forbidden not in content
                ), f"禁止接口 {forbidden} 不得出现在 {path.name}"
            for forbidden_act in forbidden_ep_config_write_acts:
                assert (
                    forbidden_act not in content
                ), f"禁止 EpConfigAgt 写动作 {forbidden_act} 不得出现在 {path.name}"
            if path not in ep_config_allowed_files:
                assert (
                    "EpConfigAgt" not in content
                ), f"EpConfigAgt 不得出现在 {path.name}"

        # AST 核实所有 local_web*.py 里所有 EpConfigAgt 调用都严格限定于 notifyTcpCfg
        ep_config_calls = []
        for path in local_web_files:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == "EpConfigAgt"
                ):
                    ep_config_calls.append(node)
        assert len(ep_config_calls) == 1
        call = ep_config_calls[0]
        assert len(call.args) == 2
        assert isinstance(call.args[1], ast.Dict)
        assert [k.value for k in call.args[1].keys if isinstance(k, ast.Constant)] == [
            "act"
        ]
        assert [
            v.value for v in call.args[1].values if isinstance(v, ast.Constant)
        ] == ["notifyTcpCfg"]

    def test_f2d1_services_yaml_and_translations_synced(self):
        """19 项 F2d-1 新服务与全部 7 语种翻译对齐，services.yaml 无顶层 response 键。"""
        yaml_services = yaml.safe_load(
            (PACKAGE_ROOT / "services.yaml").read_text(encoding="utf-8")
        )
        translation_files = sorted(TRANSLATIONS_DIR.glob("*.json"))
        assert len(translation_files) == 7
        all_services = {
            path.name: json.loads(path.read_text(encoding="utf-8"))["services"]
            for path in translation_files
        }
        en_services = all_services["en.json"]
        zh_services = all_services["zh-Hans.json"]
        en_flat = _flat_keys(en_services)

        assert F2D1_NEW_SERVICES <= set(yaml_services)
        for filename, lang_services in all_services.items():
            assert set(yaml_services) == set(lang_services), filename
            assert _flat_keys(lang_services) == en_flat, filename

        for service_name in F2D1_NEW_SERVICES:
            assert "response" not in yaml_services[service_name], service_name
            yaml_fields = set(yaml_services[service_name].get("fields", {}))
            for filename, lang_services in all_services.items():
                lang_fields = set(lang_services[service_name].get("fields", {}))
                assert yaml_fields == lang_fields, (service_name, filename)

        # 12 项跨通道共享服务文案须准确描述云端或本地 Web，而非仅云端
        shared_services = (
            "batch_set",
            "get_device_attrs",
            "get_gateway_state",
            "add_device",
            "remove_device",
            "search_smart_devices",
            "add_smart_device",
            "delete_ir_remote",
            "rename_ir_remote",
            "send_multi_ir_keys",
            "get_ir_remote",
            "get_ac_remote_state",
        )
        for svc in shared_services:
            assert "云端或本地 Web" in yaml_services[svc]["description"], svc
            assert (
                "云端或本地 Web"
                in yaml_services[svc]["fields"]["config_entry_id"]["description"]
            ), svc
            assert "cloud or local Web" in en_services[svc]["description"], svc
            assert (
                "cloud or local Web"
                in en_services[svc]["fields"]["config_entry_id"]["description"]
            ), svc
            assert "云端或本地 Web" in zh_services[svc]["description"], svc
            assert (
                "云端或本地 Web"
                in zh_services[svc]["fields"]["config_entry_id"]["description"]
            ), svc
