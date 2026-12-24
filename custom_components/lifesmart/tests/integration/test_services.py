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
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart.core.const import (
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import generate_unique_id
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

SERVICES = ("send_ir_keys", "send_ackeys", "trigger_scene", "press_switch")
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
