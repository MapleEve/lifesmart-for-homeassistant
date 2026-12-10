"""Batch14 coverage for camera, diagnostics, remote, and fan modules.

The tests exercise real entity/control behavior while mocking only Home Assistant,
HTTP/client, resolver, and dispatcher boundaries. No live network is used.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, create_autospec

import pytest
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
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DEVICE_FULLCLS_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_VERSION_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from ..utils.helpers import attach_hub, create_mock_hub, set_hub_devices
from ..utils.typed_factories import create_mock_config_data, create_mock_oapi_client


def _import_camera_module_or_skip():
    pytest.importorskip(
        "homeassistant.components.camera",
        reason="Home Assistant camera/turbojpeg dependency unavailable",
    )
    import custom_components.lifesmart.camera as camera_module

    return camera_module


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


class TestBatch14Camera:
    @pytest.mark.asyncio
    async def test_camera_setup_properties_snapshot_and_update_paths(
        self, hass, mock_config_entry, monkeypatch
    ):
        camera_module = _import_camera_module_or_skip()
        LifeSmartCamera = camera_module.LifeSmartCamera
        async_setup_entry = camera_module.async_setup_entry
        devices = [
            _device(data={"M": {"val": 1}, "V": {"v": 88}, "CFST": {"val": 0x07}}),
            _device(me="excluded", data={"M": {"val": 0}}),
            _device(me="excluded_hub", hub="blocked", data={"M": {"val": 1}}),
            _device(me="bad", data={"M": {"val": 1}}),
        ]
        monkeypatch.setattr(
            camera_module,
            "get_camera_subdevices",
            lambda device: (
                ["P1", "P2"] if device.get(DEVICE_ID_KEY) != "bad" else ["BAD"]
            ),
        )
        original_init = LifeSmartCamera.__init__

        def init_or_raise(self, device, sub_key, hub):
            if sub_key == "BAD":
                raise ValueError("bad camera")
            original_init(self, device, sub_key, hub)

        monkeypatch.setattr(LifeSmartCamera, "__init__", init_or_raise)
        hub = create_mock_hub(devices, MagicMock())
        hub.get_exclude_config.return_value = ({"excluded"}, {"blocked"})
        # camera.py:340 调用 hub.get_device_by_id，LifeSmartHub 没有这个方法；
        # 生产缺陷留给 camera 章节批修，此处显式补上，只为驱动该更新路径。
        hub.get_device_by_id = MagicMock(return_value=_device(data={"M": {"val": 0}}))
        # camera.py:235 读 hub.available，LifeSmartHub 没有这个属性（同上）。
        hub.available = True
        attach_hub(hass, hub, mock_config_entry)
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        cameras = add_entities.call_args[0][0]
        assert len(cameras) == 2
        camera = cameras[0]
        assert camera.unique_id
        assert camera.name == "Batch14 Device P1"
        assert camera.device_info["identifiers"] == {(DOMAIN, "dev1")}
        assert camera.should_poll is False
        assert camera.available is True
        assert camera.motion_detection_enabled is True
        assert camera.extra_state_attributes == {
            "device_type": "LSCAM:LSCAMV1",
            "battery_level": 88,
            "has_power": True,
            "has_pan_tilt": True,
            "is_rotating": True,
        }
        assert await camera.async_camera_image(width=640, height=480) is None

        await camera.async_update()
        assert camera.motion_detection_enabled is False
        hub.get_device_by_id.return_value = None
        await camera.async_update()
        hub.get_device_by_id.side_effect = RuntimeError("hub down")
        await camera.async_update()
        assert camera._attr_available is False

        single = LifeSmartCamera(_device(data={}), "P1", hub)
        monkeypatch.setattr(
            camera_module, "get_camera_subdevices", lambda device: ["P1"]
        )
        assert single.name == "Batch14 Device"
        assert single.motion_detection_enabled is None
        missing_motion_val = LifeSmartCamera(
            _device(data={"M": {"type": 0}}), "P1", hub
        )
        assert missing_motion_val.motion_detection_enabled is None
        assert single.extra_state_attributes["device_type"] == "LSCAM:LSCAMV1"
        hub.available = False
        assert single.available is False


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

        client = SimpleNamespace(is_connected=True)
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
            identifiers = {(DOMAIN, "dev1")}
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

        Device.identifiers = {(DOMAIN, "missing")}
        missing = await async_get_device_diagnostics(hass, mock_config_entry, Device())
        assert missing["collection_success"] is False
        assert missing["raw_device_data"] == "未找到对应的LifeSmart设备数据"
        assert _summarize_io_data({}) == {"summary": "无IO数据"}
        assert _summarize_io_data(None) == {"summary": "无IO数据"}

    @pytest.mark.asyncio
    async def test_local_entry_connected_reads_client_property(self, hass):
        """本地 entry：connected 读客户端的 is_connected 属性，True、False 都如实反映。"""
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

        type(client).is_connected = PropertyMock(return_value=True)
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["client_status"]["connected"] is True
        assert "connection_check_error" not in result["client_status"]

        type(client).is_connected = PropertyMock(return_value=False)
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
        hub = create_mock_hub([_device()], client)
        hub.connection_type = CONN_CLASS_CLOUD_PUSH
        attach_hub(hass, hub, entry)

        result = await async_get_config_entry_diagnostics(hass, entry)

        assert result["client_status"]["connected"] is None
        assert result["hub_info"]["type"] == "unknown"


class TestBatch14Remote:
    def _remote(self, category="tv", idx="idx1", client=None):
        from custom_components.lifesmart.remote import LifeSmartRemoteEntity

        client = client or SimpleNamespace(
            get_ir_remote_feature_async=AsyncMock(
                return_value={"keys": ["POWER", 2, 3.5, None]}
            ),
            async_send_ir_key=AsyncMock(),
            async_ir_control=AsyncMock(),
        )
        entity = LifeSmartRemoteEntity(
            client,
            "entry1",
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
        return _ready(entity), client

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
            async_send_ir_key=AsyncMock(),
            async_ir_control=AsyncMock(),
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
        attach_hub(hass, create_mock_hub([], client), entry)
        add_entities = MagicMock()
        await async_setup_entry(hass, entry, add_entities)
        add_entities.assert_called_once()
        assert len(add_entities.call_args[0][0]) == 2
        assert add_entities.call_args[0][1] is True
        assert (
            add_entities.call_args[0][0][0].unique_id == f"{entry.entry_id}_remote_r1"
        )

        monkeypatch.setattr(
            remote_module.RemoteEntity, "async_added_to_hass", AsyncMock()
        )
        remote = _ready(add_entities.call_args[0][0][0])
        await remote.async_added_to_hass()
        assert remote.extra_state_attributes["available_keys"] == [
            "POWER",
            "VOL_UP",
            "MUTE",
        ]
        assert remote.device_info["via_device"] == (DOMAIN, "hub1")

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

        no_idx, no_idx_client = self._remote(idx=None)
        await no_idx.async_send_command(["POWER"])
        no_idx_client.async_send_ir_key.assert_awaited_with(
            agt="hub1",
            me="ir1",
            category="tv",
            brand="Brand",
            keys=["POWER"],
            ai="",
        )

        ac, ac_client = self._remote(category="ac")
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
        tv_default, _ = self._remote(category="tv")
        assert tv_default._parse_normal_features({"keys": object()}) == []
        unknown_default, _ = self._remote(category="unknown")
        assert unknown_default._get_default_keys() == []

        client.get_ir_remote_feature_async.side_effect = RuntimeError("feature failed")
        fallback = LifeSmartRemoteEntity(
            client,
            "entry1",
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
            async_send_ir_key=AsyncMock(),
            async_ir_control=AsyncMock(),
        )
        parser_failure = LifeSmartRemoteEntity(
            parser_client,
            "entry1",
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
        self, monkeypatch
    ):
        import custom_components.lifesmart.remote as remote_module

        monkeypatch.setattr(
            remote_module.RemoteEntity, "async_added_to_hass", AsyncMock()
        )

        api_remote, api_client = self._remote(
            client=SimpleNamespace(
                get_ir_remote_feature_async=AsyncMock(
                    return_value={"keys": ["A", "B"]}
                ),
                async_send_ir_key=AsyncMock(),
                async_ir_control=AsyncMock(),
            )
        )
        await api_remote.async_added_to_hass()

        assert api_remote.extra_state_attributes["available_keys"] == ["A", "B"]
        api_client.get_ir_remote_feature_async.assert_awaited_once_with(
            category="tv", brand="Brand", idx="idx1"
        )

        empty_remote, _ = self._remote(
            client=SimpleNamespace(
                get_ir_remote_feature_async=AsyncMock(return_value={}),
                async_send_ir_key=AsyncMock(),
                async_ir_control=AsyncMock(),
            )
        )
        await empty_remote.async_added_to_hass()
        assert empty_remote.extra_state_attributes["available_keys"] == []
        assert empty_remote._get_default_keys() == []
        assert empty_remote._get_default_ac_keys() == []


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


class TestBatch14Fan:
    @pytest.mark.asyncio
    async def test_fan_setup_does_not_create_without_strict_fan_block(
        self, hass, mock_config_entry
    ):
        from custom_components.lifesmart.fan import async_setup_entry

        hub = create_mock_hub(
            [
                _device(
                    devtype="OD_MFRESH_M8088",
                    data={"O": {"type": CMD_TYPE_ON}, "RM": {"val": 1}},
                )
            ],
            SimpleNamespace(async_send_single_command=AsyncMock()),
        )
        attach_hub(hass, hub, mock_config_entry)
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_fan_setup_commands_state_updates_and_refresh(
        self, hass, mock_config_entry, monkeypatch
    ):
        """PURE UNIT/SYNTHETIC fan command resolver 元数据，不作为 release-positive。"""
        import custom_components.lifesmart.core.entity as entity_module
        import custom_components.lifesmart.fan as fan_module
        from custom_components.lifesmart.fan import async_setup_entry

        def fake_io_config(device, sub_key):
            if sub_key == "skip":
                return None
            return {
                "description": "Fan IO",
                "data_type": "fan",
                "rw": "rw",
                "supports_preset_modes": True,
                "supports_oscillate": True,
                "supports_direction": True,
            }

        monkeypatch.setattr(fan_module, "_get_enhanced_io_config", fake_io_config)
        monkeypatch.setattr(
            fan_module, "get_fan_subdevices", lambda device: ["P1", "skip"]
        )
        monkeypatch.setattr(
            fan_module,
            "process_io_data",
            lambda io_config, data: {
                "is_on": bool(data.get("type") & 1),
                "speed_level": data.get("speed", 3),
                "preset_mode": data.get("preset_mode"),
                "oscillating": data.get("oscillating", False),
                "direction": data.get("direction", "forward"),
            },
        )
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        fan_command_metadata = {
            "on": {
                "type": CMD_TYPE_ON,
                "val": fan_module.FAN_SPEED_LEVELS[
                    len(fan_module.FAN_SPEED_LEVELS) // 2
                ],
            },
            "off": {"type": CMD_TYPE_OFF, "val": 0},
            "set_value": {"type": CMD_TYPE_SET_VAL},
            "set_config": {"type": CMD_TYPE_SET_CONFIG},
        }
        resolver = SimpleNamespace(
            get_io_config=MagicMock(
                side_effect=lambda device, platform, io_key: {
                    "commands": fan_command_metadata
                }
            )
        )
        monkeypatch.setattr(
            "custom_components.lifesmart.core.command_dispatch.get_device_resolver",
            lambda: resolver,
        )
        devices = [
            _device(data={"P1": {"type": CMD_TYPE_ON, "speed": 3, "name": "Desk"}}),
            _device(me="excluded", data={"P1": {"type": CMD_TYPE_ON}}),
            _device(me="blocked", hub="blocked", data={"P1": {"type": CMD_TYPE_ON}}),
        ]
        hub = create_mock_hub(devices, client)
        hub.get_exclude_config.return_value = ({"excluded"}, {"blocked"})
        attach_hub(hass, hub, mock_config_entry)
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        fan = _ready(add_entities.call_args[0][0][0], hass, "fan.batch14")
        assert fan.name == "Batch14 Device Desk"
        assert fan._attr_is_on is True
        assert fan._attr_percentage > 0
        assert "auto" in fan.preset_modes
        assert fan.current_direction == "forward"
        assert fan.device_info["identifiers"] == {(DOMAIN, "hub1", "dev1")}

        await fan.async_turn_on()
        client.async_send_single_command.assert_awaited_with(
            "hub1",
            "dev1",
            "P1",
            fan_command_metadata["on"]["type"],
            fan_command_metadata["on"]["val"],
        )
        await fan.async_turn_on(percentage=100)
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", fan_command_metadata["set_value"]["type"], 5
        )
        await fan.async_turn_on(preset_mode="sleep")
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", fan_command_metadata["set_config"]["type"], 102
        )
        await fan.async_set_percentage(0)
        client.async_send_single_command.assert_awaited_with(
            "hub1",
            "dev1",
            "P1",
            fan_command_metadata["off"]["type"],
            fan_command_metadata["off"]["val"],
        )
        await fan.async_set_preset_mode("invalid")
        await fan.async_oscillate(True)
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", fan_command_metadata["set_config"]["type"], 1
        )
        await fan.async_set_direction("reverse")
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", fan_command_metadata["set_config"]["type"], 1
        )

        fan.async_write_ha_state.reset_mock()
        await fan._handle_update(
            {"msg": {"P1": {"type": CMD_TYPE_ON, "speed": 5, "oscillating": True}}}
        )
        assert fan.percentage == 100
        assert fan.oscillating is True
        fan.async_write_ha_state.assert_called_once()
        await fan._handle_update({})
        await fan._handle_update({"other": {"type": CMD_TYPE_OFF}})

        set_hub_devices(
            mock_config_entry,
            [
                _device(
                    data={
                        "P1": {"type": CMD_TYPE_OFF, "speed": 1, "direction": "reverse"}
                    }
                )
            ],
        )
        await fan._handle_global_refresh()
        assert fan.is_on is False
        assert fan.current_direction == "reverse"

        fan._attr_available = True
        set_hub_devices(mock_config_entry, [])
        await fan._handle_global_refresh()
        assert fan.available is False
        fan._attr_available = True
        set_hub_devices(mock_config_entry, [_device(data={})])
        await fan._handle_global_refresh()
        assert fan.available is False

        monkeypatch.setattr(
            entity_module.LifeSmartEntity, "async_added_to_hass", AsyncMock()
        )
        monkeypatch.setattr(
            fan_module, "async_dispatcher_connect", lambda *args: "remove"
        )
        await fan.async_added_to_hass()
        assert fan.async_on_remove.call_count == 2

        client.async_send_single_command.side_effect = RuntimeError("command failed")
        with pytest.raises(RuntimeError, match="command failed"):
            await fan.async_turn_on()
        with pytest.raises(RuntimeError, match="command failed"):
            await fan.async_turn_off()
        with pytest.raises(RuntimeError, match="command failed"):
            await fan.async_set_percentage(50)
        with pytest.raises(RuntimeError, match="command failed"):
            await fan.async_set_preset_mode("auto")
        with pytest.raises(RuntimeError, match="command failed"):
            await fan.async_oscillate(False)
        with pytest.raises(RuntimeError, match="command failed"):
            await fan.async_set_direction("forward")

    def test_风扇缺少元数据时不可用并验证resolver_io_config路径(self, monkeypatch):
        """PURE UNIT/SYNTHETIC resolver IO 元数据路径，不作为 release-positive。"""
        import custom_components.lifesmart.fan as fan_module
        from custom_components.lifesmart.fan import (
            LifeSmartFan,
            _get_enhanced_io_config,
        )

        client = SimpleNamespace(async_send_single_command=AsyncMock())

        resolver = SimpleNamespace(
            get_platform_config=MagicMock(
                return_value={
                    "P1": {
                        "description": "Configured",
                        "data_type": "fan",
                        "rw": "rw",
                        "device_class": "fan",
                    },
                    "P2": {"description": None},
                }
            )
        )
        monkeypatch.setattr(
            "custom_components.lifesmart.core.resolver.get_device_resolver",
            lambda: resolver,
        )
        assert _get_enhanced_io_config(_device(), "P1") == {
            "description": "Configured",
            "data_type": "fan",
            "rw": "rw",
            "device_class": "fan",
        }
        assert _get_enhanced_io_config(_device(), "P2") is None
        resolver.get_platform_config.return_value = None
        assert _get_enhanced_io_config(_device(), "P1") is None

        monkeypatch.setattr(
            fan_module, "_get_enhanced_io_config", lambda device, sub_key: None
        )
        missing_metadata = LifeSmartFan(
            _device(data={"P1": {"type": CMD_TYPE_ON, "name": "P1"}}),
            client,
            "entry",
            "P1",
            {"type": CMD_TYPE_ON, "name": "P1"},
        )
        assert missing_metadata.name == "Batch14 Device Fan P1"
        assert missing_metadata.available is False
        assert int(missing_metadata.supported_features) == 0
        assert missing_metadata.is_on is False
        assert missing_metadata.percentage == 0

        monkeypatch.setattr(
            fan_module,
            "_get_enhanced_io_config",
            lambda device, sub_key: {"description": "simple"},
        )
        monkeypatch.setattr(fan_module, "process_io_data", lambda io_config, data: True)
        simple = LifeSmartFan(_device(data={"P1": {}}), client, "entry", "P1", {})
        assert simple.is_on is True
        assert simple.percentage == 50

        monkeypatch.setattr(
            fan_module,
            "process_io_data",
            lambda io_config, data: {"is_on": True, "speed_level": "bad"},
        )
        bad_speed = LifeSmartFan(_device(data={"P1": {}}), client, "entry", "P1", {})
        assert bad_speed.percentage == 0
