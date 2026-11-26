"""
LifeSmart 门锁 (Lock) 平台测试套件。

测试 LifeSmartLock 实体的核心行为：
- 平台设置和实体创建
- Lock/Unlock/Open 命令派发
- 状态更新（通过 dispatcher）
- Gen2 lock_features 消费（alm_bitmask 报警状态；OPEN 由命令元数据驱动）
- 边界条件处理

现状:
  extended_static_config_preprocessor.py 把 "lock_features" 与
  "_generation" / "climate_config" / "cover_features" 一同复制进静态配置，
  get_generation2_features(device, "lock") 可从 source_mapping 取得
  lock_features；提取失败时 lock.py 的 _get_lock_features 返回 None。
  SL_LK_LS 的 IO 依据仓库规格 md 2.8.1（全部 IO 为 R，没有下发命令）。
"""

from unittest.mock import AsyncMock, MagicMock
from typing import Any

import pytest
from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN, LockEntityFeature
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import SERVICE_LOCK, SERVICE_UNLOCK
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart import lock as lock_platform
from custom_components.lifesmart.core.const import (
    LIFESMART_SIGNAL_UPDATE_ENTITY,
    DEVICE_DATA_KEY,
)
from custom_components.lifesmart.core.data.processors.feature_extraction import (
    FeatureExtractionError,
    get_generation2_features,
    has_generation2_features,
)
from custom_components.lifesmart.core.resolver import (
    get_device_resolver,
    validate_device_support,
)
from ..utils.typed_factories import create_gen2_devices
from ..utils.helpers import create_mock_hub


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

    @pytest.mark.asyncio
    async def test_lock_features_extraction_available_and_error_returns_none(
        self,
        mock_lock_devices_only: list,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """验证 lock_features 可提取，且提取失败时 _get_lock_features 返回 None。

        lock_features 经 extended_static_config_preprocessor 流入 source_mapping；
        lock.py 的 _get_lock_features 捕获 FeatureExtractionError 并返回 None。
        """
        device = mock_lock_devices_only[0]

        # SL_LK_LS 的 lock_features 已可通过 Gen2 特性提取接口取得
        assert has_generation2_features(
            device, "lock"
        ), "SL_LK_LS 应具备 Gen2 lock_features"
        assert (
            lock_platform._get_lock_features(device) is not None
        ), "_get_lock_features 应返回 SL_LK_LS 的 lock_features"

        # 提取接口抛出 FeatureExtractionError 时，_get_lock_features 返回 None
        def _raise_feature_extraction_error(
            device: dict[str, Any], platform: str
        ) -> dict[str, Any]:
            raise FeatureExtractionError(
                f"Missing Gen2 lock_features for device {device.get('me')}"
            )

        monkeypatch.setattr(
            lock_platform,
            "get_generation2_features",
            _raise_feature_extraction_error,
        )
        result = lock_platform._get_lock_features(device)
        assert (
            result is None
        ), "_get_lock_features 应在 FeatureExtractionError 时返回 None"


# ==================== Lock 命令测试 ====================


class TestLockCommands:
    """测试锁的 lock/unlock/open 命令派发。

    依据仓库规格 md 2.8.1（全部 IO 为 R，没有下发命令），device_specs.py 中
    SL_LK_LS 的 EVTLO 没有命令元数据。因此 lock/unlock 调用会因缺失命令
    元数据而抛出 HomeAssistantError，不回退到猜测的命令。
    """

    @pytest.mark.asyncio
    async def test_lock_command_fails_with_no_command_metadata(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
    ):
        """验证 EVTLO 只读端口锁定时正确报错（当前规范限制）。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        from homeassistant.exceptions import HomeAssistantError

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                LOCK_DOMAIN,
                SERVICE_LOCK,
                {"entity_id": entity_id},
                blocking=True,
            )
        assert "No lock.EVTLO.lock command metadata found" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_unlock_command_fails_with_no_command_metadata(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
    ):
        """验证 EVTLO 只读端口解锁时正确报错（当前规范限制）。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        from homeassistant.exceptions import HomeAssistantError

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                LOCK_DOMAIN,
                SERVICE_UNLOCK,
                {"entity_id": entity_id},
                blocking=True,
            )
        assert "No lock.EVTLO.unlock command metadata found" in str(exc_info.value)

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

    @pytest.mark.asyncio
    async def test_alarm_state_extraction(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """验证 ALM bitmask 报警状态提取（基于 lock_features 的 bit_definitions）。

        alarm_states 以 bit 名 → bool 字典形式暴露在实体属性中。
        """
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        device = mock_lock_devices_only[0]
        device[DEVICE_DATA_KEY] = {
            "EVTLO": {"val": 4121, "type": 1},
            "ALM": {"val": 2},
            "BAT": {"val": 88},
        }

        async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None

        extra_attrs = lock_state.attributes
        alarm_states = extra_attrs.get("alarm_states", {})
        assert isinstance(alarm_states, dict), "alarm_states 应为字典（即使为空）"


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

    @pytest.mark.asyncio
    async def test_lock_with_invalid_alm_value(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """验证 ALM 值格式错误时锁不会崩溃。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None, "锁实体应已注册"

        device = mock_lock_devices_only[0]
        device[DEVICE_DATA_KEY] = {
            "EVTLO": {"val": 0},
            "ALM": {"invalid": 0},
            "BAT": {"val": 50},
        }

        async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        lock_state = hass.states.get(entity_id)
        assert lock_state is not None, "ALM 格式无效时锁不应崩溃"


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
        assert has_generation2_features(device, "lock")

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
        """lock_features 可用时 OPEN 仍不被支持：OPEN 只由命令元数据驱动。

        依据：修回后的仓库规格 md 2.8.1 全部 IO 为 R（没有下发命令），
        device_specs.py 中 SL_LK_LS 的 EVTLO 没有 commands；lock_features
        可用不应使 OPEN 被开启。
        """
        device = mock_lock_devices_only[0]
        assert (
            lock_platform._get_lock_features(device) is not None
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

    @pytest.mark.asyncio
    async def test_alarm_states_mapped_from_alm_bitmask(
        self,
        hass: HomeAssistant,
        setup_integration_lock_only: ConfigEntry,
        mock_lock_devices_only: list,
    ):
        """ALM bitmask 报警位映射为具名报警状态。"""
        entity_id = _get_lock_entity_id(hass)
        assert entity_id is not None

        device = mock_lock_devices_only[0]
        device[DEVICE_DATA_KEY] = {
            "EVTLO": {"val": 4121, "type": 1},
            "ALM": {"val": 3},
            "BAT": {"val": 88},
        }

        async_dispatcher_send(hass, LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        alarm_states = hass.states.get(entity_id).attributes.get("alarm_states", {})
        assert len(alarm_states) > 0, "alarm_states 应包含具名报警位"
        assert isinstance(alarm_states, dict)
        assert any(alarm_states.values()), "bits 0+1 中至少应有一个活跃报警"
