"""Batch11 remaining platform entity runtime/property coverage.

These tests exercise entity internals, command dispatch, state updates, and strict
unsupported paths without real Home Assistant live runtime or network calls.
"""

import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.button import ButtonDeviceClass
from homeassistant.components.fan import FanEntityFeature
from homeassistant.components.lock import LockEntityFeature
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_PRESS,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from ..utils.helpers import attach_hub, create_mock_hub, set_hub_devices
from ..utils.typed_factories import create_gen2_devices, create_virtual_test_devices


def _device(devtype="BATCH11_DEV", me="dev1", data=None, name="Batch11 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


def _entity_ready(entity, hass=None, entity_id="test.batch11"):
    if hass is not None:
        entity.hass = hass
    entity.entity_id = entity_id
    entity.async_write_ha_state = MagicMock()
    return entity


class TestBatch11SensorRuntime:
    @pytest.mark.asyncio
    async def test_sensor_properties_attributes_update_refresh_and_strict_missing_config(
        self, hass
    ):
        from custom_components.lifesmart.sensor import (
            LifeSmartSensor,
            build_sensor_description,
        )

        io_config = {
            "device_class": "temperature",
            "state_class": "measurement",
            "unit_of_measurement": "°C",
            "conversion": "val_div_10",
            "processor_type": "val_div_10",
        }
        device = _device(data={"P1": {"val": 215, "name": "Temp"}})
        hub = create_mock_hub([device], MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry")
        sensor = _entity_ready(
            LifeSmartSensor(
                entry, device, "BATCH11_DEV", build_sensor_description("P1", io_config)
            ),
            hass,
            "sensor.batch11",
        )

        assert sensor.name == "Temp"
        assert sensor.device_class == SensorDeviceClass.TEMPERATURE
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor.native_unit_of_measurement == "°C"
        assert sensor.native_value == 21.5
        assert sensor.extra_state_attributes is None

        # 推送载荷是扁平的 IO 字典：有效值更新并恢复可用，无效值与嵌套 msg 变为未知。
        sensor._attr_available = False
        sensor.async_write_ha_state.reset_mock()
        sensor._handle_push("P1", {"val": 223})
        assert sensor.native_value == 22.3
        assert sensor.available is True
        sensor.async_write_ha_state.assert_called_once()

        sensor._handle_push("P1", {"val": "not-a-number"})
        assert sensor.native_value is None
        sensor._handle_push("P1", {"msg": {"P1": {"val": 223}}})
        assert sensor.native_value is None

        # 全局刷新从 hub 当前设备表（hub.get_devices()）取值，而不是装载时的列表。
        hub.get_devices.return_value = [
            _device(data={"P1": {"val": 199, "name": "Temp"}})
        ]
        sensor.async_write_ha_state.reset_mock()
        sensor._handle_refresh()
        assert sensor.native_value == 19.9
        sensor.async_write_ha_state.assert_called_once()

        # 描述构造严格校验：缺处理器或枚举值非法都抛 ValueError。
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_sensor_description("BAD", {"device_class": "temperature"})
        with pytest.raises(ValueError, match="bogus"):
            build_sensor_description(
                "BAD", {"processor_type": "val_div_10", "device_class": "bogus"}
            )
        with pytest.raises(ValueError, match="bogus"):
            build_sensor_description(
                "BAD", {"processor_type": "val_div_10", "state_class": "bogus"}
            )

    @pytest.mark.asyncio
    async def test_sensor_global_refresh_marks_missing_device_and_subdevice_unavailable(
        self, hass
    ):
        from custom_components.lifesmart.sensor import (
            LifeSmartSensor,
            build_sensor_description,
        )

        io_config = {"processor_type": "friendly_value"}
        device = _device(data={"P1": {"v": 1}})
        hub = create_mock_hub([device], MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry")
        sensor = _entity_ready(
            LifeSmartSensor(
                entry, device, "BATCH11_DEV", build_sensor_description("P1", io_config)
            ),
            hass,
        )
        assert sensor.available is True
        assert sensor.native_value == 1

        # 设备不在设备表中：不可用。
        hub.get_devices.return_value = []
        sensor._handle_refresh()
        assert sensor.available is False

        # 设备在但缺少该 IO：保持可用，值为未知。
        hub.get_devices.return_value = [_device(data={})]
        sensor._handle_refresh()
        assert sensor.available is True
        assert sensor.native_value is None


class TestBatch11BinarySensorRuntime:
    @pytest.mark.asyncio
    async def test_binary_sensor_bitmask_momentary_attributes_updates_and_strict_errors(
        self, hass
    ):
        from custom_components.lifesmart.binary_sensor import (
            LifeSmartBinarySensor,
            build_binary_sensor_description,
        )

        lock = create_gen2_devices(["SL_LK_LS"])[0]
        hub = create_mock_hub([lock], MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry")
        _, config = hub.resolved_devices[0]
        description = build_binary_sensor_description(
            "ALM", config.platforms["binary_sensor"]["ALM"]
        )
        assert description.attribute_generator == "raw_value_attributes"
        assert description.device_class == BinarySensorDeviceClass.PROBLEM

        binary = _entity_ready(
            LifeSmartBinarySensor(entry, lock, config.model, description),
            hass,
            "binary_sensor.batch11",
        )
        legacy_keys = {"agt", "me", "devtype"}
        assert binary.is_on is True
        assert binary.device_class == BinarySensorDeviceClass.PROBLEM
        assert binary.extra_state_attributes["val"] == 2
        assert not legacy_keys & set(binary.extra_state_attributes)

        # 扁平推送：值与原始 val 属性同步更新。
        binary.async_write_ha_state.reset_mock()
        binary._handle_push("ALM", {"val": 0})
        assert binary.is_on is False
        assert binary.extra_state_attributes["val"] == 0
        binary.async_write_ha_state.assert_called_once()

        # 推送为 None：值未知，不带属性，不报错。
        binary._handle_push("ALM", None)
        assert binary.is_on is None
        assert binary.extra_state_attributes is None

        # 全局刷新：设备不在设备表中不可用；设备在但缺少该 IO 时可用且值未知。
        hub.get_devices.return_value = []
        binary._handle_refresh()
        assert binary.available is False

        without_io = copy.deepcopy(lock)
        del without_io[DEVICE_DATA_KEY]["ALM"]
        hub.get_devices.return_value = [without_io]
        binary._handle_refresh()
        assert binary.available is True
        assert binary.is_on is None
        assert binary.extra_state_attributes is None

        # 描述构造严格校验：缺处理器或枚举值非法都抛 ValueError。
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_binary_sensor_description("BAD", {"device_class": "motion"})
        with pytest.raises(ValueError, match="bogus"):
            build_binary_sensor_description(
                "BAD", {"processor_type": "motion_sensor", "device_class": "bogus"}
            )


class TestBatch11ButtonFanLockRuntime:
    @pytest.mark.asyncio
    async def test_button_properties_command_and_update_paths(self, monkeypatch, hass):
        import custom_components.lifesmart.button as button_module
        from custom_components.lifesmart.button import LifeSmartButton

        identify_supported = hasattr(ButtonDeviceClass, "IDENTIFY")
        raw_device_class = "identify" if identify_supported else "update"
        expected_device_class = ButtonDeviceClass(raw_device_class)
        send_mock = AsyncMock(side_effect=[0, RuntimeError("boom")])
        monkeypatch.setattr(button_module, "async_send_io_command", send_mock)
        client = SimpleNamespace(async_send_single_command=AsyncMock())
        button = _entity_ready(
            LifeSmartButton(
                _device(
                    data={"P1": {"name": "Identify", "device_class": raw_device_class}}
                ),
                client,
                "entry",
                "P1",
                {"name": "Identify", "device_class": raw_device_class},
                {"device_class": raw_device_class},
            ),
            hass,
            "button.batch11",
        )
        assert button.name == "Batch11 Device Identify"
        assert button.device_class == expected_device_class
        assert button.available is True
        assert button.device_info["manufacturer"]

        await button.async_press()
        send_mock.assert_awaited_once_with(
            client,
            button._raw_device,
            "button",
            "P1",
            "press",
        )
        with pytest.raises(RuntimeError, match="boom"):
            await button.async_press()
        button.async_write_ha_state.reset_mock()
        button._handle_coordinator_update()
        button.async_write_ha_state.assert_called_once()

        with pytest.raises(ValueError):
            LifeSmartButton(
                _device(data={"P2": {"device_class": "not-real"}}),
                SimpleNamespace(async_send_single_command=AsyncMock()),
                "entry",
                "P2",
                {"device_class": "not-real"},
                {"device_class": "not-real"},
            )

        runtime_only = LifeSmartButton(
            _device(data={"P3": {"device_class": raw_device_class}}),
            SimpleNamespace(async_send_single_command=AsyncMock()),
            "entry",
            "P3",
            {"device_class": raw_device_class},
            {},
        )
        assert runtime_only.device_class is None

    @pytest.mark.asyncio
    async def test_fan_features_commands_updates_and_refresh(self, monkeypatch, hass):
        import custom_components.lifesmart.fan as fan_module
        from custom_components.lifesmart.fan import LifeSmartFan

        cfg = {
            "description": "Fan",
            "supports_preset_modes": True,
            "supports_oscillate": True,
            "supports_direction": True,
        }
        processed = {
            "is_on": True,
            "speed_level": fan_module.FAN_SPEED_LEVELS[1],
            "preset_mode": "auto",
            "oscillating": True,
            "direction": "reverse",
        }
        monkeypatch.setattr(
            fan_module, "_get_enhanced_io_config", lambda device, sub_key: cfg
        )

        def fake_fan_process(io_config, data):
            result = processed.copy()
            if data.get("val") == 0:
                result["is_on"] = False
                result["speed_level"] = None
            return result

        monkeypatch.setattr(fan_module, "process_io_data", fake_fan_process)
        send_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(fan_module, "async_send_io_command_with_value", send_mock)
        client = SimpleNamespace(async_send_single_command=AsyncMock())
        fan = _entity_ready(
            LifeSmartFan(
                _device(data={"P1": {"val": 1}}, name="Fan Device"),
                client,
                "entry",
                "P1",
                {"val": 1},
            ),
            hass,
            "fan.batch11",
        )

        assert fan.supported_features & FanEntityFeature.PRESET_MODE
        assert fan.supported_features & FanEntityFeature.OSCILLATE
        assert fan.supported_features & FanEntityFeature.DIRECTION
        assert fan.is_on is True
        assert fan.percentage > 0
        assert fan.preset_mode == "auto"
        assert fan.oscillating is True
        assert fan.current_direction == "reverse"

        await fan.async_turn_on()
        send_mock.assert_awaited_with(
            client,
            fan._raw_device,
            "fan",
            "P1",
            "on",
            fan_module.FAN_SPEED_LEVELS[len(fan_module.FAN_SPEED_LEVELS) // 2],
        )
        await fan.async_set_percentage(0)
        send_mock.assert_awaited_with(client, fan._raw_device, "fan", "P1", "off", 0)
        await fan.async_set_percentage(100)
        send_mock.assert_awaited_with(
            client,
            fan._raw_device,
            "fan",
            "P1",
            "set_value",
            fan_module.FAN_SPEED_LEVELS[-1],
        )
        await fan.async_set_preset_mode("sleep")
        send_mock.assert_awaited_with(
            client, fan._raw_device, "fan", "P1", "set_config", 102
        )
        await fan.async_oscillate(False)
        send_mock.assert_awaited_with(
            client, fan._raw_device, "fan", "P1", "set_config", 0
        )
        await fan.async_set_direction("reverse")
        send_mock.assert_awaited_with(
            client, fan._raw_device, "fan", "P1", "set_config", 1
        )

        fan.async_write_ha_state.reset_mock()
        await fan._handle_update({"msg": {"P1": {"val": 2}}})
        assert fan.async_write_ha_state.call_count in {0, 1}

        attach_hub(
            hass,
            create_mock_hub([_device(data={"P1": {"val": 0}})], MagicMock()),
            entry_id="entry",
        )
        await fan._handle_global_refresh()
        assert fan._attr_is_on is False
        assert fan.percentage == 0

    @pytest.mark.asyncio
    async def test_lock_commands_attributes_update_and_setup_item_resolution(
        self, monkeypatch, hass
    ):
        import custom_components.lifesmart.lock as lock_module
        from custom_components.lifesmart.core.command_dispatch import get_io_command
        from custom_components.lifesmart.lock import LifeSmartLock, _get_lock_items

        client = SimpleNamespace(async_send_single_command=AsyncMock())
        hub = create_mock_hub([], client)
        device = _device(
            "SL_LK_LS",
            data={"EVTLO": {"val": 1}, "BAT": {"val": 88}, "UMD": {"val": 2}},
        )
        lock = _entity_ready(
            LifeSmartLock(
                device,
                "EVTLO",
                {"name": "Front", "processor_type": "type_bit_0_switch"},
                hub,
            ),
            hass,
            "lock.batch11",
        )
        assert lock.name == "Batch11 Device Front"
        assert lock.unique_id
        assert lock.available is True
        assert not (lock.supported_features & LockEntityFeature.OPEN)
        assert lock.device_info["manufacturer"]

        monkeypatch.setattr(
            lock_module,
            "get_io_command",
            MagicMock(
                side_effect=HomeAssistantError(
                    "No lock.EVTLO.open command metadata found for device dev1"
                )
            ),
        )
        assert lock._has_lock_command("open") is False
        monkeypatch.setattr(
            lock_module,
            "get_io_command",
            MagicMock(
                side_effect=HomeAssistantError(
                    "Invalid lock.EVTLO.open command metadata for device dev1"
                )
            ),
        )
        with pytest.raises(
            HomeAssistantError, match="Invalid lock.EVTLO.open command metadata"
        ):
            lock._has_lock_command("open")
        monkeypatch.setattr(lock_module, "get_io_command", get_io_command)

        with pytest.raises(
            HomeAssistantError, match="No lock.EVTLO.lock command metadata"
        ):
            await lock.async_lock()
        with pytest.raises(
            HomeAssistantError, match="No lock.EVTLO.unlock command metadata"
        ):
            await lock.async_unlock()
        await lock.async_open()
        assert [c for c in hub.mock_calls if c != call.get_client()] == []
        client.async_send_single_command.assert_not_awaited()

        def fake_process(config, data):
            if config.get("processor_type") == "direct_value":
                return data.get("val")
            return {
                "is_locked": False,
                "is_jammed": True,
                "unlock_method": 1,
                "battery_level": 77,
            }

        monkeypatch.setattr(lock_module, "process_io_data", fake_process)
        lock.async_write_ha_state.reset_mock()
        lock._handle_coordinator_update()
        assert lock.is_locked is False
        assert lock.is_jammed is True
        attrs = lock.extra_state_attributes
        assert attrs["battery_level"] == 88
        assert attrs["unlock_method"] != "Unknown"
        lock.async_write_ha_state.assert_called_once()

        platform_config = {
            "EVTLO": {"description": "lock", "data_type": "event", "enabled": True},
            "DISABLED": {"description": "off", "data_type": "event", "enabled": False},
        }
        monkeypatch.setattr(
            lock_module,
            "get_device_resolver",
            lambda: SimpleNamespace(
                get_platform_config=MagicMock(return_value=platform_config)
            ),
        )
        items = _get_lock_items(device, {"lock": ["EVTLO", "MISSING"]})
        assert items == [
            ("EVTLO", {"description": "lock", "data_type": "event", "enabled": True})
        ]
        assert _get_lock_items(device, {}) == []

        monkeypatch.setattr(
            lock_module,
            "get_device_resolver",
            lambda: SimpleNamespace(
                get_platform_config=MagicMock(side_effect=RuntimeError("resolver boom"))
            ),
        )
        with pytest.raises(RuntimeError, match="resolver boom"):
            _get_lock_items(device, {"lock": ["EVTLO"]})

    @pytest.mark.asyncio
    async def test_non_light_write_command_failures_propagate_for_siren_number_remote_lock(
        self, hass
    ):
        from custom_components.lifesmart.core.resolver import get_device_resolver
        from custom_components.lifesmart.lock import LifeSmartLock
        from custom_components.lifesmart.number import LifeSmartNumber
        from custom_components.lifesmart.remote import LifeSmartRemoteEntity
        from custom_components.lifesmart.siren import LifeSmartSiren

        resolver = get_device_resolver()

        siren_client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=1)
        )
        siren = _entity_ready(
            LifeSmartSiren(
                _device(
                    "SL_DF_SR", data={"P1": {"type": 1, "val": 2}}, name="Real Siren"
                ),
                siren_client,
                "entry",
                "P1",
                {"type": 1, "val": 2},
            ),
            hass,
            "siren.batch11_fail",
        )
        with pytest.raises(HomeAssistantError, match="result=1"):
            await siren.async_turn_off()
        assert siren.is_on is True
        siren.async_write_ha_state.assert_not_called()

        number_device = _device("SL_SC_CN", data={"P2": {"val": 5}}, name="Real Noise")
        number_cfg = resolver.get_io_config(number_device, "number", "P2")
        number_client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=1)
        )
        number = LifeSmartNumber(
            number_device, "P2", number_cfg, number_client, "entry"
        )
        with pytest.raises(HomeAssistantError, match="result=1"):
            await number.async_set_native_value(12)

        remote_client = SimpleNamespace(
            async_send_ir_key=AsyncMock(side_effect=RuntimeError("ir failed")),
            async_ir_control=AsyncMock(),
        )
        remote = _entity_ready(
            LifeSmartRemoteEntity(
                remote_client,
                "entry",
                "tv_fail",
                {
                    "hub_id": "hub1",
                    "device_id": "ir1",
                    "category": "tv",
                    "brand": "sony",
                },
            ),
            hass,
            "remote.batch11_fail",
        )
        with pytest.raises(RuntimeError, match="ir failed"):
            await remote.async_send_command(["POWER"])

        lock_client = SimpleNamespace(async_send_single_command=AsyncMock())
        lock_hub = create_mock_hub([], lock_client)
        lock = _entity_ready(
            LifeSmartLock(
                _device(
                    "SL_LK_LS", data={"EVTLO": {"type": 1, "val": 1}}, name="Real Lock"
                ),
                "EVTLO",
                resolver.get_io_config(_device("SL_LK_LS"), "lock", "EVTLO"),
                lock_hub,
            ),
            hass,
            "lock.batch11_fail",
        )
        with pytest.raises(
            HomeAssistantError, match="No lock.EVTLO.lock command metadata"
        ):
            await lock.async_lock()
        lock_client.async_send_single_command.assert_not_awaited()
        assert [c for c in lock_hub.mock_calls if c != call.get_client()] == []


class TestBatch11RemoteSceneRuntime:
    @pytest.mark.asyncio
    async def test_remote_setup_features_attributes_and_command_dispatch(
        self, hass, mock_config_entry
    ):
        from custom_components.lifesmart.remote import (
            LifeSmartRemoteEntity,
            async_setup_entry,
        )

        client = SimpleNamespace(
            get_ir_remote_feature_async=AsyncMock(
                side_effect=[
                    {"keys": "POWER,VOL_UP"},
                    {"code_mode": "keys", "keys": ["power", "temp_up"]},
                ]
            ),
            async_send_ir_key=AsyncMock(),
            async_ir_control=AsyncMock(),
        )
        remote = _entity_ready(
            LifeSmartRemoteEntity(
                client,
                "entry",
                "tv1",
                {
                    "name": "TV Remote",
                    "hub_id": "hub1",
                    "device_id": "ir1",
                    "category": "tv",
                    "brand": "sony",
                    "idx": "idx1",
                },
            ),
            hass,
            "remote.batch11",
        )
        await remote.async_added_to_hass()
        assert remote.is_on is True
        assert remote.extra_state_attributes["available_keys"] == ["POWER", "VOL_UP"]
        assert remote.device_info["model"] == "sony tv Remote"

        await remote.async_send_command(["POWER"])
        client.async_send_ir_key.assert_awaited_once_with(
            agt="hub1",
            me="ir1",
            category="tv",
            brand="sony",
            keys=["POWER"],
            ai="",
            idx="idx1",
        )
        await remote.async_turn_off()
        await remote.async_send_command(["VOL_UP"])
        assert client.async_send_ir_key.await_count == 1
        await remote.async_turn_on()
        await remote.async_send_command([])
        assert client.async_send_ir_key.await_count == 1

        ac = _entity_ready(
            LifeSmartRemoteEntity(
                client,
                "entry",
                "ac1",
                {
                    "hub_id": "hub1",
                    "device_id": "acdev",
                    "category": "ac",
                    "brand": "gree",
                    "idx": "idx2",
                },
            ),
            hass,
            "remote.batch11_ac",
        )
        await ac.async_added_to_hass()
        assert "power" in ac.extra_state_attributes["available_keys"]
        assert "feature_completeness" not in remote.extra_state_attributes
        await ac.async_send_command(["power"], temp=26, mode=2, keyDetail={"raw": 1})
        client.async_ir_control.assert_awaited_once()
        assert client.async_ir_control.await_args.args[0] == "acdev"
        assert client.async_ir_control.await_args.args[1]["temp"] == 26

        config_entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id="entry",
            options={
                "remotes": {
                    "one": {
                        "hub_id": "hub1",
                        "device_id": "ir1",
                        "category": "tv",
                        "brand": "sony",
                    }
                }
            },
        )
        attach_hub(hass, create_mock_hub([], client), config_entry)
        added = []
        await async_setup_entry(
            hass, config_entry, lambda entities, update=False: added.extend(entities)
        )
        assert len(added) == 1

    @pytest.mark.asyncio
    async def test_scene_legacy_async_send_command_activation_attributes_update_and_refresh(
        self, hass
    ):
        """Pure legacy/unit coverage for scene's current async_send_command path."""
        from custom_components.lifesmart.scene import LifeSmartScene

        client = SimpleNamespace(
            async_send_command=AsyncMock(side_effect=[None, RuntimeError("boom")])
        )
        scene = _entity_ready(
            LifeSmartScene(
                _device(data={"P1": {"val": 7, "scene_name": "Morning"}}),
                client,
                "entry",
                "P1",
                {"val": 7, "scene_name": "Morning"},
            ),
            hass,
            "scene.batch11",
        )
        assert scene.name == "Batch11 Device Morning"
        assert scene.extra_state_attributes["scene_id"] == 7
        assert scene.extra_state_attributes["scene_name"] == "Morning"
        assert scene.device_info["manufacturer"]

        await scene.async_activate()
        # LEGACY/UNIT: scene.py still issues the old client.async_send_command
        # tuple directly; keep this assertion explicitly labeled so it is not
        # counted as a Gen2/release-positive metadata-derived write-path test.
        client.async_send_command.assert_awaited_once_with(
            "hub1", "dev1", "P1", CMD_TYPE_PRESS, 1
        )
        assert "last_activated" in scene.extra_state_attributes
        await scene.async_activate()  # logged error path

        scene.async_write_ha_state.reset_mock()
        await scene._handle_update(
            {"msg": {"P1": {"type": CMD_TYPE_ON, "val": 8, "scene_name": "Night"}}}
        )
        assert scene.extra_state_attributes["scene_id"] == 8
        assert scene.extra_state_attributes["scene_name"] == "Night"
        assert scene.async_write_ha_state.call_count >= 1

        entry = attach_hub(
            hass,
            create_mock_hub(
                [_device(data={"P1": {"val": 9, "name": "Away"}})], MagicMock()
            ),
            entry_id="entry",
        )
        await scene._handle_global_refresh()
        assert scene.extra_state_attributes["scene_id"] == 9
        assert scene.extra_state_attributes["scene_name"] == "Away"

        set_hub_devices(entry, [])
        scene._attr_available = True
        await scene._handle_global_refresh()
        assert scene.available is False

    @pytest.mark.asyncio
    async def test_scene_setup_entry_reads_hub_from_runtime_data(self, hass):
        """scene 平台 setup 从 config_entry.runtime_data 取 hub 并读取其设备表。"""
        from custom_components.lifesmart.scene import async_setup_entry

        hub = create_mock_hub(create_virtual_test_devices(), MagicMock())
        config_entry = attach_hub(hass, hub, entry_id="scene_entry")
        add_entities = MagicMock()

        await async_setup_entry(hass, config_entry, add_entities)

        hub.get_exclude_config.assert_called_once_with()
        hub.get_devices.assert_called_once_with()
        # 夹具中的 SL_SCENE 设备没有 IO 数据，不产生场景实体
        add_entities.assert_not_called()
