"""Batch14 coverage for diagnostics, remote, and fan modules.

The tests exercise real entity/control behavior while mocking only Home Assistant,
HTTP/client, resolver, and dispatcher boundaries. No live network is used.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, create_autospec

import pytest
from homeassistant.components.diagnostics import REDACTED
from homeassistant.config_entries import CONN_CLASS_CLOUD_PUSH, CONN_CLASS_LOCAL_PUSH
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_TYPE,
    CONF_USERNAME,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.client import (
    LifeSmartOpenAPIClient,
    LifeSmartTCPClient,
)
from custom_components.lifesmart.core.const import (
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERPASSWORD,
    CONF_LIFESMART_USERTOKEN,
    DEVICE_DATA_KEY,
    DEVICE_FULLCLS_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_VERSION_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.exceptions import LifeSmartAPIError
from ..utils.helpers import attach_hub, create_mock_hub
from ..utils.typed_factories import create_mock_config_data, create_mock_oapi_client


def _device(me="dev1", hub="hub1", devtype="LSCAM", name="Batch14 Device", data=None):
    return {
        HUB_ID_KEY: hub,
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        DEVICE_FULLCLS_KEY: f"{devtype}.full",
        DEVICE_VERSION_KEY: "1.0",
        "stat": 1,
        "dev_rt": "LSCAM:LSCAMV1",
        DEVICE_DATA_KEY: data or {},
    }


def _ready(entity, hass=None, entity_id="test.batch14"):
    if hass is not None:
        entity.hass = hass
    entity.entity_id = entity_id
    entity.async_write_ha_state = MagicMock()
    entity.async_on_remove = MagicMock()
    return entity


class TestBatch14Diagnostics:
    @pytest.mark.asyncio
    async def test_config_entry_and_device_diagnostics_success_and_errors(
        self, hass, mock_config_entry
    ):
        from custom_components.lifesmart.diagnostics import (
            _summarize_io_data,
            async_get_config_entry_diagnostics,
            async_get_device_diagnostics,
        )

        assert await async_get_config_entry_diagnostics(hass, mock_config_entry) == {
            "error": "集成数据不存在"
        }
        assert await async_get_device_diagnostics(hass, mock_config_entry, None) == {
            "error": "集成数据不存在"
        }

        client = SimpleNamespace(push_connected=None)
        devices = [
            _device(data={"P1": {"type": 1, "val": 20}, "RAW": "nonstandard"}),
            _device(me="dev2", hub="hub2", data={"P2": {"type": 2}}),
        ]
        hub = create_mock_hub(devices, client)
        hub.get_exclude_config.return_value = ({"devx"}, {"hubx"})
        hub.get_concurrency_stats.return_value = {"active": 1}
        hub.connection_type = CONN_CLASS_CLOUD_PUSH
        attach_hub(hass, hub, mock_config_entry)

        result = await async_get_config_entry_diagnostics(hass, mock_config_entry)

        assert result["hub_info"]["device_count"] == 2
        assert result["hub_info"]["hub_count"] == 2
        assert result["client_status"]["client_type"] == "SimpleNamespace"
        assert result["client_status"]["connected"] is None
        assert result["exclude_config"] == {
            "excluded_device_count": 1,
            "excluded_hub_count": 1,
        }
        assert result["concurrency_stats"] == {"active": 1}
        assert result["hubs"] == [{"hub_id": "hub1"}, {"hub_id": "hub2"}]
        assert result["devices"][0]["data_keys"] == ["P1", "RAW"]

        class Device:
            identifiers = {(DOMAIN, "hub1", "dev1")}
            name = "HA Device"
            model = "Model"
            manufacturer = None
            sw_version = "sw"
            hw_version = "hw"
            entry_type = None
            via_device_id = "via"
            area_id = "area"
            disabled_by = None

        device_diag = await async_get_device_diagnostics(
            hass, mock_config_entry, Device()
        )
        assert device_diag["collection_success"] is True
        assert device_diag["raw_device_data"]["device_id"] == "dev1"
        assert (
            device_diag["raw_device_data"]["io_data_summary"]["io_types"]["P1"][
                "has_val"
            ]
            is True
        )
        assert device_diag["raw_device_data"]["io_data_summary"]["io_types"]["RAW"] == {
            "data_format": "非标准格式"
        }

        Device.identifiers = {(DOMAIN, "hub1", "missing")}
        missing = await async_get_device_diagnostics(hass, mock_config_entry, Device())
        assert missing["collection_success"] is False
        assert missing["raw_device_data"] == "未找到对应的LifeSmart设备数据"
        assert _summarize_io_data({}) == {"summary": "无IO数据"}
        assert _summarize_io_data(None) == {"summary": "无IO数据"}

    @pytest.mark.asyncio
    async def test_device_diagnostics_matches_gateway_and_device(
        self, hass, mock_config_entry
    ):
        """两台网关有同号设备时，只导出设备标识指向的那一台。"""
        from custom_components.lifesmart.diagnostics import (
            async_get_device_diagnostics,
        )

        devices = [_device(me="same", hub="hub1"), _device(me="same", hub="hub2")]
        hub = create_mock_hub(devices, SimpleNamespace(push_connected=None))
        attach_hub(hass, hub, mock_config_entry)

        for agt in ("hub2", "hub1"):
            result = await async_get_device_diagnostics(
                hass,
                mock_config_entry,
                SimpleNamespace(
                    identifiers={(DOMAIN, agt, "same")},
                    name="HA Device",
                    model="Model",
                    manufacturer=None,
                    sw_version=None,
                    hw_version=None,
                    entry_type=None,
                    via_device_id=None,
                    area_id=None,
                    disabled_by=None,
                ),
            )
            assert result["raw_device_data"]["hub_id"] == agt

    @pytest.mark.asyncio
    async def test_local_entry_connected_reads_client_property(self, hass):
        """本地 entry：connected 读客户端的 push_connected 属性，True、False 都如实反映。"""
        from custom_components.lifesmart.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
                CONF_HOST: "192.0.2.20",
                CONF_PORT: 8888,
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "pass",
            },
            entry_id="batch14_local_diag",
        )
        client = create_autospec(LifeSmartTCPClient, instance=True)
        hub = create_mock_hub([_device()], client)
        hub.connection_type = CONN_CLASS_LOCAL_PUSH
        attach_hub(hass, hub, entry)

        type(client).push_connected = PropertyMock(return_value=True)
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["client_status"]["connected"] is True
        assert "connection_check_error" not in result["client_status"]

        type(client).push_connected = PropertyMock(return_value=False)
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["client_status"]["connected"] is False
        assert "connection_check_error" not in result["client_status"]

    @pytest.mark.asyncio
    async def test_cloud_entry_without_conn_type_reports_connected_none(self, hass):
        """经 UI 创建的云端 entry 不存 CONF_TYPE：诊断正常返回，connected 为 None。"""
        from custom_components.lifesmart.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        data = create_mock_config_data()
        del data[CONF_TYPE]
        entry = MockConfigEntry(domain=DOMAIN, data=data, entry_id="batch14_cloud_diag")
        client = create_mock_oapi_client(spec=LifeSmartOpenAPIClient)
        client.push_connected = None
        hub = create_mock_hub([_device()], client)
        hub.connection_type = CONN_CLASS_CLOUD_PUSH
        attach_hub(hass, hub, entry)

        result = await async_get_config_entry_diagnostics(hass, entry)

        assert result["client_status"]["connected"] is None
        assert result["hub_info"]["type"] == "unknown"

    @pytest.mark.asyncio
    async def test_password_login_entry_hides_credentials_keeps_device_ids(self, hass):
        """密码登录的云端 entry：凭据与 userid 被遮，设备 ID、hub ID 原样保留。"""
        from custom_components.lifesmart.diagnostics import (
            async_get_config_entry_diagnostics,
            async_get_device_diagnostics,
        )

        secrets = {
            CONF_LIFESMART_USERPASSWORD: "FAKE-userpassword",
            CONF_LIFESMART_USERTOKEN: "FAKE-usertoken",
            CONF_LIFESMART_APPTOKEN: "FAKE-apptoken",
            CONF_LIFESMART_USERID: "FAKE-userid",
        }
        data = {
            **create_mock_config_data(),
            **secrets,
            CONF_LIFESMART_AUTH_METHOD: "password",
        }
        entry = MockConfigEntry(
            domain=DOMAIN, data=data, entry_id="batch14_password_diag"
        )
        client = create_mock_oapi_client(spec=LifeSmartOpenAPIClient)
        hub = create_mock_hub([_device(me="FAKE-me", hub="FAKE-agt")], client)
        hub.connection_type = CONN_CLASS_CLOUD_PUSH
        attach_hub(hass, hub, entry)

        result = await async_get_config_entry_diagnostics(hass, entry)

        exported = json.dumps(result, ensure_ascii=False, default=str)
        for key, secret in secrets.items():
            assert result["config_entry"]["data"][key] == REDACTED
            assert secret not in exported
        assert result["config_entry"]["data"][CONF_LIFESMART_AUTH_METHOD] == "password"
        assert result["hubs"] == [{"hub_id": "FAKE-agt"}]
        assert result["devices"][0]["device_id"] == "FAKE-me"
        assert result["devices"][0]["hub_id"] == "FAKE-agt"
        assert entry.data[CONF_LIFESMART_USERPASSWORD] == "FAKE-userpassword"

        device = SimpleNamespace(
            identifiers={(DOMAIN, "FAKE-agt", "FAKE-me")},
            name="HA Device",
            model="Model",
            manufacturer=None,
            sw_version=None,
            hw_version=None,
            entry_type=None,
            via_device_id=None,
            area_id=None,
            disabled_by=None,
        )
        device_diag = await async_get_device_diagnostics(hass, entry, device)
        assert device_diag["device_info"]["identifiers"] == [
            (DOMAIN, "FAKE-agt", "FAKE-me")
        ]
        assert device_diag["raw_device_data"]["device_id"] == "FAKE-me"
        assert device_diag["raw_device_data"]["hub_id"] == "FAKE-agt"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("username", "password", "expected_username", "expected_password"),
        [
            ("admin", "admin", "admin", "admin"),
            ("admin", "FAKE-local-pass", "admin", REDACTED),
            ("FAKE-local-user", "admin", REDACTED, "admin"),
            ("FAKE-local-user", "FAKE-local-pass", REDACTED, REDACTED),
        ],
    )
    async def test_local_entry_keeps_only_vendor_default_login(
        self, hass, username, password, expected_username, expected_password
    ):
        """本地 entry：账号与密码各自仅在等于缺省值 admin 时保留原值。"""
        from custom_components.lifesmart.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        login = {CONF_USERNAME: username, CONF_PASSWORD: password}
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
                CONF_HOST: "192.0.2.20",
                CONF_PORT: 8888,
                **login,
            },
            options=login,
            entry_id="batch14_local_login_diag",
        )
        client = create_autospec(LifeSmartTCPClient, instance=True)
        type(client).push_connected = PropertyMock(return_value=True)
        hub = create_mock_hub([_device()], client)
        hub.connection_type = CONN_CLASS_LOCAL_PUSH
        attach_hub(hass, hub, entry)

        result = await async_get_config_entry_diagnostics(hass, entry)

        for section in ("data", "options"):
            exported = result["config_entry"][section]
            assert exported[CONF_USERNAME] == expected_username
            assert exported[CONF_PASSWORD] == expected_password


class TestBatch14Remote:
    def _remote(self, hass, category="tv", idx="idx1", client=None):
        from custom_components.lifesmart.remote import LifeSmartRemoteEntity

        client = client or SimpleNamespace(
            get_ir_remote_feature_async=AsyncMock(
                return_value={"keys": ["POWER", 2, 3.5, None]}
            ),
            async_send_ir_key=AsyncMock(return_value=0),
            async_ir_control=AsyncMock(return_value=0),
        )
        entry = attach_hub(
            hass, create_mock_hub([], client), entry_id="batch14_remote_entry"
        )
        entity = LifeSmartRemoteEntity(
            entry,
            "remote1",
            {
                "name": "Living Remote",
                "hub_id": "hub1",
                "device_id": "ir1",
                "category": category,
                "brand": "Brand",
                "idx": idx,
            },
        )
        return _ready(entity, hass), client

    @pytest.mark.asyncio
    async def test_remote_setup_added_commands_and_parsers(
        self, hass, mock_config_entry, monkeypatch
    ):
        import custom_components.lifesmart.remote as remote_module
        from custom_components.lifesmart.remote import (
            LifeSmartRemoteEntity,
            async_setup_entry,
        )

        client = SimpleNamespace(
            get_ir_remote_feature_async=AsyncMock(
                return_value={"keys": "POWER,VOL_UP,, MUTE"}
            ),
            async_send_ir_key=AsyncMock(return_value=0),
            async_ir_control=AsyncMock(return_value=0),
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=mock_config_entry.entry_id,
            options={
                "remotes": {
                    "r1": {
                        "name": "TV Remote",
                        "hub_id": "hub1",
                        "device_id": "ir1",
                        "category": "tv",
                        "brand": "Brand",
                        "idx": "idx1",
                    },
                    "r2": {"category": "fan", "hub_id": "hub1", "device_id": "ir2"},
                }
            },
        )
        hub = create_mock_hub([], client)
        hub.gateway_device_id.return_value = "gw_dev_1"
        attach_hub(hass, hub, entry)
        add_entities = MagicMock()
        await async_setup_entry(hass, entry, add_entities)
        add_entities.assert_called_once()
        assert len(add_entities.call_args[0]) == 1
        assert add_entities.call_args.kwargs == {}
        assert len(add_entities.call_args[0][0]) == 2
        assert (
            add_entities.call_args[0][0][0].unique_id == f"{entry.entry_id}_remote_r1"
        )

        monkeypatch.setattr(
            remote_module.RemoteEntity, "async_added_to_hass", AsyncMock()
        )
        remote = _ready(add_entities.call_args[0][0][0], hass)
        await remote.async_added_to_hass()
        assert remote.extra_state_attributes["available_keys"] == [
            "POWER",
            "VOL_UP",
            "MUTE",
        ]
        assert remote.device_info["via_device_id"] == "gw_dev_1"
        assert "via_device" not in remote.device_info
        hub.gateway_device_id.assert_called_with("hub1")

        await remote.async_turn_off()
        assert remote.is_on is False
        await remote.async_send_command(["POWER"])
        client.async_send_ir_key.assert_not_awaited()
        await remote.async_turn_on()
        await remote.async_send_command([])
        client.async_send_ir_key.assert_not_awaited()
        await remote.async_send_command(["POWER", "VOL_UP"])
        client.async_send_ir_key.assert_awaited_with(
            agt="hub1",
            me="ir1",
            category="tv",
            brand="Brand",
            keys=["POWER", "VOL_UP"],
            ai="",
            idx="idx1",
        )

        no_idx, no_idx_client = self._remote(hass, idx=None)
        await no_idx.async_send_command(["POWER"])
        no_idx_client.async_send_ir_key.assert_awaited_with(
            agt="hub1",
            me="ir1",
            category="tv",
            brand="Brand",
            keys=["POWER"],
            ai="",
        )

        ac, ac_client = self._remote(hass, category="ac")
        await ac.async_send_command(
            ["cool"], power=1, mode=2, temp=24, wind=3, swing=1, keyDetail="x"
        )
        ac_client.async_ir_control.assert_awaited_once()
        assert ac_client.async_ir_control.await_args.args[0] == "ir1"
        assert ac_client.async_ir_control.await_args.args[1]["keyDetail"] == "x"

        ac_keys = ac._parse_ac_features(
            {"code_mode": "keys", "keys": ["power", 1, "", None]}
        )
        assert ac_keys == ["power", "1"]
        full_keys = ac._parse_ac_features(
            {
                "code_mode": "full",
                "ability": [
                    {"ability": "power", "values": [0, 1]},
                    {"ability": "mode", "values": ["auto", "cool", "heat", "eco"]},
                    {"ability": "temp", "values": ["18", "19", "bad", "30"]},
                    {"ability": "wind", "values": ["auto", "low", "high"]},
                    {"ability": "swing", "values": ["off", "on"]},
                    "bad-entry",
                ],
            }
        )
        assert "mode_cool" in full_keys
        attrs = ac.extra_state_attributes
        assert attrs["temperature_range"] == {"min": 18, "max": 30, "unit": "℃"}
        assert attrs["feature_completeness"]["has_mode_list"] is True
        assert ac._parse_ac_features({"ability": []}) == []
        assert ac._parse_ac_features({"keys": "bad"}) == []
        assert ac._parse_ac_features("bad") == []
        assert ac._parse_normal_features({"keys": 7}) == ["7"]
        tv_default, _ = self._remote(hass, category="tv")
        assert tv_default._parse_normal_features({"keys": object()}) == []

        client.get_ir_remote_feature_async.side_effect = LifeSmartAPIError(
            "feature failed"
        )
        fallback = LifeSmartRemoteEntity(
            entry,
            "remote2",
            {"category": "dvd", "hub_id": "hub1", "device_id": "ir2"},
        )
        monkeypatch.setattr(
            remote_module.RemoteEntity, "async_added_to_hass", AsyncMock()
        )
        await fallback.async_added_to_hass()
        assert fallback.extra_state_attributes["available_keys"] == []

        parser_client = SimpleNamespace(
            get_ir_remote_feature_async=AsyncMock(
                return_value={"code_mode": "full", "ability": []}
            ),
            async_send_ir_key=AsyncMock(return_value=0),
            async_ir_control=AsyncMock(return_value=0),
        )
        parser_entry = attach_hub(
            hass, create_mock_hub([], parser_client), entry_id="batch14_parser_entry"
        )
        parser_failure = LifeSmartRemoteEntity(
            parser_entry,
            "remote3",
            {"category": "ac", "hub_id": "hub1", "device_id": "ir3"},
        )
        monkeypatch.setattr(
            parser_failure,
            "_parse_ac_features",
            MagicMock(side_effect=RuntimeError("parser boom")),
        )
        with pytest.raises(RuntimeError, match="parser boom"):
            await parser_failure.async_added_to_hass()

        ac_client.async_ir_control.side_effect = RuntimeError("send failed")
        with pytest.raises(RuntimeError, match="send failed"):
            await ac.async_send_command(["power"])

    @pytest.mark.asyncio
    async def test_remote_advertised_keys_are_only_from_ir_feature_api(
        self, hass, monkeypatch
    ):
        import custom_components.lifesmart.remote as remote_module

        monkeypatch.setattr(
            remote_module.RemoteEntity, "async_added_to_hass", AsyncMock()
        )

        api_remote, api_client = self._remote(
            hass,
            client=SimpleNamespace(
                get_ir_remote_feature_async=AsyncMock(
                    return_value={"keys": ["A", "B"]}
                ),
                async_send_ir_key=AsyncMock(return_value=0),
                async_ir_control=AsyncMock(return_value=0),
            ),
        )
        await api_remote.async_added_to_hass()

        assert api_remote.extra_state_attributes["available_keys"] == ["A", "B"]
        api_client.get_ir_remote_feature_async.assert_awaited_once_with(
            category="tv", brand="Brand", idx="idx1"
        )

        empty_remote, _ = self._remote(
            hass,
            client=SimpleNamespace(
                get_ir_remote_feature_async=AsyncMock(return_value={}),
                async_send_ir_key=AsyncMock(return_value=0),
                async_ir_control=AsyncMock(return_value=0),
            ),
        )
        await empty_remote.async_added_to_hass()
        assert empty_remote.extra_state_attributes["available_keys"] == []


class TestBatch14RemoteOpenAPI:
    def _client(self):
        from custom_components.lifesmart.core.client.openapi_client import (
            LifeSmartOpenAPIClient,
        )

        return LifeSmartOpenAPIClient(
            hass=None,
            region="AUTO",
            appkey="appkey",
            apptoken="apptoken",
            usertoken="real-token",
            userid="real-user",
        )

    @pytest.mark.asyncio
    async def test_ir_catalogue_uses_fixed_identity_but_send_uses_real_user(
        self, monkeypatch
    ):
        client = self._client()
        bodies = []
        signatures = []

        monkeypatch.setattr("time.time", lambda: 1447641115)

        async def fake_post(url, data, headers):
            bodies.append((url, json.loads(data)))
            return json.dumps({"code": 0, "message": ["tv"]})

        def fake_signature(sdata):
            signatures.append(sdata)
            return "signed"

        monkeypatch.setattr(client, "_post_async", fake_post)
        monkeypatch.setattr(client, "_get_signature", fake_signature)

        assert await client.get_ir_categories_async() == ["tv"]
        assert bodies[-1][0].endswith("/irapi.GetCategory")
        assert bodies[-1][1]["system"]["userid"] == "10001"
        assert "userid:10001" in signatures[-1]
        assert "usertoken:10001" in signatures[-1]

        await client._async_send_ir_key(
            "hub1", "spot1", "tv", "tcl", '["POWER"]', idx="005.irxs"
        )
        assert bodies[-1][0].endswith("/irapi.SendKeys")
        assert bodies[-1][1]["system"]["userid"] == "real-user"
        assert "userid:real-user" in signatures[-1]
        assert "usertoken:real-token" in signatures[-1]

    @pytest.mark.asyncio
    async def test_send_codes_requires_documented_agt_and_never_uses_unknown(
        self, monkeypatch
    ):
        client = self._client()
        calls = []

        async def fake_call(method, params=None, api_path="/api"):
            calls.append((method, params, api_path))
            return {"code": 0, "message": "ok"}

        monkeypatch.setattr(client, "_async_call_api", fake_call)

        assert await client._async_send_ir_code("spot1", [0x01, 0x8B]) == -1
        assert calls == []

        assert (
            await client._async_send_ir_code(
                "spot1", {"agt": "hub1", "data": [0x01, 0x8B]}
            )
            == 0
        )
        assert calls[-1][0] == "SendCodes"
        assert calls[-1][1]["agt"] == "hub1"
        assert calls[-1][1]["me"] == "spot1"
        assert calls[-1][1]["agt"] != "unknown"
        assert json.loads(calls[-1][1]["keys"])[0]["param"] == {
            "data": "018B",
            "type": 1,
        }

    def test_ir_api_support_is_separate_from_device_specs_remote_io_config(self):
        from custom_components.lifesmart.core.config.device_specs import (
            DEVICE_SPECS_DATA,
        )
        from custom_components.lifesmart.core.client.openapi_client import (
            _IR_CATALOG_METHODS,
        )

        production_remote_io_configs = [
            spec.get("platforms", {}).get("remote", {}).get("io_configs")
            for spec in DEVICE_SPECS_DATA.values()
            if "remote" in spec.get("platforms", {})
        ]

        assert production_remote_io_configs in ([], [0])
        assert {
            "GetCategory",
            "GetBrands",
            "GetRemoteIdxs",
            "GetCodes",
            "GetACCodes",
        }.issubset(_IR_CATALOG_METHODS)
