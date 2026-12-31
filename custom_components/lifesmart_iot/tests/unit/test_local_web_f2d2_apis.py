"""F2d-2 本地 Web DEFED、DEFED_Keypad、RF4CEAPI 与本地门锁接口单元测试。

核对标准：
- 《LifeSmart 智慧中心本地web服务接口 - DEFED.pdf》：p17-19（DfGetAreas）、
  p19-20（DfGetArea）、p20-21（DfCreateSubArea）、p21-22（DfDeleteSubArea）、
  p22-23（DfModifyArea）、p24（DfSwitchAreaMode）、p25-26（EpSetAttrs）；
- 《LifeSmart 智慧中心本地web服务接口 - DEFED_Keypad.pdf》：p3（用户属性）、
  p7-9（DfKeypadQueryUsers / whereCond）、p10-12（DfKeypadOperUser）；
- 《LifeSmart 智慧中心本地web服务接口 - RF4CEAPI.pdf》：p5-9（RF4CECtl：仅限
  ShutterCmd 开/关/停与常用位及 CancelCommand；禁用 §7.2 危险与诊断指令）、
  p10-12（EpAdd / EpRemove cls=="RC" 扩展超时）；
- 《LifeSmart 智慧中心本地web服务接口 - 门锁.pdf》：p3-5（GetDoorLockUsers）、
  p5-6（UnlockDoor）、p6-9（SetDoorLockTempPwUser）、p9-14（CtlDoorLockV3）、
  p14-23（CtlDoorLockSwifte；白名单严禁 SwifteOta p21/p23-24）。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import traceback
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from homeassistant.exceptions import HomeAssistantError

from custom_components.lifesmart_iot.config_flow import _validate_local_web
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
    LifeSmartConnectionError,
    LifeSmartResponseError,
)
from custom_components.lifesmart_iot.core.log_redaction import (
    REDACTED,
    VENDOR_DEFAULT_PASSWORD,
    redact_text,
    redact_value,
)

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
TRANSLATIONS_DIR = PACKAGE_ROOT / "translations"
WEB_CLIENT_MODULE = "custom_components.lifesmart_iot.core.client.local_web_client"

GATEWAY = "AGT_XXXXXXXX"
PUBLIC_GATEWAY = f"{GATEWAY}{LOCAL_WEB_GATEWAY_SUFFIX}"
FOREIGN_GATEWAY = f"OTHER_GW{LOCAL_WEB_GATEWAY_SUFFIX}"
HOST = "192.0.2.2"
PORT = 8008
USER = "localadmin"
PASSWORD = "local-secret-password!"

F2D2_LOCAL_ONLY_CAPABILITIES = (
    ClientCapability.GET_SECURITY_AREA,
    ClientCapability.CREATE_SECURITY_SUB_AREA,
    ClientCapability.MODIFY_SECURITY_AREA,
    ClientCapability.DELETE_SECURITY_SUB_AREA,
    ClientCapability.QUERY_KEYPAD_USERS,
    ClientCapability.OPERATE_KEYPAD_USER,
    ClientCapability.RF4CE_SHUTTER_COMMAND,
    ClientCapability.RF4CE_CANCEL_COMMAND,
    ClientCapability.GET_DOOR_LOCK_USERS,
    ClientCapability.UNLOCK_DOOR,
    ClientCapability.SET_DOOR_LOCK_TEMP_PASSWORD,
    ClientCapability.CONTROL_DOOR_LOCK_V3,
    ClientCapability.CONTROL_DOOR_LOCK_SWIFTE,
)

F2D2_NEW_SERVICES = {
    "get_security_area",
    "create_security_sub_area",
    "modify_security_area",
    "delete_security_sub_area",
    "set_device_attrs",
    "query_keypad_users",
    "operate_keypad_user",
    "rf4ce_shutter_command",
    "rf4ce_cancel_command",
    "get_door_lock_users",
    "unlock_door",
    "set_door_lock_temp_password",
    "control_door_lock_v3",
    "control_door_lock_swifte",
}

FORBIDDEN_RF4CE_ACTS = (
    "FactoryReset",
    "SoftReset",
    "UpgradeModuleFW",
    "Native",
    "ListNodes",
    "GetNodeInfo",
    "GetNodeRSSI",
    "GetFwVersion",
)

FORBIDDEN_SHUTTER_SUBCOMMANDS = (
    "factoryInspec",
    "learnDataReset",
    "pairBle",
    "pairRf4ce",
    "getStatus",
    "Momentary_open",
    "Momentary_close",
    "Momentary_release",
    "release",
)

FORBIDDEN_DOOR_LOCK_ACTS = ("SwifteOta",)

FORBIDDEN_SOURCE_TOKENS = (
    *FORBIDDEN_RF4CE_ACTS,
    "factoryInspec",
    "learnDataReset",
    *FORBIDDEN_DOOR_LOCK_ACTS,
)

_dumps = json.dumps


class _FakeSession:
    """记录经 aiohttp 发送的完整 HTTP URL、JSON 请求体与 timeout。"""

    def __init__(self, reply_message: object = "success", *, code: object = 0) -> None:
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


def _patch_session(reply_message: object = "success", *, code: object = 0):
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


class TestLocalWebDefedAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - DEFED.pdf》p17-26 全量核对。"""

    @pytest.mark.asyncio
    async def test_existing_df_get_areas_and_switch_area_mode_zero_regression(
        self, hass
    ):
        """回归保护：既有 DfGetAreas（p17-19）与 DfSwitchAreaMode（p24）零回归。"""
        client = _make_local_client(hass)
        areas_reply = [
            {
                "agt": GATEWAY,
                "cgy": "area",
                "cls": "defed",
                "id": "main",
                "mode": "disarm",
                "name": "Default Area",
                "ty": "main",
            }
        ]
        session1, patched1 = _patch_session(areas_reply)
        with patched1:
            areas = await client.async_get_area_list()
        _assert_local_request(session1, method="DfGetAreas", params={"detailed": 1})
        assert areas == [{**areas_reply[0], "agt": PUBLIC_GATEWAY}]

        session2, patched2 = _patch_session("success")
        with patched2:
            assert (
                await client.async_switch_area_mode(
                    PUBLIC_GATEWAY, "main", "main", "arm"
                )
                == 0
            )
            assert (
                await client.async_switch_area_mode(
                    PUBLIC_GATEWAY, "sub", "area1", "home"
                )
                == 0
            )
        _assert_local_request(
            session2,
            method="DfSwitchAreaMode",
            params={"ty": "main", "id": "main", "mode": "arm", "includeSubs": 1},
            index=0,
        )
        _assert_local_request(
            session2,
            method="DfSwitchAreaMode",
            params={"ty": "sub", "id": "area1", "mode": "home"},
            index=1,
        )

    @pytest.mark.asyncio
    async def test_df_get_area_pdf_example_and_gateway_rewrite(self, hass):
        """DfGetArea（p19-20）：支持 ty/id/可选 detailed，返回值 agt 转为公开标识。"""
        client = _make_local_client(hass)
        reply = {
            "agt": GATEWAY,
            "cgy": "area",
            "cls": "defed",
            "icon": "27278e1bc63446cda684c8775995d95c",
            "id": "area1",
            "ind": "",
            "list": [{"me": "84d2"}, {"me": "84d3"}, {"me": "84d4"}],
            "mode": "arm",
            "name": "Entrance",
            "runlog": "",
            "sts": 1625038755,
            "ty": "sub",
        }
        session, patched = _patch_session(reply)

        with patched:
            res_det = await client.async_get_security_area(
                PUBLIC_GATEWAY, "sub", "area1", detailed=1
            )
            res_default = await client.async_get_security_area(
                PUBLIC_GATEWAY, "main", "main"
            )

        _assert_local_request(
            session,
            method="DfGetArea",
            params={"ty": "sub", "id": "area1", "detailed": 1},
            index=0,
        )
        _assert_local_request(
            session,
            method="DfGetArea",
            params={"ty": "main", "id": "main"},
            index=1,
        )
        assert res_det == {**reply, "agt": PUBLIC_GATEWAY}
        assert res_default["agt"] == PUBLIC_GATEWAY

    @pytest.mark.asyncio
    async def test_df_create_sub_area_pdf_example(self, hass):
        """DfCreateSubArea（p20-21）：list 序列化为紧凑 JSON 数组字符串。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_create_security_sub_area(
                    PUBLIC_GATEWAY,
                    "area4",
                    "AREA4",
                    [{"me": "5401"}, {"me": "5403"}],
                )
                == 0
            )
            assert (
                await client.async_create_security_sub_area(
                    PUBLIC_GATEWAY,
                    "area5",
                    "AREA5",
                    '[{"me":"5401","idx":"A"}]',
                )
                == 0
            )

        _assert_local_request(
            session,
            method="DfCreateSubArea",
            params={
                "id": "area4",
                "name": "AREA4",
                "list": '[{"me":"5401"},{"me":"5403"}]',
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="DfCreateSubArea",
            params={
                "id": "area5",
                "name": "AREA5",
                "list": '[{"me":"5401","idx":"A"}]',
            },
            index=1,
        )

    @pytest.mark.asyncio
    async def test_df_delete_sub_area_pdf_example(self, hass):
        """DfDeleteSubArea（p21-22）：params 仅含 id，无 agt。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_delete_security_sub_area(
                    PUBLIC_GATEWAY, "area4"
                )
                == 0
            )

        _assert_local_request(
            session, method="DfDeleteSubArea", params={"id": "area4"}
        )

    @pytest.mark.asyncio
    async def test_df_modify_area_pdf_example_and_empty_field_safety(self, hass):
        """DfModifyArea（p22-23）：支持改名/改列表，空白字段绝不下发清空配置。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_modify_security_area(
                    PUBLIC_GATEWAY,
                    "main",
                    "main",
                    devices=[{"me": "5401", "idx": "A"}, {"me": "5402"}],
                )
                == 0
            )
            assert (
                await client.async_modify_security_area(
                    PUBLIC_GATEWAY,
                    "sub",
                    "area1",
                    name="NewEntrance",
                    devices="   ",
                )
                == 0
            )
            assert (
                await client.async_modify_security_area(
                    PUBLIC_GATEWAY,
                    "sub",
                    "area1",
                    name="   ",
                    devices=[],
                )
                == 0
            )

        _assert_local_request(
            session,
            method="DfModifyArea",
            params={
                "ty": "main",
                "id": "main",
                "list": '[{"me":"5401","idx":"A"},{"me":"5402"}]',
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="DfModifyArea",
            params={"ty": "sub", "id": "area1", "name": "NewEntrance"},
            index=1,
        )
        _assert_local_request(
            session,
            method="DfModifyArea",
            params={"ty": "sub", "id": "area1", "list": "[]"},
            index=2,
        )

        # 未提供任何有效更新或传空字典 {} 给 devices 均被拒绝
        with pytest.raises(ValueError, match="name 或 devices"):
            await client.async_modify_security_area(
                PUBLIC_GATEWAY, "sub", "area1", name="   ", devices=""
            )
        with pytest.raises(ValueError, match="devices"):
            await client.async_modify_security_area(
                PUBLIC_GATEWAY,
                "sub",
                "area1",
                devices={},  # type: ignore[arg-type]
            )

    @pytest.mark.asyncio
    async def test_ep_set_attrs_pdf_example_and_delete_null(self, hass):
        """EpSetAttrs（p25-26）：attrs 序列化为 JSON 对象串，支持 'NULL' 删除，拒绝空对象。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert (
                await client.async_set_device_attrs(
                    PUBLIC_GATEWAY,
                    "ME_XXXXXXXX",
                    {"P_tHT": 240, "P_tHC": 31},
                )
                == 0
            )
            assert (
                await client.async_set_device_attrs(
                    PUBLIC_GATEWAY,
                    "ME_XXXXXXXX",
                    '{"P_tHT":"NULL"}',
                )
                == 0
            )
            assert (
                await client.async_set_device_attrs(
                    PUBLIC_GATEWAY,
                    "ME_XXXXXXXX",
                    {"P_XX": "encoded"},
                    attr_metas={"P_XX": "base64"},
                )
                == 0
            )

        _assert_local_request(
            session,
            method="EpSetAttrs",
            params={
                "me": "ME_XXXXXXXX",
                "attrs": '{"P_tHT":240,"P_tHC":31}',
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="EpSetAttrs",
            params={
                "me": "ME_XXXXXXXX",
                "attrs": '{"P_tHT":"NULL"}',
            },
            index=1,
        )
        _assert_local_request(
            session,
            method="EpSetAttrs",
            params={
                "me": "ME_XXXXXXXX",
                "attrs": '{"P_XX":"encoded"}',
                "attrMetas": '{"P_XX":"base64"}',
            },
            index=2,
        )

        with pytest.raises(ValueError, match="attrs"):
            await client.async_set_device_attrs(PUBLIC_GATEWAY, "ME_XXXXXXXX", {})
        with pytest.raises(ValueError, match="attrs"):
            await client.async_set_device_attrs(PUBLIC_GATEWAY, "ME_XXXXXXXX", "{}")


class TestLocalWebDefedKeypadAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - DEFED_Keypad.pdf》p7-12 核对。"""

    @pytest.mark.asyncio
    async def test_df_keypad_query_users_pdf_example_and_where_cond(self, hass):
        """DfKeypadQueryUsers（p7-9）：分页、whereCond 与排序参数按 PDF 范例发送。"""
        client = _make_local_client(hass)
        reply = {
            "items": [
                {
                    "st": 2,
                    "id": 1,
                    "kp": "[ep/2711]",
                    "tk": "123456",
                    "ts_cr": 1670985578,
                    "ty": "key",
                },
                {
                    "st": 2,
                    "id": 2,
                    "kp": "[ep/2711]",
                    "tk": "156123",
                    "ts_cr": 1670987157,
                    "ty": "key",
                },
            ],
            "total": 2,
        }
        session, patched = _patch_session(reply)

        with patched:
            res_full = await client.async_query_keypad_users(
                PUBLIC_GATEWAY,
                page=1,
                page_size=10,
                column_mode=0,
                where_cond={"st": 1, "ty": "key"},
                sort_column="id",
                sort_descending=0,
            )
            res_min = await client.async_query_keypad_users(
                PUBLIC_GATEWAY,
                where_cond={},
                sort_column="   ",
            )

        _assert_local_request(
            session,
            method="DfKeypadQueryUsers",
            params={
                "page": 1,
                "pageSize": 10,
                "columnMode": 0,
                "whereCond": '{"st":1,"ty":"key"}',
                "sortColumn": "id",
                "sortDescending": 0,
            },
            index=0,
        )
        _assert_local_request(
            session,
            method="DfKeypadQueryUsers",
            params={},
            index=1,
        )
        assert res_full == reply
        assert res_min == reply

    @pytest.mark.asyncio
    async def test_df_keypad_oper_user_add_modify_delete_pdf_examples(self, hass):
        """DfKeypadOperUser（p10-12）：覆盖 Add、Modify（仅传修改项）与 Delete 范例。"""
        client = _make_local_client(hass)

        session_add, patched_add = _patch_session(10)
        with patched_add:
            added_id = await client.async_operate_keypad_user(
                PUBLIC_GATEWAY,
                "Add",
                {
                    "id": 10,
                    "ty": "key",
                    "tk": "654310",
                    "kp": "[ep/2712][ep/2711]",
                },
            )
        assert added_id == 10
        _assert_local_request(
            session_add,
            method="DfKeypadOperUser",
            params={
                "act": "Add",
                "actargs": (
                    '{"id":10,"ty":"key","tk":"654310",'
                    '"kp":"[ep/2712][ep/2711]"}'
                ),
            },
        )

        # Modify 仅下发提供的键，不填充未给的字段
        session_mod, patched_mod = _patch_session(10)
        with patched_mod:
            mod_id = await client.async_operate_keypad_user(
                PUBLIC_GATEWAY,
                "Modify",
                {"id": 10, "st": 3},
            )
        assert mod_id == 10
        _assert_local_request(
            session_mod,
            method="DfKeypadOperUser",
            params={"act": "Modify", "actargs": '{"id":10,"st":3}'},
        )

        session_del, patched_del = _patch_session([10, 70])
        with patched_del:
            deleted_ids = await client.async_operate_keypad_user(
                PUBLIC_GATEWAY,
                "Delete",
                {"ids": [10], "tks": ["654370"]},
            )
        assert deleted_ids == [10, 70]
        _assert_local_request(
            session_del,
            method="DfKeypadOperUser",
            params={
                "act": "Delete",
                "actargs": '{"ids":[10],"tks":["654370"]}',
            },
        )

    @pytest.mark.asyncio
    async def test_df_keypad_oper_user_modify_guards_and_none_stripping(self, hass):
        """Modify 须含至少一项可改字段、拒绝纯空白 kp/pl，且剥离 None 可选子键。"""
        client = _make_local_client(hass)
        session_bad, patched_bad = _patch_session(10)

        with patched_bad:
            for bad_args in (
                {"id": 10},
                {"id": 10, "st": None, "kp": None, "pl": None, "mn": None},
                {"id": 10, "kp": "   "},
                {"id": 10, "pl": " \t "},
            ):
                with pytest.raises(ValueError):
                    await client.async_operate_keypad_user(
                        PUBLIC_GATEWAY, "Modify", bad_args
                    )
            for bad_add in (
                {"ty": "key", "tk": "654310", "kp": "   "},
                {"ty": "key", "tk": "654310", "pl": "\n"},
            ):
                with pytest.raises(ValueError):
                    await client.async_operate_keypad_user(
                        PUBLIC_GATEWAY, "Add", bad_add
                    )
        assert session_bad.requests == []

        # 显式空串 "" 清空 kp/pl 允许下发，显式 None 子键不序列化为 null
        session_clr, patched_clr = _patch_session(10)
        with patched_clr:
            assert (
                await client.async_operate_keypad_user(
                    PUBLIC_GATEWAY,
                    "Modify",
                    {"id": 10, "kp": "", "pl": None, "mn": None},
                )
                == 10
            )
            assert (
                await client.async_operate_keypad_user(
                    PUBLIC_GATEWAY,
                    "Add",
                    {
                        "id": None,
                        "st": None,
                        "ty": "key",
                        "tk": "654310",
                        "kp": None,
                        "pl": None,
                        "mn": None,
                    },
                )
                == 10
            )
            assert (
                await client.async_operate_keypad_user(
                    PUBLIC_GATEWAY,
                    "Delete",
                    {"ids": [10], "tks": None},
                )
                == 10
            )
        _assert_local_request(
            session_clr,
            method="DfKeypadOperUser",
            params={"act": "Modify", "actargs": '{"id":10,"kp":""}'},
            index=0,
        )
        _assert_local_request(
            session_clr,
            method="DfKeypadOperUser",
            params={"act": "Add", "actargs": '{"ty":"key","tk":"654310"}'},
            index=1,
        )
        _assert_local_request(
            session_clr,
            method="DfKeypadOperUser",
            params={"act": "Delete", "actargs": '{"ids":[10]}'},
            index=2,
        )


class TestLocalWebRf4ceAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - RF4CEAPI.pdf》p5-13 核对。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "command",
        [
            "open",
            "close",
            "stop",
            "setFavorite1",
            "setFavorite2",
            "favorite1",
            "favorite2",
        ],
    )
    async def test_rf4ce_shutter_command_all_allowed_user_commands(
        self, hass, command
    ):
        """RF4CECtl ShutterCmd（p8-9）：白名单放行全部 7 个开/关/停/常用位动作。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            res = await client.async_rf4ce_shutter_command(
                PUBLIC_GATEWAY, "6e04", command
            )

        assert res == 0
        _assert_local_request(
            session,
            method="RF4CECtl",
            params={
                "act": "ShutterCmd",
                "actargs": f'{{"me":"6e04","command":"{command}"}}',
            },
        )

    @pytest.mark.asyncio
    async def test_rf4ce_cancel_command_pdf_example(self, hass):
        """RF4CECtl CancelCommand（p6-7）：仅发 act，不含 actargs 与 agt。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            res = await client.async_rf4ce_cancel_command(PUBLIC_GATEWAY)

        assert res == 0
        _assert_local_request(
            session, method="RF4CECtl", params={"act": "CancelCommand"}
        )

    @pytest.mark.asyncio
    async def test_rf4ce_ep_add_and_ep_remove_optarg_timeout(self, hass):
        """RF4CEAPI EpAdd/EpRemove（p10-12）：cls=='RC' 按 period + 15s 放宽超时。"""
        client = _make_local_client(hass)
        session_add, patched_add = _patch_session({"me": "6df0"})

        with patched_add:
            assert (
                await client.async_add_device(
                    PUBLIC_GATEWAY, {"cls": "RC", "exarg": {"period": 60}}
                )
                == {"me": "6df0"}
            )
            await client.async_add_device(PUBLIC_GATEWAY, {"cls": "RC"})
            await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "rc", "exarg": {"period": 254}}
            )
            await client.async_add_device(
                PUBLIC_GATEWAY, {"cls": "RC", "exarg": {"period": 999}}
            )

        _assert_local_request(
            session_add,
            method="EpAdd",
            params={"optarg": '{"cls":"RC","exarg":{"period":60}}'},
            index=0,
            expected_timeout=75.0,
        )
        assert [req[2] for req in session_add.requests] == [
            75.0,
            75.0,
            269.0,
            269.0,
        ]

        session_rem, patched_rem = _patch_session("success")
        with patched_rem:
            assert (
                await client.async_remove_device(
                    PUBLIC_GATEWAY,
                    "6df0",
                    optarg={"cls": "RC", "exarg": {"period": 60}},
                )
                == 0
            )
            await client.async_remove_device(
                PUBLIC_GATEWAY, "6df0", optarg={"cls": "RC"}
            )
            await client.async_remove_device(
                PUBLIC_GATEWAY,
                "6df0",
                optarg={"cls": "RC", "exarg": {"period": 120}},
            )

        _assert_local_request(
            session_rem,
            method="EpRemove",
            params={
                "me": "6df0",
                "optarg": '{"cls":"RC","exarg":{"period":60}}',
            },
            index=0,
            expected_timeout=75.0,
        )
        assert [req[2] for req in session_rem.requests] == [75.0, 45.0, 75.0]

        # 非有限/非法 period 回退默认值，绝不生成非法超时
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "RC", "exarg": {"period": float("inf")}},
                default_zg_period=60,
                max_zg_period=254,
            )
            == 75.0
        )
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "RC", "exarg": {"period": True}},
                default_zg_period=30,
                max_zg_period=60,
            )
            == 45.0
        )
        assert (
            LifeSmartLocalWebClient._optarg_timeout(
                {"cls": "OTHER", "exarg": {"period": 200}},
                default_zg_period=60,
                max_zg_period=254,
            )
            == HTTP_TIMEOUT
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("forbidden_act", [*FORBIDDEN_RF4CE_ACTS, "", "Unknown"])
    async def test_rf4ce_ctl_whitelist_blocks_all_forbidden_acts(
        self, hass, forbidden_act
    ):
        """RF4CECtl 内部白名单严格拦截全部 §7.2 危险、重置、升级与诊断动作。"""
        client = _make_local_client(hass)
        client._request = AsyncMock()

        with pytest.raises(ValueError, match="不允许"):
            await client._async_rf4ce_ctl(PUBLIC_GATEWAY, forbidden_act)
        client._request.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "forbidden_cmd", [*FORBIDDEN_SHUTTER_SUBCOMMANDS, "", "invalid"]
    )
    async def test_rf4ce_shutter_whitelist_blocks_inspection_and_unapproved_cmds(
        self, hass, forbidden_cmd
    ):
        """ShutterCmd 子动作白名单严格阻断检验模式、重置学习数据及非批准子指令。"""
        client = _make_local_client(hass)
        client._request = AsyncMock()

        with pytest.raises(ValueError, match="不允许"):
            await client.async_rf4ce_shutter_command(
                PUBLIC_GATEWAY, "6e04", forbidden_cmd
            )
        client._request.assert_not_awaited()


class TestLocalWebDoorLockAPIs:
    """《LifeSmart 智慧中心本地web服务接口 - 门锁.pdf》p3-24 核对。"""

    @pytest.mark.asyncio
    async def test_get_door_lock_users_pdf_example(self, hass):
        """GetDoorLockUsers（p3-5）：params 仅含 me，返回用户字典列表。"""
        client = _make_local_client(hass)
        users = [
            {"ty": "F", "sn": "1", "name": "家庭成员爸爸"},
            {"ty": "F", "sn": "2"},
            {"ty": "P", "sn": "1", "name": "家庭成员妈妈"},
        ]
        session, patched = _patch_session(users)

        with patched:
            result = await client.async_get_door_lock_users(PUBLIC_GATEWAY, "2d77")

        _assert_local_request(
            session, method="GetDoorLockUsers", params={"me": "2d77"}
        )
        assert result == users

    @pytest.mark.asyncio
    async def test_unlock_door_with_and_without_tag(self, hass):
        """UnlockDoor（p5-6）：支持可选 tag，空串/纯空白不写入 params。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")

        with patched:
            assert await client.async_unlock_door(PUBLIC_GATEWAY, "2d77") == 0
            assert (
                await client.async_unlock_door(PUBLIC_GATEWAY, "2d77", tag="m") == 0
            )
            assert (
                await client.async_unlock_door(PUBLIC_GATEWAY, "2d77", tag="   ")
                == 0
            )

        _assert_local_request(
            session, method="UnlockDoor", params={"me": "2d77"}, index=0
        )
        _assert_local_request(
            session,
            method="UnlockDoor",
            params={"me": "2d77", "tag": "m"},
            index=1,
        )
        _assert_local_request(
            session, method="UnlockDoor", params={"me": "2d77"}, index=2
        )

    @pytest.mark.asyncio
    async def test_set_door_lock_temp_pw_user_create_modify_delete_pdf_examples(
        self, hass
    ):
        """SetDoorLockTempPwUser（p6-9）：create/modify/delete 均按 PDF 范例下发。"""
        client = _make_local_client(hass)

        session_create, patched_create = _patch_session("1")
        create_args = {
            "oper": "create",
            "name": "TempUser",
            "pw": "222222",
            "cnt": 1,
            "sprd": "0 0 10 ? * 1,2,3,4,5,6,7 *",
            "eprd": "0 0 15 ? * 1,2,3,4,5,6,7 *",
        }
        with patched_create:
            sn = await client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY, "2d77", create_args
            )
        assert sn == "1"
        _assert_local_request(
            session_create,
            method="SetDoorLockTempPwUser",
            params={
                "me": "2d77",
                "args": json.dumps(
                    create_args, separators=(",", ":"), ensure_ascii=False
                ),
            },
        )

        session_mod, patched_mod = _patch_session("success")
        modify_args = {
            "oper": "modify",
            "sn": "1",
            "name": "TempUserM",
            "en": 1,
            "pw": "313313",
            "cnt": 1,
            "sts": 1700000000,
            "ets": 1700003600,
        }
        with patched_mod:
            res_mod = await client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY, "2d77", modify_args
            )
        assert res_mod == "success"
        _assert_local_request(
            session_mod,
            method="SetDoorLockTempPwUser",
            params={
                "me": "2d77",
                "args": json.dumps(
                    modify_args, separators=(",", ":"), ensure_ascii=False
                ),
            },
        )

        session_del, patched_del = _patch_session("success")
        with patched_del:
            res_del = await client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY, "2d77", {"oper": "delete", "sn": "1"}
            )
        assert res_del == "success"
        _assert_local_request(
            session_del,
            method="SetDoorLockTempPwUser",
            params={"me": "2d77", "args": '{"oper":"delete","sn":"1"}'},
        )

    @pytest.mark.asyncio
    async def test_ctl_door_lock_v3_all_four_acts_pdf_examples(self, hass):
        """CtlDoorLockV3（p9-14）：覆盖 Info、GetUsers、AddUser、DelUser 全部范例。"""
        client = _make_local_client(hass)

        info_reply = {
            "passwordAdminN": 0,
            "fingerAdminN": 2,
            "nfcAdminN": 0,
            "passwordN": 6,
            "fingerN": 2,
            "nfcN": 0,
        }
        s1, p1 = _patch_session(info_reply)
        with p1:
            assert (
                await client.async_control_door_lock_v3(
                    PUBLIC_GATEWAY, "a072", "Info"
                )
                == info_reply
            )
        _assert_local_request(
            s1, method="CtlDoorLockV3", params={"me": "a072", "act": "Info"}
        )

        users_reply = {"users": [{"userid": 4106, "flag": 1}]}
        s2, p2 = _patch_session(users_reply)
        with p2:
            assert (
                await client.async_control_door_lock_v3(
                    PUBLIC_GATEWAY, "a072", "GetUsers", {"fromAID": 4096}
                )
                == users_reply
            )
        _assert_local_request(
            s2,
            method="CtlDoorLockV3",
            params={
                "me": "a072",
                "act": "GetUsers",
                "actargs": '{"fromAID":4096}',
            },
        )

        s3, p3 = _patch_session("success")
        with p3:
            assert (
                await client.async_control_door_lock_v3(
                    PUBLIC_GATEWAY,
                    "a072",
                    "AddUser",
                    {"userid": 4128, "userpwd": "123456"},
                )
                == "success"
            )
            assert (
                await client.async_control_door_lock_v3(
                    PUBLIC_GATEWAY, "a072", "DelUser", {"userid": 4128}
                )
                == "success"
            )
        _assert_local_request(
            s3,
            method="CtlDoorLockV3",
            params={
                "me": "a072",
                "act": "AddUser",
                "actargs": '{"userid":4128,"userpwd":"123456"}',
            },
            index=0,
        )
        _assert_local_request(
            s3,
            method="CtlDoorLockV3",
            params={
                "me": "a072",
                "act": "DelUser",
                "actargs": '{"userid":4128}',
            },
            index=1,
        )

    @pytest.mark.asyncio
    async def test_ctl_door_lock_swifte_all_ten_user_acts_pdf_examples(self, hass):
        """CtlDoorLockSwifte（p14-23）：覆盖全部 10 个用户态 act（不含 OTA）。"""
        client = _make_local_client(hass)

        mode_reply = {
            "motorVoltage": 0,
            "primaryAndSecondaryLockSetting": 0,
            "magnetic": 1,
            "unlockMode": 0,
            "bleSetting": 1,
            "keepOpenAfterTurningKnob": 1,
            "volume": 3,
            "ocButton": 1,
            "time": 1658671960,
            "direction": 1,
            "lenSetting": 32,
        }
        cases = [
            ("Sync", None, "success", {"me": "8cb0", "act": "Sync"}),
            (
                "Info",
                None,
                {"userN": 5, "bat": 95},
                {"me": "8cb0", "act": "Info"},
            ),
            (
                "GetUsers",
                {"fromAID": 0, "maxcnt": 7},
                {"users": [{"userid": 10, "flag": 1}]},
                {
                    "me": "8cb0",
                    "act": "GetUsers",
                    "actargs": '{"fromAID":0,"maxcnt":7}',
                },
            ),
            (
                "AddUser",
                {"userid": 10, "userpwd": "123456", "update": 1},
                "success",
                {
                    "me": "8cb0",
                    "act": "AddUser",
                    "actargs": '{"userid":10,"userpwd":"123456","update":1}',
                },
            ),
            (
                "AddUser",
                {
                    "userid": 11,
                    "userpwdRaw": [0x11, 0x22, 0x33, 0x44],
                    "userTimeLimitRaw": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
                },
                "success",
                {
                    "me": "8cb0",
                    "act": "AddUser",
                    "actargs": (
                        '{"userid":11,"userpwdRaw":[17,34,51,68],'
                        '"userTimeLimitRaw":[1,2,3,4,5,6,7,8,9,10]}'
                    ),
                },
            ),
            (
                "DelUser",
                {"userid": 0x00FF},
                "success",
                {
                    "me": "8cb0",
                    "act": "DelUser",
                    "actargs": '{"userid":255}',
                },
            ),
            (
                "GetUser",
                {"userid": 10},
                {
                    "password": "654321",
                    "authMode": 1,
                    "daySetting": 65535,
                    "effectiveTs1": 0,
                    "effectiveTs2": 0,
                    "id": 10,
                },
                {
                    "me": "8cb0",
                    "act": "GetUser",
                    "actargs": '{"userid":10}',
                },
            ),
            (
                "SetMode",
                mode_reply,
                "success",
                {
                    "me": "8cb0",
                    "act": "SetMode",
                    "actargs": json.dumps(
                        mode_reply, separators=(",", ":"), ensure_ascii=False
                    ),
                },
            ),
            ("GetMode", None, mode_reply, {"me": "8cb0", "act": "GetMode"}),
            (
                "Oper",
                {"operType": "Open"},
                "success",
                {
                    "me": "8cb0",
                    "act": "Oper",
                    "actargs": '{"operType":"Open"}',
                },
            ),
            (
                "HwInfo",
                None,
                {
                    "IO_INNER_Ver": "0.3.3.93",
                    "IO_OUTER_Ver": "0.3.3.15",
                    "BLE_Ver": "1.0.2",
                },
                {"me": "8cb0", "act": "HwInfo"},
            ),
        ]

        for act, actargs, reply, expected_params in cases:
            session, patched = _patch_session(reply)
            with patched:
                result = await client.async_control_door_lock_swifte(
                    PUBLIC_GATEWAY, "8cb0", act, actargs
                )
            assert result == reply, act
            _assert_local_request(
                session, method="CtlDoorLockSwifte", params=expected_params
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "forbidden_act", [*FORBIDDEN_DOOR_LOCK_ACTS, "OTA", "", "Unknown"]
    )
    async def test_ctl_door_lock_swifte_blocks_ota_and_unknown_acts(
        self, hass, forbidden_act
    ):
        """CtlDoorLockSwifte 白名单严禁 SwifteOta 及任何未知指令。"""
        client = _make_local_client(hass)
        client._request = AsyncMock()

        with pytest.raises(ValueError, match="不允许"):
            await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                forbidden_act,
                {"tag": "IO_INNER", "ver": "0.3.3.93"},
            )
        client._request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_door_lock_methods_strip_explicit_none_optional_subkeys(self, hass):
        """门锁 args/actargs 校验后剔除显式 None 子键，绝不序列化出 null。"""
        client = _make_local_client(hass)

        s_pw, p_pw = _patch_session("1")
        with p_pw:
            await client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY,
                "2d77",
                {
                    "oper": "create",
                    "name": "Guest",
                    "pw": "222222",
                    "cnt": None,
                    "sts": None,
                    "ets": None,
                    "sprd": None,
                    "eprd": None,
                },
            )
            await client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY,
                "2d77",
                {"oper": "delete", "sn": "1", "cnt": None},
            )
        _assert_local_request(
            s_pw,
            method="SetDoorLockTempPwUser",
            params={
                "me": "2d77",
                "args": '{"oper":"create","name":"Guest","pw":"222222"}',
            },
            index=0,
        )
        _assert_local_request(
            s_pw,
            method="SetDoorLockTempPwUser",
            params={"me": "2d77", "args": '{"oper":"delete","sn":"1"}'},
            index=1,
        )

        s_v3, p_v3 = _patch_session({"users": []})
        with p_v3:
            await client.async_control_door_lock_v3(
                PUBLIC_GATEWAY,
                "a072",
                "GetUsers",
                {"fromAID": 0, "maxcnt": None},
            )
        _assert_local_request(
            s_v3,
            method="CtlDoorLockV3",
            params={"me": "a072", "act": "GetUsers", "actargs": '{"fromAID":0}'},
        )

        s_sw, p_sw = _patch_session("success")
        with p_sw:
            await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "GetUsers",
                {"fromAID": 0, "maxcnt": None},
            )
            await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "AddUser",
                {
                    "userid": 10,
                    "userpwdRaw": [17, 34, 51, 68],
                    "userpwd": None,
                    "userTimeLimitRaw": None,
                    "update": None,
                },
            )
            await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "SetMode",
                {"volume": 3, "bleSetting": None},
            )
            with pytest.raises(ValueError, match="SetMode"):
                await client.async_control_door_lock_swifte(
                    PUBLIC_GATEWAY,
                    "8cb0",
                    "SetMode",
                    {"volume": None},
                )
        _assert_local_request(
            s_sw,
            method="CtlDoorLockSwifte",
            params={"me": "8cb0", "act": "GetUsers", "actargs": '{"fromAID":0}'},
            index=0,
        )
        _assert_local_request(
            s_sw,
            method="CtlDoorLockSwifte",
            params={
                "me": "8cb0",
                "act": "AddUser",
                "actargs": '{"userid":10,"userpwdRaw":[17,34,51,68]}',
            },
            index=1,
        )
        _assert_local_request(
            s_sw,
            method="CtlDoorLockSwifte",
            params={"me": "8cb0", "act": "SetMode", "actargs": '{"volume":3}'},
            index=2,
        )


class TestLocalWebF2d2IsolationAndGuards:
    """跨网关拦截、通道隔离、§7.2 源码守卫与三方服务元数据同步。"""

    @pytest.mark.asyncio
    async def test_all_14_f2d2_methods_reject_foreign_gateway_before_http(
        self, hass
    ):
        """全部 14 个 F2d-2 方法在跨网关调用时在发 HTTP 前抛 foreign_hub_device。"""
        client = _make_local_client(hass)
        session, patched = _patch_session("success")
        calls = (
            lambda: client.async_get_security_area(
                FOREIGN_GATEWAY, "sub", "area1"
            ),
            lambda: client.async_create_security_sub_area(
                FOREIGN_GATEWAY, "area4", "AREA4", [{"me": "5401"}]
            ),
            lambda: client.async_modify_security_area(
                FOREIGN_GATEWAY, "sub", "area1", name="New"
            ),
            lambda: client.async_delete_security_sub_area(
                FOREIGN_GATEWAY, "area4"
            ),
            lambda: client.async_set_device_attrs(
                FOREIGN_GATEWAY, "2711", {"P_tHT": 240}
            ),
            lambda: client.async_query_keypad_users(FOREIGN_GATEWAY),
            lambda: client.async_operate_keypad_user(
                FOREIGN_GATEWAY, "Delete", {"ids": [10]}
            ),
            lambda: client.async_rf4ce_shutter_command(
                FOREIGN_GATEWAY, "6e04", "open"
            ),
            lambda: client.async_rf4ce_cancel_command(FOREIGN_GATEWAY),
            lambda: client.async_get_door_lock_users(FOREIGN_GATEWAY, "2d77"),
            lambda: client.async_unlock_door(FOREIGN_GATEWAY, "2d77"),
            lambda: client.async_set_door_lock_temp_password(
                FOREIGN_GATEWAY, "2d77", {"oper": "delete", "sn": "1"}
            ),
            lambda: client.async_control_door_lock_v3(
                FOREIGN_GATEWAY, "a072", "Info"
            ),
            lambda: client.async_control_door_lock_swifte(
                FOREIGN_GATEWAY, "8cb0", "GetMode"
            ),
        )
        assert len(calls) == 14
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

    @pytest.mark.asyncio
    @pytest.mark.parametrize("client_kind", ["cloud", "tcp"])
    async def test_cloud_and_tcp_unsupported_for_all_14_f2d2_capabilities(
        self, hass, client_kind
    ):
        """云端与 8888 对 13 项本地独有 F2d-2 能力抛不支持；SET_DEVICE_ATTRS 已与云端 v1.40 共享。"""
        client = (
            _make_cloud_client(hass)
            if client_kind == "cloud"
            else LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        local_web = _make_local_client(hass)
        assert local_web.supports(ClientCapability.SET_DEVICE_ATTRS)
        assert (
            client.supports(ClientCapability.SET_DEVICE_ATTRS)
            is (client_kind == "cloud")
        )
        for cap in F2D2_LOCAL_ONLY_CAPABILITIES:
            assert local_web.supports(cap), f"本地 Web 应支持 {cap}"
            assert not client.supports(cap), f"{client_kind} 不应支持 {cap}"

        invocations = (
            (
                ClientCapability.GET_SECURITY_AREA,
                lambda: client.async_get_security_area("agt", "sub", "area1"),
            ),
            (
                ClientCapability.CREATE_SECURITY_SUB_AREA,
                lambda: client.async_create_security_sub_area(
                    "agt", "area4", "AREA4", [{"me": "5401"}]
                ),
            ),
            (
                ClientCapability.MODIFY_SECURITY_AREA,
                lambda: client.async_modify_security_area(
                    "agt", "sub", "area1", name="New"
                ),
            ),
            (
                ClientCapability.DELETE_SECURITY_SUB_AREA,
                lambda: client.async_delete_security_sub_area("agt", "area4"),
            ),
            (
                ClientCapability.QUERY_KEYPAD_USERS,
                lambda: client.async_query_keypad_users("agt"),
            ),
            (
                ClientCapability.OPERATE_KEYPAD_USER,
                lambda: client.async_operate_keypad_user(
                    "agt", "Delete", {"ids": [10]}
                ),
            ),
            (
                ClientCapability.RF4CE_SHUTTER_COMMAND,
                lambda: client.async_rf4ce_shutter_command("agt", "6e04", "open"),
            ),
            (
                ClientCapability.RF4CE_CANCEL_COMMAND,
                lambda: client.async_rf4ce_cancel_command("agt"),
            ),
            (
                ClientCapability.GET_DOOR_LOCK_USERS,
                lambda: client.async_get_door_lock_users("agt", "2d77"),
            ),
            (
                ClientCapability.UNLOCK_DOOR,
                lambda: client.async_unlock_door("agt", "2d77"),
            ),
            (
                ClientCapability.SET_DOOR_LOCK_TEMP_PASSWORD,
                lambda: client.async_set_door_lock_temp_password(
                    "agt", "2d77", {"oper": "delete", "sn": "1"}
                ),
            ),
            (
                ClientCapability.CONTROL_DOOR_LOCK_V3,
                lambda: client.async_control_door_lock_v3("agt", "a072", "Info"),
            ),
            (
                ClientCapability.CONTROL_DOOR_LOCK_SWIFTE,
                lambda: client.async_control_door_lock_swifte(
                    "agt", "8cb0", "GetMode"
                ),
            ),
        )
        assert {cap for cap, _ in invocations} == set(F2D2_LOCAL_ONLY_CAPABILITIES)
        for cap, invoke in invocations:
            with pytest.raises(HomeAssistantError) as exc_info:
                await invoke()
            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == "capability_unsupported"
            assert exc_info.value.translation_placeholders == {
                "capability": cap.value
            }

    def test_no_public_rf4ce_passthrough_and_forbidden_tokens_absent(self, hass):
        """绝不暴露任意 RF4CECtl 透传口子，且 §7.2 禁止项不出现在生产代码与 services.yaml。"""
        local_web = _make_local_client(hass)
        assert not hasattr(local_web, "async_rf4ce_ctl")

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
            for forbidden in FORBIDDEN_SOURCE_TOKENS:
                assert (
                    forbidden not in content
                ), f"禁止项 {forbidden} 不得出现在 {path.name}"

    def test_f2d2_services_yaml_and_translations_synced(self):
        """14 项 F2d-2 服务在 services.yaml 与全部 7 语种翻译对齐，无顶层 response 键。"""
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

        assert F2D2_NEW_SERVICES <= set(yaml_services)
        for filename, lang_services in all_services.items():
            assert set(yaml_services) == set(lang_services), filename
            assert _flat_keys(lang_services) == en_flat, filename

        for service_name in F2D2_NEW_SERVICES:
            assert "response" not in yaml_services[service_name], service_name
            yaml_fields = set(yaml_services[service_name].get("fields", {}))
            for filename, lang_services in all_services.items():
                lang_fields = set(lang_services[service_name].get("fields", {}))
                assert yaml_fields == lang_fields, (service_name, filename)


class TestF2d2CredentialRedactionAndZeroLeak:
    """全链路密码 / PIN / 卡密脱敏红线：日志、异常文案、回溯均零明文泄露。"""

    def test_log_redaction_covers_keypad_and_door_lock_keys_and_raw_bytes(self):
        """log_redaction 覆盖 pw/tk/tks 及 rb'...'/br\"...\"，不误伤通用字段与 admin/defPwd。"""
        for key in ("pw", "tk", "tks"):
            assert redact_value({key: "FAKE-SECRET-991"}) == {key: REDACTED}
            assert redact_text(f'{{"{key}": "FAKE-SECRET-991", "code": 0}}') == (
                f'{{"{key}": "{REDACTED}", "code": 0}}'
            )

        # 嵌套转义 JSON：whereCond.tk 对象、Delete.tks 数组、TempPw.pw、Swifte.userpwdRaw
        nested_payloads = [
            (
                json.dumps(
                    {
                        "whereCond": json.dumps({"tk": {"like": "654321"}}),
                        "code": 0,
                    }
                ),
                "654321",
            ),
            (
                json.dumps(
                    {
                        "act": "Delete",
                        "actargs": json.dumps(
                            {"ids": [10], "tks": ["HABCDEF0123", "987654"]}
                        ),
                    }
                ),
                "HABCDEF0123",
            ),
            (
                json.dumps(
                    {
                        "me": "2d77",
                        "args": json.dumps(
                            {"oper": "create", "name": "Guest", "pw": "246810"}
                        ),
                    }
                ),
                "246810",
            ),
            (
                json.dumps(
                    {
                        "me": "8cb0",
                        "act": "AddUser",
                        "actargs": json.dumps(
                            {"userid": 10, "userpwdRaw": [55, 51, 57, 49]}
                        ),
                    }
                ),
                "55, 51, 57, 49",
            ),
        ]
        for raw, secret in nested_payloads:
            redacted = redact_text(raw)
            assert secret not in redacted
            assert REDACTED in redacted
            assert redact_text(redacted) == redacted

        # rb'...' / br"..." 原始字节字面量边界
        assert (
            redact_text("{'command_data': rb'),5:7391', 'code': 0}")
            == f"{{'command_data': rb'{REDACTED}', 'code': 0}}"
        )
        assert (
            redact_text('pin: BR"a=1,5:7391", code: 0')
            == f'pin: BR"{REDACTED}", code: 0'
        )
        assert (
            redact_text('tk=br"secret,x:1"&code=0')
            == f'tk=br"{REDACTED}"&code=0'
        )

        # 绝不误遮通用键、defPwd、passwordN/passwordAdminN 与厂商缺省密码 admin
        safe_payload = {
            "code": 0,
            "data": {"L1": {"val": 1}},
            "me": "8cb0",
            "agt": "AGT_1",
            "uuid": "00000000-fake-0000-0000-000000000001",
            "id": 10,
            "type": 129,
            "defPwd": "FAKE-default",
            "passwordN": 6,
            "passwordAdminN": 2,
            "pw": VENDOR_DEFAULT_PASSWORD,
            "tk": VENDOR_DEFAULT_PASSWORD,
        }
        assert redact_value(safe_payload) is safe_payload
        safe_json = json.dumps(safe_payload)
        assert redact_text(safe_json) == safe_json

    @pytest.mark.asyncio
    async def test_keypad_and_door_lock_success_never_logs_plaintext_secrets(
        self, hass, caplog
    ):
        """键盘与门锁所有含密请求与含密响应成功执行时，caplog 零明文泄露。"""
        client = _make_local_client(hass)
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        secrets = (
            "KP_SECRET_112233",
            "KP_DEL_445566",
            "33445566",
            "77889900",
            "99887766",
            "SWIFTE_RESP_554433",
        )

        _, p1 = _patch_session(
            {"items": [{"id": 1, "ty": "key", "tk": "KP_SECRET_112233"}], "total": 1}
        )
        with p1:
            resp = await client.async_query_keypad_users(
                PUBLIC_GATEWAY, where_cond={"tk": {"like": "KP_SECRET_112233"}}
            )
            assert resp["items"][0]["tk"] == "KP_SECRET_112233"

        _, p2 = _patch_session(10)
        with p2:
            await client.async_operate_keypad_user(
                PUBLIC_GATEWAY,
                "Add",
                {"ty": "key", "tk": "KP_SECRET_112233"},
            )

        _, p3 = _patch_session([10])
        with p3:
            await client.async_operate_keypad_user(
                PUBLIC_GATEWAY,
                "Delete",
                {"tks": ["KP_DEL_445566"]},
            )

        _, p4 = _patch_session("1")
        with p4:
            await client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY,
                "2d77",
                {"oper": "create", "name": "Temp", "pw": "33445566"},
            )

        _, p5 = _patch_session("success")
        with p5:
            await client.async_control_door_lock_v3(
                PUBLIC_GATEWAY,
                "a072",
                "AddUser",
                {"userid": 4100, "userpwd": "77889900"},
            )

        _, p6 = _patch_session(
            {"password": "SWIFTE_RESP_554433", "authMode": 1, "id": 10}
        )
        with p6:
            await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "AddUser",
                {"userid": 10, "userpwd": "99887766"},
            )
            user_info = await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY, "8cb0", "GetUser", {"userid": 10}
            )
            assert user_info["password"] == "SWIFTE_RESP_554433"

        for secret in (*secrets, PASSWORD):
            assert secret not in caplog.text

    @pytest.mark.asyncio
    async def test_api_error_non_int_code_and_network_error_strip_secrets(
        self, hass, caplog
    ):
        """错误码、非整数恶意 code 与底层网络异常均不回显明文且剥离原因链（__cause__ is None）。"""
        client = _make_local_client(hass)
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        secret_tk = "ULTRA_SECRET_TK_8899"
        secret_pw = "66778899"

        # 1. 错误码响应 message 带明文（10009 & 10005）
        for code, exc_cls in ((10009, LifeSmartAPIError), (10005, LifeSmartAuthError)):
            _, patched = _patch_session(f"conflict tk={secret_tk}", code=code)
            with patched, pytest.raises(exc_cls) as exc_info:
                await client.async_operate_keypad_user(
                    PUBLIC_GATEWAY, "Add", {"ty": "key", "tk": secret_tk}
                )
            assert secret_tk not in str(exc_info.value)
            assert secret_tk not in caplog.text

        # 2. 恶意非整数 code 含密码明文时输出 unknown，不回显 code 原文；bool code 严禁判成功
        for bad_code in (f"BAD_{secret_pw}", False, True):
            _, p_bad_code = _patch_session("err", code=bad_code)
            with p_bad_code, pytest.raises(LifeSmartAPIError) as bad_code_exc:
                await client.async_set_door_lock_temp_password(
                    PUBLIC_GATEWAY,
                    "2d77",
                    {"oper": "create", "name": "Temp", "pw": secret_pw},
                )
            assert bad_code_exc.value.code is None
            assert secret_pw not in str(bad_code_exc.value)
            assert "unknown" in str(bad_code_exc.value)
            assert secret_pw not in caplog.text

        # 3. 底层网络异常文案含密码明文时，抛出显式 LifeSmartConnectionError 且剥离原因链
        failing_session = MagicMock()
        failing_session.post.side_effect = OSError(
            f"transport failed payload={secret_tk} {secret_pw}"
        )
        with (
            patch(
                f"{WEB_CLIENT_MODULE}.async_get_clientsession",
                return_value=failing_session,
            ),
            pytest.raises(LifeSmartConnectionError) as net_exc,
        ):
            await client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "AddUser",
                {"userid": 10, "userpwd": secret_pw},
            )
        rendered_tb = "".join(traceback.format_exception(net_exc.value))
        assert isinstance(net_exc.value, LifeSmartAPIError)
        assert net_exc.value.__cause__ is None
        assert net_exc.value.__suppress_context__ is True
        assert secret_tk not in str(net_exc.value)
        assert secret_pw not in str(net_exc.value)
        assert secret_tk not in rendered_tb
        assert secret_pw not in rendered_tb
        assert secret_tk not in caplog.text
        assert secret_pw not in caplog.text

        # 4. config_flow._validate_local_web 显式区分连接异常与应答格式异常
        sample_data = {
            "host": HOST,
            "port": PORT,
            "username": USER,
            "password": PASSWORD,
        }
        for exc_obj, expected_err in (
            (LifeSmartConnectionError("connect failed"), "cannot_connect"),
            (LifeSmartResponseError("bad reply"), "invalid_response"),
        ):
            fake_client = MagicMock()
            fake_client.async_get_all_devices = AsyncMock(side_effect=exc_obj)
            with patch(
                "custom_components.lifesmart_iot.config_flow._local_web_client",
                return_value=fake_client,
            ):
                devices, err_key = await _validate_local_web(hass, sample_data)
            assert devices == []
            assert err_key == expected_err

    @pytest.mark.asyncio
    async def test_invalid_secret_validation_errors_never_echo_and_strip_cause(
        self, hass, caplog
    ):
        """非法密码/JSON 校验失败时，异常文本、回溯与日志均零明文且 __cause__ 为 None。"""
        client = _make_local_client(hass)
        caplog.set_level(logging.DEBUG, logger="custom_components.lifesmart_iot")
        caplog.clear()

        secret = "SECRET_VAL_7391XYZ"
        bad_calls = (
            lambda: client.async_query_keypad_users(
                PUBLIC_GATEWAY, where_cond=f'{{"tk": "{secret}"'
            ),
            lambda: client.async_operate_keypad_user(
                PUBLIC_GATEWAY, "Add", f'{{"tk": "{secret}"'
            ),
            lambda: client.async_operate_keypad_user(
                PUBLIC_GATEWAY, "Add", {"ty": "bad", "tk": secret}
            ),
            lambda: client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY,
                "2d77",
                {"oper": "create", "name": "Temp", "pw": secret},
            ),
            lambda: client.async_set_door_lock_temp_password(
                PUBLIC_GATEWAY, "2d77", f'{{"pw": "{secret}"'
            ),
            lambda: client.async_control_door_lock_v3(
                PUBLIC_GATEWAY,
                "a072",
                "AddUser",
                {"userid": 4128, "userpwd": secret},
            ),
            lambda: client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "AddUser",
                {"userid": 10, "userpwd": secret},
            ),
            lambda: client.async_control_door_lock_swifte(
                PUBLIC_GATEWAY,
                "8cb0",
                "AddUser",
                {"userid": 10, "userpwdRaw": [secret]},  # type: ignore[list-item]
            ),
        )
        for invoke in bad_calls:
            with pytest.raises(ValueError) as exc_info:
                await invoke()
            rendered = "".join(traceback.format_exception(exc_info.value))
            assert exc_info.value.__cause__ is None
            assert secret not in str(exc_info.value)
            assert secret not in rendered
            assert secret not in caplog.text
