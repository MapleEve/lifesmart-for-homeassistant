"""Real behavior tests for third party/versioned mapping helpers."""

from __future__ import annotations

import runpy

from custom_components.lifesmart.core.config import third_party_mapping as mapping


def test_direct_lookup_and_type_classification_use_real_mapping_data():
    daikin = mapping.get_third_party_device_info("V_AIR_P", "0.0.0.1")
    assert daikin is not None
    assert daikin["model"] == "DTA116A621"
    assert daikin["third_party"] is True

    assert mapping.get_third_party_device_info("V_AIR_P", "missing") is None
    assert mapping.get_third_party_device_info("UNKNOWN", "0.0.0.1") is None
    assert mapping.is_third_party_device("V_AIR_P") is True
    assert mapping.is_third_party_device("SL_SW_DM1") is False

    dimmer = mapping.get_versioned_device_info("SL_SW_DM1", "V1")
    assert dimmer is not None
    assert dimmer["third_party"] is False
    assert mapping.get_versioned_device_info("SL_SW_DM1", "missing") is None
    assert mapping.is_versioned_device("SL_SW_DM1") is True
    assert mapping.is_versioned_device("V_AIR_P") is False


def test_v_fresh_p_versions_follow_spec_appendix_3_6():
    """规格书第 90-91 页：V_FRESH_P 的 ver、编号与第三方设备型号。"""
    assert {
        version: (info["code"], info["model"])
        for version, info in mapping.THIRD_PARTY_DEVICES["V_FRESH_P"].items()
    } == {
        "0.0.0.3": ("000003", "KV11_RTU"),
        "0.0.0.8": ("000008", "CA-S2"),
        "0.0.0.9": ("000009", "TJ802"),
        "0.0.0.14": ("00000E", "ECSEAL-610X"),
        "0.0.0.16": ("000010", "FY-RS15ZDP2C"),
        "0.0.0.20": ("000014", "Q-TOUCH-E"),
        "0.0.0.22": ("000016", "NAVIEN-TAC550"),
        "0.0.0.23": ("000017", "KD-1-E"),
        "0.0.0.31": ("00001F", "CLP5DO"),
    }


def test_support_info_defaults_unknown_levels_and_preserves_flags():
    community = mapping.get_device_support_info({})
    assert community["support_level"] == "community"
    assert community["third_party"] is False
    assert community["experimental"] is False
    assert community["name"] == mapping.SUPPORT_LEVELS["community"]["name"]

    unknown = mapping.get_device_support_info(
        {"support_level": "future", "third_party": True, "experimental": True}
    )
    assert unknown["support_level"] == "future"
    assert unknown["third_party"] is True
    assert unknown["experimental"] is True
    assert unknown["name"] == mapping.SUPPORT_LEVELS["community"]["name"]


def test_bulk_queries_return_copies_with_metadata():
    all_devices = mapping.get_all_third_party_devices()
    assert all_devices == mapping.THIRD_PARTY_DEVICES
    assert all_devices is not mapping.THIRD_PARTY_DEVICES

    experimental = mapping.get_devices_by_support_level("experimental")
    assert experimental
    assert all(device["support_level"] == "experimental" for device in experimental)
    assert {"device_type", "version", "source"}.issubset(experimental[0])
    assert {device["source"] for device in experimental} <= {"third_party", "versioned"}

    daikin_devices = mapping.get_devices_by_manufacturer("daikin")
    assert daikin_devices
    assert all("daikin" in device["manufacturer"].lower() for device in daikin_devices)
    assert {"device_type", "version"}.issubset(daikin_devices[0])
    assert mapping.get_devices_by_manufacturer("no such manufacturer") == []


def test_validate_device_mapping_reports_current_statistics_and_recommendations():
    result = mapping.validate_device_mapping()

    assert result["valid"] is True
    assert result["errors"] == []
    assert result["warnings"] == []
    assert result["statistics"]["third_party_devices"] == sum(
        len(versions) for versions in mapping.THIRD_PARTY_DEVICES.values()
    )
    assert result["statistics"]["versioned_devices"] == sum(
        len(versions) for versions in mapping.VERSIONED_DEVICE_TYPES.values()
    )
    assert result["statistics"]["total_devices"] == (
        result["statistics"]["third_party_devices"]
        + result["statistics"]["versioned_devices"]
    )
    assert result["recommendations"] == ["实验性设备比例较高，建议加强稳定性测试"]


def test_validate_device_mapping_detects_malformed_temporary_mapping(monkeypatch):
    monkeypatch.setattr(
        mapping,
        "THIRD_PARTY_DEVICES",
        {
            "BROKEN": {
                "0.0.0.1": {
                    "code": "000001",
                    "model": "broken",
                    "third_party": True,
                    "support_level": "invalid",
                    "experimental": True,
                }
            }
        },
    )
    monkeypatch.setattr(
        mapping,
        "VERSIONED_DEVICE_TYPES",
        {"BROKEN_VERSIONED": {"V1": {"type": "broken", "third_party": False}}},
    )

    result = mapping.validate_device_mapping()

    assert result["valid"] is False
    assert any("缺少必需字段: name" in error for error in result["errors"])
    assert any("支持级别无效: invalid" in error for error in result["errors"])
    assert any("缺少必需字段: description" in error for error in result["errors"])
    assert result["statistics"] == {
        "third_party_devices": 1,
        "versioned_devices": 1,
        "experimental_devices": 1,
        "total_devices": 2,
        "support_levels": len(mapping.SUPPORT_LEVELS),
        "device_categories": 1,
    }


def test_module_main_self_check_prints_success(capsys):
    runpy.run_path(mapping.__file__, run_name="__main__")

    output = capsys.readouterr().out
    assert "LifeSmart第三方设备映射配置加载成功" in output
    assert "统计信息" in output
