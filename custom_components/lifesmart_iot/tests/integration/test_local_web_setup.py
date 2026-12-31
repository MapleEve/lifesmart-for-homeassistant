"""本地 Web 条目的添加、重新登录、遥控器选择，以及相关的 hub 与客户端行为。

页码出处：主文档《智慧中心本地 web 服务接口》；超级碗分册另行注明。标识与设备为合成值。
"""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_TYPE,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import selector
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.config_flow import LifeSmartOptionsFlowHandler
from custom_components.lifesmart_iot.core.client.local_web_client import (
    LifeSmartLocalWebClient,
)
from custom_components.lifesmart_iot.core.const import CONF_EXCLUDE_AGTS, DOMAIN
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from custom_components.lifesmart_iot.core.local_web_discovery import DiscoveredGateway

from .test_local_web import (
    AUTH_OK,
    GATEWAY,
    PASSWORD,
    WEB_CLIENT,
    WEB_GATEWAY,
    FakeHub,
    _frame,
    _plug,
)

_real_sleep = asyncio.sleep

USER_INPUT = {
    CONF_HOST: "192.0.2.1",
    CONF_PORT: 8008,
    CONF_USERNAME: "admin",
    CONF_PASSWORD: PASSWORD,
}
ENTRY_DATA = {**USER_INPUT, CONF_TYPE: "local_web"}
SPOT = {**_plug(), "me": "2718", "devtype": "SL_SPOT", "name": "Spot", "data": {}}
# GetRemoteList 的应答（超级碗分册 p3-4）
REMOTES = {"AI_IR_1": {"category": "tv", "brand": "tcl", "name": "TCL Remote"}}


@pytest.fixture
async def fake(hass: HomeAssistant):
    """替换 HTTP 会话与建连；用例结束时卸载本域条目。"""

    async def short_sleep(delay, result=None):
        return await _real_sleep(min(delay, 0.01), result)

    hub = FakeHub()
    with (
        patch(f"{WEB_CLIENT}.async_get_clientsession", return_value=hub),
        patch("asyncio.open_connection", new=hub.open),
        patch(f"{WEB_CLIENT}.asyncio.sleep", side_effect=short_sleep),
    ):
        yield hub
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.fixture
def discovered():
    """搜索结果；默认搜不到。"""
    with patch(
        "custom_components.lifesmart_iot.config_flow.async_discover_gateways",
        return_value=[],
    ) as search:
        yield search


async def _open_form(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TYPE: "local_web"}
    )


async def _submit(hass: HomeAssistant, result: dict, user_input: dict) -> dict:
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done()
    return result


def _field(result: dict, name: str):
    return next(v for k, v in result["data_schema"].schema.items() if k == name)


class TestAddGateway:
    async def test_manual_form_creates_entry(
        self, hass: HomeAssistant, fake, discovered, caplog
    ):
        result = await _open_form(hass)
        assert result["step_id"] == "local_web"
        assert _field(result, CONF_HOST) is str

        result = await _submit(hass, result, USER_INPUT)

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"] == {**ENTRY_DATA, "gateways": [WEB_GATEWAY]}
        assert result["result"].unique_id == f"local_web_{WEB_GATEWAY}"
        assert PASSWORD not in result["title"]
        assert PASSWORD not in caplog.text

    async def test_discovered_gateways_are_offered(
        self, hass: HomeAssistant, fake, discovered
    ):
        discovered.return_value = [
            DiscoveredGateway("192.0.2.1", "HUB", "SN01", "Home")
        ]
        result = await _open_form(hass)

        field = _field(result, CONF_HOST)
        assert isinstance(field, selector.SelectSelector)
        assert field.config["custom_value"] is True
        assert [o["value"] for o in field.config["options"]] == ["192.0.2.1"]

    @pytest.mark.parametrize(
        "failure, error",
        [
            ("credential", "invalid_auth"),
            ("transport", "cannot_connect"),
            ("reply", "invalid_response"),
        ],
    )
    async def test_errors(
        self, hass: HomeAssistant, fake, discovered, caplog, failure, error
    ):
        result = await _open_form(hass)
        if failure == "credential":
            fake.codes["EpGetAll"] = 10005  # 错误码见 PDF p7
        elif failure == "reply":
            fake.messages["EpGetAll"] = "not a list"
        post = fake.post
        if failure == "transport":

            @asynccontextmanager
            async def broken():
                raise ClientConnectionError("refused")
                yield

            def post(url, **kwargs):
                return broken()

        with patch.object(fake, "post", post):
            result = await _submit(hass, result, USER_INPUT)

        assert result["errors"] == {"base": error}
        assert PASSWORD not in caplog.text
        discovered.assert_awaited_once()

    async def test_empty_device_list_creates_nothing(
        self, hass: HomeAssistant, fake, discovered
    ):
        fake.messages["EpGetAll"] = []
        result = await _submit(hass, await _open_form(hass), USER_INPUT)

        assert result["errors"] == {"base": "local_web_no_devices"}
        assert not hass.config_entries.async_entries(DOMAIN)

    @pytest.mark.parametrize(
        "state", [ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY]
    )
    async def test_new_address_updates_entry_and_reloads_once(
        self, hass: HomeAssistant, fake, discovered, state
    ):
        if state is ConfigEntryState.SETUP_RETRY:
            fake.messages["EpGetAll"] = []
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={**ENTRY_DATA, "gateways": [WEB_GATEWAY]},
            unique_id=f"local_web_{WEB_GATEWAY}",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is state
        fake.messages["EpGetAll"] = [_plug()]

        with patch.object(
            hass.config_entries,
            "async_reload",
            wraps=hass.config_entries.async_reload,
        ) as reload:
            result = await _submit(
                hass,
                await _open_form(hass),
                {**USER_INPUT, CONF_HOST: "192.0.2.2", CONF_PORT: 8009},
            )

        assert result["reason"] == "local_web_updated"
        assert (entry.data[CONF_HOST], entry.data[CONF_PORT]) == ("192.0.2.2", 8009)
        assert entry.state is ConfigEntryState.LOADED
        reload.assert_awaited_once_with(entry.entry_id)

    async def test_overlapping_gateways_are_the_same_entry(
        self, hass: HomeAssistant, fake, discovered
    ):
        other = {**_plug(), "agt": "OTHER_GATEWAY"}
        fake.messages["EpGetAll"] = [_plug(), other]
        await _submit(hass, await _open_form(hass), USER_INPUT)
        fake.messages["EpGetAll"] = [other]
        result = await _submit(hass, await _open_form(hass), USER_INPUT)

        assert result["reason"] == "local_web_updated"
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1

    async def test_different_gateways_are_added_separately(
        self, hass: HomeAssistant, fake, discovered
    ):
        await _submit(hass, await _open_form(hass), USER_INPUT)
        fake.messages["EpGetAll"] = [{**_plug(), "agt": "OTHER_GATEWAY"}]
        result = await _submit(
            hass, await _open_form(hass), {**USER_INPUT, CONF_HOST: "192.0.2.2"}
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_reauth_updates_credentials(hass: HomeAssistant, fake):
    """重新登录只问用户名和密码，用本地 Web 校验。"""
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA)
    entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )
    assert result["step_id"] == "local_web_reauth"
    assert set(result["data_schema"].schema) == {CONF_USERNAME, CONF_PASSWORD}

    fake.codes["EpGetAll"] = 10005
    login = {CONF_USERNAME: "admin", CONF_PASSWORD: "new-pass"}
    result = await _submit(hass, result, login)
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data == ENTRY_DATA

    fake.codes.clear()
    result = await _submit(hass, result, login)
    assert result["reason"] == "reauth_successful"
    assert entry.data == {**ENTRY_DATA, **login}


@pytest.mark.parametrize(
    "old_gateway, devices, reason",
    [
        (WEB_GATEWAY, [_plug()], "reauth_successful"),
        ("OTHER_web", [_plug()], "wrong_gateway"),
        ("OTHER_web", [], "reauth_successful"),
    ],
    ids=["same_gateway", "wrong_gateway", "empty_devices_allowed"],
)
async def test_reauth_checks_gateway_identity(
    hass: HomeAssistant, fake, old_gateway, devices, reason
):
    """本地 Web 重新登录：原网关非空且返回设备无交集时拒接，空设备表不误拒。"""
    before = {**ENTRY_DATA, "gateways": [old_gateway]}
    entry = MockConfigEntry(domain=DOMAIN, data=before, unique_id="local_web_old")
    entry.add_to_hass(hass)
    fake.messages["EpGetAll"] = devices

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )
    login = {CONF_USERNAME: "admin", CONF_PASSWORD: "new-pass"}
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await _submit(hass, result, login)

    assert result["reason"] == reason
    if reason == "reauth_successful":
        assert entry.data == {**before, **login}
        reload.assert_called_once_with(entry.entry_id)
    else:
        assert entry.data == before
        reload.assert_not_called()


@pytest.mark.parametrize(
    "password", ["new-pass", PASSWORD], ids=["loaded_changed", "loaded_unchanged"]
)
async def test_reauth_loaded_entry_reloads_once(
    hass: HomeAssistant, fake, password: str
):
    """已加载的本地 Web 条目重新登录：密码变与不变都恰好重载一次。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**ENTRY_DATA, "gateways": [WEB_GATEWAY]},
        unique_id=f"local_web_{WEB_GATEWAY}",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )
    with patch.object(
        hass.config_entries,
        "async_reload",
        wraps=hass.config_entries.async_reload,
    ) as reload:
        result = await _submit(
            hass, result, {CONF_USERNAME: "admin", CONF_PASSWORD: password}
        )

    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    reload.assert_awaited_once_with(entry.entry_id)


@pytest.mark.parametrize(
    "old_gateway, reason",
    [(WEB_GATEWAY, "reconfigure_successful"), ("OTHER_web", "wrong_gateway")],
)
async def test_reconfigure(hass: HomeAssistant, fake, old_gateway, reason):
    """改地址与账号；网关集合与原来没有交集时拒绝。"""
    before = {**ENTRY_DATA, "gateways": [old_gateway]}
    entry = MockConfigEntry(domain=DOMAIN, data=before, unique_id="local_web_old")
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    assert result["step_id"] == "reconfigure_local_web"

    changed = {**USER_INPUT, CONF_HOST: "192.0.2.2", CONF_PASSWORD: "new-pass"}
    result = await _submit(hass, result, changed)

    assert result["reason"] == reason
    assert entry.unique_id == "local_web_old"
    if reason == "reconfigure_successful":
        assert entry.data == {**before, **changed}
        assert entry.state is ConfigEntryState.LOADED
    else:
        assert entry.data == before


class TestRemotes:
    async def _start(self, hass: HomeAssistant, entry) -> dict:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["menu_options"] == ["main_params", "add_remote"]
        return await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "add_remote"}
        )

    async def test_select_remote_and_send_with_ai(self, hass: HomeAssistant, fake):
        fake.messages["EpGetAll"] = [_plug(), SPOT]
        fake.messages["GetRemoteList"] = REMOTES
        entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA)
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)

        result = await self._start(hass, entry)
        assert result["step_id"] == "local_remote"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"ai": "AI_IR_1", "spot": f"{WEB_GATEWAY}/2718"}
        )
        await hass.async_block_till_done()

        assert entry.options["remotes"]["AI_IR_1"] == {
            "name": "TCL Remote",
            "hub_id": WEB_GATEWAY,
            "device_id": "2718",
            "category": "tv",
            "brand": "tcl",
            "ai": "AI_IR_1",
        }
        await hass.services.async_call(
            "remote",
            "send_command",
            {"entity_id": "remote.tcl_remote", "command": ["POWER"]},
            blocking=True,
        )
        # SendKeys（超级碗分册 p6-7）
        params = fake.bodies("SendKeys")[-1]["params"]
        assert (params["ai"], params["me"]) == ("AI_IR_1", "2718")

    @pytest.mark.parametrize(
        "devices, remotes, reason",
        [([_plug()], REMOTES, "no_spot"), ([SPOT], {}, "no_remotes")],
    )
    async def test_nothing_to_select(
        self, hass: HomeAssistant, fake, devices, remotes, reason
    ):
        fake.messages["EpGetAll"] = devices
        fake.messages["GetRemoteList"] = remotes
        entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA)
        entry.add_to_hass(hass)

        result = await self._start(hass, entry)

        assert result["reason"] == reason


async def test_same_model_cloud_remotes_coexist(hass: HomeAssistant):
    """同型号的两个遥控器并存；已有的保存键不变，原样再存一次不新增。"""
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={})
    entry.add_to_hass(hass)

    for name, spot in (("A", "s1"), ("B", "s2"), ("B", "s2"), ("A", "s1")):
        flow = LifeSmartOptionsFlowHandler()
        flow.hass = hass
        flow.handler = entry.entry_id
        flow.temp_data = {
            "remote_name": name,
            "hub_id": "agt",
            "device_id": spot,
            "category": "tv",
            "brand": "BrandA",
        }
        result = await flow.async_step_select_model({"idx": "001"})
        hass.config_entries.async_update_entry(entry, options=result["data"])

    assert {k: v["name"] for k, v in entry.options["remotes"].items()} == {
        "tv_BrandA_001": "A",
        "tv_BrandA_001_2": "B",
    }


async def test_gateway_name_and_excluded_hubs(hass: HomeAssistant, fake):
    """网关名不带通道后缀；排除网关认用户在 App 里看到的原标识。"""
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    device = dr.async_get(hass).async_get_device({(DOMAIN, WEB_GATEWAY)})
    assert device.name == f"LifeSmart Hub ({GATEWAY[-6:]})"

    excluded = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, options={CONF_EXCLUDE_AGTS: GATEWAY}
    )
    assert WEB_GATEWAY in LifeSmartHub(hass, excluded).get_exclude_config()[1]


async def test_backoff_resets_only_after_a_stable_connection(
    hass: HomeAssistant, fake
):
    """认证后马上断开时退避继续增长；心跳发出后还收得到帧才清零。"""
    attempts = []

    def delay(attempt, *_):
        attempts.append(attempt)
        if len(attempts) == 3:
            stable = fake.queue(AUTH_OK)
            writer = fake.connections[-1][1]

            def answer(frame):
                if frame[5] == 11:  # 心跳帧类型（PDF p64-65）
                    stable.feed_data(_frame(12, {"code": 0}))
                    stable.feed_eof()

            writer.write.side_effect = answer
        if len(attempts) == 4:
            client.disconnect()
        return 0

    for _ in range(3):
        fake.queue(AUTH_OK).feed_eof()
    client = LifeSmartLocalWebClient(hass, "192.0.2.1", 8008, "admin", PASSWORD)

    with (
        patch(f"{WEB_CLIENT}.LOCAL_WEB_HEARTBEAT_INTERVAL", 0.01),
        patch(f"{WEB_CLIENT}.calculate_reconnect_delay", delay),
    ):
        with pytest.raises(asyncio.CancelledError):
            async with asyncio.timeout(5):
                await asyncio.create_task(client.async_connect(None))

    assert attempts == [1, 2, 3, 1]
