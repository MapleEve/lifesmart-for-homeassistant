"""Local Web F2d-2 DEFED security, keypad, RF4CE and door lock service integration tests."""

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
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from ._services_helpers import (
    _assert_translated,
    _assert_no_secret_in_invalid_chain,
    _attach_entry,
    _attach_local_web_entry,
    _reauth_flows,
)


LOCAL_WEB_F2D2_RESPONSE_MODES = {
    "get_security_area": SupportsResponse.ONLY,
    "create_security_sub_area": SupportsResponse.NONE,
    "modify_security_area": SupportsResponse.NONE,
    "delete_security_sub_area": SupportsResponse.NONE,
    "set_device_attrs": SupportsResponse.NONE,
    "query_keypad_users": SupportsResponse.ONLY,
    "operate_keypad_user": SupportsResponse.OPTIONAL,
    "rf4ce_shutter_command": SupportsResponse.NONE,
    "rf4ce_cancel_command": SupportsResponse.NONE,
    "get_door_lock_users": SupportsResponse.ONLY,
    "unlock_door": SupportsResponse.NONE,
    "set_door_lock_temp_password": SupportsResponse.OPTIONAL,
    "control_door_lock_v3": SupportsResponse.OPTIONAL,
    "control_door_lock_swifte": SupportsResponse.OPTIONAL,
}


class TestF2d2SecurityAndLockServices:
    """F2d-2 本地 Web DEFED、Keypad、RF4CE 与本地门锁服务路由、白名单与脱敏契约。"""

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

    async def test_f2d2_services_registered_with_expected_response_modes(
        self, hass: HomeAssistant, setup_services
    ):
        """全部 14 项 F2d-2 新增服务均已注册且 SupportsResponse 模式符合契约。"""
        for svc, expected in LOCAL_WEB_F2D2_RESPONSE_MODES.items():
            assert hass.services.has_service(DOMAIN, svc), svc
            assert hass.services.supports_response(DOMAIN, svc) is expected, svc

    @pytest.mark.parametrize(
        ("svc", "data", "server_msg", "expected_resp", "expected_method"),
        [
            (
                "get_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "sub",
                    "area_id": "area1",
                    "detailed": "1",
                },
                {
                    "agt": "LOCAL_GW",
                    "id": "area1",
                    "ty": "sub",
                    "mode": "arm",
                    "name": "Entrance",
                    "list": [{"me": "84d2"}],
                },
                {
                    "agt": "LOCAL_GW_web",
                    "id": "area1",
                    "ty": "sub",
                    "mode": "arm",
                    "name": "Entrance",
                    "list": [{"me": "84d2"}],
                },
                "DfGetArea",
            ),
            (
                "query_keypad_users",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "page": 1,
                    "page_size": 10,
                    "column_mode": "0",
                    "where_cond": {"st": 2, "ty": "key"},
                    "sort_column": "id",
                    "sort_descending": "0",
                },
                {
                    "items": [{"id": 1, "ty": "key", "tk": "123456", "st": 2}],
                    "total": 1,
                },
                {
                    "items": [{"id": 1, "ty": "key", "st": 2}],
                    "total": 1,
                },
                "DfKeypadQueryUsers",
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Add",
                    "actargs": {"id": 10, "ty": "key", "tk": "654310"},
                },
                10,
                {"result": 10},
                "DfKeypadOperUser",
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Delete",
                    "actargs": {"ids": [10], "tks": ["654370"]},
                },
                [10, 70],
                {"result": [10, 70]},
                "DfKeypadOperUser",
            ),
            (
                "get_door_lock_users",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2d77"},
                [{"ty": "F", "sn": "1", "name": "爸爸"}],
                {"users": [{"ty": "F", "sn": "1", "name": "爸爸"}]},
                "GetDoorLockUsers",
            ),
            (
                "set_door_lock_temp_password",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2d77",
                    "args": {
                        "oper": "create",
                        "name": "TempUser",
                        "pw": "222222",
                        "cnt": 1,
                    },
                },
                "1",
                {"result": "1"},
                "SetDoorLockTempPwUser",
            ),
            (
                "control_door_lock_v3",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "a072",
                    "act": "Info",
                },
                {"passwordAdminN": 0, "fingerAdminN": 2, "passwordN": 6},
                {"passwordAdminN": 0, "fingerAdminN": 2, "passwordN": 6},
                "CtlDoorLockV3",
            ),
            (
                "control_door_lock_v3",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "a072",
                    "act": "AddUser",
                    "actargs": {"userid": 4128, "userpwd": "123456"},
                },
                "success",
                {"result": "success"},
                "CtlDoorLockV3",
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "GetUser",
                    "actargs": {"userid": 10},
                },
                {"password": "SWIFTE_SECRET_9012", "authMode": 1, "id": 10},
                {"authMode": 1, "id": 10},
                "CtlDoorLockSwifte",
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "Oper",
                    "actargs": {"operType": "Open"},
                },
                "success",
                {"result": "success"},
                "CtlDoorLockSwifte",
            ),
        ],
    )
    async def test_f2d2_response_services_end_to_end_and_no_secret_in_logs(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        caplog,
        svc,
        data,
        server_msg,
        expected_resp,
        expected_method,
    ):
        """带返回载荷的 F2d-2 服务路由正确，敏感凭据从响应与日志中均已剥离。"""
        caplog.clear()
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
        for secret in ("123456", "654310", "654370", "222222", "SWIFTE_SECRET_9012"):
            assert secret not in caplog.text
            assert secret not in str(resp)

    @pytest.mark.parametrize(
        ("svc", "data", "expected_method", "expected_params"),
        [
            (
                "create_security_sub_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_id": "area4",
                    "name": "AREA4",
                    "devices": [{"me": "5401"}, {"me": "5403"}],
                },
                "DfCreateSubArea",
                {
                    "id": "area4",
                    "name": "AREA4",
                    "list": '[{"me":"5401"},{"me":"5403"}]',
                },
            ),
            (
                "modify_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "main",
                    "area_id": "main",
                    "devices": [{"me": "5401", "idx": "A"}],
                },
                "DfModifyArea",
                {
                    "ty": "main",
                    "id": "main",
                    "list": '[{"me":"5401","idx":"A"}]',
                },
            ),
            (
                "delete_security_sub_area",
                {HUB_ID_KEY: "LOCAL_GW_web", "area_id": "area4"},
                "DfDeleteSubArea",
                {"id": "area4"},
            ),
            (
                "set_device_attrs",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "attrs": {"P_tHT": 240, "P_tHC": "NULL"},
                },
                "EpSetAttrs",
                {"me": "2711", "attrs": '{"P_tHT":240,"P_tHC":"NULL"}'},
            ),
            (
                "rf4ce_shutter_command",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "6e04",
                    "command": "favorite1",
                },
                "RF4CECtl",
                {
                    "act": "ShutterCmd",
                    "actargs": '{"me":"6e04","command":"favorite1"}',
                },
            ),
            (
                "rf4ce_cancel_command",
                {HUB_ID_KEY: "LOCAL_GW_web"},
                "RF4CECtl",
                {"act": "CancelCommand"},
            ),
            (
                "unlock_door",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2d77",
                    "tag": "m",
                },
                "UnlockDoor",
                {"me": "2d77", "tag": "m"},
            ),
        ],
    )
    async def test_f2d2_command_services_end_to_end(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        svc,
        data,
        expected_method,
        expected_params,
    ):
        """纯写类 F2d-2 服务经本地 Web 客户端发出精确 method 与 params。"""
        await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            expected_method,
            expected_params,
        )

    async def test_f2d2_only_response_services_require_return_response(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """SupportsResponse.ONLY 查询服务不带 return_response 被拒。"""
        for svc, data in (
            (
                "get_security_area",
                {
                    HUB_ID_KEY: self._PUBLIC_GW,
                    "area_type": "main",
                    "area_id": "main",
                },
            ),
            ("query_keypad_users", {HUB_ID_KEY: self._PUBLIC_GW}),
            (
                "get_door_lock_users",
                {HUB_ID_KEY: self._PUBLIC_GW, DEVICE_ID_KEY: "2d77"},
            ),
        ):
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN,
                    svc,
                    {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
                    blocking=True,
                    return_response=False,
                )
        local_client._request.assert_not_awaited()

    async def test_f2d2_modify_security_area_omits_blank_fields(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """modify_security_area 忽略空白 devices/name，不误清空网关原有防区配置。"""
        await hass.services.async_call(
            DOMAIN,
            "modify_security_area",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "area_type": "sub",
                "area_id": "area1",
                "name": "Hallway",
                "devices": "   ",
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "DfModifyArea",
            {"ty": "sub", "id": "area1", "name": "Hallway"},
        )

    @pytest.mark.parametrize("client_kind", ["cloud", "tcp"])
    async def test_f2d2_cloud_and_tcp_entries_raise_capability_unsupported(
        self, hass: HomeAssistant, setup_services, client_kind
    ):
        """云端与 8888 条目调用 F2d-2 服务抛出 capability_unsupported。"""
        client = (
            LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
            if client_kind == "cloud"
            else LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        entry = _attach_entry(hass, 0, client)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "query_keypad_users",
                {ATTR_CONFIG_ENTRY_ID: entry.entry_id, HUB_ID_KEY: "AGT1"},
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value,
            "capability_unsupported",
            {"capability": "query_keypad_users"},
        )

    async def test_f2d2_foreign_gateway_and_error_mapping(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """跨网关拦截、10005 触发 reauth、10009 映射 api_error 且不触发 reauth。"""
        with pytest.raises(HomeAssistantError) as foreign_exc:
            await hass.services.async_call(
                DOMAIN,
                "unlock_door",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: "OTHER_GW_web",
                    DEVICE_ID_KEY: "2d77",
                },
                blocking=True,
            )
        _assert_translated(
            foreign_exc.value, "foreign_hub_device", {"agt": "OTHER_GW_web"}
        )
        local_client._request.assert_not_awaited()

        local_client._request.side_effect = LifeSmartAPIError("failed 10009", 10009)
        with pytest.raises(HomeAssistantError) as api_exc:
            await hass.services.async_call(
                DOMAIN,
                "rf4ce_cancel_command",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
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
                "get_door_lock_users",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                    DEVICE_ID_KEY: "2d77",
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(auth_exc.value, "auth_error", {"error": "rejected 10005"})
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, local_entry)) == 1

    @pytest.mark.parametrize(
        ("svc", "bad_data", "expect_redacted_secret"),
        [
            (
                "modify_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "sub",
                    "area_id": "area1",
                    "name": "   ",
                },
                False,
            ),
            (
                "modify_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "sub",
                    "area_id": "area1",
                    "devices": {},
                },
                False,
            ),
            (
                "set_device_attrs",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "attrs": {},
                },
                False,
            ),
            (
                "query_keypad_users",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "where_cond": '{"tk": "SECRET_PIN_XYZ"',
                },
                True,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Add",
                    "actargs": {"ty": "invalid", "tk": "SECRET_PIN_XYZ"},
                },
                True,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Delete",
                    "actargs": {"tks": [12345]},
                },
                True,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Modify",
                    "actargs": {"id": 10},
                },
                False,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Modify",
                    "actargs": {"id": 10, "st": None, "kp": None},
                },
                False,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Modify",
                    "actargs": {"id": 10, "kp": "   "},
                },
                False,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Add",
                    "actargs": {"ty": "key", "tk": "SECRET_PIN_XYZ", "pl": "   "},
                },
                True,
            ),
            (
                "rf4ce_shutter_command",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "6e04",
                    "command": "factoryInspec",
                },
                False,
            ),
            (
                "rf4ce_shutter_command",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "6e04",
                    "command": "learnDataReset",
                },
                False,
            ),
            (
                "set_door_lock_temp_password",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2d77",
                    "args": {
                        "oper": "create",
                        "name": "Temp",
                        "pw": "SECRET_PIN_XYZ",
                    },
                },
                True,
            ),
            (
                "control_door_lock_v3",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "a072",
                    "act": "AddUser",
                    "actargs": {"userid": 4128, "userpwd": "SECRET_PIN_XYZ"},
                },
                True,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "SwifteOta",
                    "actargs": {"tag": "IO_INNER", "ver": "0.3.3.93"},
                },
                False,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "AddUser",
                    "actargs": {"userid": 10, "userpwdRaw": ["SECRET_PIN_XYZ"]},
                },
                True,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "SetMode",
                    "actargs": {},
                },
                False,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "SetMode",
                    "actargs": {"volume": None},
                },
                False,
            ),
        ],
    )
    async def test_f2d2_schema_rejects_invalid_and_forbidden_without_secret_echo(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        svc,
        bad_data,
        expect_redacted_secret,
    ):
        """非法入参与 §7.2 禁用指令被 schema 拦下，敏感字段报错链零明文且无底层 __cause__。"""
        with pytest.raises(vol.Invalid) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **bad_data},
                blocking=True,
                return_response=LOCAL_WEB_F2D2_RESPONSE_MODES[svc]
                is SupportsResponse.ONLY,
            )
        if expect_redacted_secret:
            _assert_no_secret_in_invalid_chain(
                exc_info.value, "SECRET_PIN_XYZ"
            )
        local_client._request.assert_not_awaited()

    async def test_f2d2_services_strip_explicit_none_optional_subkeys(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """键盘与门锁服务剔除显式 None 可选子键，不下发 null 字段。"""
        local_client._request.return_value = 10
        await hass.services.async_call(
            DOMAIN,
            "operate_keypad_user",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "act": "Modify",
                "actargs": {"id": 10, "kp": "", "pl": None, "mn": None},
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "DfKeypadOperUser",
            {"act": "Modify", "actargs": '{"id":10,"kp":""}'},
        )

        local_client._request.return_value = [10]
        await hass.services.async_call(
            DOMAIN,
            "operate_keypad_user",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "act": "Delete",
                "actargs": {"ids": [10], "tks": None},
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "DfKeypadOperUser",
            {"act": "Delete", "actargs": '{"ids":[10]}'},
        )

        local_client._request.return_value = "1"
        await hass.services.async_call(
            DOMAIN,
            "set_door_lock_temp_password",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "2d77",
                "args": {
                    "oper": "create",
                    "name": "TempUser",
                    "pw": "222222",
                    "cnt": None,
                    "sts": None,
                    "ets": None,
                },
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "SetDoorLockTempPwUser",
            {
                "me": "2d77",
                "args": '{"oper":"create","name":"TempUser","pw":"222222"}',
            },
        )

        local_client._request.return_value = {"users": []}
        await hass.services.async_call(
            DOMAIN,
            "control_door_lock_v3",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "a072",
                "act": "GetUsers",
                "actargs": {"fromAID": 0, "maxcnt": None},
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "CtlDoorLockV3",
            {"me": "a072", "act": "GetUsers", "actargs": '{"fromAID":0}'},
        )

        local_client._request.return_value = "success"
        await hass.services.async_call(
            DOMAIN,
            "control_door_lock_swifte",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "8cb0",
                "act": "AddUser",
                "actargs": {
                    "userid": 10,
                    "userpwdRaw": [17, 34, 51, 68],
                    "userpwd": None,
                    "userTimeLimitRaw": None,
                    "update": None,
                },
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "CtlDoorLockSwifte",
            {
                "me": "8cb0",
                "act": "AddUser",
                "actargs": '{"userid":10,"userpwdRaw":[17,34,51,68]}',
            },
        )


async def test_admin_only_services_reject_non_admin_and_allow_admin(
    hass: HomeAssistant, setup_services
):
    """敏感管理与门锁/凭据服务要求管理员权限；普通服务允许非管理员调用。"""
    from homeassistant.core import Context, ServiceCall
    from homeassistant.exceptions import Unauthorized
    from homeassistant.helpers import service as ha_service
    from custom_components.lifesmart_iot.services import _ALL_SERVICES
    from custom_components.lifesmart_iot.services.validators import (
        strip_credential_fields,
    )

    admin_user = await hass.auth.async_create_user(
        "admin-test", group_ids=["system-admin"]
    )
    user = await hass.auth.async_create_user(
        "member-test", group_ids=["system-read-only"]
    )
    admin_specs = [spec for spec in _ALL_SERVICES if spec.admin_only]
    non_admin_specs = [spec for spec in _ALL_SERVICES if not spec.admin_only]
    assert len(admin_specs) == 40
    assert len(non_admin_specs) == 21
    for spec in admin_specs:
        handler = hass.services._services[DOMAIN][spec.name]
        assert handler.job.target.func is ha_service._async_admin_handler
        with pytest.raises(Unauthorized):
            await handler.job.target(
                ServiceCall(
                    hass,
                    DOMAIN,
                    spec.name,
                    {},
                    context=Context(user_id=user.id),
                )
            )
    for spec in non_admin_specs:
        handler = hass.services._services[DOMAIN][spec.name]
        target = handler.job.target
        assert getattr(target, "func", None) is not ha_service._async_admin_handler
    # 管理员身份通过 _async_admin_handler 权限检查（随后因参数为空在业务层报错）
    admin_handler = hass.services._services[DOMAIN]["query_keypad_users"]
    with pytest.raises(KeyError):
        await admin_handler.job.target(
            ServiceCall(
                hass,
                DOMAIN,
                "query_keypad_users",
                {},
                context=Context(user_id=admin_user.id),
            )
        )
    # 递归脱敏不改写原对象且剥离各层级凭据字段
    raw = {
        "items": [
            {
                "id": 1,
                "tk": "123456",
                "pin": "9999",
                "nested": {"password": "pw", "userpwdRaw": [1, 2], "ok": True},
            }
        ],
        "key": "k",
        "total": 1,
    }
    cleaned = strip_credential_fields(raw)
    assert cleaned == {
        "items": [{"id": 1, "nested": {"ok": True}}],
        "total": 1,
    }
    assert raw["items"][0]["tk"] == "123456"


async def test_query_keypad_users_admin_end_to_end(
    hass: HomeAssistant, setup_services
):
    """端到端校验 query_keypad_users 拒绝非管理员、允许管理员并剥离明文 tk。"""
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    client = LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
    client._gateways = {"LOCAL_GW"}
    client._request = AsyncMock(
        return_value={
            "items": [{"id": 1, "ty": "key", "tk": "123456", "st": 2}],
            "total": 1,
        }
    )
    entry = _attach_local_web_entry(hass, 0, client)
    admin_user = await hass.auth.async_create_user(
        "admin-e2e", group_ids=["system-admin"]
    )
    member = await hass.auth.async_create_user(
        "member-e2e", group_ids=["system-read-only"]
    )
    call_data = {
        ATTR_CONFIG_ENTRY_ID: entry.entry_id,
        HUB_ID_KEY: "LOCAL_GW_web",
    }
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "query_keypad_users",
            call_data,
            blocking=True,
            context=Context(user_id=member.id),
            return_response=True,
        )
    client._request.assert_not_awaited()
    resp = await hass.services.async_call(
        DOMAIN,
        "query_keypad_users",
        call_data,
        blocking=True,
        context=Context(user_id=admin_user.id),
        return_response=True,
    )
    assert resp == {"items": [{"id": 1, "ty": "key", "st": 2}], "total": 1}
