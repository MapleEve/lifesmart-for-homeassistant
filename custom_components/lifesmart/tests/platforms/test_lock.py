"""
LifeSmart 门锁 (Lock) 平台测试套件。

测试 LifeSmartLock 实体的核心行为：
- 平台设置和实体创建
- 只读：lock/unlock 服务一律抛 ServiceNotSupported 且不下发命令
- 状态极性依规格书 v2.32 第 50 页（type%2==1 打开、type%2==0 关闭）
- 状态更新（全局刷新与单实体推送）
- 设备注册表信息、命名、可用性（缺设备不可用、缺 IO 为 unknown）

SL_LK_LS 的 IO 依据规格书（全部 IO 为 R，没有下发命令）。
"""

import copy
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typing import Any
from homeassistant.components.lock import (
    DOMAIN as LOCK_DOMAIN,
    LockEntityFeature,
    LockState,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    SERVICE_LOCK,
    SERVICE_UNLOCK,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceNotSupported
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart import lock as lock_platform
from custom_components.lifesmart.core.const import (
    DOMAIN,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
    DEVICE_DATA_KEY,
    MANUFACTURER,
)
from custom_components.lifesmart.core.data.processors.feature_extraction import (
    get_generation2_features,
)
from custom_components.lifesmart.core.helpers import generate_unique_id
from custom_components.lifesmart.core.resolver import (
    get_device_resolver,
    validate_device_support,
)
from ..utils.typed_factories import create_gen2_devices, create_mock_config_data
from ..utils.helpers import create_mock_hub, patched_hub_setup


# ==================== 内联 Fixture ====================


@pytest.fixture
def mock_lock_devices_only() -> list[dict[str, Any]]:
    """提供严格的 Gen2 门锁测试设备 fixture。

    使用 create_gen2_devices 创建 SL_LK_LS 设备，该设备在
    device_specs.py 中定义了 lock_features（包含 alm_bitmask + evtlo_data）。
    lock_features 经 extended_static_config_preprocessor.py 流入
    source_mapping，锁实体以提取到的 lock_features 初始化。
    """
    return create_gen2_devices(["SL_LK_LS"])


@pytest.fixture
async def setup_integration_lock_only(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_lock_devices_only: list,
):
    """专用的 setup fixture，仅加载门锁设备进行锁平台测试。"""
    mock_config_entry.add_to_hass(hass)

    hub_instance = create_mock_hub(mock_lock_devices_only, mock_client)
    hub_instance.get_exclude_config.return_value = (set(), set())

    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    mock_hub_class.assert_called_once()
    hub_instance.async_setup.assert_called_once()

    yield mock_config_entry

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


# ==================== 测试辅助函数 ====================


def _get_lock_entities(hass: HomeAssistant) -> list:
    """获取当前已注册的 lock 实体列表。"""
    registry = async_get_entity_registry(hass)
    return [
        entry for entry in registry.entities.values() if entry.domain == LOCK_DOMAIN
    ]


def _get_lock_entity_id(hass: HomeAssistant) -> str | None:
    """获取第一个已注册 lock 实体的 entity_id。"""
    entities = _get_lock_entities(hass)
    if not entities:
        return None
    return entities[0].entity_id


# ==================== Lock 平台设置测试 ====================


class TestLockSetup:
    """测试锁平台的设置和实体创建。"""

    @pytest.mark.asyncio
    async def test_setup_lock_entity(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
    ):
        """验证锁实体从 SL_LK_LS 设备正确创建。"""
        lock_entities = _get_lock_entities(hass)
        assert (
            len(lock_entities) == 1
        ), f"应为 SL_LK_LS 设备创建恰好 1 个锁实体，实际为 {len(lock_entities)} 个"

        entity = lock_entities[0]
        assert entity.domain == LOCK_DOMAIN
        entity_id = entity.entity_id
        assert "main_lock" in entity_id.lower() or "sl_lk_ls" in entity_id.lower()
        assert entity.disabled_by is None, "锁实体不应默认禁用"

    @pytest.mark.asyncio
    async def test_lock_device_resolves_through_gen2_resolver(
        self,
        mock_lock_devices_only: list,
    ):
        """验证 Gen2 static resolver 能解析锁设备。"""
        resolver = get_device_resolver()
        device = mock_lock_devices_only[0]

        assert validate_device_support(
            device, "lock"
        ), "Gen2 resolver 应将 SL_LK_LS 标记为 lock 平台支持"

        result = resolver.resolve_device_config(device)
        assert result.success, f"SL_LK_LS 解析失败: {result.error_message}"

        lock_config = result.device_config.get_platform_config("lock")
        assert lock_config is not None, "lock 平台配置不应为 None"
        assert isinstance(lock_config, dict), "lock 平台配置应为字典"
        assert "EVTLO" in lock_config, "lock 平台配置应包含 EVTLO IO"

# ==================== Lock 命令测试 ====================


class TestLockCommands:
    """测试锁的 lock/unlock 服务：实体只读，一律抛 ServiceNotSupported。

    依据规格书（全部 IO 为 R，没有下发命令），SL_LK_LS 的 EVTLO 没有命令元数据，
    所以上锁与解锁都不支持，且不得调用客户端。
    """

    @pytest.mark.asyncio
    async def test_lock_service_raises_service_not_supported(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_client: AsyncMock,
    ):
        """lock 服务抛 ServiceNotSupported，客户端从不被调用（N39）。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        with pytest.raises(ServiceNotSupported):
            await hass.services.async_call(
                LOCK_DOMAIN,
                SERVICE_LOCK,
                {"entity_id": entity_id},
                blocking=True,
            )
        mock_client.async_send_single_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unlock_service_raises_service_not_supported(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_client: AsyncMock,
    ):
        """unlock 服务抛 ServiceNotSupported，客户端从不被调用（N39）。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        with pytest.raises(ServiceNotSupported):
            await hass.services.async_call(
                LOCK_DOMAIN,
                SERVICE_UNLOCK,
                {"entity_id": entity_id},
                blocking=True,
            )
        mock_client.async_send_single_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_open_command_is_feature_driven(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
    ):
        """验证 OPEN 功能通过 LockEntityFeature 标志位驱动。

        SL_LK_LS 没有 open 命令元数据，OPEN 不应被支持。
        """
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None

        supported_features = lock_state.attributes.get("supported_features", 0)
        has_open = bool(supported_features & LockEntityFeature.OPEN)
        assert not has_open, "没有 open 命令元数据时 OPEN 不应被支持"


# ==================== Lock 状态更新测试 ====================


class TestLockStateUpdates:
    """测试锁实体通过 dispatcher 接收状态更新。"""

    @pytest.mark.asyncio
    async def test_state_update_via_dispatcher(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """验证通过 dispatcher 触发状态更新时锁实体正确更新状态。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        device = mock_lock_devices_only[0]
        device[DEVICE_DATA_KEY] = {
            "EVTLO": {"val": 4121, "type": 1},
            "ALM": {"val": 0},
            "BAT": {"val": 90},
        }

        async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None, "dispatcher 更新后锁实体应仍存在"
        assert (
            lock_state.state == LockState.UNLOCKED
        ), "type=1 表示打开，应为 unlocked"

    @pytest.mark.asyncio
    async def test_lock_state_persists_through_empty_update(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """验证设备数据为空时锁实体不会崩溃（边界条件）。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        device = mock_lock_devices_only[0]
        device[DEVICE_DATA_KEY] = {}

        async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None, "数据为空时锁实体应保持注册状态（不应崩溃）"
        assert lock_state.state == STATE_UNKNOWN, "缺 EVTLO 时应为 unknown"

# ==================== Lock 边界条件测试 ====================


class TestLockEdgeCases:
    """测试锁平台的边界条件和错误处理。"""

    @pytest.mark.asyncio
    async def test_lock_without_evtlo_data(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """验证 EVTLO IO 数据缺失时锁不会崩溃。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        device = mock_lock_devices_only[0]
        device[DEVICE_DATA_KEY] = {
            "ALM": {"val": 0},
            "BAT": {"val": 50},
        }

        async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None, "缺少 EVTLO 时锁不应崩溃"
        assert lock_state.state == STATE_UNKNOWN, "缺少 EVTLO 时应为 unknown"

# ==================== Gen2 lock_features 验证测试 ====================
# extended_static_config_preprocessor.py 把 lock_features 复制进静态配置，
# 以下测试验证 lock_features 提取、OPEN 标志与 ALM 报警状态。


class TestLockGen2Features:
    """lock_features 经 preprocessor 流入 source_mapping 后的验证测试。"""

    @pytest.mark.asyncio
    async def test_lock_features_extractable_via_gen2(
        self,
        mock_lock_devices_only: list,
    ):
        """lock_features 可通过 get_generation2_features 提取。"""
        device = mock_lock_devices_only[0]

        lf = get_generation2_features(device, "lock")
        assert lf is not None
        assert "virtual_entities" in lf

        ve = lf["virtual_entities"]
        assert "alm_bitmask" in ve
        assert "evtlo_data" in ve

        alm_bm = ve["alm_bitmask"]
        bit_defs = alm_bm.get("bit_definitions", {})
        assert len(bit_defs) > 0, "应包含至少 1 个报警位定义"

        evtlo = ve["evtlo_data"]
        data_defs = evtlo.get("data_definitions", {})
        assert len(data_defs) > 0, "应包含至少 1 个事件数据定义"

    @pytest.mark.asyncio
    async def test_open_not_supported_with_lock_features_available(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """lock_features 可用时 OPEN 仍不被支持：实体不声明任何功能位。

        依据：规格书全部 IO 为 R（没有下发命令），device_specs.py 中
        SL_LK_LS 的 EVTLO 没有 commands；lock_features 可用不应使 OPEN 被开启。
        """
        device = mock_lock_devices_only[0]
        assert (
            get_generation2_features(device, "lock") is not None
        ), "SL_LK_LS 的 lock_features 应已可用"

        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None

        supported_features = lock_state.attributes.get("supported_features", 0)
        has_open = bool(supported_features & LockEntityFeature.OPEN)
        assert (
            not has_open
        ), "lock_features 可用但没有 open 命令元数据时 OPEN 不应被支持"


# ==================== A3-5 合同测试 ====================

_A35_ENTRY_ID = "lock_a35_entry"


def _a35_client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _a35_lock_device(io: dict | None = None, name: str | None = None) -> dict:
    """SL_LK_LS 工厂设备；io 为 None 时去掉 EVTLO，否则以 io 替换其数据。"""
    device = create_gen2_devices(["SL_LK_LS"])[0]
    if io is None:
        device[DEVICE_DATA_KEY].pop("EVTLO", None)
    else:
        device[DEVICE_DATA_KEY]["EVTLO"] = dict(io)
        if name is not None:
            device[DEVICE_DATA_KEY]["EVTLO"]["name"] = name
    return device


def _a35_entity_id(hass: HomeAssistant, device: dict) -> str | None:
    """按 unique_id 取 lock 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        LOCK_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], "EVTLO"),
    )


async def _a35_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a35_loaded_entry(hass, devices, client=None, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_A35_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _a35_client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart.core.hub.LifeSmartHub.async_setup",
                        new=_a35_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _a35_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
    await hass.async_block_till_done()


async def _a35_push(hass: HomeAssistant, device: dict, payload: dict) -> None:
    """向 EVTLO 的单实体信号推送一条 IO 数据。"""
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], "EVTLO"
    )
    async_dispatcher_send(
        hass, f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{unique_id}", payload
    )
    await hass.async_block_till_done()


class TestBuildLockDescription:
    """build_lock_description 的校验与取值规则。"""

    def test_builds_description_without_commands(self):
        description = lock_platform.build_lock_description(
            "EVTLO", {"processor_type": "type_bit_0_switch"}
        )

        assert isinstance(description, lock_platform.LifeSmartLockEntityDescription)
        assert description.key == "EVTLO"
        io = description.ios["EVTLO"]
        assert io.processor_type == "type_bit_0_switch"
        assert io.commands == {}

    def test_missing_processor_type_raises(self):
        with pytest.raises(ValueError, match="Missing processor_type"):
            lock_platform.build_lock_description("EVTLO", {})


class TestLockA35Contracts:
    """A3-5：lock 平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """N5：设备注册表条目的厂商、三元组标识符、上级网关与固件版本。"""
        device = _a35_lock_device({"type": 1, "val": 0})
        device["ver"] = "2.0.1"

        async with _a35_loaded_entry(hass, [device], register_gateways=True) as (
            entry,
            _,
        ):
            gateway_id = entry.runtime_data.gateway_device_id(device["agt"])
            assert gateway_id is not None

            identifiers = {(DOMAIN, device["agt"], device["me"])}
            device_entry = dr.async_get(hass).async_get_device(identifiers=identifiers)
            assert device_entry is not None
            assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
            assert device_entry.identifiers == identifiers
            assert device_entry.via_device_id == gateway_id
            assert device_entry.sw_version == "2.0.1"

    @pytest.mark.asyncio
    async def test_entity_naming_and_parallel_updates(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称按 has_entity_name 取 IO 名称或键。"""
        assert lock_platform.PARALLEL_UPDATES == 0
        named = _a35_lock_device({"type": 1, "val": 0}, name="Front Door")
        unnamed = _a35_lock_device({"type": 1, "val": 0})
        unnamed.update({"me": "lk_ls_unnamed", "name": "Unnamed Lock"})

        async with _a35_loaded_entry(hass, [named, unnamed]):
            registry = er.async_get(hass)
            for device, expected_name in ((named, "Front Door"), (unnamed, "EVTLO")):
                entity_id = _a35_entity_id(hass, device)
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name == expected_name
                entity = hass.data["entity_components"][LOCK_DOMAIN].get_entity(
                    entity_id
                )
                assert entity.has_entity_name is True
                assert entity.supported_features == LockEntityFeature(0)

    @pytest.mark.parametrize(
        ("io_type", "expected_state"),
        [(1, LockState.UNLOCKED), (0, LockState.LOCKED)],
        ids=["type_1_unlocked", "type_0_locked"],
    )
    @pytest.mark.asyncio
    async def test_polarity_follows_spec_p50(
        self, hass: HomeAssistant, io_type: int, expected_state: str
    ):
        """规格书 v2.32 第 50 页：type%2==1 打开（unlocked）、type%2==0 关闭（locked）。"""
        device = _a35_lock_device({"type": io_type, "val": 0})

        async with _a35_loaded_entry(hass, [device]):
            entity_id = _a35_entity_id(hass, device)
            assert hass.states.get(entity_id).state == expected_state

    @pytest.mark.asyncio
    async def test_push_updates_state_and_restores_availability(
        self, hass: HomeAssistant
    ):
        """T3：单实体推送更新状态；设备缺失致不可用后推送恢复可用。"""
        device = _a35_lock_device({"type": 1, "val": 0})

        async with _a35_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a35_entity_id(hass, device)
            assert hass.states.get(entity_id).state == LockState.UNLOCKED

            await _a35_push(hass, device, {"type": 0, "val": 0})
            assert hass.states.get(entity_id).state == LockState.LOCKED

            get_devices.return_value = []
            await _a35_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _a35_push(hass, device, {"type": 1, "val": 0})
            assert hass.states.get(entity_id).state == LockState.UNLOCKED

    @pytest.mark.asyncio
    async def test_missing_io_is_unknown_and_available(self, hass: HomeAssistant):
        """T3：设备数据里没有 EVTLO 时实体仍创建、unknown 且可用；刷新后保持。"""
        device = _a35_lock_device(None)

        async with _a35_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a35_entity_id(hass, device)
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            get_devices.return_value = [copy.deepcopy(device)]
            await _a35_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_service_calls_never_reach_client(self, hass: HomeAssistant):
        """N39：lock 与 unlock 服务抛 ServiceNotSupported，不下发任何命令。"""
        device = _a35_lock_device({"type": 1, "val": 0})
        client = _a35_client()

        async with _a35_loaded_entry(hass, [device], client):
            entity_id = _a35_entity_id(hass, device)
            for service in (SERVICE_LOCK, SERVICE_UNLOCK):
                with pytest.raises(ServiceNotSupported):
                    await hass.services.async_call(
                        LOCK_DOMAIN, service, {"entity_id": entity_id}, blocking=True
                    )
            client.async_send_single_command.assert_not_awaited()
