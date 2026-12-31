"""
测试 LifeSmart 二元传感器平台。

此测试套件提供全面的功能验证，包括：
- 实体创建和设备过滤逻辑
- 设备类别识别和状态解析
- 实时更新和全局刷新处理
- 特殊设备类型的逻辑（门锁、按钮、温控器等）
- 属性解析和错误处理
- 边界条件和异常情况
"""

import copy
import logging
from contextlib import asynccontextmanager
from unittest.mock import MagicMock

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.const import (
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
    MANUFACTURER,
)
from custom_components.lifesmart_iot.binary_sensor import (
    LifeSmartBinarySensor,
    build_binary_sensor_description,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from ..utils.typed_factories import create_gen2_devices, create_mock_config_data
from ..utils.helpers import (
    async_return_to_table,
    attach_hub,
    create_mock_hub,
    current_table,
    find_test_device,
    get_attached_hub,
    get_hub_id,
    get_loaded_entry_id,
    patched_hub_setup,
    set_hub_devices,
)


@pytest.fixture(autouse=True)
def patch_binary_sensor_attribute_processor(monkeypatch):
    """Bridge the current O(1) attribute processor call shape for this platform test."""
    from custom_components.lifesmart_iot.core.data.processors import io_processors

    original_process_io_attributes = io_processors.process_io_attributes

    def compatible_process_io_attributes(*args):
        if len(args) == 5:
            _devtype, _sub_key, io_config, raw_data, current_state = args
            return original_process_io_attributes(io_config, raw_data, current_state)
        return original_process_io_attributes(*args)

    monkeypatch.setattr(
        io_processors, "process_io_attributes", compatible_process_io_attributes
    )


@pytest.fixture
def mock_binary_sensor_devices_only():
    """Current Gen2 devices that expose binary_sensor IOs."""
    return create_gen2_devices(["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"])


# ==================== 测试数据 ====================


def generate_binary_sensor_test_cases():
    """从工厂数据动态生成二进制传感器测试参数"""
    devices = create_gen2_devices(["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"])
    test_cases = []

    # 预定义每种设备类型和子键对应的设备类型和期望状态
    device_mappings = {
        ("SL_SC_G", "G"): (BinarySensorDeviceClass.DOOR, STATE_ON),  # 门传感器
        ("SL_SC_MHW", "M"): (BinarySensorDeviceClass.MOTION, STATE_ON),  # 动态感应器
        ("SL_SC_WA", "WA"): (BinarySensorDeviceClass.MOISTURE, STATE_ON),  # 水浸传感器
        ("SL_LK_LS", "ALM"): (
            BinarySensorDeviceClass.PROBLEM,
            STATE_ON,
        ),  # 智能门锁报警
        ("SL_LK_LS", "EVTLO"): (BinarySensorDeviceClass.LOCK, STATE_ON),  # 门锁开关
    }

    for device in devices:
        devtype = device.get("devtype")
        me = device.get("me")
        data = device.get("data", {})

        for (target_devtype, sub_key), (
            device_class,
            expected_state,
        ) in device_mappings.items():
            if devtype == target_devtype and sub_key in data:
                test_cases.append((me, sub_key, device_class, expected_state))
                break  # 只添加第一个匹配的设备

    return test_cases


# 生成测试参数
BINARY_SENSOR_TEST_CASES = generate_binary_sensor_test_cases()


def generate_state_parsing_test_cases():
    """生成状态解析测试参数"""
    devices = create_gen2_devices(["SL_SC_G", "SL_SC_MHW", "SL_SC_WA"])
    test_cases = []

    # 预定义状态测试场景
    state_scenarios = [
        (
            "SL_SC_G",
            "G",
            [
                ({"val": 0}, True),  # 门开
                ({"val": 1}, False),  # 门关
            ],
        ),
        (
            "SL_SC_MHW",
            "M",
            [
                ({"val": 1}, True),  # 检测到运动
                ({"val": 0}, False),  # 未检测到运动
            ],
        ),
        (
            "SL_SC_WA",
            "WA",
            [
                ({"val": 1}, True),  # 检测到水
                ({"val": 0}, False),  # 未检测到水
            ],
        ),
    ]

    for device in devices:
        devtype = device.get("devtype")
        me = device.get("me")
        data = device.get("data", {})

        for target_devtype, sub_key, scenarios in state_scenarios:
            if devtype == target_devtype and sub_key in data:
                for test_data, expected_state in scenarios:
                    test_cases.append((me, sub_key, test_data, expected_state))
                break  # 只添加第一个匹配的设备

    return test_cases


# 生成状态解析测试参数
STATE_PARSING_TEST_CASES = generate_state_parsing_test_cases()

# 设备类型和子设备映射
DEVICE_TYPE_MAPPINGS = {
    # 门窗感应器
    "SL_SC_G": {"device_class": BinarySensorDeviceClass.DOOR, "sub_keys": ["G"]},
    "SL_SC_GS": {
        "device_class": BinarySensorDeviceClass.VIBRATION,
        "sub_keys": ["AXS", "P1"],
    },
    # 动态感应器
    "SL_SC_MHW": {"device_class": BinarySensorDeviceClass.MOTION, "sub_keys": ["M"]},
    # 水浸传感器
    "SL_SC_WA": {"device_class": BinarySensorDeviceClass.MOISTURE, "sub_keys": ["WA"]},
    # 云防系列
    "bs_defed": {"device_class": BinarySensorDeviceClass.MOTION, "sub_keys": ["M"]},
    # 烟雾感应器
    "bs_smoke": {"device_class": BinarySensorDeviceClass.SMOKE, "sub_keys": ["P1"]},
    # 人体存在感应器
    "bs_radar": {"device_class": BinarySensorDeviceClass.OCCUPANCY, "sub_keys": ["P1"]},
    # 门锁
    "SL_LK_LS": {
        "device_classes": {
            "ALM": BinarySensorDeviceClass.PROBLEM,
            "EVTLO": BinarySensorDeviceClass.LOCK,
        },
        "sub_keys": ["ALM", "EVTLO"],
    },
}

# 状态测试用例
STATE_TEST_CASES = [
    # 门窗感应器 - G键：0=开，其他=关
    {"devices": "SL_SC_G", "sub_key": "G", "test_data": {"val": 0}, "expected": True},
    {"devices": "SL_SC_G", "sub_key": "G", "test_data": {"val": 1}, "expected": False},
    # 动态感应器 - M键：非0=检测到
    {"devices": "SL_SC_MHW", "sub_key": "M", "test_data": {"val": 1}, "expected": True},
    {
        "devices": "SL_SC_MHW",
        "sub_key": "M",
        "test_data": {"val": 0},
        "expected": False,
    },
    # 水浸传感器 - WA键：非0=检测到水
    {"devices": "SL_SC_WA", "sub_key": "WA", "test_data": {"val": 1}, "expected": True},
    {
        "devices": "SL_SC_WA",
        "sub_key": "WA",
        "test_data": {"val": 0},
        "expected": False,
    },
    # 烟雾感应器 - P1键：非0=检测到烟雾
    {"devices": "bs_smoke", "sub_key": "P1", "test_data": {"val": 1}, "expected": True},
    {
        "devices": "bs_smoke",
        "sub_key": "P1",
        "test_data": {"val": 0},
        "expected": False,
    },
    # 人体存在感应器 - P1键：非0=检测到人体
    {"devices": "bs_radar", "sub_key": "P1", "test_data": {"val": 1}, "expected": True},
    {
        "devices": "bs_radar",
        "sub_key": "P1",
        "test_data": {"val": 0},
        "expected": False,
    },
]

# 按钮事件测试用例
BUTTON_EVENT_CASES = [
    {"val": 1, "event_name": "single_click"},
    {"val": 2, "event_name": "double_click"},
    {"val": 255, "event_name": "long_press"},
]


# ==================== 实体创建和设置测试 ====================


class TestBinarySensorSetup:
    """测试二元传感器平台的设置和实体创建。"""

    @pytest.mark.asyncio
    async def test_setup_creates_expected_entities(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试设置过程创建了所有预期的实体。"""
        entity_registry = er.async_get(hass)

        # 获取所有二进制传感器实体
        created_entities = {
            entry.entity_id
            for entry in entity_registry.entities.values()
            if entry.platform == DOMAIN and entry.domain == BINARY_SENSOR_DOMAIN
        }

        # 使用工厂函数获取测试设备来验证实体创建
        test_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )

        # 验证应该创建的设备类型和数量
        expected_device_types = {
            "SL_SC_G",  # 门禁感应器
            "SL_SC_MHW",  # 动态感应器
            "SL_SC_WA",  # 水浸感应器
            "SL_LK_LS",  # 智能门锁报警
        }

        # 查找对应的设备并验证实体创建
        found_devices = set()
        for device in test_devices:
            if device["devtype"] in expected_device_types:
                found_devices.add(device["devtype"])

        # 验证每种设备类型都有对应的实体创建
        assert len(found_devices) == len(
            expected_device_types
        ), f"应该找到{len(expected_device_types)}种设备类型，实际找到{len(found_devices)}"

        # 验证至少创建了预期数量的二进制传感器实体
        # SL_SC_G: 1个实体 (G)
        # SL_SC_MHW: 1个实体 (M)
        # SL_SC_WA: 1个实体 (WA)
        # SL_LK_LS: 2个实体 (ALM、EVTLO)
        expected_entity_count = 5

        assert (
            len(created_entities) >= expected_entity_count
        ), f"应该创建至少{expected_entity_count}个二进制传感器实体，实际创建了{len(created_entities)}个"

        # 验证具体的实体类型存在（基于设备类型而不是hardcode的entity_id）
        entity_unique_ids = {
            entry.unique_id
            for entry in entity_registry.entities.values()
            if entry.platform == DOMAIN and entry.domain == BINARY_SENSOR_DOMAIN
        }

        # 验证门锁报警实体的unique_id存在
        lock_alm_found = any(
            "sl_lk_ls" in uid and "alm" in uid for uid in entity_unique_ids
        )

        assert lock_alm_found, "应该创建门锁告警传感器"

    @pytest.mark.asyncio
    async def test_setup_respects_device_exclusion(
        self,
        hass: HomeAssistant,
    ):
        """测试设置过程正确排除指定的设备。"""
        from custom_components.lifesmart_iot.binary_sensor import async_setup_entry

        # 使用工厂函数创建测试设备
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )

        # 创建模拟的 hub 和 config_entry
        mock_hub = create_mock_hub(mock_lifesmart_devices, MagicMock())
        mock_hub.get_exclude_config.return_value = ({"SL_SC_G"}, set())  # 排除门传感器

        mock_config_entry = MockConfigEntry(domain=DOMAIN, entry_id="test_entry")

        # 把 hub 挂到 config entry 上
        attach_hub(hass, mock_hub, mock_config_entry)

        entities_added = []

        def mock_add_entities(entities):
            entities_added.extend(entities)

        await async_setup_entry(hass, mock_config_entry, mock_add_entities)

        # 验证被排除的设备没有创建实体
        door_entities = [entity for entity in entities_added if entity._me == "SL_SC_G"]
        assert len(door_entities) == 0, "被排除的设备不应该创建实体"

    @pytest.mark.asyncio
    async def test_setup_respects_hub_exclusion(
        self,
        hass: HomeAssistant,
    ):
        """测试设置过程正确排除指定的 hub。"""
        from custom_components.lifesmart_iot.binary_sensor import async_setup_entry

        # 使用工厂函数创建测试设备
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )

        mock_hub = create_mock_hub(mock_lifesmart_devices, MagicMock())
        mock_hub.get_exclude_config.return_value = (
            set(),
            {"mocked_agt"},
        )  # 排除整个 hub

        mock_config_entry = MockConfigEntry(domain=DOMAIN, entry_id="test_entry")

        attach_hub(hass, mock_hub, mock_config_entry)

        entities_added = []

        def mock_add_entities(entities):
            entities_added.extend(entities)

        await async_setup_entry(hass, mock_config_entry, mock_add_entities)

        # 验证来自被排除 hub 的设备没有创建实体
        excluded_hub_entities = [
            entity for entity in entities_added if entity._agt == "mocked_agt"
        ]
        assert len(excluded_hub_entities) == 0, "来自被排除hub的设备不应该创建实体"


# ==================== 设备类别和属性测试 ====================


class TestDeviceClassification:
    """测试设备类别识别和属性解析。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "device_me, sub_key, expected_class, expected_state",
        BINARY_SENSOR_TEST_CASES,
        ids=[f"{me}-{sub_key}" for me, sub_key, _, _ in BINARY_SENSOR_TEST_CASES],
    )
    async def test_device_class_and_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
        device_me: str,
        sub_key: str,
        expected_class: BinarySensorDeviceClass | None,
        expected_state: str,
    ):
        """测试设备类别识别和初始状态。"""
        # 使用工厂函数获取测试设备
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        device = find_test_device(mock_lifesmart_devices, device_me)
        # For duplicate devices IDs, find the binary sensor devices specifically
        if device is None or sub_key not in device.get("data", {}):
            # Try to find the Door Sensor (SL_SC_G) specifically by hub ID
            device = find_test_device(mock_lifesmart_devices, device_me, get_hub_id(6))

        assert device is not None, f"设备 {device_me} 应该存在于mock数据中"
        assert sub_key in device.get(
            "data", {}
        ), f"设备 {device_me} 应该包含键 {sub_key}"

        entity_registry = er.async_get(hass)
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], sub_key
        )
        entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
        )

        assert entity_id is not None, f"实体 {device_me}-{sub_key} 应该存在"

        state = hass.states.get(entity_id)
        assert state is not None, f"实体状态 {entity_id} 应该存在"
        assert state.state == expected_state, f"初始状态应该是 {expected_state}"

        expected_class_value = expected_class.value if expected_class else None
        assert (
            state.attributes.get("device_class") == expected_class_value
        ), f"设备类别应该是 {expected_class_value}"

    @pytest.mark.asyncio
    async def test_lock_entity_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """门锁为 EVTLO 与 ALM 创建二元传感器实体，ALM 带 alarm_type（PDF p50）。"""
        mock_lifesmart_devices = create_gen2_devices(["SL_LK_LS"])
        lock_device = find_test_device(mock_lifesmart_devices, "SL_LK_LS")
        assert lock_device is not None, "应该找到门锁测试设备"

        entity_registry = er.async_get(hass)

        evtlo_unique_id = generate_unique_id(
            lock_device[DEVICE_TYPE_KEY],
            lock_device[HUB_ID_KEY],
            lock_device[DEVICE_ID_KEY],
            "EVTLO",
        )
        evtlo_entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, evtlo_unique_id
        )
        assert hass.states.get(evtlo_entity_id).state == STATE_ON

        alm_unique_id = generate_unique_id(
            lock_device[DEVICE_TYPE_KEY],
            lock_device[HUB_ID_KEY],
            lock_device[DEVICE_ID_KEY],
            "ALM",
        )
        alm_entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, alm_unique_id
        )
        alm_state = hass.states.get(alm_entity_id)
        assert alm_state is not None, "门锁报警传感器应该存在"
        assert alm_state.attributes.get("alarm_type") == 2, "ALM 沿用 main 的属性名"

    @pytest.mark.asyncio
    async def test_water_sensor_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试水浸传感器的特殊属性。"""
        # 使用工厂函数获取测试设备
        mock_lifesmart_devices = create_gen2_devices(["SL_SC_WA"])
        device = find_test_device(
            mock_lifesmart_devices, "SL_SC_WA"
        )  # SL_SC_WA水浸传感器
        entity_registry = er.async_get(hass)
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "WA"
        )
        entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
        )

        state = hass.states.get(entity_id)
        assert state is not None, "水浸传感器应该存在"
        assert state.attributes.get("val") == 1, "当前Gen2默认属性保留原始水浸值"


# ==================== 状态解析测试 ====================


class TestStateParsingLogic:
    """测试各种设备类型的状态解析逻辑。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "device_me, sub_key, test_data, expected_state",
        STATE_PARSING_TEST_CASES,
        ids=[
            f"{me}-{sub_key}-{'On' if expected_state else 'Off'}"
            for me, sub_key, _, expected_state in STATE_PARSING_TEST_CASES
        ],
    )
    async def test_state_parsing(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
        device_me: str,
        sub_key: str,
        test_data: dict,
        expected_state: bool,
    ):
        """测试各种设备类型的状态解析逻辑。"""
        # 使用工厂函数获取测试设备
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA"]
        )
        device = find_test_device(mock_lifesmart_devices, device_me)
        # For duplicate devices IDs, find the binary sensor devices specifically
        if device is None or sub_key not in device.get("data", {}):
            # Try to find the Door Sensor (SL_SC_G) specifically by hub ID
            device = find_test_device(mock_lifesmart_devices, device_me, get_hub_id(6))
        entity_registry = er.async_get(hass)
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], sub_key
        )
        entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
        )

        # 发送更新数据
        async_dispatcher_send(
            hass,
            push_signal(setup_integration_binary_sensor_only.entry_id, unique_id),
            test_data,
        )
        await hass.async_block_till_done()

        state = hass.states.get(entity_id)
        assert state is not None, f"实体 {entity_id} 应该存在"

        expected_ha_state = STATE_ON if expected_state else STATE_OFF
        assert state.state == expected_ha_state, f"状态应该是 {expected_ha_state}"

    @pytest.mark.asyncio
    async def test_lock_state_parsing_complex(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试Gen2门锁ALM报警二元传感器状态解析。"""
        mock_lifesmart_devices = create_gen2_devices(["SL_LK_LS"])
        device = find_test_device(mock_lifesmart_devices, "SL_LK_LS")
        entity_registry = er.async_get(hass)

        alm_unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "ALM"
        )
        alm_entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, alm_unique_id
        )

        async_dispatcher_send(
            hass,
            push_signal(setup_integration_binary_sensor_only.entry_id, alm_unique_id),
            {"val": 0},
        )
        await hass.async_block_till_done()
        state = hass.states.get(alm_entity_id)
        assert state.state == STATE_OFF, "ALM=0时门锁报警状态应该是 OFF"

        async_dispatcher_send(
            hass,
            push_signal(setup_integration_binary_sensor_only.entry_id, alm_unique_id),
            {"val": 2},
        )
        await hass.async_block_till_done()
        state = hass.states.get(alm_entity_id)
        assert state.state == STATE_ON, "ALM非0时门锁报警状态应该是 ON"


# ==================== 按钮事件测试 ====================


class TestButtonEventHandling:
    """Active strict assertions for devices migrated from binary_sensor to event."""

    @pytest.mark.parametrize("devtype", ["SL_SC_BB", "SL_P_B"])
    def test_button_devices_are_not_binary_sensor_platforms(self, devtype: str):
        """SL_SC_BB/SL_P_B must resolve to event only, with no binary/button fallback."""
        from custom_components.lifesmart_iot.core.platform.platform_detection import (
            get_device_platform_mapping,
        )

        devices = create_gen2_devices([devtype])
        device = find_test_device(devices, devtype)
        platforms = get_device_platform_mapping(device)

        assert platforms.get("event") == [
            "B"
        ], f"{devtype} should expose event platform"
        assert (
            "button" not in platforms
        ), f"{devtype} event IOs must not be exposed as button entities"
        assert (
            "binary_sensor" not in platforms
        ), f"{devtype} button IOs must not be exposed as binary_sensor entities"

    @pytest.mark.parametrize("devtype", ["SL_SC_BB", "SL_P_B"])
    def test_button_unique_ids_have_no_binary_registry_entry(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
        devtype: str,
    ):
        """Binary-sensor-only setup must not register button-device unique IDs."""
        devices = create_gen2_devices([devtype])
        device = find_test_device(devices, devtype)
        entity_registry = er.async_get(hass)

        for sub_key in ["B"]:
            unique_id = generate_unique_id(
                device[DEVICE_TYPE_KEY],
                device[HUB_ID_KEY],
                device[DEVICE_ID_KEY],
                sub_key,
            )
            assert (
                entity_registry.async_get_entity_id(
                    BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
                )
                is None
            )


# ==================== 更新处理测试 ====================


class TestUpdateHandling:
    """测试实时更新和全局刷新处理。"""

    @pytest.mark.asyncio
    async def test_real_time_update_handling(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试实时更新处理。"""
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        device = find_test_device(mock_lifesmart_devices, "SL_SC_G")
        entity_registry = er.async_get(hass)
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "G"
        )
        entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
        )

        # 获取初始状态
        initial_state = hass.states.get(entity_id)
        assert initial_state.state == STATE_ON, "初始状态应该是 ON"

        # 发送更新使状态变为 OFF
        update_data = {"val": 1}  # 门关闭
        async_dispatcher_send(
            hass,
            push_signal(setup_integration_binary_sensor_only.entry_id, unique_id),
            update_data,
        )
        await hass.async_block_till_done()

        # 验证状态已更新
        updated_state = hass.states.get(entity_id)
        assert updated_state.state == STATE_OFF, "状态应该更新为 OFF"

    @pytest.mark.asyncio
    async def test_global_refresh_handling(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试全局刷新处理。"""
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        # 从测试设备中找到门传感器设备 - 动态获取
        door_devices = [
            d for d in mock_lifesmart_devices if d.get("devtype") == "SL_SC_G"
        ]
        assert len(door_devices) > 0, "应该至少有一个门传感器设备"
        door_device = door_devices[0]  # 使用第一个门传感器

        entity_registry = er.async_get(hass)
        unique_id = generate_unique_id(
            door_device[DEVICE_TYPE_KEY],
            door_device[HUB_ID_KEY],
            door_device[DEVICE_ID_KEY],
            "G",
        )
        entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
        )

        # 获取初始状态
        initial_state = hass.states.get(entity_id)
        assert initial_state.state == STATE_ON, "初始状态应该是 ON"

        # 修改 hub 设备表中的设备数据
        devices = get_attached_hub(setup_integration_binary_sensor_only).get_devices()
        test_door_devices = [d for d in devices if d.get("devtype") == "SL_SC_G"]
        assert len(test_door_devices) > 0, "hub 设备表中应该有门传感器设备"
        test_door_device = test_door_devices[0]
        test_door_device[DEVICE_DATA_KEY]["G"] = {"val": 1, "type": 0}  # 门关闭

        # 发送全局刷新信号
        async_dispatcher_send(
            hass, refresh_signal(setup_integration_binary_sensor_only.entry_id)
        )
        await hass.async_block_till_done()

        # 验证状态已更新
        updated_state = hass.states.get(entity_id)
        assert updated_state.state == STATE_OFF, "全局刷新后状态应该更新为 OFF"

    @pytest.mark.asyncio
    async def test_update_error_handling(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
        caplog,
    ):
        """测试更新过程中的错误处理。"""
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        device = find_test_device(mock_lifesmart_devices, "SL_SC_G")
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "G"
        )

        # 发送 None 数据（应该被忽略）
        async_dispatcher_send(
            hass,
            push_signal(setup_integration_binary_sensor_only.entry_id, unique_id),
            None,
        )
        await hass.async_block_till_done()

        # 应该没有错误日志（None 数据被正常处理）
        error_logs = [
            record
            for record in caplog.records
            if record.levelname == "ERROR"
            and record.name.startswith("custom_components.lifesmart_iot")
        ]
        update_errors = [
            log for log in error_logs if "Error handling update" in log.message
        ]
        assert len(update_errors) == 0, "None数据应该被正常处理，不产生错误日志"

    @pytest.mark.asyncio
    async def test_global_refresh_missing_device(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
        caplog,
    ):
        """测试全局刷新时设备不存在的情况。"""
        # 清空设备列表模拟设备丢失
        set_hub_devices(setup_integration_binary_sensor_only, [])

        # 发送全局刷新信号
        async_dispatcher_send(
            hass, refresh_signal(setup_integration_binary_sensor_only.entry_id)
        )
        await hass.async_block_till_done()

        # 不应该有错误日志，因为缺失设备是正常情况
        error_logs = [
            record
            for record in caplog.records
            if record.levelname == "ERROR"
            and record.name.startswith("custom_components.lifesmart_iot")
        ]
        refresh_errors = [
            log for log in error_logs if "Error during global refresh" in log.message
        ]
        assert len(refresh_errors) == 0, "设备缺失应该被正常处理"


# ==================== 特殊设备类型测试 ====================


class TestSpecialDeviceTypes:
    """测试特殊设备类型的逻辑。"""

    @pytest.mark.asyncio
    async def test_guard_sensor_variations(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试不同类型的门窗感应器。"""
        create_gen2_devices(["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"])
        # 测试震动感应器 (假设我们有 SL_SC_BG 设备)
        # 这里需要根据实际的测试设备数据进行调整
        pass

    @pytest.mark.asyncio
    async def test_climate_device_binary_sensors(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试温控设备的二元传感器功能。"""
        # 测试温控器的阀门状态等
        # 这需要在 conftest.py 中添加相应的温控设备数据
        pass

    @pytest.mark.asyncio
    async def test_unknown_device_handling(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
        caplog,
    ):
        """未知设备类型在 hub 解析时被跳过并记一条 WARNING；描述构造严格校验。"""
        unknown_device = {
            DEVICE_TYPE_KEY: "UNKNOWN_TYPE",
            HUB_ID_KEY: "test_hub",
            DEVICE_ID_KEY: "unknown_device",
            DEVICE_DATA_KEY: {"P1": {"val": 1, "type": 0}},
            "name": "Unknown Device",
        }
        hub = LifeSmartHub(hass, MockConfigEntry(domain=DOMAIN))
        hub.devices = [unknown_device]
        caplog.clear()

        with caplog.at_level(logging.DEBUG):
            hub.resolve_devices()

        assert hub.resolved_devices == ()
        warnings = [
            r
            for r in caplog.records
            if r.levelno == logging.WARNING
            and r.name.startswith("custom_components.lifesmart_iot")
        ]
        assert len(warnings) == 1
        assert "UNKNOWN_TYPE" in warnings[0].getMessage()

        with pytest.raises(ValueError, match="Missing processor_type"):
            build_binary_sensor_description("P1", {"device_class": "door"})
        with pytest.raises(ValueError):
            build_binary_sensor_description(
                "P1",
                {"processor_type": "type_bit_0_switch", "device_class": "bogus"},
            )


# ==================== 边界条件和异常测试 ====================


class TestEdgeCasesAndExceptions:
    """测试边界条件和异常情况。"""

    @pytest.mark.asyncio
    async def test_entity_with_missing_data(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试数据缺失时的实体行为。"""
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        device = find_test_device(mock_lifesmart_devices, "SL_SC_G")
        entity_registry = er.async_get(hass)
        unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "G"
        )

        # 发送空数据
        async_dispatcher_send(
            hass,
            push_signal(setup_integration_binary_sensor_only.entry_id, unique_id),
            {},
        )
        await hass.async_block_till_done()

        entity_id = entity_registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id
        )
        state = hass.states.get(entity_id)
        assert state is not None, "即使数据缺失，实体仍应存在"

    @pytest.mark.asyncio
    async def test_entity_device_info(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试实体的设备信息。"""
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        device = find_test_device(mock_lifesmart_devices, "SL_SC_G")
        identifiers = {(DOMAIN, device[HUB_ID_KEY], device[DEVICE_ID_KEY])}

        device_entry = dr.async_get(hass).async_get_device(identifiers=identifiers)

        assert device_entry is not None, "应该有设备信息"
        assert device_entry.identifiers == identifiers, "设备标识符应该正确"
        assert device_entry.name == device["name"], "设备名称应该正确"
        assert device_entry.manufacturer == MANUFACTURER, "制造商应该正确"

    @pytest.mark.asyncio
    async def test_entity_unique_id_and_object_id(
        self,
        hass: HomeAssistant,
        setup_integration_binary_sensor_only: ConfigEntry,
    ):
        """测试实体的唯一ID、命名方式与注册后的实体ID。"""
        mock_lifesmart_devices = create_gen2_devices(
            ["SL_SC_G", "SL_SC_MHW", "SL_SC_WA", "SL_LK_LS"]
        )
        device = find_test_device(mock_lifesmart_devices, "SL_SC_G")
        hub = create_mock_hub([device], MagicMock())
        entry = attach_hub(
            hass, hub, MockConfigEntry(domain=DOMAIN, entry_id="unique_id_entry")
        )
        _, config = hub.resolved_devices[0]
        sensor = LifeSmartBinarySensor(
            entry,
            device,
            config.model,
            build_binary_sensor_description(
                "G", config.platforms["binary_sensor"]["G"]
            ),
        )

        # 测试唯一ID
        expected_unique_id = generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], "G"
        )
        assert sensor.unique_id == expected_unique_id, "唯一ID应该正确生成"

        # 实体名称只含 IO 部分，设备名由 has_entity_name 在注册后拼接，不设 object_id
        assert sensor.has_entity_name is True
        assert sensor._attr_name == "G", "实体名称应该正确生成"
        assert getattr(sensor, "_attr_object_id", None) is None

        # 经集成装载的实体：实体ID以 _g 结尾，状态名为「设备名 G」
        entity_id = er.async_get(hass).async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, expected_unique_id
        )
        assert entity_id is not None
        assert entity_id.endswith("_g")
        assert hass.states.get(entity_id).name == f"{device['name']} G"


# ==================== A3-3 合同测试 ====================

_A33_HUB_ENTRY_ID = "binary_sensor_a33_entry"


@asynccontextmanager
async def _a33_loaded_entry(hass, devices):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A33_HUB_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, MagicMock()) as (_, get_devices, _c):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, get_devices


def _a33_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取 binary_sensor 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        BINARY_SENSOR_DOMAIN,
        DOMAIN,
        generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], io_key
        ),
    )


async def _a33_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


class TestBinarySensorA33Contracts:
    """A3-3：二元传感器平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_missing_io_data_creates_unknown_binary_sensor(
        self, hass: HomeAssistant
    ):
        """N40：设备数据里没有 G 时实体仍创建，状态未知而非不可用。"""
        device = create_gen2_devices(["SL_SC_G"])[0]
        del device[DEVICE_DATA_KEY]["G"]

        async with _a33_loaded_entry(hass, [device]):
            entity_id = _a33_entity_id(hass, device, "G")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_global_refresh_availability_and_missing_io(
        self, hass: HomeAssistant
    ):
        """全局刷新按设备表更新可用性；IO 缺失为未知，设备缺失为不可用。"""
        device = create_gen2_devices(["SL_SC_G"])[0]

        async with _a33_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a33_entity_id(hass, device, "G")
            assert hass.states.get(entity_id).state == STATE_ON

            without_io = copy.deepcopy(device)
            del without_io[DEVICE_DATA_KEY]["G"]
            get_devices.return_value = [without_io]
            await _a33_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            get_devices.return_value = []
            await _a33_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            get_devices.return_value = [copy.deepcopy(device)]
            await _a33_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_ON

    @pytest.mark.asyncio
    async def test_push_while_missing_keeps_binary_sensor_unavailable(
        self, hass: HomeAssistant
    ):
        """设备缺失致不可用后，该 IO 的推送不让实体恢复可用；回到设备表后实体可用并带上新状态。"""
        device = create_gen2_devices(["SL_SC_G"])[0]

        async with _a33_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a33_entity_id(hass, device, "G")
            table = current_table(hass)
            get_devices.return_value = []
            await _a33_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            unique_id = generate_unique_id(
                device[DEVICE_TYPE_KEY],
                device[HUB_ID_KEY],
                device[DEVICE_ID_KEY],
                "G",
            )
            async_dispatcher_send(
                hass, push_signal(get_loaded_entry_id(hass), unique_id), {"val": 0}
            )
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            assert hass.states.get(entity_id).state == STATE_ON

    @pytest.mark.asyncio
    async def test_no_legacy_extra_state_attributes_while_keeping_alarm_type(
        self, hass: HomeAssistant
    ):
        """状态属性不再带 agt、me、devtype；门锁 ALM 带 main 的 alarm_type。"""
        door = create_gen2_devices(["SL_SC_G"])[0]
        lock = create_gen2_devices(["SL_LK_LS"])[0]

        async with _a33_loaded_entry(hass, [door, lock]):
            legacy = {"agt", "me", "devtype"}

            door_state = hass.states.get(_a33_entity_id(hass, door, "G"))
            assert door_state is not None
            assert not legacy & set(door_state.attributes)

            alm_state = hass.states.get(_a33_entity_id(hass, lock, "ALM"))
            assert alm_state is not None
            assert alm_state.attributes.get("alarm_type") == 2
            assert not legacy & set(alm_state.attributes)
