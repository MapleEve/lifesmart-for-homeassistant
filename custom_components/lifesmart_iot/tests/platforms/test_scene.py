"""LifeSmart scene 平台测试：云端场景列表、实体创建、激活命令与错误映射。"""

from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.scene import DOMAIN as SCENE_DOMAIN
from homeassistant.config_entries import (
    CONN_CLASS_LOCAL_PUSH,
    SOURCE_REAUTH,
)
from homeassistant.const import ATTR_ENTITY_ID, CONF_TYPE, SERVICE_TURN_ON, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, PlatformNotReady
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.scene as scene_module
from custom_components.lifesmart_iot.core.const import CONF_EXCLUDE_AGTS, DOMAIN
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.tests.utils.helpers import (
    attach_hub,
    create_mock_hub,
    patched_hub_setup,
)
from custom_components.lifesmart_iot.tests.utils.typed_factories import (
    create_mock_config_data,
)

_A35_ENTRY_ID = "scene_a35_entry"
_HUB_A = "hub_a"
_HUB_B = "hub_b"
_EXCLUDED_HUB = "hub_excluded"

_SCENES = {
    _HUB_A: [
        {"cls": "scene", "id": "s1", "name": "Home"},
        {"cls": "scene", "id": "s2", "name": "Away"},
        {"cls": "groupsw", "id": "g1", "name": "Group"},
    ],
    _HUB_B: [{"cls": "scene", "id": "s3", "name": "Night"}],
}


def _a35_device(agt: str, me: str) -> dict:
    """场景测试只读取网关 ID 的最小设备。"""
    return {
        "agt": agt,
        "me": me,
        "devtype": "SL_P_SW",
        "name": f"Device {me}",
        "data": {},
    }


def _a35_client(scenes: dict | None = None, return_code: int = 0) -> MagicMock:
    """SceneGet 按网关返回场景列表、SceneSet 返回 return_code 的客户端替身。"""
    client = MagicMock()
    lists = _SCENES if scenes is None else scenes
    client.async_get_scene_list = AsyncMock(side_effect=lambda agt: lists[agt])
    client.async_set_scene = AsyncMock(return_value=return_code)
    return client


def _a35_devices() -> list[dict]:
    """含三个网关的最小设备列表。"""
    return [
        _a35_device(_HUB_A, "a1"),
        _a35_device(_HUB_A, "a2"),
        _a35_device(_HUB_B, "b1"),
        _a35_device(_EXCLUDED_HUB, "x1"),
    ]


def _a35_hub(client, *, excluded_hubs=(_EXCLUDED_HUB,), connection_type=None):
    """含三个网关设备的 hub 替身；connection_type 为 None 时保持云端。"""
    hub = create_mock_hub(_a35_devices(), client)
    hub.get_exclude_config.return_value = (set(), set(excluded_hubs))
    if connection_type is not None:
        hub.connection_type = connection_type
    return hub


async def _a35_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a35_loaded_scene_entry(
    hass: HomeAssistant,
    client,
    *,
    excluded_hubs=(_EXCLUDED_HUB,),
    connection_type=None,
):
    """经真实 async_setup 加载 entry 并仅转发 scene 平台。"""
    data = create_mock_config_data()
    if connection_type is not None:
        data[CONF_TYPE] = connection_type
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=data,
        options={CONF_EXCLUDE_AGTS: ",".join(excluded_hubs)},
        entry_id=_A35_ENTRY_ID,
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(_a35_devices(), client):
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                    new=_a35_register_gateways,
                )
            )
            stack.enter_context(
                patch(
                    "custom_components.lifesmart_iot._get_active_platforms",
                    return_value=[Platform.SCENE],
                )
            )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry


def _a35_entity_id(hass: HomeAssistant, agt: str, scene_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        SCENE_DOMAIN, DOMAIN, f"{agt}_scene_{scene_id}"
    )


def _a35_scene_entries(hass: HomeAssistant) -> list:
    registry = er.async_get(hass)
    return [e for e in registry.entities.values() if e.domain == SCENE_DOMAIN]


async def _a35_turn_on(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call(
        SCENE_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


class TestSceneSetupFailure:
    """不经 mock_hub_for_testing，直接验证 async_setup_entry 的失败语义。"""

    @pytest.mark.parametrize(
        "error",
        [LifeSmartAPIError("boom", 10008), ConnectionResetError("lost")],
        ids=["api_error", "os_error"],
    )
    @pytest.mark.asyncio
    async def test_scene_list_failure_raises_platform_not_ready(
        self, hass: HomeAssistant, error
    ):
        """SceneGet 失败时抛 PlatformNotReady，原因保留为 __cause__。"""
        client = _a35_client()
        client.async_get_scene_list.side_effect = error
        entry = attach_hub(hass, _a35_hub(client), entry_id=_A35_ENTRY_ID)
        add_entities = MagicMock()

        with pytest.raises(PlatformNotReady, match=_HUB_A) as exc_info:
            await scene_module.async_setup_entry(hass, entry, add_entities)

        assert exc_info.value.__cause__ is error
        add_entities.assert_not_called()


class TestSceneA35Contracts:
    """A3-5：scene 平台重建为云端 SceneGet/SceneSet 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_naming_and_parallel_updates(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称就是场景名，使用 has_entity_name。"""
        assert scene_module.PARALLEL_UPDATES == 0
        async with _a35_loaded_scene_entry(hass, _a35_client()):
            entity_id = _a35_entity_id(hass, _HUB_A, "s1")
            entry = er.async_get(hass).async_get(entity_id)
            assert entry.has_entity_name is True
            assert entry.original_name == "Home"
            entity = hass.data["entity_components"][SCENE_DOMAIN].get_entity(entity_id)
            assert entity.has_entity_name is True

    @pytest.mark.asyncio
    async def test_cloud_entry_creates_only_scene_class_entities(
        self, hass: HomeAssistant
    ):
        """N37：只收 cls 为 scene 的项，挂在所属网关设备下，跳过被排除的网关。"""
        client = _a35_client()
        async with _a35_loaded_scene_entry(hass, client):
            entries = _a35_scene_entries(hass)
            assert sorted(e.unique_id for e in entries) == [
                f"{_HUB_A}_scene_s1",
                f"{_HUB_A}_scene_s2",
                f"{_HUB_B}_scene_s3",
            ]
            assert _a35_entity_id(hass, _HUB_A, "g1") is None
            queried = [c.args[0] for c in client.async_get_scene_list.await_args_list]
            assert sorted(queried) == [_HUB_A, _HUB_B]

            devices = dr.async_get(hass)
            for agt, scene_id in ((_HUB_A, "s1"), (_HUB_A, "s2"), (_HUB_B, "s3")):
                gateway = devices.async_get_device(identifiers={(DOMAIN, agt)})
                entity_id = _a35_entity_id(hass, agt, scene_id)
                entry = er.async_get(hass).async_get(entity_id)
                assert entry.device_id == gateway.id

    @pytest.mark.asyncio
    async def test_local_entry_creates_no_scene_entities(self, hass: HomeAssistant):
        """本地 entry 不取场景列表，也不创建场景实体。"""
        client = _a35_client()
        client.supports.return_value = False
        async with _a35_loaded_scene_entry(
            hass, client, connection_type=CONN_CLASS_LOCAL_PUSH
        ):
            client.async_get_scene_list.assert_not_awaited()
            assert _a35_scene_entries(hass) == []

    @pytest.mark.asyncio
    async def test_turn_on_sets_scene_by_id(self, hass: HomeAssistant):
        """N38：scene.turn_on 以网关 ID 与场景 ID 调用 SceneSet 一次（云平台 PDF p47）。"""
        client = _a35_client()
        async with _a35_loaded_scene_entry(hass, client):
            await _a35_turn_on(hass, _a35_entity_id(hass, _HUB_A, "s2"))

            client.async_set_scene.assert_awaited_once_with(_HUB_A, "s2")

    @pytest.mark.asyncio
    async def test_same_name_scenes_activate_their_own_id(self, hass: HomeAssistant):
        """两个同名场景各自触发自己的 ID。"""
        client = _a35_client(
            {
                _HUB_A: [
                    {"cls": "scene", "id": "s1", "name": "Home"},
                    {"cls": "scene", "id": "s2", "name": "Home"},
                ],
                _HUB_B: [],
            }
        )
        async with _a35_loaded_scene_entry(hass, client):
            for scene_id in ("s2", "s1"):
                await _a35_turn_on(hass, _a35_entity_id(hass, _HUB_A, scene_id))
                client.async_set_scene.assert_awaited_with(_HUB_A, scene_id)

    @pytest.mark.parametrize(
        ("error", "translation_key", "reauth", "placeholders"),
        [
            (5, "command_failed", False, {"code": "5"}),
            (LifeSmartAuthError("expired", 10005), "auth_error", True, None),
            (LifeSmartAPIError("boom", 10008), "api_error", False, None),
            (ConnectionResetError("lost"), "communication_error", False, None),
        ],
        ids=["command_failed", "auth_error", "api_error", "communication_error"],
    )
    @pytest.mark.asyncio
    async def test_activate_error_mapping(
        self, hass: HomeAssistant, error, translation_key, reauth, placeholders
    ):
        """T2：命令错误按类型映射，仅凭据错误发起 reauth。

        HA 的 scene 在调用 async_activate 之前就已写入时间戳状态，所以不断言状态不变。
        """
        client = _a35_client()
        if isinstance(error, int):
            client.async_set_scene.return_value = error
        else:
            client.async_set_scene.side_effect = error
        async with _a35_loaded_scene_entry(hass, client) as entry:
            with pytest.raises(HomeAssistantError) as exc_info:
                await _a35_turn_on(hass, _a35_entity_id(hass, _HUB_A, "s1"))

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)
