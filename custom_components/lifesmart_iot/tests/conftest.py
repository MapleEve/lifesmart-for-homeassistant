"""
共享的 pytest fixtures，用于 LifeSmart 集成测试。 @MapleEve

此文件是整个测试框架的基石，提供跨目录（unit / platforms / integration）共享的
核心模拟客户端、配置项、安全防护（禁用 socket / 线程泄漏）及通用平台装载辅助函数。
仅用于 platforms/ 的设备夹具与平台装载夹具已下沉至 tests/platforms/conftest.py。
"""

from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    DOMAIN,
)
from .utils.constants import (
    REGION_IDENTIFIERS,
    TEST_CONFIG_ENTRY,
    TEST_EXCLUSION_CONFIG,
)
from .utils.helpers import create_mock_hub, patched_hub_setup


@pytest.fixture(scope="session", autouse=True)
def prevent_socket_access():
    """
    一个全局的、自动执行的 Fixture，用于在整个测试会话期间
    阻止任何意外的网络 socket 连接。

    这是通过 aiohttp 的 `TraceConfig` 实现的，它会在 DNS 解析开始前
    就引发一个运行时错误，从而有效地阻止了 aiodns 定时器的创建，
    这是导致 "Lingering timer" 错误的主要原因。

    注意：这个fixture是GH CI必需的，不能删除。
    """

    async def _on_dns_resolvehost_start(session, trace_config_ctx, params):
        raise RuntimeError(
            f"Socket access is disabled for tests. Tried to resolve {params.host}"
        )

    trace_config = aiohttp.TraceConfig()

    # 使用 aiohttp 提示的正确属性名 on_dns_resolvehost_start
    trace_config.on_dns_resolvehost_start.append(_on_dns_resolvehost_start)

    # 通过 patch aiohttp.ClientSession，强制所有新创建的会话都使用我们
    # 配置好的 trace_config，从而阻止 DNS 解析。
    original_client_session = aiohttp.ClientSession

    def patched_client_session(*args, **kwargs):
        existing_trace_configs = kwargs.get("trace_configs") or []
        return original_client_session(
            *args, **kwargs, trace_configs=[*existing_trace_configs, trace_config]
        )

    with patch("aiohttp.ClientSession", new=patched_client_session):
        yield


@pytest.fixture(autouse=True)
def expected_lingering_timers() -> bool:
    """
    严格执行测试清理检查。

    no-degrade 测试语义下，lingering timer 检查始终严格执行；
    出现残留定时器时应暴露真实清理问题，而不是静默允许残留。
    """
    return False


@pytest.fixture(name="mock_config_data")
def mock_config_data_fixture():
    """
    提供标准的模拟配置数据。

    这个 Fixture 封装了一套标准的云端模式配置信息，用于在测试中创建
    `MockConfigEntry`。这确保了所有测试都使用一致的凭据，简化了测试的编写。
    """
    from .utils.typed_factories import create_mock_config_data

    return create_mock_config_data()


@pytest.fixture
def mock_sensor_devices_only():
    """
    创建仅包含数值传感器设备的模拟数据列表。
    使用create_gen2_devices来测试传感器分类功能。
    """
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_SC_THL", "SL_SC_THL", "SL_SC_THL"])


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """
    自动为所有测试启用自定义组件集成。

    这是一个 `autouse` fixture，它会自动应用到所有测试中，确保
    `pytest-homeassistant-custom-component` 的功能被激活。
    """
    yield


@pytest.fixture
def mock_client_class(mock_sensor_devices_only):
    """
    一个高级 fixture，它 patch LifeSmartOAPIClient 类并返回这个类的 Mock。

    这允许测试根据需要控制 `LifeSmartOAPIClient()` 的返回值，对于测试重载
    (reload) 行为至关重要。通过 patch 类本身，我们可以确保每次调用
    `hass.config_entries.async_reload` 时，后续的 `LifeSmartOAPIClient()`
    调用都会返回一个我们可以控制的新实例。
    """
    with patch(
        "custom_components.lifesmart_iot.core.hub.LifeSmartOpenAPIClient",
        autospec=True,
    ) as mock_class:
        # 配置默认的实例行为
        instance = mock_class.return_value
        instance.async_get_all_devices.return_value = mock_sensor_devices_only
        instance.login_async.return_value = {
            "usertoken": "mock_new_usertoken",
            "userid": "mock_userid",
            "region": REGION_IDENTIFIERS["china_region"],
        }
        instance.async_refresh_token.return_value = {
            "usertoken": "mock_refreshed_usertoken",
            "expiredtime": 9999999999,
        }

        # 为底层 Gen2-native 控制方法预设异步 mock，以捕获调用
        instance.set_single_ep_async = AsyncMock(return_value=0)
        instance.set_multi_eps_async = AsyncMock(return_value=0)
        instance.open_cover_async = AsyncMock(return_value=0)
        instance.close_cover_async = AsyncMock(return_value=0)
        instance.stop_cover_async = AsyncMock(return_value=0)
        instance.set_cover_position_async = AsyncMock(return_value=0)
        instance.async_set_climate_hvac_mode = AsyncMock(return_value=0)
        instance.async_set_climate_fan_mode = AsyncMock(return_value=0)
        instance.async_set_climate_temperature = AsyncMock(return_value=0)
        instance.get_wss_url.return_value = "wss://example.com/ws"
        instance.ws_connect = AsyncMock()
        instance.ws_disconnect = AsyncMock()

        # 为灯光测试中使用的底层命令方法提供 mock
        instance.async_send_single_command = AsyncMock(return_value=0)
        instance.async_send_multi_command = AsyncMock(return_value=0)

        # 云端 entry 会转发 scene 平台并拉取场景列表，默认返回空列表
        instance.async_get_scene_list = AsyncMock(return_value=[])
        # 有红外发射器的 entry 会拉取遥控器列表，默认返回空字典
        instance.async_get_ir_remote_list = AsyncMock(return_value={})

        yield mock_class


@pytest.fixture
def mock_client(mock_client_class):
    """
    提供一个默认的模拟 LifeSmartOAPIClient 实例。

    这个 fixture 依赖于 `mock_client_class`，为不需要控制重载行为的
    标准测试提供向后兼容性。它只是简单地返回 `mock_client_class`
    所创建的那个模拟实例。
    """
    return mock_client_class.return_value


@pytest.fixture
def mock_config_entry(mock_config_data) -> MockConfigEntry:
    """
    提供一个模拟的 ConfigEntry 实例。

    这个 Fixture 使用 `mock_config_data` 来创建一个标准的、可用于测试的
    `MockConfigEntry` 对象，并预设了排除选项，用于测试相关的逻辑。
    """
    return MockConfigEntry(
        domain=DOMAIN,
        data=mock_config_data,
        entry_id=TEST_CONFIG_ENTRY["mock_entry_id"],
        title=TEST_CONFIG_ENTRY["mock_title"],
        options={
            CONF_EXCLUDE_ITEMS: TEST_EXCLUSION_CONFIG["excluded_device"],
            CONF_EXCLUDE_AGTS: TEST_EXCLUSION_CONFIG["excluded_hub"],
        },
    )


@pytest.fixture
def mock_hub_class():
    """
    一个高级 fixture，它 patch LifeSmartHub 类并返回这个类的 Mock。

    这允许我们验证其方法（如 `async_setup`, `async_unload`）是否在集成的生命周期中
    （设置、卸载、重载）被正确调用。
    """
    with patch("custom_components.lifesmart_iot.LifeSmartHub", autospec=True) as mock_class:
        mock_class.return_value = create_mock_hub([], MagicMock())
        yield mock_class


@pytest.fixture(autouse=True)
def auto_prevent_thread_creation(request):
    """
    精准的autouse fixture：只防止线程/定时器创建，不影响业务逻辑。

    设计原则：
    1. 只mock会产生线程残留的基础设施组件
    2. 完全保留业务逻辑，允许测试验证真实的成功/失败场景
    3. 从根源解决线程残留问题，而不是"允许残留"
    4. 对于Hub单元测试，提供更精细的控制

    被mock的组件：
    - async_track_time_interval: Hub中用于令牌刷新的定时任务
    - LifeSmartStateManager: WebSocket连接管理器，会创建异步任务

    不被mock的组件：
    - Hub的所有业务方法 (async_setup, get_devices等)
    - 客户端的所有API调用
    - 配置和数据处理逻辑

    特殊处理：
    - test_hub.py 中的测试需要验证真实的定时器和状态管理器创建
    - 但prevent_socket_access已经阻止了网络访问，所以只需要跳过线程mock
    """
    # 检查是否在test_hub.py中运行
    if "test_hub.py" in request.fspath.basename:
        # test_hub.py需要测试真实的Hub逻辑，包括定时器和状态管理器的创建
        # prevent_socket_access fixture已经处理了网络访问阻止
        # 所以这里只需要让测试正常运行，不添加额外的mock
        yield
    else:
        # 其他测试文件使用完整的线程防护
        with (
            patch(
                # 防止创建真实的定时器任务（线程残留的根源）
                "custom_components.lifesmart_iot.core.hub.async_track_time_interval",
                return_value=MagicMock(),
            ),
            patch(
                # 防止创建真实的WebSocket状态管理器（异步任务残留的根源）
                "custom_components.lifesmart_iot.core.hub.LifeSmartStateManager",
                return_value=AsyncMock(),
            ),
        ):
            yield


@pytest.fixture
def mock_hub_for_testing():
    """
    显式fixture：为需要完全控制Hub行为的测试提供mock。

    使用场景：
    - 测试集成的设置/卸载流程
    - 需要验证Hub方法调用的测试
    - 需要模拟特定设备列表的测试

    与auto_prevent_thread_creation的区别：
    - 这个fixture mock业务逻辑，那个只mock基础设施
    - 这个是显式使用，那个是自动应用
    """
    with (
        patched_hub_setup() as (mock_hub_setup, mock_get_devices, mock_get_client),
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_unload",
            return_value=True,
        ) as mock_hub_unload,
    ):
        yield mock_hub_setup, mock_get_devices, mock_get_client, mock_hub_unload


async def _setup_integration_platform_generic(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    devices_list: list,
    platform_name: str,
):
    """
    通用的平台专用集成设置函数。

    这个函数封装了所有setup_integration_*_only fixtures的共同逻辑，
    消除95%的代码重复，提高维护效率。

    Args:
        hass: HomeAssistant实例
        mock_config_entry: 模拟配置条目
        mock_client: 模拟客户端
        mock_hub_class: 模拟Hub类
        devices_list: 平台特定的设备列表
        platform_name: 平台名称(用于调试)

    Yields:
        ConfigEntry: 配置好的集成条目
    """
    mock_config_entry.add_to_hass(hass)

    # 使用工厂函数创建mock hub实例
    hub_instance = create_mock_hub(devices_list, mock_client)

    # Configure mock_hub_class to return our hub_instance
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    mock_hub_class.assert_called_once()
    hub_instance.async_setup.assert_called_once()

    yield mock_config_entry

    # 清理
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


@pytest.fixture
def local_protocol_frames():
    """提供已脱敏的本地协议真实帧（登录回包、get-config 请求与回包、推送等）及 AGT 占位。"""
    from .utils.local_protocol_frames import LOCAL_PROTOCOL_FRAMES

    return LOCAL_PROTOCOL_FRAMES


_BANNER_SHOWN = False


def _show_banner_once():
    """确保banner只显示一次的内部函数"""
    global _BANNER_SHOWN
    if _BANNER_SHOWN:
        return

    _BANNER_SHOWN = True

    try:
        from .pytest_maple_banner import pytest_sessionstart as banner_sessionstart

        banner_sessionstart(None)
    except Exception:
        # 如果banner导入失败，使用简单的版本显示
        try:
            import homeassistant.const as ha_const
            import aiohttp

            ha_version = getattr(ha_const, "__version__", "Unknown")
            aiohttp_version = getattr(aiohttp, "__version__", "Unknown")
            print(f"🏠 Home Assistant: {ha_version} | 🌐 aiohttp: {aiohttp_version}")
        except ImportError as import_err:
            print(f"⚠️  Could not determine Home Assistant version: {import_err}")
        print()


def pytest_sessionstart(session):
    """pytest会话开始时显示banner"""
    _show_banner_once()


@pytest.fixture(autouse=True)
def reset_global_singletons():
    """
    在每次测试后自动重置核心组件的全局单例。

    这是确保 Phase 2 DeviceResolver 测试隔离性的关键步骤，
    防止状态从一个测试泄漏到另一个测试中。
    """
    yield  # 运行测试

    # 在测试结束后执行清理。Gen2 production exposes only the package static resolver.
    try:
        import custom_components.lifesmart_iot.core.resolver as resolver_module

        resolver_module._global_device_resolver = None
    except ImportError:
        # 如果模块还未导入，跳过清理
        pass
