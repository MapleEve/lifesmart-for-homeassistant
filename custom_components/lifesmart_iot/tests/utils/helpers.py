"""
测试辅助函数模块。@MapleEve

此模块包含：
1. 实体操作和设备查找函数
2. Hub ID获取辅助函数
3. 设备数据操作辅助函数
4. 其他测试相关的辅助工具
"""

from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import (
    AsyncMock,
    MagicMock,
    PropertyMock,
    create_autospec,
    patch,
)

from homeassistant.config_entries import CONN_CLASS_CLOUD_PUSH, ConfigEntryState
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.client import LifeSmartTCPClient
from custom_components.lifesmart_iot.core.command_dispatch import resolve_command_type
from custom_components.lifesmart_iot.core.const import DEVICE_ID_KEY, DOMAIN
import custom_components.lifesmart_iot.core.resolver as core_resolver
from custom_components.lifesmart_iot.core.helpers import refresh_signal
from custom_components.lifesmart_iot.core.hub import LifeSmartHub, resolve_device_table
from .constants import (
    TEST_CONFIG_ENTRY,
    TEST_HUB_IDS,
    SPECIALIZED_TEST_DEVICE_IDS,
    TEST_ERROR_MESSAGES,
    FRIENDLY_DEVICE_NAMES,
)


# ============================================================================
# === 实体和设备操作函数 ===
# ============================================================================


def get_expected_entity_id_from_device(
    platform_domain: str, device: dict, sub_key: str = None
) -> str:
    """
    根据设备数据生成期望的 entity_id。

    这个函数模拟 LifeSmartBaseLight 中的 object_id 生成逻辑。

    参数:
        platform_domain: 平台域名，如 'light'
        device: 设备数据字典
        sub_key: 子设备键名（可选）

    返回:
        期望的 entity_id
    """
    if "name" not in device:
        raise KeyError(
            "get_expected_entity_id_from_device 需要完整 fixture 的 name 字段；"
            "不能默认使用 Unknown Device 掩盖旧 schema/残缺 fixture。"
        )
    base_name = device["name"]

    if sub_key:
        # 有子设备的情况，模拟 LifeSmartBaseLight 的逻辑
        sub_key_slug = sub_key.lower()
        object_id = f"{base_name.lower().replace(' ', '_')}_{sub_key_slug}"
    else:
        # 没有子设备的情况
        object_id = base_name.lower().replace(" ", "_")

    return f"{platform_domain}.{object_id}"


def get_entity_unique_id(
    platform_or_hass, device_me_or_entity_id=None, hub_id=None
) -> str:
    """
    多功能实体 ID 处理函数。

    支持两种调用模式：
    1. get_entity_unique_id(hass, entity_id) - 通过 entity_id 获取实体的 unique_id
    2. get_entity_unique_id(platform, device, sub_key) - 基于真实设备数据生成 entity_id

    参数:
        platform_or_hass: Platform string 或 Home Assistant 实例
        device_me_or_entity_id: 设备字典或 entity_id
        hub_id: 子设备 IO key（仅在生成模式下使用）

    返回:
        unique_id 或基于当前实体命名规则生成的 entity_id

    抛出:
        AssertionError: 如果实体在注册表中未找到，或调用了旧的 device_me 拼接模式。
    """
    if hub_id is None and hasattr(platform_or_hass, "states"):
        hass = platform_or_hass
        entity_id = device_me_or_entity_id
        entity_registry = async_get_entity_registry(hass)
        entry = entity_registry.async_get(entity_id)
        assert entry is not None, f"实体 {entity_id} 未在注册表中找到"
        return entry.unique_id

    platform = platform_or_hass
    device = device_me_or_entity_id
    if isinstance(device, dict):
        return get_expected_entity_id_from_device(platform, device, hub_id)

    raise AssertionError(
        "get_entity_unique_id(platform, device_me, hub_id) 属于旧架构 helper，"
        "会按 me 拼接过时 entity_id 并掩盖真实实体命名错误；"
        "请传入完整设备字典，或在测试中读取 HA entity_registry。"
    )

def find_test_device(devices: list, me: str, agt: str = None):
    """
    测试专用辅助函数，用于从模拟设备列表中按设备标识查找设备。

    无 agt 调用只允许匹配到唯一设备；多个 hub 下存在相同 me 时立即失败，
    要求测试显式传入 agt，避免 helper 静默选中错误设备。
    当入参看起来是 Gen2 devtype（例如 SL_*、V_*、OD_*、MSL_*）时，
    helper 同时允许匹配 devtype；如果多个不同设备满足条件同样失败，
    以便暴露 fixture 的 me/devtype 漂移。

    参数:
        devices: 包含模拟设备字典的列表。
        me: 要查找的设备 me，或显式的 Gen2 devtype。
        agt: 可选 hub ID；提供时必须同时匹配 hub 与设备标识。

    返回:
        找到的设备字典，或在未找到时返回 None。
    """

    def _matches_identifier(device):
        if device.get(DEVICE_ID_KEY) == me:
            return True
        if _looks_like_devtype(me) and device.get("devtype") == me:
            return True
        return False

    candidates = [d for d in devices if _matches_identifier(d)]
    if agt is not None:
        candidates = [d for d in candidates if d.get("agt") == agt]

    if not candidates:
        return None
    if len(candidates) > 1:
        identities = [
            f"agt={d.get('agt')}, me={d.get(DEVICE_ID_KEY)}, devtype={d.get('devtype')}"
            for d in candidates
        ]
        raise AssertionError(
            f"find_test_device({me!r}) 匹配到多个设备，必须显式传入 agt 或修正 fixture："
            + "; ".join(identities)
        )
    return candidates[0]


def _looks_like_devtype(identifier: str) -> bool:
    """判断测试入参是否像当前 Gen2 设备类型，而不是普通设备 me。"""
    return isinstance(identifier, str) and identifier.startswith(
        ("SL_", "V_", "OD_", "MSL_")
    )


def find_test_device_by_type(devices: list, devtype: str):
    """
    测试专用辅助函数，用于从模拟设备列表中通过设备类型查找设备。

    参数:
        devices: 包含模拟设备字典的列表。
        devtype: 要查找的设备类型，如 'SL_SW_IF3'。

    返回:
        找到的设备字典，或在未找到时返回 None。
    """
    return next((d for d in devices if d.get("devtype") == devtype), None)


# ============================================================================
# === Hub ID 辅助函数 ===
# ============================================================================


def get_hub_id(index=0):
    """
    根据索引获取hub ID，循环使用。

    参数:
        index: hub索引，如果超出范围会循环使用

    返回:
        str: 对应的hub ID
    """
    return TEST_HUB_IDS[index % len(TEST_HUB_IDS)]


def get_all_hub_ids():
    """
    获取所有可用的hub ID列表。

    返回:
        list: 所有hub ID的副本
    """
    return TEST_HUB_IDS.copy()


# ============================================================================
# === 设备数据辅助函数 ===
# ============================================================================


def get_specialized_device_ids(device_type):
    """
    获取专用测试设备的ID信息。

    参数:
        device_type: 设备类型，如 'climate_fancoil'

    返回:
        dict: 包含agt和me的字典，如果设备类型不存在则返回None
    """
    return SPECIALIZED_TEST_DEVICE_IDS.get(device_type)


def create_device_with_hub(device_data, hub_index=0):
    """
    为设备数据分配指定的hub ID。

    参数:
        device_data: 原始设备数据字典
        hub_index: hub索引

    返回:
        dict: 更新了hub ID的设备数据
    """
    updated_device = device_data.copy()
    updated_device["agt"] = get_hub_id(hub_index)
    return updated_device


# ============================================================================
# === 测试数据验证辅助函数 ===
# ============================================================================


def validate_device_data(device_data):
    """
    验证设备数据的基本结构。

    参数:
        device_data: 设备数据字典

    抛出:
        ValueError: 如果数据结构无效

    返回:
        None: 验证成功时不返回任何值
    """
    required_fields = ["agt", "me", "devtype", "name", "data"]

    if not isinstance(device_data, dict):
        raise ValueError(f"设备数据必须是字典类型，实际类型：{type(device_data)}")

    for field in required_fields:
        if field not in device_data:
            raise ValueError(TEST_ERROR_MESSAGES["missing_data_field"].format(field))

    # 验证data字段是字典
    if not isinstance(device_data["data"], dict):
        raise ValueError(
            f"data字段必须是字典类型，实际类型：{type(device_data['data'])}"
        )

    # 验证基本字段类型
    if not isinstance(device_data["agt"], str):
        raise ValueError(
            f"agt字段必须是字符串类型，实际类型：{type(device_data['agt'])}"
        )

    if not isinstance(device_data["me"], str):
        raise ValueError(f"me字段必须是字符串类型，实际类型：{type(device_data['me'])}")

    if not isinstance(device_data["devtype"], str):
        raise ValueError(
            f"devtype字段必须是字符串类型，实际类型：{type(device_data['devtype'])}"
        )

    if not isinstance(device_data["name"], str):
        raise ValueError(
            f"name字段必须是字符串类型，实际类型：{type(device_data['name'])}"
        )


def get_device_type_from_friendly_name(friendly_name):
    """
    根据友好设备名称获取实际的设备类型。

    参数:
        friendly_name: 友好的设备名称，如 'sw_if3', 'light_bright'

    返回:
        str: 对应的设备类型，如 'SL_SW_IF3', 'SL_LI_WW'

    抛出:
        KeyError: 如果友好名称未找到
    """
    if friendly_name not in FRIENDLY_DEVICE_NAMES:
        raise KeyError(TEST_ERROR_MESSAGES["device_not_found"].format(friendly_name))

    return FRIENDLY_DEVICE_NAMES[friendly_name]


def find_device_by_friendly_name(devices_list, friendly_name):
    """
    通过友好设备名称查找设备。

    参数:
        devices_list: 设备列表
        friendly_name: 友好的设备名称

    返回:
        dict: 找到的设备，或在未找到时返回 None
    """
    # 首先尝试直接通过me字段匹配
    device = find_test_device(devices_list, friendly_name)
    if device:
        return device

    # 如果没找到，尝试通过友好名称映射匹配设备类型
    try:
        device_type = get_device_type_from_friendly_name(friendly_name)
        return find_test_device_by_type(devices_list, device_type)
    except KeyError:
        return None


def is_valid_hub_id(hub_id):
    """
    检查是否是有效的hub ID格式。

    参数:
        hub_id: 要检查的hub ID字符串

    返回:
        bool: 如果格式有效则返回True

    抛出:
        ValueError: 如果hub_id格式无效且需要详细错误信息时
    """
    if not isinstance(hub_id, str):
        return False

    # 基本长度检查（LifeSmart hub ID通常是22字符左右）
    if len(hub_id) < 20 or len(hub_id) > 25:
        return False

    # 检查是否只包含合法字符（Base64字符）
    import string

    valid_chars = string.ascii_letters + string.digits
    is_valid = all(c in valid_chars for c in hub_id)

    return is_valid


def validate_hub_id_format(hub_id):
    """
    验证hub ID格式，如果格式无效则抛出异常。

    参数:
        hub_id: 要验证的hub ID

    抛出:
        ValueError: 如果hub ID格式无效
    """
    if not is_valid_hub_id(hub_id):
        raise ValueError(TEST_ERROR_MESSAGES["invalid_hub_id"].format(hub_id))


# ============================================================================
# === 设备列表操作辅助函数 ===
# ============================================================================


def group_devices_by_hub(devices_list):
    """
    按hub ID分组设备列表。

    参数:
        devices_list: 设备列表

    返回:
        dict: 以hub ID为键，设备列表为值的字典
    """
    grouped = {}
    for device in devices_list:
        hub_id = device.get("agt")
        if hub_id not in grouped:
            grouped[hub_id] = []
        grouped[hub_id].append(device)
    return grouped


def count_devices_by_type(devices_list):
    """
    统计各设备类型的数量。

    参数:
        devices_list: 设备列表

    返回:
        dict: 以设备类型为键，数量为值的字典
    """
    counts = {}
    for device in devices_list:
        devtype = device.get("devtype")
        counts[devtype] = counts.get(devtype, 0) + 1
    return counts


def filter_devices_by_hub(devices_list, hub_index):
    """
    筛选指定hub的设备。

    参数:
        devices_list: 设备列表
        hub_index: hub索引

    返回:
        list: 属于指定hub的设备列表
    """
    target_hub_id = get_hub_id(hub_index)
    return [device for device in devices_list if device.get("agt") == target_hub_id]


# ============================================================================
# === 命令元数据解析辅助函数 ===
# ============================================================================

_UNSET: Any = object()


def resolve_test_io_command(
    device: dict,
    platform: str,
    io_key: str,
    command_name: str,
    value: Any = _UNSET,
) -> SimpleNamespace:
    """
    按设备规格里的命令元数据解析期望的下发命令（只给测试断言使用）。

    不给 value 时取元数据里显式声明的 val；给 value 时用它作为运行时 val。

    返回:
        SimpleNamespace: idx、command_type、val

    异常:
        AssertionError: 规格里没有该 IO 或命令的元数据，或固定值命令缺少 val
    """
    io_config = (core_resolver.get_device_resolver().get_platform_config(device, platform) or {}).get(io_key)
    assert isinstance(io_config, dict), f"{platform} IO {io_key} 没有配置元数据"
    commands = io_config.get("commands")
    assert (
        isinstance(commands, dict) and command_name in commands
    ), f"{platform}.{io_key}.{command_name} 没有命令元数据"
    cmd = commands[command_name]
    assert "val" in cmd or value is not _UNSET, (
        f"{platform}.{io_key}.{command_name} 缺少 val，需给出运行时值"
    )
    return SimpleNamespace(
        idx=str(cmd.get("idx", io_key)),
        command_type=resolve_command_type(cmd.get("type")),
        val=cmd["val"] if value is _UNSET else value,
    )


# ============================================================================
# === Mock对象创建辅助函数 ===
# ============================================================================


def create_mock_hub(devices_list, mock_client):
    """
    创建按 LifeSmartHub autospec 的 hub 实例替身。

    读取或调用 LifeSmartHub 上不存在的名字会立即 AttributeError；
    协程方法（async_setup、async_unload、data_update_handler）自动为 AsyncMock。

    参数:
        devices_list: 设备列表
        mock_client: 模拟的客户端对象

    返回:
        配置好的 hub 实例替身
    """
    mock_hub = create_autospec(LifeSmartHub, instance=True)
    mock_hub.async_setup.return_value = True
    mock_hub.async_unload.return_value = None
    mock_hub.get_devices.return_value = devices_list
    mock_hub.get_device.side_effect = lambda agt, me: next(
        (
            d
            for d in mock_hub.get_devices.return_value
            if d.get("agt") == agt and d.get("me") == me
        ),
        None,
    )
    # 可用性用 hub 的真实计算
    mock_hub._offline_hubs = set()
    mock_hub.device_available.side_effect = partial(
        LifeSmartHub.device_available, mock_hub
    )
    mock_hub.gateway_device_id.return_value = None
    mock_hub.get_client.return_value = mock_client
    mock_hub.get_exclude_config.return_value = (set(), set())
    type(mock_hub).resolved_devices = PropertyMock(
        side_effect=lambda: resolve_device_table(
            mock_hub.get_devices.return_value,
            *mock_hub.get_exclude_config.return_value,
            core_resolver.get_device_resolver(),
        )[0]
    )
    mock_hub.platforms = []
    mock_hub.connection_type = CONN_CLASS_CLOUD_PUSH
    mock_hub.async_discover_ir_remotes.return_value = None
    type(mock_hub).discovered_ir_remotes = PropertyMock(return_value=())
    type(mock_hub).ir_discovery_complete = PropertyMock(return_value=True)
    return mock_hub


def _register_entry(hass, entry, entry_id):
    """把 entry 注册进 hass；未给 entry 时按 entry_id 复用或新建。"""
    if entry is None:
        registered = hass.config_entries.async_get_entry(entry_id)
        if registered is not None:
            return registered
        entry = MockConfigEntry(domain=DOMAIN, entry_id=entry_id)
        entry.add_to_hass(hass)
        return entry
    registered = hass.config_entries.async_get_entry(entry.entry_id)
    if registered is None:
        entry.add_to_hass(hass)
    elif registered is not entry:
        raise AssertionError(
            f"entry_id {entry.entry_id} 已注册为另一个 config entry 对象"
        )
    return entry


def attach_hub(hass, hub, entry=None, *, entry_id=TEST_CONFIG_ENTRY["mock_entry_id"]):
    """
    把 hub 替身挂到 config entry 上，供直接调用平台 setup 或直接构造实体的测试使用。

    参数:
        hass: Home Assistant 实例
        hub: hub 替身（通常来自 create_mock_hub）
        entry: 要挂载的 config entry；不给时按 entry_id 复用或新建
        entry_id: 未给 entry 时使用的 entry_id

    返回:
        MockConfigEntry: 挂载了 hub 的 config entry
    """
    entry = _register_entry(hass, entry, entry_id)
    entry.runtime_data = hub
    entry.mock_state(hass, ConfigEntryState.LOADED)
    return entry


def get_attached_hub(entry):
    """返回挂在 config entry 上的 hub。"""
    return entry.runtime_data


def current_table(hass) -> list:
    """当前唯一已加载 entry 的 hub 设备表。"""
    entry_id = get_loaded_entry_id(hass)
    hub = hass.config_entries.async_get_entry(entry_id).runtime_data
    return hub.get_devices.return_value


async def async_return_to_table(hass, table: list) -> None:
    """设备回到表里但不回读：实体带着缺席期间收到的推送值恢复可用。"""
    entry_id = get_loaded_entry_id(hass)
    hub = hass.config_entries.async_get_entry(entry_id).runtime_data
    hub.get_devices.return_value = table
    async_dispatcher_send(hass, refresh_signal(entry_id), False)
    await hass.async_block_till_done()


def get_loaded_entry_id(hass) -> str:
    """返回当前唯一已加载的 LifeSmart config entry 的 entry_id；不是恰好一个时失败。"""
    loaded = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    assert (
        len(loaded) == 1
    ), f"应恰有一个已加载的 LifeSmart entry，实际 {len(loaded)} 个"
    return loaded[0].entry_id


def set_hub_devices(entry, devices):
    """把 hub 当前设备表替换为 devices。"""
    get_attached_hub(entry).get_devices.return_value = devices


def use_tcp_client_capabilities(client):
    """让 8888 客户端替身的 supports() 按真实 LifeSmartTCPClient 的实现应答。"""
    real = object.__new__(LifeSmartTCPClient)  # 只看类上的实现，不需要连接参数
    client.supports = MagicMock(side_effect=partial(LifeSmartTCPClient.supports, real))


def _ensure_scene_list_default(client):
    """给尚未配置的 mock 客户端补默认空场景列表与空红外遥控器列表。

    已显式配置的返回值不覆盖；autospec 的本地 TCP 客户端不含相应方法，保持原样。
    """
    if client is None:
        client = MagicMock()
        client.async_get_scene_list = AsyncMock(return_value=[])
        client.async_get_ir_remote_list = AsyncMock(return_value={})
        return client
    if isinstance(client, MagicMock):
        mock_children = getattr(client, "_mock_children", {})
        for attr, default_value in (
            ("async_get_scene_list", []),
            ("async_get_ir_remote_list", {}),
        ):
            if attr in client.__dict__ or attr in mock_children:
                continue
            try:
                getattr(client, attr)
            except AttributeError:
                continue
            setattr(client, attr, AsyncMock(return_value=default_value))
    return client


@contextmanager
def patched_hub_setup(devices=None, client=None, *, setup_side_effect=None):
    """
    补丁 LifeSmartHub 的 async_setup、get_devices、get_client 三个类方法。

    用于经 hass.config_entries.async_setup 走真实 __init__ 的集成测试。
    给 setup_side_effect 时把它作为 async_setup 的 side_effect，否则 async_setup 返回 True。

    交出:
        (async_setup 补丁, get_devices 补丁, get_client 补丁)
    """
    setup_kwargs = (
        {"return_value": True}
        if setup_side_effect is None
        else {"side_effect": setup_side_effect}
    )
    with (
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
            **setup_kwargs,
        ) as setup,
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.get_devices",
            return_value=devices if devices is not None else [],
        ) as get_devices,
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.get_client",
            return_value=_ensure_scene_list_default(client),
        ) as get_client,
    ):
        yield setup, get_devices, get_client


def create_mock_state_manager():
    """
    创建模拟的状态管理器。

    返回:
        MagicMock: 配置好的状态管理器mock
    """
    mock_manager = MagicMock()
    mock_manager.async_start = AsyncMock(return_value=True)
    mock_manager.async_stop = AsyncMock(return_value=None)
    mock_manager.is_connected = MagicMock(return_value=True)
    return mock_manager


# ============================================================================
# === 测试验证辅助函数 ===
# ============================================================================


def verify_platform_entity_count(
    hass, platform_domain, devices_list, expected_multiplier=1
):
    """
    验证指定平台的实体数量与设备数据期望是否匹配。

    这个函数使用count_devices_by_type来计算期望的实体数量，
    然后与实际在Home Assistant中创建的实体数量进行比较。

    参数:
        hass: Home Assistant实例
        platform_domain: 平台域名 (如 'light', 'switch', 'sensor')
        devices_list: 设备数据列表
        expected_multiplier: 期望倍数（某些设备可能创建多个实体）

    返回:
        tuple: (actual_count, expected_count, devices_by_type)

    抛出:
        AssertionError: 如果实际数量与期望不符
    """

    # 获取实际创建的实体数量
    actual_count = len(hass.states.async_entity_ids(platform_domain))

    # 使用count_devices_by_type保留失败消息中的设备类型统计
    devices_by_type = count_devices_by_type(devices_list)

    # 当前Gen2平台映射依赖设备运行时数据（尤其是SL_P/SL_NATURE动态模式），
    # 因此对实际fixture逐台计算期望实体数，避免按devtype聚合丢失模式信息。
    expected_count = _calculate_expected_entity_count_from_devices(
        platform_domain, devices_list, expected_multiplier
    )

    return actual_count, expected_count, devices_by_type


def _calculate_expected_entity_count_for_platform(
    platform_domain, devices_by_type, multiplier=1
):
    """
    根据平台类型和设备统计计算期望的实体数量。

    仅用于仍只持有 devtype 统计的旧测试路径。这里不再提供字符串启发式回退；
    如果 mock IO 不足以让 Gen2 resolver 解析，测试应补充真实 fixture，而不是让
    helper 猜测平台归属。
    """
    from custom_components.lifesmart_iot.core.platform import get_device_platform_mapping
    from custom_components.lifesmart_iot.tests.utils.typed_factories import (
        GEN2_DEVICE_FACTORIES,
    )

    expected_count = 0
    for device_type, count in devices_by_type.items():
        if device_type not in GEN2_DEVICE_FACTORIES:
            raise KeyError(
                f"_calculate_expected_entity_count_for_platform 缺少 {device_type!r} "
                "的显式 Gen2 fixture factory；不能构造残缺 top-level mock 设备。"
            )
        device = GEN2_DEVICE_FACTORIES[device_type]()
        platforms = get_device_platform_mapping(device)
        expected_count += _count_platform_entities_for_device(
            platform_domain, platforms.get(platform_domain, []), device
        ) * count * multiplier

    return expected_count


def _calculate_expected_entity_count_from_devices(
    platform_domain, devices_list, multiplier=1
):
    """基于具体的 Gen2 fixture 设备计算期望实体数量。"""
    from custom_components.lifesmart_iot.core.platform import get_device_platform_mapping

    expected_count = 0
    for device in devices_list:
        platforms = get_device_platform_mapping(device)
        expected_count += _count_platform_entities_for_device(
            platform_domain, platforms.get(platform_domain, []), device
        ) * multiplier

    return expected_count


def _count_platform_entities_for_device(platform_domain, platform_ios, device):
    """按平台实体创建规则计算单个设备会生成的实体数量。"""
    if not platform_ios:
        return 0
    if platform_domain == "climate":
        # climate 平台按具体温控设备创建一个 HA 实体；映射中的多个 IO 属于同一实体。
        return 1
    if platform_domain == "sensor":
        return _count_sensor_entities_from_ios(platform_ios, device.get("data", {}))
    return len(platform_ios)


def _count_sensor_entities_from_ios(sensor_ios, device_data):
    """按 sensor 平台的通配符展开规则计算实体数量。"""
    from custom_components.lifesmart_iot.core.platform.platform_detection import (
        expand_wildcard_ios,
    )

    entity_count = 0
    for io_key in sensor_ios:
        if "*" in io_key:
            entity_count += len(
                [
                    expanded_io
                    for expanded_io in expand_wildcard_ios(io_key, device_data)
                    if device_data.get(expanded_io)
                ]
            )
        else:
            # 非通配符 IO 由 sensor 平台按映射定义创建，数据缺失由实体内部处理。
            entity_count += 1
    return entity_count


def assert_platform_entity_count_matches_devices(
    hass, platform_domain, devices_list, expected_multiplier=1
):
    """
    断言平台实体数量与设备数据匹配的便捷函数。

    这个函数结合了验证和断言，如果数量不匹配会提供详细的错误信息。

    参数:
        hass: Home Assistant实例
        platform_domain: 平台域名
        devices_list: 设备数据列表
        expected_multiplier: 期望倍数

    抛出:
        AssertionError: 详细说明数量不匹配的原因
    """
    actual_count, expected_count, devices_by_type = verify_platform_entity_count(
        hass, platform_domain, devices_list, expected_multiplier
    )

    if actual_count != expected_count:
        # 构建详细的错误信息
        error_msg = (
            f"{platform_domain}平台实体数量不匹配:\n"
            f"  实际数量: {actual_count}\n"
            f"  期望数量: {expected_count}\n"
            f"  设备类型统计: {devices_by_type}\n"
            f"  倍数: {expected_multiplier}"
        )
        raise AssertionError(error_msg)


def get_platform_device_types_for_testing(platform_domain):
    """
    获取指定平台的测试 fixture 设备类型列表。

    该 helper 只基于当前 Gen2 fixture 与 resolver 结果收集，不再遍历 specs 后用
    P1 默认 IO 或字符串启发式猜测平台归属。若 resolver 或 fixture 有问题，应让
    异常直接暴露给调用测试。

    参数:
        platform_domain: 平台域名

    返回:
        list: 该平台支持的测试 fixture 设备类型列表
    """
    from custom_components.lifesmart_iot.core.platform import get_device_platform_mapping
    from custom_components.lifesmart_iot.tests.utils.typed_factories import (
        GEN2_DEVICE_FACTORIES,
    )

    device_types = set()
    for factory_key, factory in GEN2_DEVICE_FACTORIES.items():
        device = factory()
        platforms = get_device_platform_mapping(device)
        if platform_domain in platforms:
            device_types.add(device.get("devtype", factory_key))

    return sorted(device_types)
