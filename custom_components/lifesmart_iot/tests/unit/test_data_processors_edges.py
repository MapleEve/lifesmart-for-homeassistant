"""Edge-path coverage for data processors and resolver helpers."""

import math

import pytest

from custom_components.lifesmart_iot.core.data.processors import io_processors as io_mod
from custom_components.lifesmart_iot.core.data.processors import logic_processors as logic
from custom_components.lifesmart_iot.core.config.device_specs import _RAW_DEVICE_DATA


class ExplodingProcessor(logic.DirectProcessor):
    def process_value(self, raw_value, type_value=0):
        raise RuntimeError("boom")

    def get_processor_type(self):
        return "exploding"


class ExplodingAttributeGenerator(io_mod.AttributeGenerator):
    def generate_attributes(self, io_config, raw_data, current_state):
        raise RuntimeError("attr boom")

    def get_generator_type(self):
        return "exploding_attributes"


def test_logic_processors_cover_registered_processor_values_and_types(monkeypatch):
    registry = logic.get_processor_registry()
    processors = registry._processors

    assert processors["type_bit_0_switch"].process_value(None, 1) is True

    static_rgb = processors["rgbw_color"].process_value(0x00112233, 1)
    assert static_rgb["red"] == 0x11
    assert static_rgb["green"] == 0x22
    assert static_rgb["blue"] == 0x33
    assert static_rgb["white"] == 0
    assert static_rgb["brightness"] == 0x33
    assert static_rgb["state"] is True
    dynamic_rgb = processors["rgbw_color"].process_value(0x10112233, 0)
    assert dynamic_rgb["is_dynamic"] is True
    assert dynamic_rgb["brightness"] == 255
    assert processors["rgbw_color"].process_value(None, 1) is None
    assert processors["rgbw_color"].process_value("bad", 1) is None

    assert processors["hvac_mode"].process_value(8) == "heat_cool"
    assert processors["hvac_mode"].process_value(99) == "unknown"
    assert processors["hvac_mode"].process_value(None) is None
    assert processors["hvac_mode"].process_value("bad") is None
    assert processors["temperature"].process_value(None) is None
    assert processors["temperature"].process_value(220) == 22.0
    assert processors["temperature"].process_value(0) == 0.0
    assert processors["temperature"].process_value({"v": 235}) == 23.5
    assert processors["temperature"].process_value({"v": 0}) == 0.0
    assert processors["temperature"].process_value({"val": 190}) == 19.0
    assert processors["temperature"].process_value({}) is None
    assert processors["temperature"].process_value({"v": "bad"}) is None
    assert processors["direct_value"].process_value({"v": 7, "val": 8}) == 7
    assert processors["direct_value"].process_value({"v": None, "val": 8}) == 8
    assert processors["direct_value"].process_value({}) is None

    ieee = processors["ieee754_float"].process_value({"val": 0x41200000})
    assert math.isclose(ieee, 10.0)
    assert processors["ieee754_float"].process_value("bad") is None
    assert processors["ieee754_float"].process_value({}) is None

    assert processors["lock_event"].process_value((1 << 12) | 9, 1) is True
    assert processors["lock_event"].process_value((15 << 12) | 9, 1) is False
    assert processors["lock_event"].process_value(0, 1) is False
    assert processors["lock_event"].process_value(None, 1) is None
    assert processors["lock_event"].process_value("bad", 1) is None
    dual_first_error = (((1 << 12) | 7) << 16) | ((15 << 12) | 42)
    dual_valid = (((1 << 12) | 7) << 16) | ((2 << 12) | 42)
    assert processors["lock_event"].process_value(dual_first_error, 1) is False
    assert processors["lock_event"].process_value(dual_valid, 1) is True
    assert processors["lock_event"].process_value(True, 1) is None
    assert processors["lock_event"].process_value(False, 1) is None
    assert processors["bitmask_alarm_value"].process_value(0) == 0
    assert processors["bitmask_alarm_value"].process_value(4) == 4
    assert processors["bitmask_alarm_value"].process_value("raw") == "raw"
    assert processors["bitmask_alarm_value"].process_value(None) is None
    assert processors["evtlo_lock"].process_value(0)["is_valid"] is False
    assert processors["evtlo_lock"].process_value(None) is None
    assert processors["evtlo_lock"].process_value("bad") is None
    evt = processors["evtlo_lock"].process_value((0x22 << 16) | (2 << 12) | 42)
    assert evt["user_id"] == 42
    assert evt["unlock_method"] == "fingerprint"
    assert evt["lock_status"] == "unlocked"
    for method_id, method in {
        1: "password",
        2: "fingerprint",
        3: "nfc",
        6: "one_touch",
        7: "app",
        8: "bluetooth",
        9: "manual",
    }.items():
        method_evt = processors["evtlo_lock"].process_value((method_id << 12) | 42)
        assert method_evt["unlock_method"] == method
    invalid_evt = processors["evtlo_lock"].process_value((15 << 12) | 42)
    assert invalid_evt["unlock_method"] == "error"
    assert invalid_evt["event_type"] == "status"

    assert processors["door_window_sensor"].process_value(0) is True
    assert processors["door_window_sensor"].process_value(None) is None
    assert processors["door_window_sensor"].process_value("bad") is None
    assert processors["motion_sensor"].process_value(0) is False
    assert processors["motion_sensor"].process_value(3) is True
    assert processors["motion_sensor"].process_value(None) is None
    assert processors["motion_sensor"].process_value("bad") is None
    assert processors["security_alarm"].process_value(0) is False
    assert processors["security_alarm"].process_value(2) is True
    assert processors["security_alarm"].process_value(None) is None
    assert processors["security_alarm"].process_value("bad") is None
    assert processors["water_leak_sensor"].process_value(0) is False
    assert processors["water_leak_sensor"].process_value(1) is True
    assert processors["water_leak_sensor"].process_value(None) is None
    assert processors["water_leak_sensor"].process_value("bad") is None
    zero_alarm = processors["bitmask_alarm"].process_value(0)
    assert zero_alarm["alarm_active"] is False
    assert processors["bitmask_alarm"].process_value(None) is None
    assert processors["bitmask_alarm"].process_value("bad") is None
    alarm = processors["bitmask_alarm"].process_value(0b101011)
    assert alarm["high_temp_protection"] is True
    assert alarm["external_sensor_fault"] is True
    assert alarm["device_offline"] is True
    assert alarm["alarm_active"] is True

    zero_config = processors["bitmask_config"].process_value(0)
    assert zero_config["P1"] == {"mode": "auto_reset", "delay": 5}
    assert processors["bitmask_config"].process_value(None) is None
    assert processors["bitmask_config"].process_value("bad") is None
    config = processors["bitmask_config"].process_value(0xF4310)
    assert config["P1"] == {"mode": "auto_reset", "delay": 5}
    assert config["P2"] == {"mode": "relay", "relay_id": "L1"}
    assert config["P3"] == {"mode": "relay", "relay_id": "L3"}
    assert config["P4"] == {"mode": "auto_reset", "delay": 20}
    assert config["P5"] == {"mode": "general_switch", "delay": 0}

    zero_cover = processors["cover_position"].process_value(0, 0)
    assert zero_cover == {
        "position": 0,
        "is_moving": False,
        "is_opening": False,
        "is_closing": False,
    }
    assert processors["cover_position"].process_value(None, 1) is None
    assert processors["cover_position"].process_value("bad", 1) is None
    cover = processors["cover_position"].process_value(0x85, 1)
    assert cover == {
        "position": 5,
        "is_moving": True,
        "is_opening": False,
        "is_closing": True,
    }
    zero_dooya = processors["dooya_cover_position"].process_value(0, 0)
    assert zero_dooya == {
        "position": 0,
        "is_moving": False,
        "is_opening": False,
        "is_closing": False,
    }
    assert processors["dooya_cover_position"].process_value(None, 1) is None
    assert processors["dooya_cover_position"].process_value("bad", 1) is None
    dooya = processors["dooya_cover_position"].process_value(0x85, 1)
    assert dooya["is_opening"] is True
    assert processors["cover_direction"].process_value(0x00) is True
    assert processors["cover_direction"].process_value(0x80) is False
    assert processors["cover_direction"].process_value(None) is None
    assert processors["cover_direction"].process_value("bad") is None

    monkeypatch.setitem(
        logic._processor_registry._processors, "exploding", ExplodingProcessor()
    )
    with pytest.raises(RuntimeError, match=r"Error in O\(1\) processor exploding"):
        logic.process_io_data({"processor_type": "exploding"}, {"val": 123})


def test_process_io_data_requires_native_processor_type_and_rejects_conversion_only():
    assert logic.process_io_data({}, None) is None

    with pytest.raises(RuntimeError, match="Missing processor_type"):
        logic.process_io_data({}, {"val": 44})
    with pytest.raises(RuntimeError, match="Missing processor_type"):
        logic.process_io_data({"conversion": "direct"}, {"val": 45})
    with pytest.raises(RuntimeError, match="Unknown processor type"):
        logic.process_io_data({"processor_type": "missing"}, {"val": 55})

    assert logic.process_io_data({"processor_type": "direct_value"}, {"val": 44}) == 44


def test_native_scalar_processor_types_cover_success_and_invalid_inputs():
    assert logic.process_io_data({"processor_type": "val_div_10"}, {"val": 235}) == 23.5
    assert (
        logic.process_io_data({"processor_type": "val_div_10"}, {"val": "bad"}) is None
    )
    assert (
        logic.process_io_data({"processor_type": "val_div_1000"}, {"val": 2500}) == 2.5
    )
    assert (
        logic.process_io_data({"processor_type": "val_div_1000"}, {"val": object()})
        is None
    )

    # PDF v2.32 附录 3.5.1 p.87-88：v 存在直接取用，缺 v 按 type/val 换算，
    # 换算不出取 val
    friendly = {"processor_type": "friendly_value"}
    assert logic.process_io_data(friendly, {"type": 136, "val": 250}) == 25.0
    assert logic.process_io_data(friendly, {"type": 10, "val": 5, "v": 0.05}) == 0.05
    assert logic.process_io_data(friendly, {"v": 8, "val": 9}) == 8.0
    assert logic.process_io_data(friendly, {"type": "bad", "val": 1}) == 1
    assert logic.process_io_data(friendly, {"v": True}) is None
    assert logic.process_io_data(friendly, {"v": float("nan")}) is None
    assert logic.process_io_data(friendly, {}) is None

    # PDF p.65-67：v 值可以直接使用，若不存在 v 值则手动转换 IEEE754 val
    ieee = {"processor_type": "ieee754_or_friendly"}
    assert logic.process_io_data(ieee, {"v": 9999, "val": 1069547520}) == 9999.0
    assert logic.process_io_data(ieee, {"val": 1069547520}) == pytest.approx(1.5)
    assert logic.process_io_data(ieee, {"v": 12.5}) == 12.5
    assert logic.process_io_data(ieee, {"val": "bad"}) is None
    assert logic.process_io_data(ieee, {"val": 0x7FC00000}) is None
    assert logic.process_io_data(ieee, {"val": 0x7F800000}) is None


def test_io_attribute_generators_and_light_state(monkeypatch):
    registry = io_mod._attribute_registry
    assert set(registry._generators) >= {
        "default",
        "door_lock_attributes",
        "door_lock_alarm_attributes",
        "water_sensor_attributes",
        "bitmask_alarm_attributes",
    }
    assert (
        registry.get_generator("default").generate_attributes({}, {"val": 1}, True)
        == {}
    )
    assert io_mod.process_io_attributes({}, {"val": 1}, True) == {}
    assert (
        io_mod.process_io_attributes(
            {"attribute_generator": "default"}, {"val": 1}, True
        )
        == {}
    )

    lock_attrs = io_mod.process_io_attributes(
        {
            "attribute_generator": "door_lock_attributes",
            "device_type": "SL_LOCK",
            "attribute_config": {
                "unlocking_method_field": "method",
                "unlocking_user_field": "user",
                "device_type_field": "kind",
                "unlocking_success_field": "ok",
                "last_updated_field": "updated",
            },
        },
        {"val": (1 << 12) | 7, "valts": 1000},
        True,
    )
    assert lock_attrs["user"] == 7
    assert lock_attrs["kind"] == "SL_LOCK"
    assert lock_attrs["ok"] is True
    assert lock_attrs["updated"].startswith("1970-01-01 ")
    assert lock_attrs["updated"].endswith(":00:01")

    alarm_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_alarm_attributes"}, {"val": 3}, False
    )
    assert alarm_attrs["alarm_type"] == 3
    assert alarm_attrs["error_alarm"] is True
    assert alarm_attrs["tamper_alarm"] is False
    # 实机无告警时上报 type=0x1E（30），告警位仍按 val 解码
    idle_alarm_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_alarm_attributes"},
        {"type": 30, "val": 0},
        False,
    )
    assert idle_alarm_attrs.pop("alarm_type") == 0
    assert len(idle_alarm_attrs) == 10
    assert all(value is False for value in idle_alarm_attrs.values())
    tamper_alarm_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_alarm_attributes"},
        {"type": 30, "val": 4},
        True,
    )
    assert tamper_alarm_attrs["tamper_alarm"] is True
    history_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_history_attributes"},
        {"type": 95, "val": 8194},
        8194,
    )
    assert history_attrs["unlocking_method"] == "Fingerprint"
    assert history_attrs["unlocking_user"] == 2
    assert "door_open" not in history_attrs
    water_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "water_sensor_attributes"}, {"val": 5}, False
    )
    assert water_attrs == {"conductivity_level": 5, "water_detected": True}
    bit_attrs = io_mod.process_io_attributes(
        {
            "attribute_generator": "bitmask_alarm_attributes",
            "attribute_config": {"bit_mapping": {"a": 0b1, "b": 0b10}},
        },
        {"val": 0b10},
        False,
    )
    assert bit_attrs == {"a": False, "b": True}

    missing_lock_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_attributes"}, {"valts": 1000}, None
    )
    # 取不到 val 时与 main 一样按 0 处理
    assert missing_lock_attrs["unlocking_method"] == "None"
    assert missing_lock_attrs["unlocking_user"] == 0
    assert missing_lock_attrs["unlocking_success"] is False
    missing_alarm_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_alarm_attributes"}, {}, None
    )
    assert missing_alarm_attrs["alarm_type"] == 0
    assert missing_alarm_attrs["doorbell"] is None
    missing_water_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "water_sensor_attributes"}, {}, None
    )
    assert missing_water_attrs == {
        "conductivity_level": None,
        "water_detected": None,
    }
    missing_bit_attrs = io_mod.process_io_attributes(
        {
            "attribute_generator": "bitmask_alarm_attributes",
            "attribute_config": {"bit_mapping": {"a": 0b1, "b": 0b10}},
        },
        {},
        None,
    )
    assert missing_bit_attrs == {"a": None, "b": None}

    # 非数字的 val、valts 按未知处理，不抛错
    bad_bit_attrs = io_mod.process_io_attributes(
        {
            "attribute_generator": "bitmask_alarm_attributes",
            "attribute_config": {"bit_mapping": {"a": 0b1, "b": 0b10}},
        },
        {"val": "bad"},
        None,
    )
    assert bad_bit_attrs == {"a": None, "b": None}
    bad_lock_attrs = io_mod.process_io_attributes(
        {"attribute_generator": "door_lock_attributes"},
        {"val": "bad", "valts": "bad"},
        None,
    )
    assert bad_lock_attrs["unlocking_method"] == "None"
    assert bad_lock_attrs["unlocking_user"] == 0
    assert bad_lock_attrs["last_updated"].startswith("19")

    with pytest.raises(RuntimeError, match="Unknown attribute generator: unknown"):
        io_mod.process_io_attributes(
            {"attribute_generator": "unknown"}, {"val": 9}, False
        )
    monkeypatch.setitem(
        io_mod._attribute_registry._generators,
        "exploding_attributes",
        ExplodingAttributeGenerator(),
    )
    with pytest.raises(RuntimeError, match="attr boom"):
        io_mod.process_io_attributes(
            {"attribute_generator": "exploding_attributes"}, {"val": 10}, False
        )


def test_production_light_io_configs_are_explicit_and_processable():
    light_configs = []
    for devtype, spec in _RAW_DEVICE_DATA.items():
        io_configs = spec.get("platforms", {}).get("light", {}).get("io_configs", {})
        for io_id, io_config in io_configs.items():
            light_configs.append((devtype, io_id, io_config))

    assert light_configs

    for devtype, io_id, io_config in light_configs:
        location = f"{devtype}.{io_id}"
        for field in (
            "has_brightness",
            "has_color",
            "has_color_temp",
            "switch_processor",
        ):
            assert field in io_config, f"{location} missing {field}"

        if io_config["has_brightness"]:
            assert (
                "brightness_processor" in io_config
            ), f"{location} missing brightness_processor"
        if io_config["has_color"]:
            assert "color_processor" in io_config, f"{location} missing color_processor"
        if io_config["has_color_temp"]:
            assert "temp_processor" in io_config, f"{location} missing temp_processor"

        switch_config = {**io_config, "processor_type": io_config["switch_processor"]}
        state = logic.process_io_data(switch_config, {"val": 0x10112233, "type": 1})
        assert state is True, location
