"""Edge coverage for siren and event platforms."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.lifesmart_iot.core.const import (
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.core.helpers import push_signal, refresh_signal
from ..utils.helpers import attach_hub, create_mock_hub, set_hub_devices


def _device(devtype="BATCH13_DEV", me="dev1", data=None, name="Batch13 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


_EVENT_CFG = {
    "processor_type": "direct_value",
    "device_class": "button",
    "event_types": ["button_press", "button_long_press"],
    "event_value_map": {1: "button_press", 255: "button_long_press"},
}


def _ready(entity, hass=None, entity_id="test.batch13"):
    if hass is not None:
        entity.hass = hass
    entity.entity_id = entity_id
    entity.async_write_ha_state = MagicMock()
    return entity


class TestBatch13SirenEdges:
    @pytest.mark.asyncio
    async def test_警报器自动关闭错误处理和刷新可用性(self, hass):
        from homeassistant.components.siren import SirenEntityFeature

        from custom_components.lifesmart_iot.siren import (
            LifeSmartSiren,
            build_siren_description,
        )

        client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=0),
            async_send_command=AsyncMock(
                side_effect=AssertionError("legacy siren send used")
            ),
        )
        io_config = {
            "processor_type": "type_bit_0_switch",
            "commands": {
                "set_value": {"type": 902},
                "on": {"type": 903, "val": 1},
                "off": {"type": 904, "val": 0},
            },
        }
        device = _device(data={"P1": {"type": 0, "name": "P1"}})
        entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry13")
        siren = _ready(
            LifeSmartSiren(
                entry, device, "BATCH13_DEV", build_siren_description("P1", io_config)
            ),
            hass,
            "siren.batch13",
        )
        assert siren.name == "P1"
        assert (
            siren.supported_features
            == SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF
        )
        assert siren.is_on is False
        assert siren.device_info["model"] == "BATCH13_DEV"

        # 额外的 duration、volume_level 参数被忽略，只下发 on/off 命令。
        await siren.async_turn_on(duration=5, volume_level=3)
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", 903, 1
        )
        assert siren.is_on is True
        await siren.async_turn_off()
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", 904, 0
        )
        assert siren.is_on is False
        client.async_send_command.assert_not_awaited()

        # 开关只由 type 的奇偶决定（PDF p44）；推送载荷缺 type 时状态未知，并写状态。
        siren.async_write_ha_state.reset_mock()
        siren._handle_push("P1", {})
        assert siren.is_on is None
        siren.async_write_ha_state.assert_called_once()

        set_hub_devices(entry, [])
        siren._handle_refresh()
        assert siren.available is False

        set_hub_devices(entry, [_device(data={"P1": {"type": 1, "val": 2}})])
        siren._handle_refresh()
        assert siren.available is True
        assert siren.is_on is True

        # 设备在、IO 缺失：状态未知，实体保持可用。
        set_hub_devices(entry, [_device(data={})])
        siren._handle_refresh()
        assert siren.available is True
        assert siren.is_on is None

        siren._handle_push("P1", {"type": 1})
        client.async_send_single_command.side_effect = RuntimeError("on boom")
        with pytest.raises(RuntimeError, match="on boom"):
            await siren.async_turn_off()
        assert siren.is_on is True


class TestBatch13EventEdges:
    @pytest.mark.asyncio
    async def test_event_setup_no_event_invalid_class_and_added_to_hass(self, hass):
        from custom_components.lifesmart_iot.event import (
            LifeSmartEvent,
            async_setup_entry,
            build_event_description,
        )

        from ..utils.typed_factories import create_gen2_devices

        # 没有 event 映射的设备不建实体。
        no_event = create_gen2_devices(["SL_P_SW"])[0]
        hub = create_mock_hub([no_event], MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry13")
        add_entities = MagicMock()
        await async_setup_entry(hass, entry, add_entities)
        add_entities.assert_called_once_with([])

        # device_class 不合法时构造描述抛 ValueError。
        with pytest.raises(ValueError):
            build_event_description("P1", {**_EVENT_CFG, "device_class": "not_real"})

        # 订阅：该 IO 的推送信号与全局刷新信号。
        event = _ready(
            LifeSmartEvent(
                entry,
                _device(data={"P1": {"val": 1}}),
                "BATCH13_DEV",
                build_event_description("P1", _EVENT_CFG),
            ),
            hass,
            "event.batch13",
        )
        connected = []

        def fake_dispatcher_connect(hass_arg, signal, target):
            connected.append((hass_arg, signal, target))
            return "remove"

        event.async_on_remove = MagicMock()
        with patch(
            "custom_components.lifesmart_iot.entity.async_dispatcher_connect",
            fake_dispatcher_connect,
        ):
            await event.async_added_to_hass()
        assert [(h, signal) for h, signal, _ in connected] == [
            (hass, push_signal(entry.entry_id, event.unique_id)),
            (hass, refresh_signal(entry.entry_id)),
        ]
        push_target = connected[0][2]
        assert push_target.func == event._handle_push
        assert push_target.args == ("P1",)
        assert connected[1][2] == event._handle_refresh
        assert event.async_on_remove.call_count == 2

    def test_event_description_requires_valid_config(self):
        from homeassistant.components.event import EventDeviceClass

        from custom_components.lifesmart_iot.event import (
            LifeSmartEventEntityDescription,
            build_event_description,
        )

        description = build_event_description("P1", _EVENT_CFG)
        assert isinstance(description, LifeSmartEventEntityDescription)
        assert description.key == "P1"
        assert description.device_class == EventDeviceClass.BUTTON
        assert description.event_types == ["button_press", "button_long_press"]
        assert dict(description.event_value_map) == {
            1: "button_press",
            255: "button_long_press",
        }
        assert description.ios["P1"].processor_type == "direct_value"
        assert description.ios["P1"].commands == {}

        cfg_no_class = {k: v for k, v in _EVENT_CFG.items() if k != "device_class"}
        assert build_event_description("P1", cfg_no_class).device_class is None

        def without(key):
            return {k: v for k, v in _EVENT_CFG.items() if k != key}

        with pytest.raises(ValueError, match="Missing processor_type"):
            build_event_description("P1", without("processor_type"))
        with pytest.raises(ValueError, match="event_types"):
            build_event_description("P1", without("event_types"))
        with pytest.raises(ValueError, match="event_types"):
            build_event_description("P1", {**_EVENT_CFG, "event_types": []})
        with pytest.raises(ValueError, match="event_types"):
            build_event_description("P1", {**_EVENT_CFG, "event_types": ["", "x"]})
        with pytest.raises(ValueError, match="event_value_map"):
            build_event_description("P1", without("event_value_map"))
        with pytest.raises(ValueError, match="event_value_map"):
            build_event_description(
                "P1", {**_EVENT_CFG, "event_value_map": {True: "button_press"}}
            )
        with pytest.raises(ValueError, match="event_value_map"):
            build_event_description(
                "P1", {**_EVENT_CFG, "event_value_map": {"1": "button_press"}}
            )
        with pytest.raises(ValueError, match="event_value_map"):
            build_event_description(
                "P1", {**_EVENT_CFG, "event_value_map": {1: "unknown_type"}}
            )

    @pytest.mark.asyncio
    async def test_event_unmapped_push_values_and_refresh_only_update_availability(
        self, hass
    ):
        from custom_components.lifesmart_iot.event import (
            LifeSmartEvent,
            build_event_description,
        )

        device = _device(data={"P1": {"val": 1}})
        hub = create_mock_hub([device], MagicMock())
        entry = attach_hub(hass, hub, entry_id="entry13")
        event = _ready(
            LifeSmartEvent(
                entry, device, "BATCH13_DEV", build_event_description("P1", _EVENT_CFG)
            ),
            hass,
            "event.batch13",
        )
        event._trigger_event = MagicMock()

        for value in (0, 2, 1.5, "pressed", True, None):
            event._handle_push("P1", {"type": 129, "val": value})
        event._handle_push("P1", {"msg": {"P1": {"type": 129, "val": 1}}})
        event._trigger_event.assert_not_called()

        # 整数值与整数型浮点按 event_value_map 映射。
        event._handle_push("P1", {"type": 129, "val": 255})
        event._handle_push("P1", {"type": 129, "val": 1.0})
        assert event._trigger_event.call_args_list == [
            call(
                "button_long_press",
                {"value": 255, "device_type": "BATCH13_DEV", "sub_key": "P1"},
            ),
            call(
                "button_press",
                {"value": 1.0, "device_type": "BATCH13_DEV", "sub_key": "P1"},
            ),
        ]

        # 全局刷新只更新可用性，不触发事件。
        event._trigger_event.reset_mock()
        event.async_write_ha_state.reset_mock()
        event._handle_refresh()
        assert event.available is True
        hub.get_devices.return_value = []
        event._handle_refresh()
        assert event.available is False
        assert event.async_write_ha_state.call_count == 2
        event._trigger_event.assert_not_called()
