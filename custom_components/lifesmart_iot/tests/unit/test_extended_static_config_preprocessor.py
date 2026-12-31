"""ExtendedStaticConfigPreprocessor unit tests."""

import copy
from typing import Any, Dict

import pytest

from custom_components.lifesmart_iot.core.config.extended_static_config_preprocessor import (
    DeviceSpecProcessor,
    ExtendedStaticConfigPreprocessor,
)


class TestExtendedStaticConfigPreprocessor:
    """Preprocessor tests."""

    @pytest.fixture
    def sample_gen2_device_data(self) -> Dict[str, Any]:
        """PURE UNIT/SYNTHETIC input fixture，不作为 release-positive。"""
        return {
            "TEST_SWITCH": {
                "name": "测试开关",
                "category": "switch",
                "platforms": {
                    "switch": {
                        "io_configs": {
                            "P1": {
                                "description": "开关控制",
                                "rw": "RW",
                                "data_type": "binary_switch",
                            }
                        }
                    }
                },
            },
            "TEST_DYNAMIC": {
                "name": "测试动态设备",
                "category": "climate",
                "dynamic": True,
                "platforms": {},
                "switch_mode": {
                    "condition": "P5&0xFF==1",
                    "switch": {"P1": {"data_type": "binary_switch"}},
                },
                "climate_mode": {
                    "condition": "P5&0xFF in [3,6]",
                    "climate": {
                        "P4": {
                            "description": "T当前温度",
                            "rw": "R",
                            "data_type": "temperature",
                        }
                    },
                },
            },
            "TEST_VERSIONED": {
                "name": "测试版本设备",
                "category": "switch",
                "platforms": {},
                "version_required": True,
                "version_modes": {
                    "V1": {
                        "name": "测试版本设备 V1",
                        "platforms": {
                            "switch": {
                                "io_configs": {
                                    "P1": {
                                        "description": "开关控制",
                                        "rw": "RW",
                                        "data_type": "binary_switch",
                                    }
                                }
                            }
                        },
                    }
                },
            },
            "_metadata": {"note": "explicit non-device entry"},
            "cam": {"note": "lowercase appendix/example entry"},
        }

    @pytest.fixture
    def preprocessor(self, sample_gen2_device_data):
        return ExtendedStaticConfigPreprocessor(sample_gen2_device_data)

    def test_init_has_no_legacy_format_state(self, sample_gen2_device_data):
        preprocessor = ExtendedStaticConfigPreprocessor(sample_gen2_device_data)

        assert preprocessor.raw_data == sample_gen2_device_data
        assert isinstance(preprocessor.static_configs, dict)
        assert not hasattr(preprocessor, "config_format")
        assert not hasattr(preprocessor, "_SPECIAL_DEVICE_FEATURES")
        assert not hasattr(preprocessor, "_COVER_POSITIONING_MAP")
        assert not hasattr(preprocessor, "_VERSIONED_DEVICE_CONFIG")

    def test_generate_static_configs_accepts_only_gen2_devices(self, preprocessor):
        configs = preprocessor.generate_static_configs()

        assert set(configs) == {"TEST_SWITCH", "TEST_DYNAMIC", "TEST_VERSIONED"}
        assert configs["TEST_SWITCH"]["platforms"]["switch"]["P1"]["rw"] == "RW"

    def test_generate_static_configs_ignores_explicit_non_device_entries(
        self, preprocessor
    ):
        configs = preprocessor.generate_static_configs()
        stats = preprocessor.get_preprocessing_stats()

        assert "_metadata" not in configs
        assert "cam" not in configs
        assert stats["ignored_non_device_entries"] == 2
        assert stats["total_devices"] == 3
        assert "legacy_devices" not in stats
        assert "virtual_subdevices" not in stats

    def test_virtual_test_is_explicit_test_only_non_device_entry(self):
        data = {
            "VIRTUAL_TEST": {
                "name": "虚拟测试设备",
                "sensor": {
                    "TEST": {
                        "description": "hs",
                        "data_type": "generic",
                    }
                },
            },
            "REAL_DEVICE": {
                "name": "真实设备",
                "category": "switch",
                "platforms": {},
            },
        }

        preprocessor = ExtendedStaticConfigPreprocessor(data)
        configs = preprocessor.generate_static_configs()
        stats = preprocessor.get_preprocessing_stats()

        assert set(configs) == {"REAL_DEVICE"}
        assert stats["ignored_non_device_entries"] == 1
        assert stats["total_devices"] == 1

    def test_dynamic_modes_use_gen2_processor(self, preprocessor):
        configs = preprocessor.generate_static_configs()
        dynamic_config = configs["TEST_DYNAMIC"]

        assert dynamic_config["_features"]["is_dynamic"] is True
        assert set(dynamic_config["_mode_configs"]) == {"switch_mode", "climate_mode"}
        assert dynamic_config["_mode_configs"]["switch_mode"]["condition"] == {
            "type": "expression",
            "expression": "P5&0xFF==1",
            "evaluation_method": "bitwise_and",
            "field": "P5",
            "mask": 255,
            "bitwise_and": 255,
            "value": 1,
        }

    def test_version_modes_do_not_expand_legacy_version_constants(self, preprocessor):
        configs = preprocessor.generate_static_configs()

        assert "TEST_VERSIONED" in configs
        assert "TEST_VERSIONED_V1" not in configs
        assert set(configs["TEST_VERSIONED"]["_version_configs"]) == {"V1"}

    def test_version_modes_merge_overrides_onto_root_platforms(self):
        """PURE UNIT/SYNTHETIC 输入：版本差异覆盖的合并规则（plan-a1 §3.1）。

        被替换的 IO 留在原位，新增 IO 接在平台末尾，新增平台接在基础平台之后；
        版本 model 推导为 ``<devtype>_<Vn>``；一个版本的覆盖不改根级与其他版本。
        """
        data = {
            "TEST_MERGE": {
                "name": "测试合并设备",
                "category": "switch",
                "platforms": {
                    "switch": {"io_configs": {"L1": {"rw": "RW"}, "L2": {"rw": "RW"}}},
                    "sensor": {"io_configs": {"T": {"rw": "R"}}},
                },
                "version_required": False,
                "version_modes": {
                    "V1": {
                        "name": "测试合并设备 V1",
                        "platforms": {
                            "switch": {
                                "io_configs": {
                                    "L1": {"rw": "R"},
                                    "L3": {"rw": "RW"},
                                }
                            },
                            "light": {"io_configs": {"P1": {"rw": "RW"}}},
                        },
                    },
                    "V2": {"name": "测试合并设备 V2"},
                },
            }
        }

        config = ExtendedStaticConfigPreprocessor(data).generate_static_configs()[
            "TEST_MERGE"
        ]
        v1 = config["_version_configs"]["V1"]
        v2 = config["_version_configs"]["V2"]

        assert list(v1["platforms"]) == ["switch", "sensor", "light"]
        assert list(v1["platforms"]["switch"].items()) == [
            ("L1", {"rw": "R"}),
            ("L2", {"rw": "RW"}),
            ("L3", {"rw": "RW"}),
        ]
        assert list(v1["platforms"]["sensor"].items()) == [("T", {"rw": "R"})]
        assert list(v1["platforms"]["light"].items()) == [("P1", {"rw": "RW"})]
        assert v1["model"] == "TEST_MERGE_V1"

        expected_root = [
            ("switch", [("L1", {"rw": "RW"}), ("L2", {"rw": "RW"})]),
            ("sensor", [("T", {"rw": "R"})]),
        ]
        for platforms in (config["platforms"], v2["platforms"]):
            assert [
                (platform, list(io_configs.items()))
                for platform, io_configs in platforms.items()
            ] == expected_root
        assert v2["model"] == "TEST_MERGE_V2"

    def test_no_legacy_processing_methods_remain(self, preprocessor):
        assert not hasattr(preprocessor, "_process_legacy_device")
        assert not hasattr(preprocessor, "_extract_legacy_features")
        assert not hasattr(preprocessor, "_process_legacy_dynamic_modes")
        assert not hasattr(preprocessor, "_get_virtual_subdevice_type")

    def test_spec_processor_condition_parser_supports_list_condition(self):
        processor = DeviceSpecProcessor()
        condition = processor._extract_static_condition(
            {"condition": "P5&0xFF in [3,6]"}
        )

        assert condition["field"] == "P5"
        assert condition["values"] == [3, 6]
        assert condition["evaluation_method"] == "bitwise_and"

    def test_dynamic_modes_merge_only_root_sensor_and_never_mutate_raw_config(self):
        """PURE UNIT/SYNTHETIC 输入：SL_JEMA 形态的根级 platforms 合并规则。

        根级 ``sensor`` IO（模式选择/状态元数据）并入每个模式；根级 ``switch``
        ``P2-P4`` 不得漏入自行声明了 ``switch: P8-P10`` 的 free/cover 模式；预处理
        不改写传入的 raw_config。
        """

        def _switch() -> Dict[str, Any]:
            return {"data_type": "binary_switch", "processor_type": "type_bit_0_switch"}

        data = {
            "TEST_JEMA": {
                "name": "测试HA控制器",
                "category": "cover",
                "dynamic": True,
                "cover_features": {
                    "control_modes": {
                        "free_mode": {
                            "condition": "(P1>>24)&0xe == 0",
                            "switch": {"P8": _switch(), "P9": _switch()},
                        },
                        "cover_mode": {
                            "condition": "(P1>>24)&0xe in [2,4,6]",
                            "cover": {"P2": {"processor_type": "type_bit_0_switch"}},
                            "switch": {"P8": _switch(), "P9": _switch()},
                        },
                        "switch_mode": {
                            "condition": "(P1>>24)&0xe in [8,10]",
                            "switch": {
                                "P2": _switch(),
                                "P3": _switch(),
                                "P8": _switch(),
                                "P9": _switch(),
                            },
                        },
                    }
                },
                "platforms": {
                    "switch": {
                        "io_configs": {
                            "P2": _switch(),
                            "P3": _switch(),
                            "P4": _switch(),
                            "P8": _switch(),
                            "P9": _switch(),
                        }
                    },
                    "sensor": {
                        "io_configs": {"P1": {"processor_type": "direct_value"}}
                    },
                },
            }
        }
        snapshot = copy.deepcopy(data)

        config = ExtendedStaticConfigPreprocessor(data).generate_static_configs()[
            "TEST_JEMA"
        ]
        modes = config["_mode_configs"]

        assert data == snapshot
        assert set(modes["free_mode"]["platforms"]["switch"]) == {"P8", "P9"}
        assert set(modes["cover_mode"]["platforms"]["switch"]) == {"P8", "P9"}
        assert set(modes["switch_mode"]["platforms"]["switch"]) == {
            "P2",
            "P3",
            "P8",
            "P9",
        }
        for mode in modes.values():
            assert set(mode["platforms"]["sensor"]) == {"P1"}
        assert modes["free_mode"]["condition"]["value"] == 0
        assert modes["cover_mode"]["condition"]["values"] == [2, 4, 6]
