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
from homeassistant.components.lock import LockEntityFeature
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.exceptions import HomeAssistantError, ServiceNotSupported
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.const import (
    CMD_TYPE_PRESS,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from ..utils.helpers import attach_hub, create_mock_hub
from ..utils.typed_factories import create_gen2_devices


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
        assert description.attribute_generator == "door_lock_alarm_attributes"
        assert description.device_class == BinarySensorDeviceClass.PROBLEM

        binary = _entity_ready(
            LifeSmartBinarySensor(entry, lock, config.model, description),
            hass,
            "binary_sensor.batch11",
        )
        legacy_keys = {"agt", "me", "devtype"}
        assert binary.is_on is True
        assert binary.device_class == BinarySensorDeviceClass.PROBLEM
        assert binary.extra_state_attributes["alarm_type"] == 2
        assert not legacy_keys & set(binary.extra_state_attributes)

        # 扁平推送：值与 alarm_type 属性同步更新。
        binary.async_write_ha_state.reset_mock()
        binary._handle_push("ALM", {"val": 0})
        assert binary.is_on is False
        assert binary.extra_state_attributes["alarm_type"] == 0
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
    async def test_button_properties_command_and_update_paths(self, hass):
        from custom_components.lifesmart.button import (
            LifeSmartButton,
            build_button_description,
        )

        identify_supported = hasattr(ButtonDeviceClass, "IDENTIFY")
        raw_device_class = "identify" if identify_supported else "update"
        expected_device_class = ButtonDeviceClass(raw_device_class)
        io_config = {
            "processor_type": "direct_value",
            "device_class": raw_device_class,
            "commands": {"press": {"type": CMD_TYPE_PRESS, "val": 1}},
        }
        client = SimpleNamespace(
            async_send_single_command=AsyncMock(side_effect=[0, 5])
        )
        device = _device(
            data={"P1": {"name": "Identify", "device_class": raw_device_class}}
        )
        entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry")
        button = _entity_ready(
            LifeSmartButton(
                entry, device, "BATCH11_DEV", build_button_description("P1", io_config)
            ),
            hass,
            "button.batch11",
        )
        assert button.has_entity_name is True
        assert button.name == "Identify"
        assert button.device_class == expected_device_class
        assert button.available is True
        assert button.device_info["manufacturer"]

        await button.async_press()
        client.async_send_single_command.assert_awaited_once_with(
            "hub1", "dev1", "P1", CMD_TYPE_PRESS, 1
        )
        with pytest.raises(HomeAssistantError) as exc_info:
            await button.async_press()
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "command_failed"
        assert exc_info.value.translation_placeholders == {"code": "5"}

        assert not hasattr(button, "_handle_coordinator_update")
        button.async_write_ha_state.reset_mock()
        button._handle_refresh()
        button.async_write_ha_state.assert_called_once()

        with pytest.raises(ValueError):
            build_button_description("P2", {**io_config, "device_class": "not-real"})

        runtime_only = LifeSmartButton(
            entry,
            _device(data={"P3": {"device_class": raw_device_class}}),
            "BATCH11_DEV",
            build_button_description("P3", {**io_config, "device_class": None}),
        )
        assert runtime_only.device_class is None

    @pytest.mark.usefixtures("ls_lock_platform")
    @pytest.mark.asyncio
    async def test_lock_commands_attributes_update_and_setup_item_resolution(
        self, hass
    ):
        import custom_components.lifesmart.lock as lock_module
        from custom_components.lifesmart.lock import (
            LifeSmartLock,
            build_lock_description,
        )

        client = SimpleNamespace(async_send_single_command=AsyncMock())
        device = _device(
            "SL_LK_LS",
            data={"EVTLO": {"type": 1, "val": 1, "name": "Front"}, "BAT": {"val": 88}},
        )
        hub = create_mock_hub([device], client)
        entry = attach_hub(hass, hub, entry_id="lock_entry")
        description = build_lock_description(
            "EVTLO", {"processor_type": "type_bit_0_switch"}
        )
        lock = _entity_ready(
            LifeSmartLock(entry, device, "SL_LK_LS", description), hass, "lock.batch11"
        )
        assert lock.name == "Front"
        assert lock.unique_id
        assert lock.available is True
        assert lock.supported_features == LockEntityFeature(0)
        assert lock.device_info["manufacturer"]
        assert lock.is_locked is False

        # 只读：上锁与解锁一律不支持，且不下发命令。
        with pytest.raises(ServiceNotSupported):
            await lock.async_lock()
        with pytest.raises(ServiceNotSupported):
            await lock.async_unlock()
        client.async_send_single_command.assert_not_awaited()

        # 推送载荷是扁平的 IO 字典：type%2==0 为关闭（locked），并恢复可用。
        lock._attr_available = False
        lock.async_write_ha_state.reset_mock()
        lock._handle_push("EVTLO", {"type": 0, "val": 0})
        assert lock.is_locked is True
        assert lock.available is True
        lock.async_write_ha_state.assert_called_once()

        # 全局刷新从 hub 当前设备表取值；设备表里没有该 IO 时为未知。
        hub.get_devices.return_value = [
            _device("SL_LK_LS", data={"EVTLO": {"type": 1, "val": 1}})
        ]
        lock.async_write_ha_state.reset_mock()
        lock._handle_refresh()
        assert lock.is_locked is False
        lock.async_write_ha_state.assert_called_once()
        hub.get_devices.return_value = [_device("SL_LK_LS", data={"BAT": {"val": 1}})]
        lock._handle_refresh()
        assert lock.is_locked is None
        assert lock.available is True

        # 描述构造严格校验：缺处理器抛 ValueError。
        with pytest.raises(ValueError, match="Missing processor_type"):
            build_lock_description("EVTLO", {})

        # setup 为每个映射的 lock IO 建实体，即使设备数据里没有该 IO。
        real = create_gen2_devices(["SL_LK_LS"])[0]
        real[DEVICE_DATA_KEY].pop("EVTLO", None)
        real_entry = attach_hub(
            hass, create_mock_hub([real], client), entry_id="lock_setup_entry"
        )
        added = []
        await lock_module.async_setup_entry(hass, real_entry, added.extend)
        assert [item.entity_description.key for item in added] == ["EVTLO"]
        assert added[0].is_locked is None
        assert added[0].available is True

    @pytest.mark.usefixtures("ls_lock_platform")
    @pytest.mark.asyncio
    async def test_non_light_write_command_failures_propagate_for_siren_number_remote_lock(
        self, hass
    ):
        from custom_components.lifesmart.core.resolver import get_device_resolver
        from custom_components.lifesmart.lock import (
            LifeSmartLock,
            build_lock_description,
        )
        from custom_components.lifesmart.number import (
            LifeSmartNumber,
            build_number_description,
        )
        from custom_components.lifesmart.remote import LifeSmartRemoteEntity
        from custom_components.lifesmart.siren import (
            LifeSmartSiren,
            build_siren_description,
        )

        resolver = get_device_resolver()

        siren_client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=1)
        )
        siren_device = _device(
            "SL_DF_SR", data={"P1": {"type": 1, "val": 2}}, name="Real Siren"
        )
        siren_entry = attach_hub(
            hass, create_mock_hub([siren_device], siren_client), entry_id="siren_entry"
        )
        siren = _entity_ready(
            LifeSmartSiren(
                siren_entry,
                siren_device,
                "SL_DF_SR",
                build_siren_description(
                    "P1", resolver.get_io_config(siren_device, "siren", "P1")
                ),
            ),
            hass,
            "siren.batch11_fail",
        )
        with pytest.raises(HomeAssistantError) as siren_exc:
            await siren.async_turn_off()
        assert siren_exc.value.translation_domain == DOMAIN
        assert siren_exc.value.translation_key == "command_failed"
        assert siren_exc.value.translation_placeholders == {"code": "1"}
        assert siren.is_on is True
        siren.async_write_ha_state.assert_not_called()

        number_device = _device("SL_SC_CN", data={"P2": {"val": 5}}, name="Real Noise")
        number_cfg = resolver.get_io_config(number_device, "number", "P2_threshold")
        number_client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=1)
        )
        number_entry = attach_hub(
            hass,
            create_mock_hub([number_device], number_client),
            entry_id="number_entry",
        )
        number = _entity_ready(
            LifeSmartNumber(
                number_entry,
                number_device,
                "SL_SC_CN",
                build_number_description("P2_threshold", number_cfg),
            ),
            hass,
            "number.batch11_fail",
        )
        with pytest.raises(HomeAssistantError) as number_exc:
            await number.async_set_native_value(12)
        assert number_exc.value.translation_domain == DOMAIN
        assert number_exc.value.translation_key == "command_failed"
        assert number_exc.value.translation_placeholders == {"code": "1"}

        remote_client = SimpleNamespace(
            async_send_ir_key=AsyncMock(side_effect=RuntimeError("ir failed")),
            async_ir_control=AsyncMock(return_value=0),
        )
        remote_entry = attach_hub(
            hass, create_mock_hub([], remote_client), entry_id="remote_fail_entry"
        )
        remote = _entity_ready(
            LifeSmartRemoteEntity(
                remote_entry,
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
        lock_device = _device(
            "SL_LK_LS", data={"EVTLO": {"type": 1, "val": 1}}, name="Real Lock"
        )
        lock_hub = create_mock_hub([lock_device], lock_client)
        lock_entry = attach_hub(hass, lock_hub, entry_id="lock_fail_entry")
        lock = _entity_ready(
            LifeSmartLock(
                lock_entry,
                lock_device,
                "SL_LK_LS",
                build_lock_description(
                    "EVTLO",
                    resolver.get_io_config(_device("SL_LK_LS"), "lock", "EVTLO"),
                ),
            ),
            hass,
            "lock.batch11_fail",
        )
        with pytest.raises(ServiceNotSupported):
            await lock.async_lock()
        lock_client.async_send_single_command.assert_not_awaited()
        assert [
            c
            for c in lock_hub.mock_calls
            if c != call.get_client() and c[0] != "gateway_device_id"
        ] == []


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
                    {"code_mode": "full", "ability": [{"mode": 1, "temperature": "26"}]},
                ]
            ),
            async_send_ir_key=AsyncMock(return_value=0),
            async_ir_control=AsyncMock(return_value=0),
        )
        remote_entry = attach_hub(
            hass, create_mock_hub([], client), entry_id="remote_dispatch_entry"
        )
        remote = _entity_ready(
            LifeSmartRemoteEntity(
                remote_entry,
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
                remote_entry,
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
        await ac.async_send_command(
            ["power"],
            power=1,
            mode=2,
            temp=26,
            wind=0,
            swing=0,
            keyDetail={"raw": 1},
        )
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
    async def test_scene_activate_calls_set_scene_and_maps_command_errors(self, hass):
        """激活场景调用 async_set_scene(agt, 场景 ID)，错误经 async_run_command 映射。"""
        from custom_components.lifesmart.scene import LifeSmartScene

        client = SimpleNamespace(
            async_set_scene=AsyncMock(side_effect=[0, 5, RuntimeError("boom")])
        )
        entry = attach_hub(hass, create_mock_hub([], client), entry_id="entry")
        scene = _entity_ready(
            LifeSmartScene(entry, "hub1", "7", "Morning"), hass, "scene.batch11"
        )
        assert scene.name == "Morning"
        assert scene.unique_id == "hub1_scene_7"
        assert scene.device_info["identifiers"] == {(DOMAIN, "hub1")}

        await scene.async_activate()
        # SceneSet 只收场景 id（云平台服务接口 PDF p47）
        client.async_set_scene.assert_awaited_once_with("hub1", "7")

        with pytest.raises(HomeAssistantError) as exc_info:
            await scene.async_activate()
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "command_failed"
        assert exc_info.value.translation_placeholders == {"code": "5"}

        # 非 LifeSmart 客户端异常不映射，原样上抛。
        with pytest.raises(RuntimeError, match="boom"):
            await scene.async_activate()

    @pytest.mark.asyncio
    async def test_scene_setup_entry_reads_hub_from_runtime_data(self, hass):
        """scene 平台 setup 从 runtime_data 取 hub，按网关取场景列表且只收 scene。"""
        from custom_components.lifesmart.scene import async_setup_entry

        devices = [
            {**_device(me="a1"), HUB_ID_KEY: "hubA"},
            {**_device(me="a2"), HUB_ID_KEY: "hubA"},
            {**_device(me="b1"), HUB_ID_KEY: "hubB"},
            {**_device(me="x1"), HUB_ID_KEY: "hubX"},
        ]
        scene_lists = {
            "hubA": [
                {"cls": "scene", "id": "1", "name": "Home"},
                {"cls": "groupsw", "id": "2", "name": "Group"},
                {"cls": "scene", "id": "3"},
            ],
            "hubB": [{"cls": "scene", "id": 9, "name": "Away"}],
        }
        client = SimpleNamespace(
            async_get_scene_list=AsyncMock(side_effect=lambda agt: scene_lists[agt]),
            supports=lambda capability: True,
        )
        hub = create_mock_hub(devices, client)
        hub.get_exclude_config.return_value = (set(), {"hubX"})
        config_entry = attach_hub(hass, hub, entry_id="scene_entry")
        added = []

        await async_setup_entry(hass, config_entry, added.extend)

        hub.get_exclude_config.assert_called_once_with()
        hub.get_devices.assert_called_once_with()
        assert client.async_get_scene_list.await_args_list == [
            call("hubA"),
            call("hubB"),
        ]
        assert [(s.unique_id, s.name) for s in added] == [
            ("hubA_scene_1", "Home"),
            ("hubB_scene_9", "Away"),
        ]
