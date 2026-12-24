"""LifeSmart remote 平台测试：命名、设备信息、红外命令下发与错误映射。"""

from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart.remote as remote_module
from custom_components.lifesmart.core.const import DOMAIN, MANUFACTURER
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.remote import (
    LifeSmartRemoteEntity,
    async_setup_entry,
)
from custom_components.lifesmart.tests.utils.helpers import (
    attach_hub,
    create_mock_hub,
    patched_hub_setup,
)
from custom_components.lifesmart.tests.utils.typed_factories import (
    create_mock_config_data,
)

_ENTRY_ID = "remote_a38_entry"
_DIRECT_ENTRY_ID = "remote_a38_direct_entry"
_HUB = "hub_a"
_UNREGISTERED_HUB = "hub_unregistered"
_SERVICE_SEND_COMMAND = "send_command"
_ATTR_COMMAND = "command"
_STATE = {"power": 1, "mode": 4, "temp": 22, "wind": 2, "swing": 0}

# 超级碗 PDF p44 与 p45 的能力数据范例
_FULL_FEATURES = {
    "code_mode": "full",
    "frequency": 38000,
    "ability": [
        {"temperature": "18,19,30", "mode": 0, "wind": "0,1,2,3"},
        {"temperature": "16,26", "mode": 1, "wind": "0,1"},
        {"mode": 2, "wind": "0"},
    ],
}
_KEYS_FEATURES = {
    "code_mode": "keys",
    "keys": [
        "LR SWING",
        "TEMPDOWN",
        "TEMPUP",
        "UD_WIND_MODE_SWING",
        "WIND_SPEED",
        "COOL",
        "POWER",
    ],
    "frequency": 37910,
}


def _config(category: str = "tv", hub_id: str | None = _HUB, **extra) -> dict:
    """一条遥控器配置；extra 覆盖或追加字段。"""
    config = {
        "hub_id": hub_id,
        "device_id": "ir1",
        "category": category,
        "brand": "sony",
        "idx": "idx1",
    }
    config.update(extra)
    return config


def _client(features=None) -> MagicMock:
    """红外相关客户端方法均为返回 0 的 AsyncMock。"""
    client = MagicMock()
    client.get_ir_remote_feature_async = AsyncMock(
        return_value={"keys": ["POWER", "VOL_UP"]} if features is None else features
    )
    client.async_send_ir_key = AsyncMock(return_value=0)
    client.async_ir_control = AsyncMock(return_value=0)
    return client


def _devices() -> list[dict]:
    """只含一个已注册网关的最小设备列表。"""
    return [
        {
            "agt": _HUB,
            "me": "a1",
            "devtype": "SL_P_SW",
            "name": "Device a1",
            "data": {},
        }
    ]


async def _register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _loaded_remote_entry(hass: HomeAssistant, client, remotes: dict):
    """经真实 async_setup 加载 entry 并仅转发 remote 平台。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=create_mock_config_data(),
        options={"remotes": remotes},
        entry_id=_ENTRY_ID,
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(_devices(), client):
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "custom_components.lifesmart.core.hub.LifeSmartHub.async_setup",
                    new=_register_gateways,
                )
            )
            stack.enter_context(
                patch(
                    "custom_components.lifesmart._get_active_platforms",
                    return_value=[Platform.REMOTE],
                )
            )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry


def _entity_id(hass: HomeAssistant, entry, remote_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        REMOTE_DOMAIN, DOMAIN, f"{entry.entry_id}_remote_{remote_id}"
    )


def _remote_entries(hass: HomeAssistant) -> list:
    registry = er.async_get(hass)
    return [e for e in registry.entities.values() if e.domain == REMOTE_DOMAIN]


async def _send(hass: HomeAssistant, entity_id: str, command: str) -> None:
    await hass.services.async_call(
        REMOTE_DOMAIN,
        _SERVICE_SEND_COMMAND,
        {ATTR_ENTITY_ID: entity_id, _ATTR_COMMAND: [command]},
        blocking=True,
    )


def _direct_remote(hass: HomeAssistant, client, config=None, *, hub=None):
    """不经 HA 加载，直接构造实体并替换状态写入。"""
    hub = create_mock_hub([], client) if hub is None else hub
    entry = attach_hub(hass, hub, entry_id=_DIRECT_ENTRY_ID)
    entity = LifeSmartRemoteEntity(
        entry, "r1", _config("tv") if config is None else config
    )
    entity.hass = hass
    entity.entity_id = "remote.direct"
    entity.async_write_ha_state = MagicMock()
    return entity


class TestRemoteContracts:
    """A3-8：remote 平台迁移到 LifeSmartEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_naming_device_info_and_parallel_updates(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；设备信息只写 via_device_id，不写 via_device。"""
        assert remote_module.PARALLEL_UPDATES == 0
        remotes = {
            "r1": _config("tv", name="Living Room TV"),
            "r2": _config("tv", hub_id=_UNREGISTERED_HUB),
        }
        async with _loaded_remote_entry(hass, _client(), remotes) as entry:
            gateway = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, _HUB)})
            assert gateway is not None
            assert entry.runtime_data.gateway_device_id(_HUB) == gateway.id
            assert entry.runtime_data.gateway_device_id(_UNREGISTERED_HUB) is None
            component = hass.data["entity_components"][REMOTE_DOMAIN]

            registered = component.get_entity(_entity_id(hass, entry, "r1"))
            assert registered.has_entity_name is True
            assert registered.should_poll is False
            assert registered.name is None
            info = registered.device_info
            assert info["via_device_id"] == gateway.id
            assert "via_device" not in info
            assert info["manufacturer"] == MANUFACTURER
            assert info["model"] == "sony tv Remote"
            device = dr.async_get(hass).async_get_device(
                identifiers={(DOMAIN, f"{entry.entry_id}_remote_r1")}
            )
            assert device.via_device_id == gateway.id

            orphan = component.get_entity(_entity_id(hass, entry, "r2"))
            assert "via_device_id" not in orphan.device_info
            assert "via_device" not in orphan.device_info
            orphan_device = dr.async_get(hass).async_get_device(
                identifiers={(DOMAIN, f"{entry.entry_id}_remote_r2")}
            )
            assert orphan_device.via_device_id is None

            state = hass.states.get(_entity_id(hass, entry, "r1"))
            assert state.attributes["available_keys"] == ["POWER", "VOL_UP"]
            assert state.attributes["hub_id"] == _HUB

    @pytest.mark.asyncio
    async def test_unique_id_and_friendly_name_are_unchanged(
        self, hass: HomeAssistant
    ):
        """N34：配置名与回退名原样成为 friendly_name，unique_id 保持原格式。"""
        remotes = {
            "r1": _config("tv", name="Living Room TV"),
            "r2": _config("tv"),
        }
        async with _loaded_remote_entry(hass, _client(), remotes) as entry:
            registry = er.async_get(hass)
            for remote_id, friendly_name in (
                ("r1", "Living Room TV"),
                ("r2", "遥控器 r2"),
            ):
                entity_id = _entity_id(hass, entry, remote_id)
                assert entity_id is not None
                unique_id = f"{entry.entry_id}_remote_{remote_id}"
                assert registry.async_get(entity_id).unique_id == unique_id
                state = hass.states.get(entity_id)
                assert state.attributes["friendly_name"] == friendly_name

    @pytest.mark.asyncio
    async def test_empty_options_create_no_entities(self, hass: HomeAssistant):
        """未配置遥控器时不创建实体。"""
        async with _loaded_remote_entry(hass, _client(), {}):
            assert _remote_entries(hass) == []

    @pytest.mark.parametrize("category", ["tv", "ac"])
    @pytest.mark.parametrize(
        ("error", "translation_key", "reauth", "placeholders"),
        [
            (
                LifeSmartAPIError("api boom", code=10001),
                "api_error",
                False,
                None,
            ),
            (
                LifeSmartAuthError("expired", code=10005),
                "auth_error",
                True,
                None,
            ),
            (
                LifeSmartAuthError("expired", code=10006),
                "auth_error",
                True,
                None,
            ),
            (OSError("net down"), "communication_error", False, None),
            (17, "command_failed", False, {"code": "17"}),
        ],
        ids=[
            "api_error",
            "auth_error_10005",
            "auth_error_10006",
            "communication_error",
            "command_failed",
        ],
    )
    @pytest.mark.asyncio
    async def test_send_command_error_mapping(
        self,
        hass: HomeAssistant,
        category,
        error,
        translation_key,
        reauth,
        placeholders,
    ):
        """T2：命令错误按类型映射，仅凭据错误发起 reauth。"""
        client = _client(_KEYS_FEATURES if category == "ac" else None)
        sender = client.async_send_ir_key
        if isinstance(error, int):
            sender.return_value = error
        else:
            sender.side_effect = error
        remotes = {"r1": _config(category)}
        async with _loaded_remote_entry(hass, client, remotes) as entry:
            with pytest.raises(HomeAssistantError) as exc_info:
                await _send(hass, _entity_id(hass, entry, "r1"), "power")

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            sender.assert_awaited_once()
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)

    @pytest.mark.asyncio
    async def test_send_command_service_dispatches_ir_key(self, hass: HomeAssistant):
        """remote.send_command 服务经实体下发红外按键，成功时不发起 reauth。"""
        client = _client()
        async with _loaded_remote_entry(hass, client, {"r1": _config("tv")}) as entry:
            await _send(hass, _entity_id(hass, entry, "r1"), "POWER")

            client.async_send_ir_key.assert_awaited_once_with(
                agt=_HUB,
                me="ir1",
                category="tv",
                brand="sony",
                keys=["POWER"],
                ai="",
                idx="idx1",
            )
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert flows == []


class TestRemoteSetupDirect:
    """不经 HA entry 加载的 async_setup_entry 与 DeviceInfo 单元校验。"""

    @pytest.mark.asyncio
    async def test_empty_options_skip_add_entities(self, hass: HomeAssistant):
        """未配置遥控器时不调用 async_add_entities。"""
        entry = attach_hub(hass, create_mock_hub([], _client()), entry_id="empty")
        add_entities = MagicMock()
        await async_setup_entry(hass, entry, add_entities)
        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_setup_adds_entities_without_update_before_add(
        self, hass: HomeAssistant
    ):
        """async_add_entities 只收到实体列表，不再传 update_before_add。"""
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=_DIRECT_ENTRY_ID,
            options={"remotes": {"r1": _config("tv"), "r2": _config("ac")}},
        )
        attach_hub(hass, create_mock_hub([], _client()), entry)
        add_entities = MagicMock()

        await async_setup_entry(hass, entry, add_entities)

        add_entities.assert_called_once()
        assert len(add_entities.call_args.args) == 1
        assert add_entities.call_args.kwargs == {}
        added = add_entities.call_args.args[0]
        assert [e.unique_id for e in added] == [
            f"{_DIRECT_ENTRY_ID}_remote_r1",
            f"{_DIRECT_ENTRY_ID}_remote_r2",
        ]

    @pytest.mark.parametrize(
        ("hub_id", "gateway", "expected"),
        [
            (_HUB, "gw_dev_1", {"via_device_id": "gw_dev_1"}),
            (_UNREGISTERED_HUB, None, {}),
            (None, None, {}),
        ],
        ids=["registered", "unregistered", "no_hub_id"],
    )
    @pytest.mark.asyncio
    async def test_device_info_via_device_id(
        self, hass: HomeAssistant, hub_id, gateway, expected
    ):
        """仅在网关设备已注册时写 via_device_id；无 hub_id 时不查询网关。"""
        hub = create_mock_hub([], _client())
        hub.gateway_device_id.return_value = gateway
        entity = _direct_remote(hass, hub.get_client(), _config(hub_id=hub_id), hub=hub)

        info = entity.device_info
        assert info.get("via_device_id") == expected.get("via_device_id")
        assert ("via_device_id" in info) == bool(expected)
        assert "via_device" not in info
        assert info["identifiers"] == {(DOMAIN, f"{_DIRECT_ENTRY_ID}_remote_r1")}
        if hub_id is None:
            hub.gateway_device_id.assert_not_called()
        else:
            hub.gateway_device_id.assert_called_once_with(hub_id)


class TestRemoteFeatureFetch:
    """async_added_to_hass 取按键列表的边界。"""

    @pytest.mark.asyncio
    async def test_client_without_feature_api_declares_no_keys(
        self, hass: HomeAssistant
    ):
        """本地客户端没有红外码库接口时不声明任何按键。"""
        client = SimpleNamespace(
            async_send_ir_key=AsyncMock(return_value=0),
            async_ir_control=AsyncMock(return_value=0),
        )
        entity = _direct_remote(hass, client)

        await entity.async_added_to_hass()

        assert entity.extra_state_attributes["available_keys"] == []

    @pytest.mark.parametrize(
        "error",
        [LifeSmartAPIError("feature failed"), OSError("net down"), ValueError("bad")],
        ids=["api_error", "os_error", "value_error"],
    )
    @pytest.mark.asyncio
    async def test_fetch_failure_declares_no_keys(self, hass: HomeAssistant, error):
        """取按键列表失败只记警告，不声明按键，也不抛出。"""
        client = _client()
        client.get_ir_remote_feature_async.side_effect = error
        entity = _direct_remote(hass, client)

        await entity.async_added_to_hass()

        assert entity.extra_state_attributes["available_keys"] == []

    @pytest.mark.parametrize(
        ("category", "parser"),
        [("tv", "_parse_normal_features"), ("ac", "_parse_ac_features")],
    )
    @pytest.mark.asyncio
    async def test_parser_errors_propagate(
        self, hass: HomeAssistant, monkeypatch, category, parser
    ):
        """解析器的意外异常必须暴露，不能伪装成无按键。"""
        entity = _direct_remote(hass, _client(), _config(category))
        monkeypatch.setattr(entity, parser, MagicMock(side_effect=RuntimeError("boom")))

        with pytest.raises(RuntimeError, match="boom"):
            await entity.async_added_to_hass()

    @pytest.mark.asyncio
    async def test_feature_api_called_with_config(self, hass: HomeAssistant):
        """按键列表只来自红外 features 接口，且以配置的类别、品牌、idx 查询。"""
        client = _client({"keys": "POWER, MUTE"})
        entity = _direct_remote(hass, client)

        await entity.async_added_to_hass()

        client.get_ir_remote_feature_async.assert_awaited_once_with(
            category="tv", brand="sony", idx="idx1"
        )
        assert entity.extra_state_attributes["available_keys"] == ["POWER", "MUTE"]


class TestRemoteSendCommand:
    """async_send_command 的直接行为。"""

    @pytest.mark.asyncio
    async def test_tuple_command_with_idx(self, hass: HomeAssistant):
        """command 接受任意 Iterable[str]；有 idx 时随命令下发。"""
        client = _client()
        entity = _direct_remote(hass, client)

        await entity.async_send_command(("POWER", "VOL_UP"))

        client.async_send_ir_key.assert_awaited_once_with(
            agt=_HUB,
            me="ir1",
            category="tv",
            brand="sony",
            keys=["POWER", "VOL_UP"],
            ai="",
            idx="idx1",
        )

    @pytest.mark.asyncio
    async def test_command_without_idx_omits_idx(self, hass: HomeAssistant):
        """idx 缺省时不传 idx。"""
        client = _client()
        entity = _direct_remote(hass, client, _config("tv", idx=None))

        await entity.async_send_command(["POWER"])

        client.async_send_ir_key.assert_awaited_once_with(
            agt=_HUB,
            me="ir1",
            category="tv",
            brand="sony",
            keys=["POWER"],
            ai="",
        )
        assert "idx" not in client.async_send_ir_key.await_args.kwargs

    @pytest.mark.parametrize("code_mode", ["full", "power_independent", "power_flip"])
    @pytest.mark.asyncio
    async def test_state_ac_without_state_is_refused(
        self, hass: HomeAssistant, code_mode
    ):
        """状态型空调缺任何一项状态都不下发，提示改用 send_ackeys。"""
        client = _client({**_FULL_FEATURES, "code_mode": code_mode})
        entity = _direct_remote(hass, client, _config("ac"))
        partial = {name: value for name, value in _STATE.items() if name != "swing"}

        for command, state in (("power", {}), ("temp_up", partial)):
            with pytest.raises(HomeAssistantError) as exc_info:
                await entity.async_send_command([command], **state)
            assert exc_info.value.translation_key == "ac_state_unknown"

        client.async_ir_control.assert_not_awaited()
        client.async_send_ir_key.assert_not_awaited()

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("mode", {"key": "mode"}),
            ("temp_up", {"key": "temp", "keyDetail": "TEMP_UP"}),
            ("temp_down", {"key": "temp", "keyDetail": "TEMP_DOWN"}),
        ],
    )
    @pytest.mark.asyncio
    async def test_state_ac_with_full_state(
        self, hass: HomeAssistant, command, expected
    ):
        """状态给全时走 SendACKeys，带 idx；老名称换成 PDF 的 key 与 keyDetail。"""
        client = _client(_FULL_FEATURES)
        entity = _direct_remote(hass, client, _config("ac"))

        await entity.async_send_command([command], **_STATE)

        client.async_ir_control.assert_awaited_once_with(
            "ir1",
            {
                "agt": _HUB,
                "me": "ir1",
                "category": "ac",
                "brand": "sony",
                "idx": "idx1",
                **_STATE,
                **expected,
            },
        )
        client.async_send_ir_key.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_keys_ac_uses_send_keys_and_old_names(self, hass: HomeAssistant):
        """按键型空调走 SendKeys；遥控器键名原样用，老名称换成对应键名。"""
        client = _client(_KEYS_FEATURES)
        entity = _direct_remote(hass, client, _config("ac"))

        await entity.async_send_command(
            ["power", "temp_up", "temp_down", "wind", "swing", "COOL", "mode"]
        )

        client.async_send_ir_key.assert_awaited_once_with(
            agt=_HUB,
            me="ir1",
            category="ac",
            brand="sony",
            keys=[
                "POWER",
                "TEMPUP",
                "TEMPDOWN",
                "WIND_SPEED",
                "UD_WIND_MODE_SWING",
                "COOL",
                # 范例遥控器没有 MODE 键，原样发送
                "mode",
            ],
            ai="",
            idx="idx1",
        )
        client.async_ir_control.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_ac_features_are_fetched_again_before_sending(
        self, hass: HomeAssistant
    ):
        """启动时没取到能力数据，下发前再取一次。"""
        client = _client()
        client.get_ir_remote_feature_async.side_effect = [
            LifeSmartAPIError("feature failed"),
            _KEYS_FEATURES,
        ]
        entity = _direct_remote(hass, client, _config("ac"))
        await entity.async_added_to_hass()

        await entity.async_send_command(["power"])

        assert client.async_send_ir_key.await_args.kwargs["keys"] == ["POWER"]

    @pytest.mark.asyncio
    async def test_ac_without_feature_api(self, hass: HomeAssistant):
        """8888 查不到能力数据：状态不全时拒绝，给全时按原通道下发。"""
        client = SimpleNamespace(
            async_send_ir_key=AsyncMock(return_value=0),
            async_ir_control=AsyncMock(return_value=0),
        )
        entity = _direct_remote(hass, client, _config("ac"))

        with pytest.raises(HomeAssistantError) as exc_info:
            await entity.async_send_command(["power"])
        assert exc_info.value.translation_key == "ac_state_unknown"
        client.async_ir_control.assert_not_awaited()

        await entity.async_send_command(["power"], **_STATE)
        client.async_ir_control.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_state_ac_attributes(self, hass: HomeAssistant):
        """能力数据按 PDF 的 ability 结构汇总；main 的老命令名都在列表里。"""
        entity = _direct_remote(hass, _client(_FULL_FEATURES), _config("ac"))

        await entity.async_added_to_hass()

        attrs = entity.extra_state_attributes
        assert {"power", "mode", "temp_up", "temp_down", "wind", "swing"} <= set(
            attrs["available_keys"]
        )
        assert attrs["temperature_range"] == {"min": 16, "max": 30, "unit": "℃"}
        assert attrs["supported_modes"] == [0, 1, 2]
        assert attrs["wind_levels"] == [0, 1, 2, 3]

    @pytest.mark.asyncio
    async def test_off_or_empty_command_sends_nothing(self, hass: HomeAssistant):
        """关闭状态或空命令只记警告，不下发；重新打开后恢复。"""
        client = _client()
        entity = _direct_remote(hass, client)

        await entity.async_turn_off()
        assert entity.is_on is False
        await entity.async_send_command(["POWER"])
        client.async_send_ir_key.assert_not_awaited()

        await entity.async_turn_on()
        assert entity.is_on is True
        await entity.async_send_command([])
        await entity.async_send_command(())
        client.async_send_ir_key.assert_not_awaited()
        assert entity.async_write_ha_state.call_count == 2

        await entity.async_send_command(["POWER"])
        client.async_send_ir_key.assert_awaited_once()
