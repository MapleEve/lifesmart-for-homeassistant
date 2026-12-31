"""SL_SW_DM1 规格 processor_type 与 binary_sensor 配置查找测试（A3a-0）。

输入值只取规格基线 PDF（LifeSmart 智慧设备规格属性说明 v2.32）中的示例或定义。
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from custom_components.lifesmart_iot.core.config import (
    extended_static_config_preprocessor as preprocessor_module,
)
from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.data.processors.logic_processors import (
    process_io_data,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.typed_factories import create_dimmer_motion_controller_v1


@pytest.fixture(scope="module")
def dm1_version_configs() -> dict[str, Any]:
    """预处理输出中 SL_SW_DM1 的各版本静态配置。"""
    static_configs = preprocessor_module.ExtendedStaticConfigPreprocessor(
        copy.deepcopy(DEVICE_SPECS_DATA)
    ).generate_static_configs()
    return static_configs["SL_SW_DM1"]["_version_configs"]


def _io_config(
    version_configs: dict[str, Any], version: str, platform: str, io_key: str
) -> dict[str, Any]:
    return version_configs[version]["platforms"][platform][io_key]


def test_v1_binary_sensor_p3_motion_status(dm1_version_configs):
    """p14 P3 移动检测：0 没有检测到移动，1 有检测到移动。"""
    io_config = _io_config(dm1_version_configs, "V1", "binary_sensor", "P3")

    assert process_io_data(io_config, {"val": 0}) is False
    assert process_io_data(io_config, {"val": 1}) is True


def test_v1_number_p2_indicator_brightness(dm1_version_configs):
    """p14 P2 指示灯：示例 val=12825（开 50、关 25）。"""
    io_config = _io_config(dm1_version_configs, "V1", "number", "P2_on_brightness")

    assert process_io_data(io_config, {"type": 129, "val": 12825}) == 12825


def test_v2_number_p2_indicator_brightness(dm1_version_configs):
    """p23 V2 P2 指示灯：与 V1 同一示例 val=12825。"""
    io_config = _io_config(dm1_version_configs, "V2", "number", "P2_on_brightness")

    assert process_io_data(io_config, {"type": 129, "val": 12825}) == 12825


def test_v1_number_p5_dimming_config(dm1_version_configs):
    """p15 bit16-23 最小亮度、bit24-31 最大亮度；p16 例：最小 50、最大 150。"""
    io_config = _io_config(dm1_version_configs, "V1", "number", "P5_min_brightness")
    raw_val = (150 << 24) | (50 << 16)

    assert process_io_data(io_config, {"type": 0, "val": raw_val}) == raw_val


def test_v1_number_p6_dynamic_config(dm1_version_configs):
    """p16 例：bit0-7 动态锁定时间的值为 60。"""
    io_config = _io_config(dm1_version_configs, "V1", "number", "P6_lock_time")

    assert process_io_data(io_config, {"type": 0, "val": 60}) == 60


def test_v1_fullcls_binary_sensor_p3_config_lookup():
    """p14/p6：fullCls=SL_SW_DM1_V1 的设备按 V1 取 P3 配置（LR7-13）。"""
    io_config = get_device_resolver().get_platform_config(
        create_dimmer_motion_controller_v1(), "binary_sensor"
    )["P3"]

    assert io_config["processor_type"] == "motion_sensor"
    assert io_config["device_class"] == "motion"
