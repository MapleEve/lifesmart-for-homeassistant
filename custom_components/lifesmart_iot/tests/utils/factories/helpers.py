"""Composite device factories, mock helpers, GEN2_DEVICE_FACTORIES and registry helpers."""

from copy import deepcopy
from typing import Any, Dict, List

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_SET_CONFIG,
)
from ..helpers import get_hub_id
from ._base import _device
from .outlets import (
    create_outdoor_plug_ot1,
    create_power_meter_plug,
    create_power_meter_plug_de,
    create_power_meter_plug_w,
    create_smart_plug,
    create_smart_plug_3c,
    create_smart_plug_de,
    create_smart_plug_uk,
    create_smart_plug_ul,
)
from .switches import (
    create_switch_cp1,
    create_switch_cp2,
    create_switch_cp3,
    create_switch_fe1,
    create_switch_fe2,
    create_switch_if1,
    create_switch_if2,
    create_switch_if3,
    create_switch_ol_w,
    create_switch_rc1,
    create_switch_rc2,
    create_switch_rc3,
    create_switch_sf_if1,
    create_switch_sf_if2,
    create_switch_sf_if3,
    create_switch_sf_rc,
    create_switch_sw_rc,
)
from .lights_covers import (
    create_curtain_motor,
    create_dimmer_light,
    create_rgbw_light,
)
from .sensors_climate import (
    create_door_sensor,
    create_environment_sensor,
    create_thermostat_panel,
)
from .locks_controllers import create_smart_lock


# ============================================================================
# === 组合工厂函数 ===
# ============================================================================


def create_core_devices() -> List[Dict[str, Any]]:
    """
    创建所有10个核心设备类型的设备实例。

    Returns:
        包含10个核心设备类型的设备列表
    """
    return [
        create_smart_plug(),
        create_power_meter_plug(),
        create_switch_if3(),
        create_dimmer_light(),
        create_rgbw_light(),
        create_environment_sensor(),
        create_door_sensor(),
        create_curtain_motor(),
        create_thermostat_panel(),
        create_smart_lock(),
    ]


# ============================================================================
# === 主要工厂函数 - 替代原有的create_mock_lifesmart_devices ===
# ============================================================================


def create_mock_lifesmart_devices() -> List[Dict[str, Any]]:
    """
    创建一个全面的模拟设备列表，覆盖所有平台的测试需求。
    这是原有复杂工厂系统的直接替代函数。

    Returns:
        list: 包含各种设备类型的完整设备列表
    """
    # 核心设备
    devices = create_core_devices()

    # 添加额外的测试设备
    devices.extend(create_additional_test_devices())

    return devices


def create_additional_test_devices() -> List[Dict[str, Any]]:
    """
    创建额外的测试设备以匹配原有覆盖范围。
    """
    additional_devices = []

    # 额外的开关设备 (用于特定测试)
    additional_devices.append(
        {
            "agt": get_hub_id(1),
            "me": "if3b2",  # test_helpers.py中的特定测试设备
            "devtype": "SL_SW_IF3",
            "fullCls": "SL_SW_IF3_V2",
            "name": "Test Switch IF3B2",
            "data": {
                "L1": {"type": CMD_TYPE_ON, "val": 1, "name": "TestL1", "v": 1},
                "L2": {"type": CMD_TYPE_OFF, "val": 0, "name": "TestL2", "v": 0},
                "L3": {"type": CMD_TYPE_ON, "val": 1, "name": "TestL3", "v": 1},
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    # 门锁电池传感器 (用于传感器测试)
    additional_devices.append(
        {
            "agt": get_hub_id(6),
            "me": "sensor_lock_battery",
            "devtype": "SL_LK_LS",
            "name": "Lock Battery Sensor",
            "data": {
                "EVTLO": {"val": 0},
                "ALM": {"val": 0},
                "BAT": {"val": 65, "v": 65},  # 电量65% - 主要的传感器数据
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    # 移动传感器
    additional_devices.append(
        {
            "agt": get_hub_id(6),
            "me": "SL_SC_MHW",
            "devtype": "SL_SC_MHW",
            "name": "Motion Sensor",
            "data": {
                "M": {"val": 1, "type": 0},  # 检测到运动
                "V": {"val": 82},  # 电池电量
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    # 水浸传感器
    additional_devices.append(
        {
            "agt": get_hub_id(6),
            "me": "SL_SC_WA",
            "devtype": "SL_SC_WA",
            "name": "Water Leak Sensor",
            "data": {
                "WA": {"val": 1, "type": 0},  # 检测到水
                "V": {"val": 78},  # 电池电量
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    return additional_devices


# ============================================================================
# === 保留的特殊设备工厂函数 (从原文件直接提取) ===
# ============================================================================


def create_mock_device_single_io_rgb_light() -> Dict[str, Any]:
    """
    提供一个标准的单路I/O RGB灯控设备的模拟数据。
    """
    from ..constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["single_io_rgb_light"]
    return {
        "agt": device_ids["agt"],
        "me": device_ids["me"],
        "devtype": "SL_SC_RGB",
        "name": "Single IO RGB Single Test",
        "data": {"RGB": {"type": CMD_TYPE_ON, "val": 0x64010203}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_mock_device_spot_rgb_light() -> Dict[str, Any]:
    """
    提供一个标准的RGB射灯设备的模拟数据。
    """
    from ..constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["spot_rgb_light"]
    return {
        "agt": device_ids["agt"],
        "me": device_ids["me"],
        "devtype": "SL_SPOT",
        "name": "Spot RGB Single Test",
        "data": {"RGB": {"type": CMD_TYPE_ON, "val": 0xFF8040}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_mock_device_dual_io_rgbw_light() -> Dict[str, Any]:
    """
    提供一个标准的双路I/O RGBW灯控设备的模拟数据。
    """
    from ..constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["dual_io_rgbw_light"]
    return {
        "agt": device_ids["agt"],
        "me": device_ids["me"],
        "devtype": "SL_CT_RGBW",
        "name": "Dual IO RGBW Single Test",
        "data": {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0080},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# ============================================================================
# === Mock object factory helpers ===
# ============================================================================


def create_mock_oapi_client(*, spec=None):
    """
    创建正确配置的OAPI客户端mock，区分同步和异步方法。
    """
    from unittest.mock import AsyncMock, MagicMock
    from ..constants import DEFAULT_TEST_VALUES

    # 创建带有spec的mock客户端
    mock_client = MagicMock(spec=spec) if spec else MagicMock()

    # 异步方法使用AsyncMock
    mock_client.async_refresh_token = AsyncMock()
    mock_client.async_get_all_devices = AsyncMock()
    mock_client.login_async = AsyncMock()
    mock_client.async_get_scene_list = AsyncMock(return_value=[])

    # 同步方法使用普通Mock（返回值）
    mock_client.get_wss_url = MagicMock(return_value=DEFAULT_TEST_VALUES["wss_url"])
    mock_client.generate_wss_auth = MagicMock(
        return_value=DEFAULT_TEST_VALUES["wss_auth"]
    )

    # 设置默认的成功响应
    mock_client.async_refresh_token.return_value = {
        "usertoken": DEFAULT_TEST_VALUES["usertoken"],
        "expiredtime": 9999999999,
    }
    mock_client.async_get_all_devices.return_value = []
    mock_client.login_async.return_value = {
        "usertoken": DEFAULT_TEST_VALUES["usertoken"],
        "userid": DEFAULT_TEST_VALUES["userid"],
        "region": DEFAULT_TEST_VALUES["region"],
    }

    # 为测试兼容性添加_mock_*属性别名
    mock_client._mock_get_all_devices = mock_client.async_get_all_devices
    mock_client._mock_refresh_token = mock_client.async_refresh_token

    return mock_client


def create_mock_config_data() -> Dict[str, Any]:
    """
    创建标准的模拟配置数据。
    """
    from homeassistant import config_entries
    from homeassistant.const import CONF_REGION, CONF_TYPE
    from custom_components.lifesmart_iot.core.const import (
        CONF_LIFESMART_APPKEY,
        CONF_LIFESMART_APPTOKEN,
        CONF_LIFESMART_USERID,
        CONF_LIFESMART_USERTOKEN,
    )
    from ..constants import DEFAULT_TEST_VALUES

    return {
        CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
        CONF_LIFESMART_APPKEY: DEFAULT_TEST_VALUES["appkey"],
        CONF_LIFESMART_APPTOKEN: DEFAULT_TEST_VALUES["apptoken"],
        CONF_LIFESMART_USERID: DEFAULT_TEST_VALUES["userid"],
        CONF_LIFESMART_USERTOKEN: DEFAULT_TEST_VALUES["usertoken"],
        CONF_REGION: DEFAULT_TEST_VALUES["region"],
    }


def create_mock_oapi_client_with_devices(devices_list: List[Dict[str, Any]] = None):
    """
    创建带有预配置设备列表的OAPI客户端mock。
    """
    mock_client = create_mock_oapi_client()

    if devices_list is None:
        devices_list = []

    mock_client.async_get_all_devices.return_value = devices_list
    return mock_client


def create_mock_failed_oapi_client():
    """
    创建模拟失败场景的OAPI客户端mock。
    """
    mock_client = create_mock_oapi_client()

    # 设置失败响应
    mock_client.async_refresh_token.return_value = False
    mock_client.login_async.return_value = False
    mock_client.async_get_all_devices.side_effect = Exception("Connection failed")

    return mock_client


GEN2_DEVICE_FACTORIES = {
    "SL_OL": create_smart_plug,
    "SL_OL_3C": create_smart_plug_3c,
    "SL_OL_DE": create_smart_plug_de,
    "SL_OL_UK": create_smart_plug_uk,
    "SL_OL_UL": create_smart_plug_ul,
    "OD_WE_OT1": create_outdoor_plug_ot1,
    "SL_OE_3C": create_power_meter_plug,
    "SL_OE_DE": create_power_meter_plug_de,
    "SL_OE_W": create_power_meter_plug_w,
    "SL_SF_RC": create_switch_sf_rc,
    "SL_SW_RC": create_switch_sw_rc,
    "SL_SW_IF3": create_switch_if3,
    "SL_SF_IF3": create_switch_sf_if3,
    "SL_SW_CP3": create_switch_cp3,
    "SL_SW_RC3": create_switch_rc3,
    "SL_SW_IF2": create_switch_if2,
    "SL_SF_IF2": create_switch_sf_if2,
    "SL_SW_CP2": create_switch_cp2,
    "SL_SW_FE2": create_switch_fe2,
    "SL_SW_RC2": create_switch_rc2,
    "SL_SW_IF1": create_switch_if1,
    "SL_SF_IF1": create_switch_sf_if1,
    "SL_SW_CP1": create_switch_cp1,
    "SL_SW_FE1": create_switch_fe1,
    "SL_OL_W": create_switch_ol_w,
    "SL_SW_RC1": create_switch_rc1,
    "SL_LI_WW": create_dimmer_light,
    "SL_CT_RGBW": create_rgbw_light,
    "SL_LI_RGBW": lambda: _device(
        "single_io_rgbw_single_test",
        "SL_LI_RGBW",
        "Single IO RGBW Single Test",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0080},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    ),
    "SL_SC_RGB": create_mock_device_single_io_rgb_light,
    "SL_SPOT": create_mock_device_spot_rgb_light,
    "OD_WE_QUAN": lambda: _device(
        "quantum_light",
        "OD_WE_QUAN",
        "Quantum Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 100},
            "P2": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
        },
    ),
    "SL_LI_GD1": lambda: _device(
        "wall_dimmer_light",
        "SL_LI_GD1",
        "Wall Dimmer Light",
        {"P1": {"type": CMD_TYPE_ON, "val": 100}, "P2": {"val": 0}, "P3": {"val": 100}},
    ),
    "SL_LI_UG1": lambda: _device(
        "outdoor_light",
        "SL_LI_UG1",
        "Outdoor Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 100 << 24},
            "P2": {"val": 100},
            "P3": {"val": 0},
            "P4": {"v": 100, "val": 100},
        },
    ),
    "MSL_IRCTL": lambda: _device(
        "spot_rgbw_light",
        "MSL_IRCTL",
        "Spot RGBW Light",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0080},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    ),
    "SL_SC_THL": create_environment_sensor,
    "SL_SC_G": create_door_sensor,
    "SL_SC_MHW": lambda: _device(
        "SL_SC_MHW", "SL_SC_MHW", "Motion Sensor", {"M": {"val": 1}, "V": {"val": 82}}
    ),
    "SL_SC_WA": lambda: _device(
        "SL_SC_WA",
        "SL_SC_WA",
        "Water Leak Sensor",
        {"WA": {"val": 1}, "V": {"val": 78}},
    ),
    "SL_LK_LS": create_smart_lock,
    "SL_SC_BB": lambda: _device(
        "SL_SC_BB",
        "SL_SC_BB",
        "Button Switch",
        {"B": {"type": 1, "val": 1}, "V": {"val": 95, "v": 80}},
    ),
    "SL_P_B": lambda: _device(
        "SL_P_B", "SL_P_B", "Button", {"B": {"val": 1}, "V": {"val": 95}}
    ),
    "SL_DOOYA": create_curtain_motor,
    "SL_ETDOOR": lambda: _device(
        "SL_ETDOOR",
        "SL_ETDOOR",
        "Garage Door",
        {
            # 规格 PDF 第 69 页：P1 灯光、P2 车库门状态、P3 车库门控制
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_SET_CONFIG, "val": 0},
        },
    ),
    "SL_SW_WIN": lambda: _device(
        "SL_SW_WIN", "SL_SW_WIN", "Generic Cover", {"P1": {"val": 50}}
    ),
    "SL_NATURE": create_thermostat_panel,
    "V_AIR_P": lambda: _device(
        "V_AIR_P",
        "V_AIR_P",
        "Central Air Board",
        {
            "O": {"type": CMD_TYPE_ON, "val": 1},
            "MODE": {"val": 4},
            "F": {"val": 45},
            "T": {"v": 23.5, "val": 235},
            "tT": {"v": 24.0, "val": 240},
        },
    ),
    "SL_CP_DN": lambda: _device(
        "SL_CP_DN",
        "SL_CP_DN",
        "Floor Heat",
        {
            "P1": {"type": CMD_TYPE_ON, "val": (1 << 31) | 1},
            "P2": {"val": 1},
            "P3": {"v": 23.0, "val": 230},
            "P4": {"v": 21.5, "val": 215},
        },
    ),
    "SL_CP_AIR": lambda: create_mock_device_climate_fancoil(),
    "SL_P": lambda: _device(
        "SL_P",
        "SL_P",
        "Generic P Switch",
        {
            # Gen2 SL_P mode selector: (P1 >> 24) & 0xe in [8, 10] means switch mode.
            "P1": {"type": CMD_TYPE_ON, "val": 8 << 24},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 1},
        },
    ),
    "SL_P_SW": lambda: _device(
        "SL_P_SW",
        "SL_P_SW",
        "Nine Switch",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 1},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_ON, "val": 1},
            "P4": {"type": CMD_TYPE_OFF, "val": 0},
            "P5": {"type": CMD_TYPE_ON, "val": 1},
            "P6": {"type": CMD_TYPE_OFF, "val": 0},
            "P7": {"type": CMD_TYPE_ON, "val": 1},
            "P8": {"type": CMD_TYPE_OFF, "val": 0},
            "P9": {"type": CMD_TYPE_ON, "val": 1},
        },
    ),
}


# Explicit factory aliases. Alias keys must be real DEVICE_SPECS_DATA keys and
# must point to factories that return the real target devtype. Keep empty unless
# a documented production alias exists; do not use this to hide fixture drift.
GEN2_FACTORY_ALIASES: Dict[str, str] = {}


def create_gen2_devices(gen2_keys: List[str]) -> List[Dict[str, Any]]:
    """Create direct Gen2/current device dicts for explicit test devtype keys."""
    seen: Dict[str, int] = {}
    devices: List[Dict[str, Any]] = []
    for gen2_key in gen2_keys:
        occurrence = seen.get(gen2_key, 0)
        seen[gen2_key] = occurrence + 1
        device = GEN2_DEVICE_FACTORIES[gen2_key]()
        if occurrence:
            device = _with_distinct_identity(device, occurrence + 1)
        devices.append(device)
    return devices


def _with_distinct_identity(device: Dict[str, Any], ordinal: int) -> Dict[str, Any]:
    """Return a current-spec Gen2 fixture instance with distinct HA identity.

    The first fixture instance remains byte-for-byte as defined by its factory.
    Repeated instances keep the same official devtype/fullCls and IO payload, but
    receive a unique current device id/name so Home Assistant does not collapse
    them as duplicate entities during focused platform tests.
    """
    distinct = deepcopy(device)
    if "me" not in distinct or "name" not in distinct:
        raise KeyError(
            "_with_distinct_identity 需要完整 fixture 的 me/name 字段；"
            "不能默认从 devtype/device 派生身份以掩盖残缺 fixture。"
        )
    base_me = distinct["me"]
    base_name = distinct["name"]
    distinct["me"] = f"{base_me}_{ordinal}"
    distinct["name"] = f"{base_name} {ordinal}"
    return distinct


def create_mock_device_climate_fancoil() -> Dict[str, Any]:
    from ..constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["climate_fancoil"]
    return _device(
        device_ids["me"],
        "SL_CP_AIR",
        "Fan Coil Thermostat",
        {
            "P1": {"type": CMD_TYPE_ON, "val": (1 << 15) | (1 << 13)},
            "P4": {"v": 25.0, "val": 250},
            "P5": {"v": 23.5, "val": 235},
        },
    )


def create_traditional_switch_devices() -> List[Dict[str, Any]]:
    return [create_switch_if3()]


def create_advanced_switch_devices() -> List[Dict[str, Any]]:
    return [_with_distinct_identity(create_switch_if3(), 2)]


def create_smart_plug_devices() -> List[Dict[str, Any]]:
    return [create_smart_plug()]


def create_power_meter_plug_devices() -> List[Dict[str, Any]]:
    return [create_power_meter_plug()]


def create_dimmer_light_devices() -> List[Dict[str, Any]]:
    return [create_dimmer_light()]


def create_rgbw_light_devices() -> List[Dict[str, Any]]:
    return [create_rgbw_light()]


def create_quantum_light_devices() -> List[Dict[str, Any]]:
    return [GEN2_DEVICE_FACTORIES["OD_WE_QUAN"]()]


def create_environment_sensor_devices() -> List[Dict[str, Any]]:
    return [create_environment_sensor()]


def create_gas_sensor_devices() -> List[Dict[str, Any]]:
    return [
        _device(
            "gas_sensor",
            "SL_SC_CP",
            "Gas Sensor",
            {
                "P1": {"v": 100, "val": 100},
                "P2": {"val": 100},
                "P3": {"type": CMD_TYPE_OFF, "val": 0},
            },
        )
    ]


def create_specialized_sensor_devices() -> List[Dict[str, Any]]:
    return [
        _device(
            "co2_tvoc_sensor",
            "SL_SC_CQ",
            "CO2 TVOC Sensor",
            {
                "P1": {"v": 23.5, "val": 235},
                "P2": {"v": 65.2, "val": 652},
                "P3": {"v": 800, "val": 800},
                "P4": {"v": 0.3, "val": 3},
                "P5": {"v": 85, "val": 85},
                "P6": {"v": 5, "val": 5},
            },
        )
    ]


def create_air_purifier_devices() -> List[Dict[str, Any]]:
    return [_device("air_purifier", "SL_P_A", "Air Purifier", {"P1": {"val": 1}})]


def create_virtual_test_devices() -> List[Dict[str, Any]]:
    return [_device("virtual_test", "SL_SCENE", "Virtual Test Device", {})]


def create_mock_config_data_with_validation() -> Dict[str, Any]:
    """Return the standard mock config data used by integration tests."""
    return create_mock_config_data()
