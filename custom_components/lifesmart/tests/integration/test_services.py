"""
测试 services.py 的服务注册、路由与错误契约。

- 服务在集成 async_setup 注册，没有已加载 entry 时也存在
- send_ir_keys、send_ackeys、trigger_scene 按必填的 config_entry_id 落到该 entry 的客户端
- 入参由 schema 校验，客户端异常与非 0 返回码转为带翻译的 HomeAssistantError
- press_switch 是 switch 实体动作，由实体自身下发
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    DOMAIN as HOMEASSISTANT_DOMAIN,
    HomeAssistant,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.client.local_tcp_client import (
    LifeSmartTCPClient,
)
from custom_components.lifesmart.core.client.local_web_client import (
    LifeSmartLocalWebClient,
)
from custom_components.lifesmart.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart.core.const import (
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
    LOCAL_WEB_GATEWAY_SUFFIX,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import generate_unique_id
from custom_components.lifesmart.services import _coerce_int_or_hex
from ..utils.helpers import (
    attach_hub,
    create_mock_hub,
    filter_devices_by_hub,
    get_hub_id,
    patched_hub_setup,
    resolve_test_io_command,
)
from ..utils.typed_factories import (
    create_gen2_devices,
    create_mock_config_data,
    create_mock_lifesmart_devices,
)

SERVICES = (
    "send_ir_keys",
    "send_ackeys",
    "trigger_scene",
    "press_switch",
    "batch_set",
    "ep_cmd",
    "get_device_attrs",
    "nature_control",
    "get_gateways",
    "get_gateway_state",
    "add_gateway",
    "add_device",
    "remove_device",
    "search_smart_devices",
    "add_smart_device",
    "search_idev",
    "add_idev",
    "add_ir_remote",
    "delete_ir_remote",
    "rename_ir_remote",
    "send_multi_ir_keys",
    "get_ir_remote",
    "get_ac_remote_state",
    # --- ZigBeeCtl ---
    "zigbee_door_lock_command",
    "zigbee_set_command",
    "zigbee_cancel_command",
    "zigbee_refresh_node_info",
)
EXCEPTION_KEYS = {
    "command_not_supported": ("entity_id", "command"),
    "api_error": ("error",),
    "communication_error": ("error",),
    "command_failed": ("code",),
    "auth_failed": (),
    "cannot_connect": ("error",),
    "auth_error": ("error",),
    "non_volatile_unsupported": (),
    "scene_not_found": ("name",),
    "scene_name_ambiguous": ("name", "ids"),
    "local_cannot_connect": ("host", "error"),
    "local_no_devices": ("host",),
    "local_login_rejected": ("host", "error"),
    "command_rejected": ("error",),
    "foreign_hub_device": ("agt",),
    "io_state_unknown": ("entity_id", "io"),
    "setting_locked_by_device": ("entity_id",),
    "capability_unsupported": ("capability",),
    "unknown_connection_type": ("type",),
    "ac_state_unknown": ("name",),
}
TRANSLATIONS_DIR = Path(__file__).parents[2] / "translations"


def _create_client():
    """返回各下发方法默认返回 0 的客户端替身。"""
    client = MagicMock()
    client.async_send_ir_key = AsyncMock(return_value=0)
    client.async_ir_control = AsyncMock(return_value=0)
    client.async_set_scene = AsyncMock(return_value=0)
    client.async_get_scene_id = AsyncMock(return_value="id_by_name")
    client.async_resolve_scene_id = AsyncMock(side_effect=lambda agt, scene: scene)
    client.async_send_single_command = AsyncMock(return_value=0)
    return client


def _ir_keys_data(entry_id, agt="test_hub"):
    return {
        ATTR_CONFIG_ENTRY_ID: entry_id,
        HUB_ID_KEY: agt,
        "ai": "test_ai",
        DEVICE_ID_KEY: "test_device",
        "category": "tv",
        "brand": "samsung",
        "keys": ["power", "volume_up"],
    }


def _ackeys_data(entry_id, agt="test_hub"):
    return {
        ATTR_CONFIG_ENTRY_ID: entry_id,
        HUB_ID_KEY: agt,
        "ai": "test_ai_ac",
        DEVICE_ID_KEY: "test_spot",
        "category": "ac",
        "brand": "daikin",
        "keys": "power",
        "power": 1,
        "mode": 1,
        "temp": 26,
        "wind": 2,
        "swing": 0,
    }


def _scene_data(entry_id, agt="test_hub"):
    return {ATTR_CONFIG_ENTRY_ID: entry_id, HUB_ID_KEY: agt, "id": "scene_123"}


# (服务名, 调用数据构造函数, 客户端下发方法)
AGT_SERVICE_CALLS = [
    ("send_ir_keys", _ir_keys_data, "async_send_ir_key"),
    ("send_ackeys", _ackeys_data, "async_ir_control"),
    ("trigger_scene", _scene_data, "async_set_scene"),
]


def _assert_translated(
    err, translation_key, placeholders, translation_domain=DOMAIN
):
    """断言异常带指定域（默认本集成）的翻译键与占位符。"""
    assert err.translation_domain == translation_domain
    assert err.translation_key == translation_key
    assert err.translation_placeholders == placeholders


def _assert_no_secret_in_invalid_chain(
    exc: BaseException, secret: str = "SECRET_PIN_XYZ"
) -> None:
    """沿 __cause__ 链断言：全链零明文且仅允许 vol.Invalid 包装链。"""
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None:
        assert id(cur) not in seen
        seen.add(id(cur))
        assert secret not in str(cur)
        assert secret not in repr(cur)
        cause = cur.__cause__
        if cause is not None:
            assert isinstance(cause, vol.Invalid)
        cur = cause
    assert cur is None


def _expected_press_args(device, sub_key, press_value):
    """按生产命令元数据推导 press 下发实参。"""
    command = resolve_test_io_command(
        device, "switch", sub_key, "press", press_value
    )
    return (
        device[HUB_ID_KEY],
        device[DEVICE_ID_KEY],
        command.idx,
        command.command_type,
        command.val,
    )


def _switch_entity_id(hass, device, sub_key):
    """返回工厂设备某开关 IO 口在实体注册表中的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        "switch",
        DOMAIN,
        generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], sub_key
        ),
    )
    assert entity_id is not None, f"{device[DEVICE_ID_KEY]} {sub_key} 应生成开关实体"
    return entity_id


@pytest.fixture
async def setup_services(hass: HomeAssistant):
    """经真实 async_setup 加载集成（不挂任何 entry）。"""
    assert await async_setup_component(hass, DOMAIN, {})


def _attach_entry(hass, index, client, devices=None):
    """挂一个已加载 entry，hub 为 autospec 替身，设备取工厂设备中对应 agt 的那些。"""
    if devices is None:
        devices = filter_devices_by_hub(create_mock_lifesmart_devices(), index)
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=f"services_entry_{index}", title=f"Services {index}"
    )
    return attach_hub(hass, create_mock_hub(devices, client), entry)


def _attach_cloud_entry(hass, index, client):
    """挂一个带云端 data 的已加载 entry（reauth 流程读 entry 数据）。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=create_mock_config_data(),
        entry_id=f"services_cloud_entry_{index}",
        title=f"Services Cloud {index}",
    )
    devices = filter_devices_by_hub(create_mock_lifesmart_devices(), index)
    return attach_hub(hass, create_mock_hub(devices, client), entry)


def _reauth_flows(hass, entry):
    """返回 entry 上进行中的 reauth 流程。"""
    return list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))


class TestServiceRegistration:
    """服务注册。"""

    async def test_service_registration(self, hass: HomeAssistant, setup_services):
        """集成加载后四个服务存在，不依赖任何 entry。"""
        assert not hass.config_entries.async_entries(DOMAIN)
        for service in SERVICES:
            assert hass.services.has_service(DOMAIN, service), f"应注册 {service}"

    async def test_service_without_entry_reports_entry_not_found(
        self, hass: HomeAssistant, setup_services
    ):
        """没有 entry 时调用按 agt 的服务报 service_config_entry_not_found。"""
        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN, "trigger_scene", _scene_data("missing_entry"), blocking=True
            )
        _assert_translated(
            exc_info.value,
            "service_config_entry_not_found",
            {"domain": DOMAIN, "entry_id": "missing_entry"},
            HOMEASSISTANT_DOMAIN,
        )

    @pytest.mark.parametrize("filename", ["en.json", "zh-Hans.json"])
    def test_exception_translations_present(self, filename):
        """exceptions 段的键集合等于 EXCEPTION_KEYS（服务与 hub setup 用到的键），消息含对应占位符。"""
        exceptions = json.loads(
            (TRANSLATIONS_DIR / filename).read_text(encoding="utf-8")
        )["exceptions"]
        assert set(exceptions) == set(EXCEPTION_KEYS)
        for key, placeholders in EXCEPTION_KEYS.items():
            for placeholder in placeholders:
                assert f"{{{placeholder}}}" in exceptions[key]["message"], key


class TestAgtServices:
    """send_ir_keys、send_ackeys、trigger_scene：单 entry 下的出站、schema 与异常。"""

    @pytest.fixture
    def mock_client(self):
        """提供各下发方法返回 0 的客户端替身。"""
        return _create_client()

    @pytest.fixture
    def loaded_entry(self, hass: HomeAssistant, setup_services, mock_client):
        """提供一个已加载 entry，其 hub 客户端为 mock_client。"""
        return _attach_entry(hass, 0, mock_client)

    async def test_send_ir_keys_service(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """测试发送红外按键服务。"""
        await hass.services.async_call(
            DOMAIN, "send_ir_keys", _ir_keys_data(loaded_entry.entry_id), blocking=True
        )

        mock_client.async_send_ir_key.assert_called_once_with(
            "test_hub",
            "test_device",
            "tv",
            "samsung",
            ["power", "volume_up"],
            "test_ai",
            "",
        )

    async def test_send_ir_keys_service_with_exception(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """客户端 API 错误转为带翻译的 HomeAssistantError。"""
        api_error = LifeSmartAPIError("IR command failed")
        mock_client.async_send_ir_key.side_effect = api_error

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "send_ir_keys",
                _ir_keys_data(loaded_entry.entry_id),
                blocking=True,
            )

        _assert_translated(exc_info.value, "api_error", {"error": str(api_error)})
        assert exc_info.value.__cause__ is api_error
        mock_client.async_send_ir_key.assert_called_once()

    async def test_send_ackeys_service(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """测试发送空调按键服务（keys 别名）。"""
        await hass.services.async_call(
            DOMAIN, "send_ackeys", _ackeys_data(loaded_entry.entry_id), blocking=True
        )

        expected_options = {
            "agt": "test_hub",
            "me": "test_spot",
            "ai": "test_ai_ac",
            "category": "ac",
            "brand": "daikin",
            "key": "power",
            "power": 1,
            "mode": 1,
            "temp": 26,
            "wind": 2,
            "swing": 0,
        }
        mock_client.async_ir_control.assert_called_once_with(
            "test_spot", expected_options
        )

    async def test_send_ackeys_service_with_exception(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """空调按键服务的客户端 API 错误转为带翻译的 HomeAssistantError。"""
        api_error = LifeSmartAPIError("AC IR command failed")
        mock_client.async_ir_control.side_effect = api_error

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "send_ackeys",
                _ackeys_data(loaded_entry.entry_id),
                blocking=True,
            )

        _assert_translated(exc_info.value, "api_error", {"error": str(api_error)})
        assert exc_info.value.__cause__ is api_error
        mock_client.async_ir_control.assert_called_once()

    async def test_send_ackeys_service_missing_ai_and_idx_fail_hard(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """空调服务缺少 ai/idx 由 schema 拒绝，不下发。"""
        service_data = _ackeys_data(loaded_entry.entry_id)
        del service_data["ai"]

        with pytest.raises(vol.Invalid, match="one of ai, idx must be non-empty"):
            await hass.services.async_call(
                DOMAIN, "send_ackeys", service_data, blocking=True
            )

        mock_client.async_ir_control.assert_not_called()

    async def test_trigger_scene_service_success(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """测试触发场景服务成功的情况。"""
        await hass.services.async_call(
            DOMAIN, "trigger_scene", _scene_data(loaded_entry.entry_id), blocking=True
        )

        mock_client.async_set_scene.assert_called_once_with("test_hub", "scene_123")

    async def test_trigger_scene_by_name_resolves_id_first(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """只给名称时先查出 ID，再按 ID 触发。"""
        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            {
                ATTR_CONFIG_ENTRY_ID: loaded_entry.entry_id,
                HUB_ID_KEY: "test_hub",
                "name": "Home",
            },
            blocking=True,
        )

        mock_client.async_get_scene_id.assert_awaited_once_with("test_hub", "Home")
        mock_client.async_set_scene.assert_awaited_once_with("test_hub", "id_by_name")

    async def test_trigger_scene_id_wins_over_name(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """同时给 ID 与名称时以 ID 为准，不看 name。"""
        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            {**_scene_data(loaded_entry.entry_id), "name": "Home"},
            blocking=True,
        )

        mock_client.async_get_scene_id.assert_not_awaited()
        mock_client.async_resolve_scene_id.assert_awaited_once_with(
            "test_hub", "scene_123"
        )
        mock_client.async_set_scene.assert_awaited_once_with("test_hub", "scene_123")

    async def test_trigger_scene_service_missing_agt(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """触发场景缺少 agt 由 schema 拒绝。"""
        service_data = _scene_data(loaded_entry.entry_id)
        del service_data[HUB_ID_KEY]

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN, "trigger_scene", service_data, blocking=True
            )

        mock_client.async_set_scene.assert_not_called()

    async def test_trigger_scene_service_empty_agt(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """触发场景 agt 为空串由 schema 拒绝。"""
        with pytest.raises(vol.Invalid, match="one of agt must be non-empty"):
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                _scene_data(loaded_entry.entry_id, agt=""),
                blocking=True,
            )

        mock_client.async_set_scene.assert_not_called()

    async def test_trigger_scene_service_missing_name(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """触发场景 name 与 id 都缺时由 schema 拒绝。"""
        service_data = _scene_data(loaded_entry.entry_id)
        del service_data["id"]

        with pytest.raises(vol.Invalid, match="one of name, id must be non-empty"):
            await hass.services.async_call(
                DOMAIN, "trigger_scene", service_data, blocking=True
            )

        mock_client.async_set_scene.assert_not_called()

    async def test_trigger_scene_service_with_exception(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """触发场景的客户端 API 错误转为带翻译的 HomeAssistantError。"""
        api_error = LifeSmartAPIError("Scene trigger failed")
        mock_client.async_set_scene.side_effect = api_error

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                _scene_data(loaded_entry.entry_id),
                blocking=True,
            )

        _assert_translated(exc_info.value, "api_error", {"error": str(api_error)})
        assert exc_info.value.__cause__ is api_error
        mock_client.async_set_scene.assert_called_once()

    @pytest.mark.parametrize(
        "service_data,expected_calls",
        [
            # 正常的红外服务调用
            (
                {
                    HUB_ID_KEY: "hub1",
                    "ai": "ai1",
                    DEVICE_ID_KEY: "dev1",
                    "category": "tv",
                    "brand": "lg",
                    "keys": ["power"],
                },
                1,
            ),
            # 多个按键的红外服务调用
            (
                {
                    HUB_ID_KEY: "hub2",
                    "ai": "ai2",
                    DEVICE_ID_KEY: "dev2",
                    "category": "ac",
                    "brand": "daikin",
                    "keys": ["power", "temp_up", "temp_down"],
                },
                1,
            ),
        ],
    )
    async def test_send_ir_keys_parametrized(
        self,
        hass: HomeAssistant,
        loaded_entry,
        mock_client,
        service_data,
        expected_calls,
    ):
        """参数化测试红外按键服务。"""
        await hass.services.async_call(
            DOMAIN,
            "send_ir_keys",
            {ATTR_CONFIG_ENTRY_ID: loaded_entry.entry_id, **service_data},
            blocking=True,
        )

        assert (
            mock_client.async_send_ir_key.call_count == expected_calls
        ), f"期望调用{expected_calls}次，实际调用{mock_client.async_send_ir_key.call_count}次"
        if expected_calls > 0:
            mock_client.async_send_ir_key.assert_called_with(
                service_data[HUB_ID_KEY],
                service_data[DEVICE_ID_KEY],
                service_data["category"],
                service_data["brand"],
                service_data["keys"],
                service_data["ai"],
                "",
            )

    @pytest.mark.parametrize("service,build_data,client_method", AGT_SERVICE_CALLS)
    async def test_missing_config_entry_id_rejected(
        self,
        hass: HomeAssistant,
        loaded_entry,
        mock_client,
        service,
        build_data,
        client_method,
    ):
        """config_entry_id 必填，单 entry 时也不回退。"""
        service_data = build_data(loaded_entry.entry_id)
        del service_data[ATTR_CONFIG_ENTRY_ID]

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(DOMAIN, service, service_data, blocking=True)

        getattr(mock_client, client_method).assert_not_called()

    @pytest.mark.parametrize("service,build_data,client_method", AGT_SERVICE_CALLS)
    async def test_non_zero_result_raises_command_failed(
        self,
        hass: HomeAssistant,
        loaded_entry,
        mock_client,
        service,
        build_data,
        client_method,
    ):
        """客户端返回码非 0 时报 command_failed。"""
        getattr(mock_client, client_method).return_value = -1

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN, service, build_data(loaded_entry.entry_id), blocking=True
            )

        _assert_translated(exc_info.value, "command_failed", {"code": "-1"})
        getattr(mock_client, client_method).assert_called_once()

    @pytest.mark.parametrize(
        "error",
        [ConnectionResetError("connection reset"), TimeoutError("timed out")],
        ids=["connection_reset", "timeout"],
    )
    @pytest.mark.parametrize("service,build_data,client_method", AGT_SERVICE_CALLS)
    async def test_os_error_raises_communication_error(
        self,
        hass: HomeAssistant,
        loaded_entry,
        mock_client,
        service,
        build_data,
        client_method,
        error,
    ):
        """客户端发送路径的 OSError 转为 communication_error。"""
        getattr(mock_client, client_method).side_effect = error

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN, service, build_data(loaded_entry.entry_id), blocking=True
            )

        _assert_translated(exc_info.value, "communication_error", {"error": str(error)})
        assert exc_info.value.__cause__ is error

    @pytest.mark.parametrize("service,build_data,client_method", AGT_SERVICE_CALLS)
    async def test_unexpected_error_not_wrapped(
        self,
        hass: HomeAssistant,
        loaded_entry,
        mock_client,
        service,
        build_data,
        client_method,
    ):
        """API 错误与 OSError 之外的异常原样上抛，不包装。"""
        error = RuntimeError("unexpected")
        getattr(mock_client, client_method).side_effect = error

        with pytest.raises(RuntimeError) as exc_info:
            await hass.services.async_call(
                DOMAIN, service, build_data(loaded_entry.entry_id), blocking=True
            )

        assert exc_info.value is error


class TestAgtServiceAuthErrors:
    """客户端鉴权错误：用户授权类错误码对目标 entry 发起 reauth，其余仍为 api_error。"""

    @pytest.fixture
    def mock_client(self):
        """提供各下发方法返回 0 的客户端替身。"""
        return _create_client()

    @pytest.fixture
    def cloud_entry(self, hass: HomeAssistant, setup_services, mock_client):
        """提供一个带云端 data 的已加载 entry，其 hub 客户端为 mock_client。"""
        return _attach_cloud_entry(hass, 0, mock_client)

    @pytest.mark.parametrize("code", [10005, 10006])
    @pytest.mark.parametrize(
        "service,build_data,client_method",
        [
            ("send_ir_keys", _ir_keys_data, "async_send_ir_key"),
            ("trigger_scene", _scene_data, "async_set_scene"),
        ],
    )
    async def test_credential_error_starts_reauth(
        self,
        hass: HomeAssistant,
        cloud_entry,
        mock_client,
        service,
        build_data,
        client_method,
        code,
    ):
        """10005、10006：报 auth_error，并对该 entry 发起一个 reauth 流程。"""
        err = LifeSmartAuthError("credential rejected", code)
        getattr(mock_client, client_method).side_effect = err

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN, service, build_data(cloud_entry.entry_id), blocking=True
            )

        _assert_translated(exc_info.value, "auth_error", {"error": str(err)})
        assert exc_info.value.__cause__ is err
        await hass.async_block_till_done()
        flows = _reauth_flows(hass, cloud_entry)
        assert len(flows) == 1
        assert flows[0]["context"]["entry_id"] == cloud_entry.entry_id

    @pytest.mark.parametrize(
        "err",
        [
            LifeSmartAuthError("signature rejected", 10004),
            LifeSmartAuthError("auth failed without code", None),
            LifeSmartAPIError("server error", 10008),
            LifeSmartAPIError("network unstable", 10011),
        ],
        ids=["auth_10004", "auth_none", "api_10008", "api_10011"],
    )
    async def test_non_credential_error_keeps_api_error(
        self, hass: HomeAssistant, cloud_entry, mock_client, err
    ):
        """非用户授权类错误码：仍报 api_error，不发起 reauth。"""
        mock_client.async_send_ir_key.side_effect = err

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "send_ir_keys",
                _ir_keys_data(cloud_entry.entry_id),
                blocking=True,
            )

        _assert_translated(exc_info.value, "api_error", {"error": str(err)})
        await hass.async_block_till_done()
        assert _reauth_flows(hass, cloud_entry) == []


class TestAgtServicesWithRealCloudClient:
    """用真实云端客户端走完整条路径，只替换 HTTP 收发。"""

    @pytest.fixture
    def client(self, hass: HomeAssistant):
        """真实云端客户端，_post_and_parse 由各用例设定应答。"""
        client = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        client._post_and_parse = AsyncMock(return_value={"code": 0, "message": "ok"})
        return client

    @pytest.fixture
    def cloud_entry(self, hass: HomeAssistant, setup_services, client):
        """带云端 data 的已加载 entry，其 hub 客户端为真实客户端。"""
        return _attach_cloud_entry(hass, 0, client)

    @staticmethod
    def _name_data(entry):
        return {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            HUB_ID_KEY: "test_hub",
            "name": "Home",
        }

    async def test_scene_name_sends_scene_set_with_id(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """只给名称：先 SceneGet 再以 ID 调 SceneSet（云平台 PDF p45-48）。"""
        client._post_and_parse.side_effect = [
            {
                "code": 0,
                "message": [
                    "bad",  # 非对象项应跳过，不影响按名称查询
                    {"id": "aaaaaaaa", "name": "Home", "cls": "scene"},
                    {"id": "bbbbbbb", "name": "Away", "cls": "scene"},
                ],
            },
            {"code": 0, "message": "success"},
        ]

        await hass.services.async_call(
            DOMAIN, "trigger_scene", self._name_data(cloud_entry), blocking=True
        )

        bodies = [call.args[1] for call in client._post_and_parse.await_args_list]
        assert [(b["method"], b["params"]) for b in bodies] == [
            ("SceneGet", {"agt": "test_hub"}),
            ("SceneSet", {"agt": "test_hub", "id": "aaaaaaaa"}),
        ]

    @pytest.mark.parametrize(
        ("scene_ids", "translation_key", "placeholders"),
        [
            ([], "scene_not_found", {"name": "Home"}),
            (["s2", "s1"], "scene_name_ambiguous", {"name": "Home", "ids": "s1, s2"}),
        ],
        ids=["not_found", "ambiguous"],
    )
    async def test_unresolvable_scene_name_triggers_nothing(
        self,
        hass: HomeAssistant,
        cloud_entry,
        client,
        scene_ids,
        translation_key,
        placeholders,
    ):
        """名称不存在或重名时报错，不触发任何场景。"""
        client._post_and_parse.return_value = {
            "code": 0,
            "message": [
                {"id": scene_id, "name": "Home", "cls": "scene"}
                for scene_id in scene_ids
            ],
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN, "trigger_scene", self._name_data(cloud_entry), blocking=True
            )

        _assert_translated(exc_info.value, translation_key, placeholders)
        methods = [c.args[1]["method"] for c in client._post_and_parse.await_args_list]
        assert methods == ["SceneGet"]

    @pytest.mark.parametrize(
        ("given", "sent"),
        [("Home", "aaaaaaaa"), ("bbbbbbb", "bbbbbbb"), ("cccc", "cccc")],
        ids=["name", "real_id", "id_also_used_as_name"],
    )
    async def test_scene_id_field_accepts_real_id_or_name(
        self, hass: HomeAssistant, cloud_entry, client, given, sent
    ):
        """id 填真实 ID 时按 ID 触发，填名称（main 的用法）时按名称唯一匹配。"""
        client._post_and_parse.side_effect = [
            {
                "code": 0,
                "message": [
                    "bad",
                    {"id": "aaaaaaaa", "name": "Home", "cls": "scene"},
                    {"id": "bbbbbbb", "name": "cccc", "cls": "scene"},
                    {"id": "cccc", "name": "Away", "cls": "scene"},
                ],
            },
            {"code": 0, "message": "success"},
        ]
        service_data = {**_scene_data(cloud_entry.entry_id), "id": given}

        await hass.services.async_call(
            DOMAIN, "trigger_scene", service_data, blocking=True
        )

        bodies = [call.args[1] for call in client._post_and_parse.await_args_list]
        assert [(b["method"], b["params"]) for b in bodies] == [
            ("SceneGet", {"agt": "test_hub"}),
            ("SceneSet", {"agt": "test_hub", "id": sent}),
        ]

    @pytest.mark.parametrize(
        ("scene_ids", "translation_key", "placeholders"),
        [
            ([], "scene_not_found", {"name": "scene_123"}),
            (
                ["s2", "s1"],
                "scene_name_ambiguous",
                {"name": "scene_123", "ids": "s1, s2"},
            ),
        ],
        ids=["not_found", "ambiguous"],
    )
    async def test_unresolvable_scene_id_field_triggers_nothing(
        self,
        hass: HomeAssistant,
        cloud_entry,
        client,
        scene_ids,
        translation_key,
        placeholders,
    ):
        """id 既不是真实 ID、名称又不存在或重名时报错，不触发任何场景。"""
        client._post_and_parse.return_value = {
            "code": 0,
            "message": [{"id": i, "name": "scene_123"} for i in scene_ids],
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                _scene_data(cloud_entry.entry_id),
                blocking=True,
            )

        _assert_translated(exc_info.value, translation_key, placeholders)
        methods = [c.args[1]["method"] for c in client._post_and_parse.await_args_list]
        assert methods == ["SceneGet"]

    @pytest.mark.parametrize("code", [10005, 10006])
    @pytest.mark.parametrize(
        "build_call",
        [
            lambda entry: ("send_ir_keys", _ir_keys_data(entry.entry_id)),
            lambda entry: ("send_ackeys", _ackeys_data(entry.entry_id)),
            lambda entry: ("trigger_scene", _scene_data(entry.entry_id)),
            lambda entry: (
                "trigger_scene",
                TestAgtServicesWithRealCloudClient._name_data(entry),
            ),
        ],
        ids=["send_ir_keys", "send_ackeys", "scene_by_id", "scene_by_name"],
    )
    async def test_expired_credential_starts_reauth(
        self, hass: HomeAssistant, cloud_entry, client, build_call, code
    ):
        """服务端返回 10005、10006（云平台 PDF p18）时发起一次 reauth。"""
        client._post_and_parse.return_value = {"code": code, "message": "expired"}
        service, service_data = build_call(cloud_entry)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(DOMAIN, service, service_data, blocking=True)

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "auth_error"
        assert isinstance(exc_info.value.__cause__, LifeSmartAuthError)
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, cloud_entry)) == 1


class TestAgtServiceSchema:
    """schema：类型转换、未声明字段、ai/idx 与 key/keys。"""

    @pytest.fixture
    def mock_client(self):
        """提供各下发方法返回 0 的客户端替身。"""
        return _create_client()

    @pytest.fixture
    def loaded_entry(self, hass: HomeAssistant, setup_services, mock_client):
        """提供一个已加载 entry，其 hub 客户端为 mock_client。"""
        return _attach_entry(hass, 0, mock_client)

    async def test_ackeys_select_values_coerced_to_int(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """power/mode/wind/swing 的字符串取值转为 int，temp 原样。"""
        service_data = {
            **_ackeys_data(loaded_entry.entry_id),
            "power": "1",
            "mode": "4",
            "temp": 26,
            "wind": "3",
            "swing": "0",
        }

        await hass.services.async_call(
            DOMAIN, "send_ackeys", service_data, blocking=True
        )

        options = mock_client.async_ir_control.call_args.args[1]
        assert (
            options["power"],
            options["mode"],
            options["wind"],
            options["swing"],
        ) == (
            1,
            4,
            3,
            0,
        )
        assert options["temp"] == 26

    async def test_string_fields_converted_to_str(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """YAML 中写成数字的字符串字段经 cv.string 转为字符串。"""
        service_data = {
            ATTR_CONFIG_ENTRY_ID: loaded_entry.entry_id,
            HUB_ID_KEY: 12345,
            "id": 678,
        }

        await hass.services.async_call(
            DOMAIN, "trigger_scene", service_data, blocking=True
        )

        mock_client.async_set_scene.assert_called_once_with("12345", "678")

    async def test_undeclared_field_rejected(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """services.yaml 未声明的字段被拒。"""
        service_data = {**_scene_data(loaded_entry.entry_id), "scene": "typo"}

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN, "trigger_scene", service_data, blocking=True
            )

        mock_client.async_set_scene.assert_not_called()

    async def test_empty_ai_with_idx_accepted(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """ai 为空串而 idx 非空时通过，下发 ai 为空串。"""
        service_data = {**_ir_keys_data(loaded_entry.entry_id), "ai": "", "idx": "x"}

        await hass.services.async_call(
            DOMAIN, "send_ir_keys", service_data, blocking=True
        )

        mock_client.async_send_ir_key.assert_called_once_with(
            "test_hub",
            "test_device",
            "tv",
            "samsung",
            ["power", "volume_up"],
            "",
            "x",
        )

    async def test_empty_ai_without_idx_rejected(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """ai 为空串且无 idx 时被拒（空串视为未给）。"""
        service_data = {**_ir_keys_data(loaded_entry.entry_id), "ai": ""}

        with pytest.raises(vol.Invalid, match="one of ai, idx must be non-empty"):
            await hass.services.async_call(
                DOMAIN, "send_ir_keys", service_data, blocking=True
            )

        mock_client.async_send_ir_key.assert_not_called()

    async def test_whitespace_only_ai_and_scene_fields_normalized(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """纯空白的 ai/agt/id 视同未给：单独传被拒，配对传另一字段时不透传空白。"""
        with pytest.raises(vol.Invalid, match="one of ai, idx must be non-empty"):
            await hass.services.async_call(
                DOMAIN,
                "send_ir_keys",
                {**_ir_keys_data(loaded_entry.entry_id), "ai": "   "},
                blocking=True,
            )
        mock_client.async_send_ir_key.assert_not_called()

        await hass.services.async_call(
            DOMAIN,
            "send_ir_keys",
            {**_ir_keys_data(loaded_entry.entry_id), "ai": "   ", "idx": "x"},
            blocking=True,
        )
        mock_client.async_send_ir_key.assert_called_once_with(
            "test_hub",
            "test_device",
            "tv",
            "samsung",
            ["power", "volume_up"],
            "",
            "x",
        )

        with pytest.raises(vol.Invalid, match="one of ai, idx must be non-empty"):
            await hass.services.async_call(
                DOMAIN,
                "send_ackeys",
                {**_ackeys_data(loaded_entry.entry_id), "ai": "   "},
                blocking=True,
            )
        mock_client.async_ir_control.assert_not_called()

        await hass.services.async_call(
            DOMAIN,
            "send_ackeys",
            {**_ackeys_data(loaded_entry.entry_id), "ai": "   ", "idx": "x"},
            blocking=True,
        )
        ac_options = mock_client.async_ir_control.call_args.args[1]
        assert "ai" not in ac_options
        assert ac_options["idx"] == "x"

        with pytest.raises(vol.Invalid, match="one of agt must be non-empty"):
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                _scene_data(loaded_entry.entry_id, agt="   "),
                blocking=True,
            )

        with pytest.raises(vol.Invalid, match="one of name, id must be non-empty"):
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                {
                    ATTR_CONFIG_ENTRY_ID: loaded_entry.entry_id,
                    HUB_ID_KEY: "test_hub",
                    "id": "   ",
                },
                blocking=True,
            )

        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            {
                ATTR_CONFIG_ENTRY_ID: loaded_entry.entry_id,
                HUB_ID_KEY: "test_hub",
                "id": "   ",
                "name": "Home",
            },
            blocking=True,
        )
        mock_client.async_resolve_scene_id.assert_not_awaited()
        mock_client.async_get_scene_id.assert_awaited_once_with("test_hub", "Home")
        mock_client.async_set_scene.assert_awaited_once_with(
            "test_hub", "id_by_name"
        )

    async def test_ackeys_key_and_keys_alias_send_same_options(
        self, hass: HomeAssistant, loaded_entry, mock_client
    ):
        """key 与 keys 别名单独给时下发相同。"""
        with_keys = _ackeys_data(loaded_entry.entry_id)
        with_key = dict(with_keys)
        with_key["key"] = with_key.pop("keys")

        await hass.services.async_call(DOMAIN, "send_ackeys", with_key, blocking=True)
        await hass.services.async_call(DOMAIN, "send_ackeys", with_keys, blocking=True)

        first, second = mock_client.async_ir_control.call_args_list
        assert first == second
        assert first.args[1]["key"] == "power"

    @pytest.mark.parametrize(
        "key_fields",
        [{}, {"key": "power", "keys": "mode"}],
        ids=["neither", "both"],
    )
    async def test_ackeys_key_fields_rejected(
        self, hass: HomeAssistant, loaded_entry, mock_client, key_fields
    ):
        """key 与 keys 都不给或同时给均被拒。"""
        service_data = _ackeys_data(loaded_entry.entry_id)
        del service_data["keys"]
        service_data.update(key_fields)

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN, "send_ackeys", service_data, blocking=True
            )

        mock_client.async_ir_control.assert_not_called()


class TestAgtServiceRouting:
    """按 config_entry_id 的路由。"""

    @pytest.fixture
    def clients(self):
        """两个独立客户端替身。"""
        return [_create_client(), _create_client()]

    @pytest.fixture
    def two_entries(self, hass: HomeAssistant, setup_services, clients):
        """两个已加载 entry，各自独立 hub 与客户端，设备按 agt 拆分。"""
        return [_attach_entry(hass, i, clients[i]) for i in range(2)]

    @pytest.mark.parametrize("target", [0, 1])
    @pytest.mark.parametrize("service,build_data,client_method", AGT_SERVICE_CALLS)
    async def test_routes_to_target_entry_client(
        self,
        hass: HomeAssistant,
        two_entries,
        clients,
        service,
        build_data,
        client_method,
        target,
    ):
        """多 entry 时落到 config_entry_id 指定 entry 的客户端，另一客户端不被调用。"""
        await hass.services.async_call(
            DOMAIN,
            service,
            build_data(two_entries[target].entry_id, get_hub_id(target)),
            blocking=True,
        )

        getattr(clients[target], client_method).assert_called_once()
        getattr(clients[1 - target], client_method).assert_not_called()

    async def test_routes_after_other_entry_unloaded_and_services_kept(
        self, hass: HomeAssistant, two_entries, clients
    ):
        """卸载 entry0 后仍落到 entry1；全部卸载后服务仍在，调用报未加载。"""
        with patch.object(
            hass.config_entries, "async_unload_platforms", return_value=True
        ):
            assert await hass.config_entries.async_unload(two_entries[0].entry_id)
            await hass.async_block_till_done()

        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            _scene_data(two_entries[1].entry_id, get_hub_id(1)),
            blocking=True,
        )
        clients[1].async_set_scene.assert_called_once_with(get_hub_id(1), "scene_123")
        clients[0].async_set_scene.assert_not_called()

        with patch.object(
            hass.config_entries, "async_unload_platforms", return_value=True
        ):
            assert await hass.config_entries.async_unload(two_entries[1].entry_id)
            await hass.async_block_till_done()

        for service in SERVICES:
            assert hass.services.has_service(DOMAIN, service), f"{service} 应保留"
        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "trigger_scene",
                _scene_data(two_entries[1].entry_id, get_hub_id(1)),
                blocking=True,
            )
        _assert_translated(
            exc_info.value,
            "service_config_entry_not_loaded",
            {"domain": DOMAIN, "entry_title": two_entries[1].title},
            HOMEASSISTANT_DOMAIN,
        )
        assert clients[1].async_set_scene.call_count == 1

    @pytest.mark.parametrize("service,build_data,client_method", AGT_SERVICE_CALLS)
    async def test_not_loaded_target_entry_rejected(
        self,
        hass: HomeAssistant,
        setup_services,
        clients,
        service,
        build_data,
        client_method,
    ):
        """两个已配置 entry 其一未加载：以未加载者为目标报 service_config_entry_not_loaded。"""
        _attach_entry(hass, 0, clients[0])
        not_loaded = MockConfigEntry(
            domain=DOMAIN, entry_id="services_entry_1", title="Services 1"
        )
        not_loaded.add_to_hass(hass)
        assert not_loaded.state is ConfigEntryState.NOT_LOADED

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                service,
                build_data(not_loaded.entry_id, get_hub_id(1)),
                blocking=True,
            )

        _assert_translated(
            exc_info.value,
            "service_config_entry_not_loaded",
            {"domain": DOMAIN, "entry_title": "Services 1"},
            HOMEASSISTANT_DOMAIN,
        )
        getattr(clients[0], client_method).assert_not_called()

    async def test_single_entry_with_empty_device_table_routes_by_entry_id(
        self, hass: HomeAssistant, setup_services, clients
    ):
        """设备表为空时也按 entry id 落到该客户端（不查设备表）。"""
        entry = _attach_entry(hass, 0, clients[0], devices=[])

        await hass.services.async_call(
            DOMAIN, "trigger_scene", _scene_data(entry.entry_id), blocking=True
        )

        clients[0].async_set_scene.assert_called_once_with("test_hub", "scene_123")

    async def test_config_entry_id_not_found(
        self, hass: HomeAssistant, two_entries, clients
    ):
        """给出的 config_entry_id 不存在。"""
        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN, "send_ir_keys", _ir_keys_data("no_such_entry"), blocking=True
            )

        _assert_translated(
            exc_info.value,
            "service_config_entry_not_found",
            {"domain": DOMAIN, "entry_id": "no_such_entry"},
            HOMEASSISTANT_DOMAIN,
        )
        for client in clients:
            client.async_send_ir_key.assert_not_called()

    async def test_config_entry_id_of_other_domain(
        self, hass: HomeAssistant, two_entries, clients
    ):
        """给出的 config_entry_id 属于其他集成。"""
        other = MockConfigEntry(domain="other_domain", title="Other Integration")
        other.add_to_hass(hass)

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN, "send_ackeys", _ackeys_data(other.entry_id), blocking=True
            )

        _assert_translated(
            exc_info.value,
            "service_config_entry_wrong_domain",
            {"domain": DOMAIN, "entry_title": "Other Integration"},
            HOMEASSISTANT_DOMAIN,
        )
        for client in clients:
            client.async_ir_control.assert_not_called()

    async def test_target_entry_without_agt_in_device_table_still_routes(
        self, hass: HomeAssistant, two_entries, clients
    ):
        """目标 entry 设备表不含调用的 agt 时仍落到该 entry 的客户端。"""
        devices_agts = {
            d[HUB_ID_KEY] for d in two_entries[0].runtime_data.get_devices()
        }
        assert get_hub_id(1) not in devices_agts

        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            _scene_data(two_entries[0].entry_id, get_hub_id(1)),
            blocking=True,
        )

        clients[0].async_set_scene.assert_called_once_with(get_hub_id(1), "scene_123")
        clients[1].async_set_scene.assert_not_called()

    async def test_credential_error_reauths_only_target_entry(
        self, hass: HomeAssistant, setup_services, clients
    ):
        """两个云端 entry：只对处理该调用的 entry 发起 reauth。"""
        entries = [_attach_cloud_entry(hass, i, clients[i]) for i in range(2)]
        err = LifeSmartAuthError("credential rejected", 10005)
        clients[1].async_send_ir_key.side_effect = err

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "send_ir_keys",
                _ir_keys_data(entries[1].entry_id, get_hub_id(1)),
                blocking=True,
            )

        _assert_translated(exc_info.value, "auth_error", {"error": str(err)})
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, entries[1])) == 1
        assert _reauth_flows(hass, entries[0]) == []
        clients[0].async_send_ir_key.assert_not_called()


class TestPressSwitch:
    """press_switch：switch 实体动作，由实体自身设备字典与 IO 口下发。"""

    @pytest.fixture
    def press_devices(self):
        """两台 SL_P_SW 工厂设备（第二台为工厂给出的不同身份）。"""
        return create_gen2_devices(["SL_P_SW", "SL_P_SW"])

    @pytest.fixture
    def clients(self):
        """两个独立客户端替身。"""
        return [_create_client(), _create_client()]

    @pytest.fixture
    async def press_entries(
        self, hass: HomeAssistant, mock_hub_for_testing, press_devices, clients
    ):
        """两个经真实 setup 加载的 entry，各自一台 SL_P_SW 与独立客户端。"""
        entries = []
        for i in range(2):
            entry = MockConfigEntry(
                domain=DOMAIN,
                data=create_mock_config_data(),
                entry_id=f"press_entry_{i}",
                title=f"Press {i}",
            )
            with patched_hub_setup([press_devices[i]], clients[i]):
                entry.add_to_hass(hass)
                assert await hass.config_entries.async_setup(entry.entry_id)
                await hass.async_block_till_done()
            # 设备留在表里：按键时 hub 据此判断实体可用
            entry.runtime_data.get_devices = MagicMock(return_value=[press_devices[i]])
            entries.append(entry)
        return entries

    async def test_press_switch_service_success(
        self, hass: HomeAssistant, press_entries, press_devices, clients
    ):
        """点动开关下发实参来自实体自身设备与 IO 口。"""
        entity_id = _switch_entity_id(hass, press_devices[0], "P1")

        await hass.services.async_call(
            DOMAIN,
            "press_switch",
            {"duration": 2000},
            target={"entity_id": entity_id},
            blocking=True,
        )

        clients[0].async_send_single_command.assert_called_once_with(
            *_expected_press_args(press_devices[0], "P1", 20)
        )
        clients[1].async_send_single_command.assert_not_called()

    async def test_press_switch_service_default_duration(
        self, hass: HomeAssistant, press_entries, press_devices, clients
    ):
        """未给 duration 时按默认 1000 毫秒；data 中写 entity_id 仍被接受。"""
        entity_id = _switch_entity_id(hass, press_devices[0], "P1")

        await hass.services.async_call(
            DOMAIN, "press_switch", {"entity_id": entity_id}, blocking=True
        )

        clients[0].async_send_single_command.assert_called_once_with(
            *_expected_press_args(press_devices[0], "P1", 10)
        )

    async def test_press_switch_service_missing_entity_id(
        self, hass: HomeAssistant, press_entries, clients
    ):
        """不给任何目标时由实体服务 schema 拒绝。"""
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN, "press_switch", {"duration": 1000}, blocking=True
            )

        for client in clients:
            client.async_send_single_command.assert_not_called()

    async def test_press_switch_service_entity_not_found(
        self, hass: HomeAssistant, press_entries, clients, caplog
    ):
        """目标实体不存在时 HA 记录警告且不下发（两环境实跑结果）。"""
        await hass.services.async_call(
            DOMAIN,
            "press_switch",
            {"entity_id": "switch.nonexistent_switch", "duration": 1000},
            blocking=True,
        )

        assert "switch.nonexistent_switch" in caplog.text
        for client in clients:
            client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        ("error", "translation_key"),
        [
            (LifeSmartAPIError("Press switch failed"), "api_error"),
            (ConnectionResetError("reset"), "communication_error"),
        ],
        ids=["api_error", "connection_reset"],
    )
    async def test_press_switch_service_with_exception(
        self,
        hass: HomeAssistant,
        press_entries,
        press_devices,
        clients,
        error,
        translation_key,
    ):
        """实体命令路径的客户端异常映射为带翻译键的 HomeAssistantError。"""
        clients[0].async_send_single_command.side_effect = error
        entity_id = _switch_entity_id(hass, press_devices[0], "P1")

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "press_switch",
                {"duration": 1000},
                target={"entity_id": entity_id},
                blocking=True,
            )

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == translation_key
        assert exc_info.value.__cause__ is error
        clients[0].async_send_single_command.assert_called_once()

    async def test_press_switch_non_zero_result(
        self, hass: HomeAssistant, press_entries, press_devices, clients
    ):
        """返回码非 0 时为 command_failed，占位符带返回码。"""
        clients[0].async_send_single_command.return_value = -1
        entity_id = _switch_entity_id(hass, press_devices[0], "P1")

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "press_switch",
                {"duration": 1000},
                target={"entity_id": entity_id},
                blocking=True,
            )

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "command_failed"
        assert exc_info.value.translation_placeholders == {"code": "-1"}

    async def test_press_switch_unsupported_entity_raises_command_not_supported(
        self, hass: HomeAssistant, mock_hub_for_testing
    ):
        """未声明 press 命令的开关（SL_OL）被拒，且不下发。"""
        outlet = create_gen2_devices(["SL_OL"])[0]
        client = _create_client()
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id="press_unsupported_entry",
        )
        with patched_hub_setup([outlet], client):
            entry.add_to_hass(hass)
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
        entry.runtime_data.get_devices = MagicMock(return_value=[outlet])
        entity_id = _switch_entity_id(hass, outlet, "O")

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "press_switch",
                {"duration": 1000},
                target={"entity_id": entity_id},
                blocking=True,
            )

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "command_not_supported"
        assert exc_info.value.translation_placeholders == {
            "entity_id": entity_id,
            "command": "press",
        }
        client.async_send_single_command.assert_not_called()

    async def test_press_switch_auth_error_starts_reauth(
        self, hass: HomeAssistant, press_entries, press_devices, clients
    ):
        """凭据错误只对处理该调用的 entry 发起 reauth。"""
        clients[0].async_send_single_command.side_effect = LifeSmartAuthError(
            "expired", 10005
        )
        entity_id = _switch_entity_id(hass, press_devices[0], "P1")

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "press_switch",
                {"duration": 1000},
                target={"entity_id": entity_id},
                blocking=True,
            )

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "auth_error"
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, press_entries[0])) == 1
        assert _reauth_flows(hass, press_entries[1]) == []

    @pytest.mark.parametrize(
        ("duration", "val"),
        [
            # 规格 PDF 第 13 页的三个例子：1s、200ms、2.5s
            (1000, 10),
            (200, 2),
            (2500, 25),
            # 第 13 页没有 10 秒的上限
            (10000, 100),
            (30000, 300),
            (214748364700, 0x7FFFFFFF),
            # 第 13 页：val=1 时时长可能小于 100ms；main 对不足 100 的写法也下发 1
            (50, 1),
            (0, 1),
        ],
    )
    async def test_press_switch_duration_to_command_val(
        self, hass: HomeAssistant, press_entries, press_devices, clients, duration, val
    ):
        """规格 PDF 第 13 页：下发 type=0x89，val 为 32 位整数，单位 100ms。"""
        device = press_devices[0]

        await hass.services.async_call(
            DOMAIN,
            "press_switch",
            {"duration": duration},
            target={"entity_id": _switch_entity_id(hass, device, "P1")},
            blocking=True,
        )

        clients[0].async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P1", 0x89, val
        )

    @pytest.mark.parametrize("duration", [-100, 214748364701])
    async def test_press_switch_duration_out_of_range_rejected(
        self, hass: HomeAssistant, press_entries, press_devices, clients, duration
    ):
        """duration 为负数，或换算后超出 32 位整数（规格 PDF 第 13 页）时被拒。"""
        entity_id = _switch_entity_id(hass, press_devices[0], "P1")

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "press_switch",
                {"duration": duration},
                target={"entity_id": entity_id},
                blocking=True,
            )

        clients[0].async_send_single_command.assert_not_called()

    async def test_press_switch_routes_to_entity_entry_client(
        self, hass: HomeAssistant, press_entries, press_devices, clients
    ):
        """多 entry：实体动作落到实体所属 entry 的客户端；多个目标各自下发。"""
        entity_ids = [_switch_entity_id(hass, device, "P1") for device in press_devices]

        await hass.services.async_call(
            DOMAIN,
            "press_switch",
            {"duration": 1000},
            target={"entity_id": entity_ids[1]},
            blocking=True,
        )
        clients[1].async_send_single_command.assert_called_once_with(
            *_expected_press_args(press_devices[1], "P1", 10)
        )
        clients[0].async_send_single_command.assert_not_called()

        clients[1].async_send_single_command.reset_mock()
        await hass.services.async_call(
            DOMAIN,
            "press_switch",
            {"duration": 3000},
            target={"entity_id": entity_ids},
            blocking=True,
        )
        for client, device in zip(clients, press_devices):
            client.async_send_single_command.assert_called_once_with(
                *_expected_press_args(device, "P1", 30)
            )


class TestF2bCloudServices:
    """F2b 新增云端服务：SupportsResponse、真实云端客户端出站、非云端不支持与鉴权。"""

    @pytest.fixture
    def client(self, hass: HomeAssistant):
        client = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        client._post_and_parse = AsyncMock(return_value={"code": 0, "message": "ok"})
        return client

    @pytest.fixture
    def cloud_entry(self, hass: HomeAssistant, setup_services, client):
        return _attach_cloud_entry(hass, 0, client)

    async def test_supports_response_modes_registered(
        self, hass: HomeAssistant, setup_services
    ):
        """查询服务为 ONLY，带返回载荷的写服务为 OPTIONAL，纯写服务为 NONE。"""
        expected_modes = {
            "send_ir_keys": SupportsResponse.NONE,
            "send_ackeys": SupportsResponse.NONE,
            "trigger_scene": SupportsResponse.NONE,
            "press_switch": SupportsResponse.NONE,
            "ep_cmd": SupportsResponse.NONE,
            "remove_device": SupportsResponse.NONE,
            "delete_ir_remote": SupportsResponse.NONE,
            "rename_ir_remote": SupportsResponse.NONE,
            "send_multi_ir_keys": SupportsResponse.NONE,
            "batch_set": SupportsResponse.OPTIONAL,
            "nature_control": SupportsResponse.OPTIONAL,
            "add_gateway": SupportsResponse.OPTIONAL,
            "add_device": SupportsResponse.OPTIONAL,
            "add_smart_device": SupportsResponse.OPTIONAL,
            "add_idev": SupportsResponse.OPTIONAL,
            "add_ir_remote": SupportsResponse.OPTIONAL,
            "get_device_attrs": SupportsResponse.ONLY,
            "get_gateways": SupportsResponse.ONLY,
            "get_gateway_state": SupportsResponse.ONLY,
            "search_smart_devices": SupportsResponse.ONLY,
            "search_idev": SupportsResponse.ONLY,
            "get_ir_remote": SupportsResponse.ONLY,
            "get_ac_remote_state": SupportsResponse.ONLY,
            # --- ZigBeeCtl ---
            "zigbee_door_lock_command": SupportsResponse.OPTIONAL,
            "zigbee_set_command": SupportsResponse.NONE,
            "zigbee_cancel_command": SupportsResponse.NONE,
            "zigbee_refresh_node_info": SupportsResponse.NONE,
        }
        assert set(expected_modes) == set(SERVICES)
        for svc, expected in expected_modes.items():
            assert hass.services.supports_response(DOMAIN, svc) is expected, svc

    async def test_query_service_requires_return_response_and_returns_data(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """SupportsResponse.ONLY 服务不带 return_response 被拒，带时返回 dict 载荷。"""
        gateways = [{"agt": "A1", "name": "Hub1", "stat": 1}]
        client._post_and_parse.return_value = {"code": 0, "message": gateways}

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "get_gateways",
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id},
                blocking=True,
                return_response=False,
            )

        response = await hass.services.async_call(
            DOMAIN,
            "get_gateways",
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id},
            blocking=True,
            return_response=True,
        )
        assert response == {"gateways": gateways}
        assert client._post_and_parse.await_args.args[1]["method"] == "EpGetAllAgts"

    async def test_optional_response_service_works_with_and_without_response(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """SupportsResponse.OPTIONAL 服务两种调用模式均可成功。"""
        payload = {"failedIoItems": []}
        client._post_and_parse.return_value = {"code": 0, "message": payload}
        call_data = {
            ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
            HUB_ID_KEY: "AGT1",
            "io_items": [{"me": "2f14", "idx": "L1", "type": "0x81", "val": 1}],
            "speed": "1",
            "retry": 2,
            "check_io_stat": "1",
            "uid": "batch-1",
        }

        no_resp = await hass.services.async_call(
            DOMAIN, "batch_set", call_data, blocking=True, return_response=False
        )
        assert no_resp is None

        with_resp = await hass.services.async_call(
            DOMAIN, "batch_set", call_data, blocking=True, return_response=True
        )
        assert with_resp == payload
        sent = client._post_and_parse.await_args.args[1]
        assert sent["method"] == "EpBatchSet"
        assert sent["params"]["speed"] == 1
        assert sent["params"]["checkIoStat"] == 1
        assert json.loads(sent["params"]["ioItems"]) == [
            {"me": "2f14", "idx": "L1", "type": 129, "val": 1}
        ]

    async def test_trigger_scene_with_type_and_rgbw(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """trigger_scene 支持可选 type 与 rgbw（含十六进制字符串）并透传 SceneSet。"""
        client._post_and_parse.side_effect = [
            {"code": 0, "message": [{"id": "s1", "name": "RGB"}]},
            {"code": 0, "message": "success"},
        ]

        await hass.services.async_call(
            DOMAIN,
            "trigger_scene",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "id": "s1",
                "type": "0xff",
                "rgbw": "0x00FF0000",
            },
            blocking=True,
        )

        sent = client._post_and_parse.await_args_list[1].args[1]
        assert sent["method"] == "SceneSet"
        assert sent["params"] == {
            "agt": "AGT1",
            "id": "s1",
            "type": 255,
            "RGBW": 16711680,
        }

    @pytest.mark.parametrize(
        ("svc", "data", "server_msg", "expected_resp", "expected_method"),
        [
            (
                "get_gateway_state",
                {HUB_ID_KEY: "AGT1"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                "EpGetAgtState",
            ),
            (
                "add_gateway",
                {"sn": "SN123", "name": "MyHub"},
                [{"agt": "AGT1", "name": "MyHub"}],
                {"gateways": [{"agt": "AGT1", "name": "MyHub"}]},
                "EpAddAgt",
            ),
            (
                "add_device",
                {HUB_ID_KEY: "AGT1", "optarg": {"cls": "SL_SW_ND1"}},
                {"me": "271c"},
                {"me": "271c"},
                "EpAdd",
            ),
            (
                "search_smart_devices",
                {HUB_ID_KEY: "AGT1", "mode": "auto"},
                [{"lsid": "L1", "ip": "192.168.1.5"}],
                {"devices": [{"lsid": "L1", "ip": "192.168.1.5"}]},
                "EpSearchSmart",
            ),
            (
                "add_smart_device",
                {
                    HUB_ID_KEY: "AGT1",
                    "lsid": "L1",
                    "ip": "192.168.1.5",
                    "name": "Spot",
                },
                "2d3a",
                {"me": "2d3a"},
                "EpAddSmart",
            ),
            (
                "search_idev",
                {HUB_ID_KEY: "AGT1"},
                [{"uuid": "u1", "devType": "iControl:iCamera2"}],
                {"devices": [{"uuid": "u1", "devType": "iControl:iCamera2"}]},
                "EpSearchIDev",
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "iControl:iCamera2",
                    "host": "192.168.1.222",
                    "port": 443,
                    "name": "Cam",
                    "user": "admin",
                    "pwd": "secret",
                },
                "2d3b",
                {"me": "2d3b"},
                "EpAddIDev",
            ),
            (
                "get_device_attrs",
                {HUB_ID_KEY: "AGT1", DEVICE_ID_KEY: "2e97", "attr_names": ["PairCfg"]},
                {"PairCfg": {"warning_duration": 62}},
                {"attrs": {"PairCfg": {"warning_duration": 62}}},
                "EpGetAttrs",
            ),
            (
                "nature_control",
                {HUB_ID_KEY: "AGT1", "act": "QueryFavs"},
                {"NM_HOME": {"FAV_theme": "black"}},
                {"result": {"NM_HOME": {"FAV_theme": "black"}}},
                "NatureCtl",
            ),
            (
                "add_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2718",
                    "category": "tv",
                    "brand": "tcl",
                    "idx": "005.irxs",
                    "name": "TV",
                },
                "AI_IR_2718_1",
                {"ai": "AI_IR_2718_1"},
                "AddRemote",
            ),
            (
                "get_ir_remote",
                {HUB_ID_KEY: "AGT1", "ai": "AI_IR_1", "need_keys": "2"},
                {"name": "TV", "keys": ["POWER"]},
                {"name": "TV", "keys": ["POWER"]},
                "GetRemote",
            ),
            (
                "get_ac_remote_state",
                {HUB_ID_KEY: "AGT1", "ai": "AI_IR_AC"},
                {"power": 1, "mode": 1, "temp": 25},
                {"power": 1, "mode": 1, "temp": 25},
                "GetACRemoteState",
            ),
        ],
    )
    async def test_f2b_response_services_end_to_end(
        self,
        hass: HomeAssistant,
        cloud_entry,
        client,
        svc,
        data,
        server_msg,
        expected_resp,
        expected_method,
    ):
        """所有带返回载荷的新服务都经真实云端客户端返回 dict。"""
        client._post_and_parse.return_value = {"code": 0, "message": server_msg}
        resp = await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **data},
            blocking=True,
            return_response=True,
        )
        assert resp == expected_resp
        assert client._post_and_parse.await_args.args[1]["method"] == expected_method

    @pytest.mark.parametrize(
        ("svc", "data", "expected_method"),
        [
            (
                "ep_cmd",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2e97",
                    "cmd": "audio",
                    "cmdargs": {"adcmd": "stop"},
                },
                "EpCmd",
            ),
            (
                "remove_device",
                {HUB_ID_KEY: "AGT1", DEVICE_ID_KEY: "2832"},
                "EpRemove",
            ),
            (
                "delete_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_IR_1"},
                "DelRemote",
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_IR_1", "name": "LivingTV"},
                "SetRemoteName",
            ),
            (
                "send_multi_ir_keys",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2735",
                    "keys": [
                        {
                            "category": "tv",
                            "brand": "tcl",
                            "ai": "AI_IR_1",
                            "keys": ["POWER"],
                        },
                        {
                            "category": "ac",
                            "brand": "daikin",
                            "ai": "AI_IR_2",
                            "delay": 1.2,
                            "key": "power",
                            "power": 1,
                            "mode": 1,
                            "temp": 26,
                            "wind": 2,
                            "swing": 0,
                        },
                    ],
                },
                "SendRemotesKeys",
            ),
        ],
    )
    async def test_f2b_command_services_end_to_end(
        self, hass: HomeAssistant, cloud_entry, client, svc, data, expected_method
    ):
        """纯控制类新服务经真实云端客户端下发对应接口。"""
        await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **data},
            blocking=True,
        )
        assert client._post_and_parse.await_args.args[1]["method"] == expected_method

    @pytest.mark.parametrize("client_kind", ["tcp", "local_web"])
    async def test_non_cloud_entry_raises_capability_unsupported(
        self, hass: HomeAssistant, setup_services, client_kind
    ):
        """非云端条目（8888 / 本地 Web）调用 F2b 服务抛出 capability_unsupported。"""
        non_cloud_client = (
            LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
            if client_kind == "tcp"
            else LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
        )
        entry = _attach_entry(hass, 0, non_cloud_client)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "get_gateways",
                {ATTR_CONFIG_ENTRY_ID: entry.entry_id},
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value, "capability_unsupported", {"capability": "get_all_agts"}
        )

    @pytest.mark.parametrize(
        ("code", "expected_key", "expect_reauth"),
        [
            (10005, "auth_error", True),
            (10006, "auth_error", True),
            (10004, "api_error", False),
        ],
        ids=["10005_reauth", "10006_reauth", "10004_no_reauth"],
    )
    async def test_query_service_auth_error_reauth_policy(
        self,
        hass: HomeAssistant,
        cloud_entry,
        client,
        code,
        expected_key,
        expect_reauth,
    ):
        """查询服务遵循既定鉴权策略：10005/10006 发起 reauth，10004 不发起 reauth。"""
        client._post_and_parse.return_value = {"code": code, "message": "rejected"}

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "get_gateways",
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id},
                blocking=True,
                return_response=True,
            )
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == expected_key
        await hass.async_block_till_done()
        assert bool(_reauth_flows(hass, cloud_entry)) is expect_reauth

    @pytest.mark.parametrize(
        ("svc", "bad_data"),
        [
            ("batch_set", {HUB_ID_KEY: "AGT1", "io_items": []}),
            (
                "batch_set",
                {
                    HUB_ID_KEY: "AGT1",
                    "io_items": [{"me": "m1", "idx": "L1", "type": 129, "val": 1}],
                    "speed": 9,
                },
            ),
            (
                "ep_cmd",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "m1",
                    "cmd": "audio",
                    "cmdargs": "not-json",
                },
            ),
            ("rename_ir_remote", {HUB_ID_KEY: "AGT1", "id": "AI_1"}),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "name": "   "},
            ),
            (
                "rename_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    "id": "AI_1",
                    "name": "   ",
                    "ext_loc": "   ",
                },
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": {}},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": "{}"},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": " { } "},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": "not-json"},
            ),
            (
                "rename_ir_remote",
                {HUB_ID_KEY: "AGT1", "id": "AI_1", "ext_loc": "[1, 2]"},
            ),
            (
                "add_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2718",
                    "category": "tv",
                    "brand": "tcl",
                    "idx": "005.irxs",
                    "name": "TV",
                    "ext_loc": "not-json",
                },
            ),
            (
                "add_ir_remote",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2718",
                    "category": "tv",
                    "brand": "tcl",
                    "idx": "005.irxs",
                    "name": "TV",
                    "ext_loc": "[1, 2]",
                },
            ),
            (
                "send_multi_ir_keys",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "2735",
                    "keys": [
                        {
                            "category": "ac",
                            "brand": "daikin",
                            "ai": "AI_1",
                            "keys": ["POWER"],
                        }
                    ],
                },
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "cam",
                    "host": "192.168.1.2",
                    "port": 70000,
                    "name": "Cam",
                },
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "cam",
                    "host": "192.168.1.2",
                    "port": 2.5,
                    "name": "Cam",
                },
            ),
            (
                "add_idev",
                {
                    HUB_ID_KEY: "AGT1",
                    "uuid": "u1",
                    "dev_type": "cam",
                    "host": "192.168.1.2",
                    "port": True,
                    "name": "Cam",
                },
            ),
        ],
        ids=[
            "empty_io_items",
            "bad_speed",
            "bad_cmdargs_json",
            "rename_missing_name_and_ext_loc",
            "rename_blank_name_only",
            "rename_blank_name_and_ext_loc",
            "rename_empty_dict_ext_loc",
            "rename_empty_json_str_ext_loc",
            "rename_spaced_empty_json_str_ext_loc",
            "rename_invalid_ext_loc_json",
            "rename_non_object_ext_loc_json",
            "add_ir_remote_invalid_ext_loc_json",
            "add_ir_remote_non_object_ext_loc_json",
            "multi_ir_ac_missing_state_fields",
            "add_idev_invalid_port",
            "add_idev_non_integer_float_port",
            "add_idev_bool_port",
        ],
    )
    async def test_f2b_schema_rejects_invalid_inputs(
        self, hass: HomeAssistant, cloud_entry, client, svc, bad_data
    ):
        """非法入参由 schema 在下发前拦截。"""
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **bad_data},
                blocking=True,
                return_response=hass.services.supports_response(DOMAIN, svc)
                is SupportsResponse.ONLY,
            )
        client._post_and_parse.assert_not_awaited()

    async def test_rename_ir_remote_omits_empty_name_or_ext_loc_from_params(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """rename_ir_remote 空串/纯空白字段不写入 SetRemoteName 出站 params。"""
        await hass.services.async_call(
            DOMAIN,
            "rename_ir_remote",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "id": "AI_IR_1",
                "name": "",
                "ext_loc": {"key": "LS", "location": "HangZhou"},
            },
            blocking=True,
        )
        sent_ext_only = client._post_and_parse.await_args.args[1]
        assert sent_ext_only["method"] == "SetRemoteName"
        assert sent_ext_only["params"] == {
            "agt": "AGT1",
            "id": "AI_IR_1",
            "ext_loc": '{"key":"LS","location":"HangZhou"}',
        }
        assert "name" not in sent_ext_only["params"]

        for empty_ext in ("", {}, "{}", " { } "):
            await hass.services.async_call(
                DOMAIN,
                "rename_ir_remote",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "id": "AI_IR_1",
                    "name": "LivingTV",
                    "ext_loc": empty_ext,
                },
                blocking=True,
            )
            sent_name_only = client._post_and_parse.await_args.args[1]
            assert sent_name_only["method"] == "SetRemoteName"
            assert sent_name_only["params"] == {
                "agt": "AGT1",
                "id": "AI_IR_1",
                "name": "LivingTV",
            }
            assert "ext_loc" not in sent_name_only["params"]

    async def test_add_ir_remote_ext_loc_normalization_and_serialization(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """add_ir_remote 空串/{}/'{}' ext_loc 不下发，非空 dict 与 JSON 串正常序列化。"""
        client._post_and_parse.return_value = {"code": 0, "message": "AI_IR_2718_1"}
        base_data = {
            ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
            HUB_ID_KEY: "AGT1",
            DEVICE_ID_KEY: "2718",
            "category": "tv",
            "brand": "tcl",
            "idx": "005.irxs",
            "name": "TV",
        }

        for empty_ext in ("", "   ", {}, "{}", " { } "):
            await hass.services.async_call(
                DOMAIN,
                "add_ir_remote",
                {**base_data, "ext_loc": empty_ext},
                blocking=True,
                return_response=True,
            )
            sent_empty = client._post_and_parse.await_args.args[1]
            assert sent_empty["method"] == "AddRemote"
            assert "ext_loc" not in sent_empty["params"]

        ext_json = '{"key":"LS","location":"HangZhou"}'
        await hass.services.async_call(
            DOMAIN,
            "add_ir_remote",
            {**base_data, "ext_loc": ext_json},
            blocking=True,
            return_response=True,
        )
        sent_str = client._post_and_parse.await_args.args[1]
        assert sent_str["params"]["ext_loc"] == ext_json

        await hass.services.async_call(
            DOMAIN,
            "add_ir_remote",
            {**base_data, "ext_loc": {"key": "LS", "location": "HangZhou"}},
            blocking=True,
            return_response=True,
        )
        sent_dict = client._post_and_parse.await_args.args[1]
        assert sent_dict["params"]["ext_loc"] == ext_json

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(443.0, 443), (2.0, 2), (129.0, 129), (0.0, 0)],
    )
    def test_coerce_int_or_hex_accepts_whole_floats(self, raw, expected):
        """_coerce_int_or_hex 接受整值 float 并转为 int。"""
        coerced = _coerce_int_or_hex(raw)
        assert coerced == expected
        assert type(coerced) is int

    @pytest.mark.parametrize(
        "bad_value",
        [2.5, float("inf"), float("-inf"), float("nan"), True, False],
    )
    def test_coerce_int_or_hex_rejects_non_integer_floats_and_bools(self, bad_value):
        """_coerce_int_or_hex 拒绝非整浮点、inf/nan 与 bool。"""
        with pytest.raises(vol.Invalid):
            _coerce_int_or_hex(bad_value)

    async def test_f2b_services_coerce_whole_float_fields_to_int(
        self, hass: HomeAssistant, cloud_entry, client
    ):
        """HA input_number/模板输出的整值 float（443.0/2.0/129.0）在服务入参中转为 int。"""
        client._post_and_parse.return_value = {"code": 0, "message": "2d3b"}
        await hass.services.async_call(
            DOMAIN,
            "add_idev",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "uuid": "u1",
                "dev_type": "iControl:iCamera2",
                "host": "192.168.1.222",
                "port": 443.0,
                "name": "Cam",
            },
            blocking=True,
            return_response=True,
        )
        add_idev_params = client._post_and_parse.await_args.args[1]["params"]
        assert add_idev_params["port"] == 443
        assert type(add_idev_params["port"]) is int

        client._post_and_parse.return_value = {
            "code": 0,
            "message": {"name": "TV", "keys": ["POWER"]},
        }
        await hass.services.async_call(
            DOMAIN,
            "get_ir_remote",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "ai": "AI_IR_1",
                "need_keys": 2.0,
            },
            blocking=True,
            return_response=True,
        )
        get_remote_params = client._post_and_parse.await_args.args[1]["params"]
        assert get_remote_params["needKeys"] == 2
        assert type(get_remote_params["needKeys"]) is int

        client._post_and_parse.return_value = {
            "code": 0,
            "message": {"failedIoItems": []},
        }
        await hass.services.async_call(
            DOMAIN,
            "batch_set",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "io_items": [
                    {"me": "2f14", "idx": "L1", "type": 129.0, "val": 1}
                ],
                "speed": 2.0,
            },
            blocking=True,
            return_response=True,
        )
        batch_params = client._post_and_parse.await_args.args[1]["params"]
        assert batch_params["speed"] == 2
        assert type(batch_params["speed"]) is int
        io_items = json.loads(batch_params["ioItems"])
        assert io_items == [{"me": "2f14", "idx": "L1", "type": 129, "val": 1}]
        assert type(io_items[0]["type"]) is int


# --- ZigBeeCtl ---


class TestF2c2ZigBeeServices:
    """F2c-2 ZigBeeCtl 与 EpAdd/EpRemove optarg 服务注册、schema、双通道与错误映射。"""

    @pytest.fixture
    def cloud_client(self, hass: HomeAssistant):
        client = LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
        client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "success"}
        )
        return client

    @pytest.fixture
    def cloud_entry(self, hass: HomeAssistant, setup_services, cloud_client):
        return _attach_cloud_entry(hass, 0, cloud_client)

    @pytest.fixture
    def local_web_client(self, hass: HomeAssistant):
        client = LifeSmartLocalWebClient(hass, "192.0.2.2", 8008, "admin", "admin")
        client._gateways = {"HUB1"}
        client._request = AsyncMock(return_value="success")
        return client

    @pytest.fixture
    def local_web_entry(self, hass: HomeAssistant, setup_services, local_web_client):
        return _attach_entry(hass, 1, local_web_client)

    async def test_cloud_zigbee_services_end_to_end(
        self, hass: HomeAssistant, cloud_entry, cloud_client
    ):
        """云端条目调通 4 个 ZigBeeCtl 服务与 remove_device/add_device ZigBee optarg。"""
        lock_reply = {
            "cmd": 6,
            "data_len": 9,
            "data": [5, 0, 1, 0, 4, 255, 255, 255, 255],
        }
        cloud_client._post_and_parse.return_value = {"code": 0, "message": lock_reply}
        resp = await hass.services.async_call(
            DOMAIN,
            "zigbee_door_lock_command",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "6e04",
                "zcl": "0x0101",
                "endpoint": 1.0,
                "command": "0x06",
                "command_data": ["0x29", 0, 5],
            },
            blocking=True,
            return_response=True,
        )
        assert resp == lock_reply
        sent = cloud_client._post_and_parse.await_args.args[1]
        assert sent["method"] == "ZigBeeCtl"
        assert sent["params"]["act"] == "ExecuteDoorLockCommand"
        assert json.loads(sent["params"]["actargs"]) == {
            "me": "6e04",
            "zcl": 257,
            "endpoint": 1,
            "command": 6,
            "command_data": [41, 0, 5],
        }

        cloud_client._post_and_parse.return_value = {"code": 0, "message": "success"}
        await hass.services.async_call(
            DOMAIN,
            "zigbee_set_command",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "59ff",
                "zcl": "0xef00",
                "endpoint": 1,
                "command_data": "[33, 0, 0, 33, 1, 107]",
            },
            blocking=True,
        )
        set_sent = cloud_client._post_and_parse.await_args.args[1]
        assert set_sent["params"]["act"] == "SetCommand"
        assert json.loads(set_sent["params"]["actargs"]) == {
            "me": "59ff",
            "zcl": 61184,
            "endpoint": 1,
            "commandData": [33, 0, 0, 33, 1, 107],
        }

        await hass.services.async_call(
            DOMAIN,
            "zigbee_cancel_command",
            {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, HUB_ID_KEY: "AGT1"},
            blocking=True,
        )
        assert cloud_client._post_and_parse.await_args.args[1]["params"] == {
            "agt": "AGT1",
            "act": "CancelCommand",
        }

        await hass.services.async_call(
            DOMAIN,
            "zigbee_refresh_node_info",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "idx": 14537.0,
            },
            blocking=True,
        )
        refresh_sent = cloud_client._post_and_parse.await_args.args[1]
        assert refresh_sent["params"] == {
            "agt": "AGT1",
            "act": "RefreshNodeInfo",
            "actargs": '{"idx":14537}',
        }

        # remove_device 支持可选 optarg；空串视同未传
        await hass.services.async_call(
            DOMAIN,
            "remove_device",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "6df0",
                "optarg": {"cls": "ZG", "exarg": {"period": 60}},
            },
            blocking=True,
        )
        rm_sent = cloud_client._post_and_parse.await_args.args[1]
        assert rm_sent["method"] == "EpRemove"
        assert rm_sent["params"] == {
            "agt": "AGT1",
            "me": "6df0",
            "optarg": '{"cls":"ZG","exarg":{"period":60}}',
        }

        await hass.services.async_call(
            DOMAIN,
            "remove_device",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "6df0",
                "optarg": "   ",
            },
            blocking=True,
        )
        rm_blank = cloud_client._post_and_parse.await_args.args[1]
        assert rm_blank["params"] == {"agt": "AGT1", "me": "6df0"}

        # zigbee_door_lock_command 接受显式 command_data=None 并归一化为 []
        cloud_client._post_and_parse.return_value = {"code": 0, "message": lock_reply}
        resp_none = await hass.services.async_call(
            DOMAIN,
            "zigbee_door_lock_command",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "idx": 0,
                "zcl": "0x0fa0",
                "endpoint": 1,
                "command": "0x6071",
                "command_data": None,
            },
            blocking=True,
            return_response=True,
        )
        assert resp_none == lock_reply
        none_sent = cloud_client._post_and_parse.await_args.args[1]
        assert json.loads(none_sent["params"]["actargs"]) == {
            "idx": 0,
            "zcl": 4000,
            "endpoint": 1,
            "command": 24689,
            "command_data": [],
        }

        # idx 上界 65535 (0xFFFF) 合法
        cloud_client._post_and_parse.return_value = {"code": 0, "message": "success"}
        await hass.services.async_call(
            DOMAIN,
            "zigbee_refresh_node_info",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "idx": 65535,
            },
            blocking=True,
        )
        max_idx_sent = cloud_client._post_and_parse.await_args.args[1]
        assert max_idx_sent["params"]["actargs"] == '{"idx":65535}'

    async def test_local_web_zigbee_services_and_set_command_unsupported(
        self, hass: HomeAssistant, local_web_entry, local_web_client
    ):
        """本地 Web 支持门锁/取消/刷新三项服务，调用 zigbee_set_command 抛不支持。"""
        local_agt = f"HUB1{LOCAL_WEB_GATEWAY_SUFFIX}"
        lock_reply = {"cmd": 0x6090, "data_len": 2, "data": [2, 2]}
        local_web_client._request.return_value = lock_reply
        resp = await hass.services.async_call(
            DOMAIN,
            "zigbee_door_lock_command",
            {
                ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                HUB_ID_KEY: local_agt,
                DEVICE_ID_KEY: "6e04",
                "zcl": "0x0fa0",
                "endpoint": 1,
                "command": "0x6091",
            },
            blocking=True,
            return_response=True,
        )
        assert resp == lock_reply
        local_web_client._request.assert_awaited_with(
            "ZigBeeCtl",
            {
                "act": "ExecuteDoorLockCommand",
                "actargs": (
                    '{"me":"6e04","zcl":4000,"endpoint":1,'
                    '"command":24721,"command_data":[]}'
                ),
            },
        )

        local_web_client._request.return_value = "success"
        await hass.services.async_call(
            DOMAIN,
            "zigbee_cancel_command",
            {
                ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                HUB_ID_KEY: local_agt,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            "zigbee_refresh_node_info",
            {
                ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                HUB_ID_KEY: local_agt,
                DEVICE_ID_KEY: "all",
            },
            blocking=True,
        )

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "zigbee_set_command",
                {
                    ATTR_CONFIG_ENTRY_ID: local_web_entry.entry_id,
                    HUB_ID_KEY: local_agt,
                    DEVICE_ID_KEY: "59ff",
                    "zcl": "0xef00",
                    "endpoint": 1,
                    "command_data": [0x21],
                },
                blocking=True,
            )
        _assert_translated(
            exc_info.value,
            "capability_unsupported",
            {"capability": "zigbee_set_command"},
        )

    async def test_tcp_entry_rejects_all_zigbee_services(
        self, hass: HomeAssistant, setup_services
    ):
        """8888 条目调用全部 ZigBeeCtl 服务均抛 capability_unsupported。"""
        tcp_entry = _attach_entry(
            hass, 2, LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        calls = (
            (
                "zigbee_door_lock_command",
                {
                    HUB_ID_KEY: "A",
                    DEVICE_ID_KEY: "m",
                    "zcl": 257,
                    "endpoint": 1,
                    "command": 6,
                },
                "zigbee_door_lock_command",
            ),
            (
                "zigbee_set_command",
                {
                    HUB_ID_KEY: "A",
                    DEVICE_ID_KEY: "m",
                    "zcl": 0xEF00,
                    "endpoint": 1,
                    "command_data": [1],
                },
                "zigbee_set_command",
            ),
            ("zigbee_cancel_command", {HUB_ID_KEY: "A"}, "zigbee_cancel_command"),
            (
                "zigbee_refresh_node_info",
                {HUB_ID_KEY: "A", DEVICE_ID_KEY: "all"},
                "zigbee_refresh_node_info",
            ),
        )
        for svc, data, cap in calls:
            with pytest.raises(HomeAssistantError) as exc_info:
                await hass.services.async_call(
                    DOMAIN,
                    svc,
                    {ATTR_CONFIG_ENTRY_ID: tcp_entry.entry_id, **data},
                    blocking=True,
                )
            _assert_translated(
                exc_info.value, "capability_unsupported", {"capability": cap}
            )

    @pytest.mark.parametrize(
        ("svc", "bad_data"),
        [
            (
                "zigbee_door_lock_command",
                {HUB_ID_KEY: "AGT1", "zcl": 257, "endpoint": 1, "command": 5},
            ),
            (
                "zigbee_door_lock_command",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "6e04",
                    "zcl": 257,
                    "endpoint": 1,
                    "command": 5,
                    "command_data": ["SECRET_PIN_XYZ"],
                },
            ),
            (
                "zigbee_set_command",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "59ff",
                    "zcl": "0xef00",
                    "endpoint": 1,
                    "command_data": [],
                },
            ),
            (
                "zigbee_set_command",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "59ff",
                    "zcl": "0xef00",
                    "endpoint": 1,
                    "command_data": None,
                },
            ),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1"}),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1", "idx": -1}),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1", "idx": 65536}),
            ("zigbee_refresh_node_info", {HUB_ID_KEY: "AGT1", "idx": 70000}),
            (
                "remove_device",
                {
                    HUB_ID_KEY: "AGT1",
                    DEVICE_ID_KEY: "6df0",
                    "optarg": "not-json",
                },
            ),
        ],
        ids=[
            "door_lock_missing_target",
            "door_lock_bad_command_data_no_echo",
            "set_command_empty_data",
            "set_command_none_data",
            "refresh_missing_target",
            "refresh_negative_idx",
            "refresh_idx_65536_overflow",
            "refresh_idx_70000_overflow",
            "remove_device_bad_optarg",
        ],
    )
    async def test_zigbee_service_schemas_reject_invalid_inputs_without_echoing_secret(
        self, hass: HomeAssistant, cloud_entry, cloud_client, svc, bad_data
    ):
        """非法入参由 schema 拦截且错误文案不回显门锁密码原文。"""
        with pytest.raises(vol.Invalid) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **bad_data},
                blocking=True,
            )
        assert "SECRET_PIN_XYZ" not in str(exc_info.value)
        assert "SECRET_PIN_XYZ" not in repr(exc_info.value.__cause__)
        if svc == "zigbee_door_lock_command" and "command_data" in bad_data:
            _assert_no_secret_in_invalid_chain(
                exc_info.value, "SECRET_PIN_XYZ"
            )
        cloud_client._post_and_parse.assert_not_awaited()


# --- Local Web Core / AI / Fav / Spot ---

LOCAL_WEB_F2D1_RESPONSE_MODES = {
    "get_device": SupportsResponse.ONLY,
    "get_device_dd": SupportsResponse.ONLY,
    "get_all_ais": SupportsResponse.ONLY,
    "get_ai": SupportsResponse.ONLY,
    "create_ai": SupportsResponse.OPTIONAL,
    "modify_ai": SupportsResponse.NONE,
    "delete_ai": SupportsResponse.NONE,
    "control_ai": SupportsResponse.NONE,
    "get_all_favorites": SupportsResponse.ONLY,
    "get_favorite": SupportsResponse.ONLY,
    "create_favorite": SupportsResponse.OPTIONAL,
    "modify_favorite": SupportsResponse.NONE,
    "delete_favorite": SupportsResponse.NONE,
    "get_custom_ir_keys": SupportsResponse.ONLY,
    "get_ir_remote_feature": SupportsResponse.ONLY,
    "send_ir_codes": SupportsResponse.NONE,
    "learn_ir_code": SupportsResponse.ONLY,
    "add_custom_ir_remote": SupportsResponse.OPTIONAL,
    "set_ir_remote_codes": SupportsResponse.NONE,
}


def _attach_local_web_entry(hass, index, client):
    """挂一个带 local_web data 的已加载 entry（reauth 流程读 entry 数据）。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "type": "local_web",
            "host": "192.0.2.2",
            "port": 8008,
            "username": "admin",
            "password": "local-secret-password",
        },
        entry_id=f"services_local_web_entry_{index}",
        title=f"Services LocalWeb {index}",
    )
    devices = filter_devices_by_hub(create_mock_lifesmart_devices(), index)
    return attach_hub(hass, create_mock_hub(devices, client), entry)


class TestF2d1LocalWebServices:
    """F2d-1 本地 Web 核心、AIAPI、FavAPI 与超级碗学习管理服务路由与错误映射。"""

    _GW = "LOCAL_GW"
    _PUBLIC_GW = "LOCAL_GW_web"

    @pytest.fixture
    def local_client(self, hass: HomeAssistant):
        client = LifeSmartLocalWebClient(
            hass, "192.0.2.2", 8008, "admin", "local-secret-password"
        )
        client._gateways = {self._GW}
        client._request = AsyncMock(return_value="success")
        return client

    @pytest.fixture
    def local_entry(self, hass: HomeAssistant, setup_services, local_client):
        return _attach_local_web_entry(hass, 0, local_client)

    async def test_f2d1_services_registered_with_expected_response_modes(
        self, hass: HomeAssistant, setup_services
    ):
        """全部 19 项 F2d-1 新增服务均已注册且 SupportsResponse 模式符合契约。"""
        for svc, expected in LOCAL_WEB_F2D1_RESPONSE_MODES.items():
            assert hass.services.has_service(DOMAIN, svc), svc
            assert hass.services.supports_response(DOMAIN, svc) is expected, svc

    @pytest.mark.parametrize(
        ("svc", "data", "server_msg", "expected_resp", "expected_method"),
        [
            (
                "get_device",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2711"},
                [{"agt": "LOCAL_GW", "me": "2711", "devtype": "SL_SW_IF2"}],
                {"agt": "LOCAL_GW_web", "me": "2711", "devtype": "SL_SW_IF2"},
                "EpGet",
            ),
            (
                "get_device_dd",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "0001", "idx": "4"},
                [{"key": "P4", "idx": 4, "val": 212, "type": 9}],
                {"ios": [{"key": "P4", "idx": 4, "val": 212, "type": 9}]},
                "EpGetDD",
            ),
            (
                "get_all_ais",
                {HUB_ID_KEY: "LOCAL_GW_web"},
                [{"id": "AI1", "cls": "scene", "agt": "LOCAL_GW", "name": "S1"}],
                {
                    "ais": [
                        {
                            "id": "AI1",
                            "cls": "scene",
                            "agt": "LOCAL_GW_web",
                            "name": "S1",
                        }
                    ]
                },
                "GetAllAIs",
            ),
            (
                "get_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "lang": "zh"},
                {
                    "id": "AI1",
                    "cls": "scene",
                    "config": {"items": [{"act": "SET", "agt": "LOCAL_GW"}]},
                },
                {
                    "id": "AI1",
                    "cls": "scene",
                    "config": {"items": [{"act": "SET", "agt": "LOCAL_GW_web"}]},
                },
                "GetAI",
            ),
            (
                "create_ai",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "ai": {"name": "S2", "cls": "scene", "config": {"items": []}},
                },
                {"id": "AI_NEW_1"},
                {"id": "AI_NEW_1"},
                "CreateAI",
            ),
            (
                "get_all_favorites",
                {HUB_ID_KEY: "LOCAL_GW_web", "degree": "2"},
                {
                    "favIds": ["home"],
                    "favConfigs": {
                        "home": {
                            "key": "home",
                            "name": "Home",
                            "items": [{"cgy": "ep", "agt": "LOCAL_GW", "me": "2f2a"}],
                        }
                    },
                },
                {
                    "favIds": ["home"],
                    "favConfigs": {
                        "home": {
                            "key": "home",
                            "name": "Home",
                            "items": [
                                {"cgy": "ep", "agt": "LOCAL_GW_web", "me": "2f2a"}
                            ],
                        }
                    },
                },
                "FavGetAll",
            ),
            (
                "get_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp1"},
                {
                    "key": "ugrp1",
                    "name": "客厅",
                    "items": [{"cgy": "ep", "agt": "LOCAL_GW", "me": "2f2a"}],
                },
                {
                    "key": "ugrp1",
                    "name": "客厅",
                    "items": [{"cgy": "ep", "agt": "LOCAL_GW_web", "me": "2f2a"}],
                },
                "FavGetOne",
            ),
            (
                "create_favorite",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "name": "客厅",
                    "loc": "living_room",
                    "index": 10.0,
                    "items": [{"cgy": "ep", "agt": "LOCAL_GW_web", "me": "2f2a"}],
                },
                {"favId": "ugrp7"},
                {"favId": "ugrp7"},
                "FavAddOne",
            ),
            (
                "get_custom_ir_keys",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": "AI_IR_1"},
                {"params": {"ai": "AI_IR_1"}, "data": {"gh": "CS_3"}},
                {"keys": {"gh": "CS_3"}},
                "GetCustomKeys",
            ),
            (
                "get_ir_remote_feature",
                {HUB_ID_KEY: "LOCAL_GW_web", "category": "tv", "ai": "AI_IR_1"},
                {"keys": ["POWER", "MUTE"]},
                {"keys": ["POWER", "MUTE"]},
                "GetRemoteFeature",
            ),
            (
                "learn_ir_code",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2711"},
                {"type": 1, "data": "LEARNED_HEX", "duty": 3},
                {"type": 1, "data": "LEARNED_HEX", "duty": 3},
                "LearnCode",
            ),
            (
                "add_custom_ir_remote",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "name": "custom remote",
                    "keys": {"POWER": {"data": "HEX1", "type": 1, "duty": 3}},
                },
                "AI_IR_NEW_1",
                {"ai": "AI_IR_NEW_1"},
                "AddCustomRemote",
            ),
            # 复用 F2b 服务的本地 Web 路由
            (
                "get_gateway_state",
                {HUB_ID_KEY: "LOCAL_GW_web"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                {"state": 2, "agt_ver": "1.0.68p8", "name": "Mini"},
                "EpGetAgtState",
            ),
            (
                "add_smart_device",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "lsid": "L1",
                    "ip": "192.168.1.5",
                    "name": "Spot",
                    "user": "cam",
                    "pwd": "secret",
                },
                "2d3a",
                {"me": "2d3a"},
                "EpAddSmart",
            ),
        ],
    )
    async def test_local_web_response_services_end_to_end(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        svc,
        data,
        server_msg,
        expected_resp,
        expected_method,
    ):
        """带返回载荷的本地 Web 服务与复用 F2b 服务正确路由并返回 dict。"""
        local_client._request.return_value = server_msg
        resp = await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
            return_response=True,
        )
        assert resp == expected_resp
        assert local_client._request.await_args.args[0] == expected_method

    @pytest.mark.parametrize(
        ("svc", "data", "expected_method"),
        [
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "name": "NewName"},
                "ModifyAI",
            ),
            (
                "delete_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1"},
                "DeleteAI",
            ),
            (
                "control_ai",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "id": "AI1",
                    "control": {"command": "resume"},
                    "non_resp": True,
                },
                "ControlAI",
            ),
            (
                "modify_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp7", "index": 0},
                "FavSetOne",
            ),
            (
                "delete_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp7"},
                "FavRemoveOne",
            ),
            (
                "send_ir_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2718",
                    "keys": [{"data": "018B4F", "type": 1, "duty": 3}],
                },
                "SendCodes",
            ),
            (
                "set_ir_remote_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "ai": "AI_IR_1",
                    "codes": {"UP": "NULL"},
                },
                "SetRemoteCodes",
            ),
            # 复用 send_multi_ir_keys：本地 Web 不需要提供 brand
            (
                "send_multi_ir_keys",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2735",
                    "keys": [
                        {
                            "category": "tv",
                            "ai": "AI_IR_1",
                            "delay": 1,
                            "keys": ["POWER"],
                        }
                    ],
                },
                "SendRemotesKeys",
            ),
        ],
    )
    async def test_local_web_command_services_end_to_end(
        self, hass: HomeAssistant, local_entry, local_client, svc, data, expected_method
    ):
        """纯写类本地 Web 服务与无 brand 的 send_multi_ir_keys 正常下发。"""
        await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
        )
        assert local_client._request.await_args.args[0] == expected_method

    async def test_local_web_foreign_gateway_and_auth_error_mapping(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """跨网关调用报 foreign_hub_device；10005 触发 reauth；10009 报 api_error。"""
        with pytest.raises(HomeAssistantError) as foreign_exc:
            await hass.services.async_call(
                DOMAIN,
                "get_all_ais",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: "OTHER_GW_web",
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            foreign_exc.value, "foreign_hub_device", {"agt": "OTHER_GW_web"}
        )
        local_client._request.assert_not_awaited()

        local_client._request.side_effect = LifeSmartAPIError("failed 10009", 10009)
        with pytest.raises(HomeAssistantError) as api_exc:
            await hass.services.async_call(
                DOMAIN,
                "delete_ai",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                    "id": "AI1",
                },
                blocking=True,
            )
        _assert_translated(api_exc.value, "api_error", {"error": "failed 10009"})
        await hass.async_block_till_done()
        assert _reauth_flows(hass, local_entry) == []

        local_client._request.side_effect = LifeSmartAuthError("rejected 10005", 10005)
        with pytest.raises(HomeAssistantError) as auth_exc:
            await hass.services.async_call(
                DOMAIN,
                "get_all_favorites",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(auth_exc.value, "auth_error", {"error": "rejected 10005"})
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, local_entry)) == 1

    @pytest.mark.parametrize("client_kind", ["cloud", "tcp"])
    async def test_cloud_and_tcp_entries_reject_local_web_only_service(
        self, hass: HomeAssistant, setup_services, client_kind
    ):
        """云端与 8888 条目调用本地 Web 专有服务报 capability_unsupported。"""
        client = (
            LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
            if client_kind == "cloud"
            else LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        entry = _attach_entry(hass, 0, client)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "get_all_ais",
                {ATTR_CONFIG_ENTRY_ID: entry.entry_id, HUB_ID_KEY: "AGT1"},
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value, "capability_unsupported", {"capability": "get_all_ais"}
        )

    @pytest.mark.parametrize(
        ("svc", "bad_data"),
        [
            (
                "get_device_dd",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "0001", "idx": True},
            ),
            (
                "create_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": {}},
            ),
            (
                "create_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": "{}"},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "name": "   "},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "config": {}},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "config": "{}"},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "config": " { } "},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "ext_loc": {}},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "ext_loc": "{}"},
            ),
            (
                "modify_ai",
                {HUB_ID_KEY: "LOCAL_GW_web", "id": "AI1", "ext_loc": " { } "},
            ),
            (
                "control_ai",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "id": "AI1",
                    "control": {"param": 1},
                },
            ),
            (
                "get_all_favorites",
                {HUB_ID_KEY: "LOCAL_GW_web", "degree": 3},
            ),
            (
                "modify_favorite",
                {HUB_ID_KEY: "LOCAL_GW_web", "fav_id": "ugrp7"},
            ),
            (
                "send_ir_codes",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2718", "keys": []},
            ),
            (
                "send_ir_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2718",
                    "keys": [{"data": 123}],
                },
            ),
            (
                "send_ir_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2718",
                    "keys": [{"param": {"data": 123}}],
                },
            ),
            (
                "add_custom_ir_remote",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "name": "custom",
                    "keys": {},
                },
            ),
            (
                "add_custom_ir_remote",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "name": "custom",
                    "keys": {"POWER": {"data": 123, "type": 1}},
                },
            ),
            (
                "set_ir_remote_codes",
                {HUB_ID_KEY: "LOCAL_GW_web", "ai": "AI_IR_1", "codes": {}},
            ),
            (
                "set_ir_remote_codes",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "ai": "AI_IR_1",
                    "codes": {"POWER": {"data": 123, "type": 1}},
                },
            ),
        ],
    )
    async def test_f2d1_schema_rejects_invalid_inputs(
        self, hass: HomeAssistant, local_entry, local_client, svc, bad_data
    ):
        """非法入参在进入客户端前被 schema 拦截。"""
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **bad_data},
                blocking=True,
                return_response=LOCAL_WEB_F2D1_RESPONSE_MODES[svc]
                is SupportsResponse.ONLY,
            )
        local_client._request.assert_not_awaited()

    async def test_modify_ai_drops_empty_dict_fields_and_preserves_fav_empty_items(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """modify_ai 忽略空 config/ext_loc，不清空网关配置；FavSetOne 仍允许 items=[]。"""
        await hass.services.async_call(
            DOMAIN,
            "modify_ai",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "id": "AI1",
                "name": "New",
                "config": {},
                "ext_loc": " { } ",
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "ModifyAI",
            {"id": "AI1", "name": "New"},
        )

        await hass.services.async_call(
            DOMAIN,
            "modify_favorite",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "fav_id": "ugrp7",
                "index": 0,
                "items": [],
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "FavSetOne",
            {"favId": "ugrp7", "index": 0, "items": "[]"},
        )

    async def test_send_ir_codes_cross_channel_compact_json_and_tcp_blocked(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """send_ir_codes：自动补 type=1、紧凑 JSON 下发云端/本地，8888 连断均拒绝。"""
        expected_keys = '[{"param":{"data":"018B4F","type":1}}]'

        # 本地 Web
        await hass.services.async_call(
            DOMAIN,
            "send_ir_codes",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "2718",
                "keys": [{"data": "018B4F"}],
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "SendCodes",
            {"me": "2718", "keys": expected_keys},
        )

        # 云端
        cloud_client = LifeSmartOpenAPIClient(
            hass, "cn2", "app", "apptok", "usertok", "uid"
        )
        cloud_client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "ok"}
        )
        cloud_entry = _attach_entry(hass, 1, cloud_client)
        await hass.services.async_call(
            DOMAIN,
            "send_ir_codes",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                DEVICE_ID_KEY: "2718",
                "keys": [{"data": "018B4F"}],
            },
            blocking=True,
        )
        sent_cloud = cloud_client._post_and_parse.await_args.args[1]
        assert sent_cloud["method"] == "SendCodes"
        assert sent_cloud["params"] == {
            "agt": "AGT1",
            "me": "2718",
            "keys": expected_keys,
        }

        # 8888 未连接与已连接均抛 capability_unsupported("send_ir_code")
        for idx, connected in ((2, False), (3, True)):
            tcp_client = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
            if connected:
                tcp_client.writer = MagicMock()
                tcp_client.writer.is_closing.return_value = False
                tcp_client._factory = MagicMock()
            tcp_entry = _attach_entry(hass, idx, tcp_client)
            with pytest.raises(HomeAssistantError) as exc_info:
                await hass.services.async_call(
                    DOMAIN,
                    "send_ir_codes",
                    {
                        ATTR_CONFIG_ENTRY_ID: tcp_entry.entry_id,
                        HUB_ID_KEY: "AGT1",
                        DEVICE_ID_KEY: "2718",
                        "keys": [{"data": "018B4F"}],
                    },
                    blocking=True,
                )
            _assert_translated(
                exc_info.value,
                "capability_unsupported",
                {"capability": "send_ir_code"},
            )
            if connected:
                tcp_client.writer.write.assert_not_called()

    async def test_send_multi_ir_keys_cloud_requires_brand_tcp_unsupported_first(
        self, hass: HomeAssistant, setup_services
    ):
        """send_multi_ir_keys：云端缺 brand 报 ServiceValidationError，8888 先报不支持。"""
        no_brand_call = {
            HUB_ID_KEY: "AGT1",
            DEVICE_ID_KEY: "2735",
            "keys": [{"category": "tv", "ai": "AI_IR_1", "keys": ["POWER"]}],
        }
        cloud_client = LifeSmartOpenAPIClient(
            hass, "cn2", "app", "apptok", "usertok", "uid"
        )
        cloud_client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "ok"}
        )
        cloud_entry = _attach_entry(hass, 4, cloud_client)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "send_multi_ir_keys",
                {ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id, **no_brand_call},
                blocking=True,
            )
        cloud_client._post_and_parse.assert_not_awaited()

        tcp_client = LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        tcp_entry = _attach_entry(hass, 5, tcp_client)
        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "send_multi_ir_keys",
                {ATTR_CONFIG_ENTRY_ID: tcp_entry.entry_id, **no_brand_call},
                blocking=True,
            )
        _assert_translated(
            exc_info.value,
            "capability_unsupported",
            {"capability": "send_remotes_keys"},
        )

    async def test_add_smart_device_blank_creds_on_cloud_and_empty_pwd_on_local(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """add_smart_device：云端双空凭据放行，非空 user 拒绝；本地支持非空 user+空密码。"""
        cloud_client = LifeSmartOpenAPIClient(
            hass, "cn2", "app", "apptok", "usertok", "uid"
        )
        cloud_client._post_and_parse = AsyncMock(
            return_value={"code": 0, "message": "2d3a"}
        )
        cloud_entry = _attach_entry(hass, 6, cloud_client)

        resp = await hass.services.async_call(
            DOMAIN,
            "add_smart_device",
            {
                ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                HUB_ID_KEY: "AGT1",
                "lsid": "L1",
                "ip": "192.168.1.5",
                "name": "Spot",
                "user": "",
                "pwd": "   ",
            },
            blocking=True,
            return_response=True,
        )
        assert resp == {"me": "2d3a"}
        sent_cloud = cloud_client._post_and_parse.await_args.args[1]
        assert sent_cloud["method"] == "EpAddSmart"
        assert "user" not in sent_cloud["params"]
        assert "pwd" not in sent_cloud["params"]

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "add_smart_device",
                {
                    ATTR_CONFIG_ENTRY_ID: cloud_entry.entry_id,
                    HUB_ID_KEY: "AGT1",
                    "lsid": "L1",
                    "ip": "192.168.1.5",
                    "name": "Spot",
                    "user": "admin",
                    "pwd": "",
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value, "capability_unsupported", {"capability": "add_smart"}
        )

        local_client._request.return_value = "2d3b"
        local_resp = await hass.services.async_call(
            DOMAIN,
            "add_smart_device",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "lsid": "L1",
                "ip": "192.168.1.5",
                "name": "Spot",
                "user": "admin",
                "pwd": "",
            },
            blocking=True,
            return_response=True,
        )
        assert local_resp == {"me": "2d3b"}
        assert local_client._request.await_args.args == (
            "EpAddSmart",
            {
                "lsid": "L1",
                "ip": "192.168.1.5",
                "name": "Spot",
                "user": "admin",
                "pwd": "",
            },
        )


# --- Local Web DEFED / Keypad / RF4CE / DoorLock ---

LOCAL_WEB_F2D2_RESPONSE_MODES = {
    "get_security_area": SupportsResponse.ONLY,
    "create_security_sub_area": SupportsResponse.NONE,
    "modify_security_area": SupportsResponse.NONE,
    "delete_security_sub_area": SupportsResponse.NONE,
    "set_device_attrs": SupportsResponse.NONE,
    "query_keypad_users": SupportsResponse.ONLY,
    "operate_keypad_user": SupportsResponse.OPTIONAL,
    "rf4ce_shutter_command": SupportsResponse.NONE,
    "rf4ce_cancel_command": SupportsResponse.NONE,
    "get_door_lock_users": SupportsResponse.ONLY,
    "unlock_door": SupportsResponse.NONE,
    "set_door_lock_temp_password": SupportsResponse.OPTIONAL,
    "control_door_lock_v3": SupportsResponse.OPTIONAL,
    "control_door_lock_swifte": SupportsResponse.OPTIONAL,
}


class TestF2d2SecurityAndLockServices:
    """F2d-2 本地 Web DEFED、Keypad、RF4CE 与本地门锁服务路由、白名单与脱敏契约。"""

    _GW = "LOCAL_GW"
    _PUBLIC_GW = "LOCAL_GW_web"

    @pytest.fixture
    def local_client(self, hass: HomeAssistant):
        client = LifeSmartLocalWebClient(
            hass, "192.0.2.2", 8008, "admin", "local-secret-password"
        )
        client._gateways = {self._GW}
        client._request = AsyncMock(return_value="success")
        return client

    @pytest.fixture
    def local_entry(self, hass: HomeAssistant, setup_services, local_client):
        return _attach_local_web_entry(hass, 0, local_client)

    async def test_f2d2_services_registered_with_expected_response_modes(
        self, hass: HomeAssistant, setup_services
    ):
        """全部 14 项 F2d-2 新增服务均已注册且 SupportsResponse 模式符合契约。"""
        for svc, expected in LOCAL_WEB_F2D2_RESPONSE_MODES.items():
            assert hass.services.has_service(DOMAIN, svc), svc
            assert hass.services.supports_response(DOMAIN, svc) is expected, svc

    @pytest.mark.parametrize(
        ("svc", "data", "server_msg", "expected_resp", "expected_method"),
        [
            (
                "get_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "sub",
                    "area_id": "area1",
                    "detailed": "1",
                },
                {
                    "agt": "LOCAL_GW",
                    "id": "area1",
                    "ty": "sub",
                    "mode": "arm",
                    "name": "Entrance",
                    "list": [{"me": "84d2"}],
                },
                {
                    "agt": "LOCAL_GW_web",
                    "id": "area1",
                    "ty": "sub",
                    "mode": "arm",
                    "name": "Entrance",
                    "list": [{"me": "84d2"}],
                },
                "DfGetArea",
            ),
            (
                "query_keypad_users",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "page": 1,
                    "page_size": 10,
                    "column_mode": "0",
                    "where_cond": {"st": 2, "ty": "key"},
                    "sort_column": "id",
                    "sort_descending": "0",
                },
                {
                    "items": [{"id": 1, "ty": "key", "tk": "123456", "st": 2}],
                    "total": 1,
                },
                {
                    "items": [{"id": 1, "ty": "key", "tk": "123456", "st": 2}],
                    "total": 1,
                },
                "DfKeypadQueryUsers",
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Add",
                    "actargs": {"id": 10, "ty": "key", "tk": "654310"},
                },
                10,
                {"result": 10},
                "DfKeypadOperUser",
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Delete",
                    "actargs": {"ids": [10], "tks": ["654370"]},
                },
                [10, 70],
                {"result": [10, 70]},
                "DfKeypadOperUser",
            ),
            (
                "get_door_lock_users",
                {HUB_ID_KEY: "LOCAL_GW_web", DEVICE_ID_KEY: "2d77"},
                [{"ty": "F", "sn": "1", "name": "爸爸"}],
                {"users": [{"ty": "F", "sn": "1", "name": "爸爸"}]},
                "GetDoorLockUsers",
            ),
            (
                "set_door_lock_temp_password",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2d77",
                    "args": {
                        "oper": "create",
                        "name": "TempUser",
                        "pw": "222222",
                        "cnt": 1,
                    },
                },
                "1",
                {"result": "1"},
                "SetDoorLockTempPwUser",
            ),
            (
                "control_door_lock_v3",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "a072",
                    "act": "Info",
                },
                {"passwordAdminN": 0, "fingerAdminN": 2, "passwordN": 6},
                {"passwordAdminN": 0, "fingerAdminN": 2, "passwordN": 6},
                "CtlDoorLockV3",
            ),
            (
                "control_door_lock_v3",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "a072",
                    "act": "AddUser",
                    "actargs": {"userid": 4128, "userpwd": "123456"},
                },
                "success",
                {"result": "success"},
                "CtlDoorLockV3",
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "GetUser",
                    "actargs": {"userid": 10},
                },
                {"password": "SWIFTE_SECRET_9012", "authMode": 1, "id": 10},
                {"password": "SWIFTE_SECRET_9012", "authMode": 1, "id": 10},
                "CtlDoorLockSwifte",
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "Oper",
                    "actargs": {"operType": "Open"},
                },
                "success",
                {"result": "success"},
                "CtlDoorLockSwifte",
            ),
        ],
    )
    async def test_f2d2_response_services_end_to_end_and_no_secret_in_logs(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        caplog,
        svc,
        data,
        server_msg,
        expected_resp,
        expected_method,
    ):
        """带返回载荷的 F2d-2 服务路由正确，敏感密码仅经响应返回而不进日志。"""
        caplog.clear()
        local_client._request.return_value = server_msg
        resp = await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
            return_response=True,
        )
        assert resp == expected_resp
        assert local_client._request.await_args.args[0] == expected_method
        for secret in ("123456", "654310", "654370", "222222", "SWIFTE_SECRET_9012"):
            assert secret not in caplog.text

    @pytest.mark.parametrize(
        ("svc", "data", "expected_method", "expected_params"),
        [
            (
                "create_security_sub_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_id": "area4",
                    "name": "AREA4",
                    "devices": [{"me": "5401"}, {"me": "5403"}],
                },
                "DfCreateSubArea",
                {
                    "id": "area4",
                    "name": "AREA4",
                    "list": '[{"me":"5401"},{"me":"5403"}]',
                },
            ),
            (
                "modify_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "main",
                    "area_id": "main",
                    "devices": [{"me": "5401", "idx": "A"}],
                },
                "DfModifyArea",
                {
                    "ty": "main",
                    "id": "main",
                    "list": '[{"me":"5401","idx":"A"}]',
                },
            ),
            (
                "delete_security_sub_area",
                {HUB_ID_KEY: "LOCAL_GW_web", "area_id": "area4"},
                "DfDeleteSubArea",
                {"id": "area4"},
            ),
            (
                "set_device_attrs",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "attrs": {"P_tHT": 240, "P_tHC": "NULL"},
                },
                "EpSetAttrs",
                {"me": "2711", "attrs": '{"P_tHT":240,"P_tHC":"NULL"}'},
            ),
            (
                "rf4ce_shutter_command",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "6e04",
                    "command": "favorite1",
                },
                "RF4CECtl",
                {
                    "act": "ShutterCmd",
                    "actargs": '{"me":"6e04","command":"favorite1"}',
                },
            ),
            (
                "rf4ce_cancel_command",
                {HUB_ID_KEY: "LOCAL_GW_web"},
                "RF4CECtl",
                {"act": "CancelCommand"},
            ),
            (
                "unlock_door",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2d77",
                    "tag": "m",
                },
                "UnlockDoor",
                {"me": "2d77", "tag": "m"},
            ),
        ],
    )
    async def test_f2d2_command_services_end_to_end(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        svc,
        data,
        expected_method,
        expected_params,
    ):
        """纯写类 F2d-2 服务经本地 Web 客户端发出精确 method 与 params。"""
        await hass.services.async_call(
            DOMAIN,
            svc,
            {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            expected_method,
            expected_params,
        )

    async def test_f2d2_only_response_services_require_return_response(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """SupportsResponse.ONLY 查询服务不带 return_response 被拒。"""
        for svc, data in (
            (
                "get_security_area",
                {
                    HUB_ID_KEY: self._PUBLIC_GW,
                    "area_type": "main",
                    "area_id": "main",
                },
            ),
            ("query_keypad_users", {HUB_ID_KEY: self._PUBLIC_GW}),
            (
                "get_door_lock_users",
                {HUB_ID_KEY: self._PUBLIC_GW, DEVICE_ID_KEY: "2d77"},
            ),
        ):
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN,
                    svc,
                    {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **data},
                    blocking=True,
                    return_response=False,
                )
        local_client._request.assert_not_awaited()

    async def test_f2d2_modify_security_area_omits_blank_fields(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """modify_security_area 忽略空白 devices/name，不误清空网关原有防区配置。"""
        await hass.services.async_call(
            DOMAIN,
            "modify_security_area",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "area_type": "sub",
                "area_id": "area1",
                "name": "Hallway",
                "devices": "   ",
            },
            blocking=True,
        )
        assert local_client._request.await_args.args == (
            "DfModifyArea",
            {"ty": "sub", "id": "area1", "name": "Hallway"},
        )

    @pytest.mark.parametrize("client_kind", ["cloud", "tcp"])
    async def test_f2d2_cloud_and_tcp_entries_raise_capability_unsupported(
        self, hass: HomeAssistant, setup_services, client_kind
    ):
        """云端与 8888 条目调用 F2d-2 服务抛出 capability_unsupported。"""
        client = (
            LifeSmartOpenAPIClient(hass, "cn2", "app", "apptok", "usertok", "uid")
            if client_kind == "cloud"
            else LifeSmartTCPClient("192.0.2.1", 8888, "admin", "admin")
        )
        entry = _attach_entry(hass, 0, client)

        with pytest.raises(HomeAssistantError) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                "query_keypad_users",
                {ATTR_CONFIG_ENTRY_ID: entry.entry_id, HUB_ID_KEY: "AGT1"},
                blocking=True,
                return_response=True,
            )
        _assert_translated(
            exc_info.value,
            "capability_unsupported",
            {"capability": "query_keypad_users"},
        )

    async def test_f2d2_foreign_gateway_and_error_mapping(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """跨网关拦截、10005 触发 reauth、10009 映射 api_error 且不触发 reauth。"""
        with pytest.raises(HomeAssistantError) as foreign_exc:
            await hass.services.async_call(
                DOMAIN,
                "unlock_door",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: "OTHER_GW_web",
                    DEVICE_ID_KEY: "2d77",
                },
                blocking=True,
            )
        _assert_translated(
            foreign_exc.value, "foreign_hub_device", {"agt": "OTHER_GW_web"}
        )
        local_client._request.assert_not_awaited()

        local_client._request.side_effect = LifeSmartAPIError("failed 10009", 10009)
        with pytest.raises(HomeAssistantError) as api_exc:
            await hass.services.async_call(
                DOMAIN,
                "rf4ce_cancel_command",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                },
                blocking=True,
            )
        _assert_translated(api_exc.value, "api_error", {"error": "failed 10009"})
        await hass.async_block_till_done()
        assert _reauth_flows(hass, local_entry) == []

        local_client._request.side_effect = LifeSmartAuthError("rejected 10005", 10005)
        with pytest.raises(HomeAssistantError) as auth_exc:
            await hass.services.async_call(
                DOMAIN,
                "get_door_lock_users",
                {
                    ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                    HUB_ID_KEY: self._PUBLIC_GW,
                    DEVICE_ID_KEY: "2d77",
                },
                blocking=True,
                return_response=True,
            )
        _assert_translated(auth_exc.value, "auth_error", {"error": "rejected 10005"})
        await hass.async_block_till_done()
        assert len(_reauth_flows(hass, local_entry)) == 1

    @pytest.mark.parametrize(
        ("svc", "bad_data", "expect_redacted_secret"),
        [
            (
                "modify_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "sub",
                    "area_id": "area1",
                    "name": "   ",
                },
                False,
            ),
            (
                "modify_security_area",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "area_type": "sub",
                    "area_id": "area1",
                    "devices": {},
                },
                False,
            ),
            (
                "set_device_attrs",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2711",
                    "attrs": {},
                },
                False,
            ),
            (
                "query_keypad_users",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "where_cond": '{"tk": "SECRET_PIN_XYZ"',
                },
                True,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Add",
                    "actargs": {"ty": "invalid", "tk": "SECRET_PIN_XYZ"},
                },
                True,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Delete",
                    "actargs": {"tks": [12345]},
                },
                True,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Modify",
                    "actargs": {"id": 10},
                },
                False,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Modify",
                    "actargs": {"id": 10, "st": None, "kp": None},
                },
                False,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Modify",
                    "actargs": {"id": 10, "kp": "   "},
                },
                False,
            ),
            (
                "operate_keypad_user",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    "act": "Add",
                    "actargs": {"ty": "key", "tk": "SECRET_PIN_XYZ", "pl": "   "},
                },
                True,
            ),
            (
                "rf4ce_shutter_command",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "6e04",
                    "command": "factoryInspec",
                },
                False,
            ),
            (
                "rf4ce_shutter_command",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "6e04",
                    "command": "learnDataReset",
                },
                False,
            ),
            (
                "set_door_lock_temp_password",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "2d77",
                    "args": {
                        "oper": "create",
                        "name": "Temp",
                        "pw": "SECRET_PIN_XYZ",
                    },
                },
                True,
            ),
            (
                "control_door_lock_v3",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "a072",
                    "act": "AddUser",
                    "actargs": {"userid": 4128, "userpwd": "SECRET_PIN_XYZ"},
                },
                True,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "SwifteOta",
                    "actargs": {"tag": "IO_INNER", "ver": "0.3.3.93"},
                },
                False,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "AddUser",
                    "actargs": {"userid": 10, "userpwdRaw": ["SECRET_PIN_XYZ"]},
                },
                True,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "SetMode",
                    "actargs": {},
                },
                False,
            ),
            (
                "control_door_lock_swifte",
                {
                    HUB_ID_KEY: "LOCAL_GW_web",
                    DEVICE_ID_KEY: "8cb0",
                    "act": "SetMode",
                    "actargs": {"volume": None},
                },
                False,
            ),
        ],
    )
    async def test_f2d2_schema_rejects_invalid_and_forbidden_without_secret_echo(
        self,
        hass: HomeAssistant,
        local_entry,
        local_client,
        svc,
        bad_data,
        expect_redacted_secret,
    ):
        """非法入参与 §7.2 禁用指令被 schema 拦下，敏感字段报错链零明文且无底层 __cause__。"""
        with pytest.raises(vol.Invalid) as exc_info:
            await hass.services.async_call(
                DOMAIN,
                svc,
                {ATTR_CONFIG_ENTRY_ID: local_entry.entry_id, **bad_data},
                blocking=True,
                return_response=LOCAL_WEB_F2D2_RESPONSE_MODES[svc]
                is SupportsResponse.ONLY,
            )
        if expect_redacted_secret:
            _assert_no_secret_in_invalid_chain(
                exc_info.value, "SECRET_PIN_XYZ"
            )
        local_client._request.assert_not_awaited()

    async def test_f2d2_services_strip_explicit_none_optional_subkeys(
        self, hass: HomeAssistant, local_entry, local_client
    ):
        """键盘与门锁服务剔除显式 None 可选子键，不下发 null 字段。"""
        local_client._request.return_value = 10
        await hass.services.async_call(
            DOMAIN,
            "operate_keypad_user",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "act": "Modify",
                "actargs": {"id": 10, "kp": "", "pl": None, "mn": None},
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "DfKeypadOperUser",
            {"act": "Modify", "actargs": '{"id":10,"kp":""}'},
        )

        local_client._request.return_value = [10]
        await hass.services.async_call(
            DOMAIN,
            "operate_keypad_user",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                "act": "Delete",
                "actargs": {"ids": [10], "tks": None},
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "DfKeypadOperUser",
            {"act": "Delete", "actargs": '{"ids":[10]}'},
        )

        local_client._request.return_value = "1"
        await hass.services.async_call(
            DOMAIN,
            "set_door_lock_temp_password",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "2d77",
                "args": {
                    "oper": "create",
                    "name": "TempUser",
                    "pw": "222222",
                    "cnt": None,
                    "sts": None,
                    "ets": None,
                },
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "SetDoorLockTempPwUser",
            {
                "me": "2d77",
                "args": '{"oper":"create","name":"TempUser","pw":"222222"}',
            },
        )

        local_client._request.return_value = {"users": []}
        await hass.services.async_call(
            DOMAIN,
            "control_door_lock_v3",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "a072",
                "act": "GetUsers",
                "actargs": {"fromAID": 0, "maxcnt": None},
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "CtlDoorLockV3",
            {"me": "a072", "act": "GetUsers", "actargs": '{"fromAID":0}'},
        )

        local_client._request.return_value = "success"
        await hass.services.async_call(
            DOMAIN,
            "control_door_lock_swifte",
            {
                ATTR_CONFIG_ENTRY_ID: local_entry.entry_id,
                HUB_ID_KEY: self._PUBLIC_GW,
                DEVICE_ID_KEY: "8cb0",
                "act": "AddUser",
                "actargs": {
                    "userid": 10,
                    "userpwdRaw": [17, 34, 51, 68],
                    "userpwd": None,
                    "userTimeLimitRaw": None,
                    "update": None,
                },
            },
            blocking=True,
            return_response=True,
        )
        assert local_client._request.await_args.args == (
            "CtlDoorLockSwifte",
            {
                "me": "8cb0",
                "act": "AddUser",
                "actargs": '{"userid":10,"userpwdRaw":[17,34,51,68]}',
            },
        )
