"""local_web 条目经真实 hub 与客户端装载：从推送字节到实体状态，从实体动作到请求体。

页码出处：主文档《智慧中心本地 web 服务接口》，超级碗与 AIAPI 分册另行注明。
帧按 PDF p64 的帧头逐字节构造（字节序按大端假设）；标识与设备为合成值。
"""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import (
    CONN_CLASS_CLOUD_PUSH,
    ConfigEntry,
    ConfigEntryState,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_TYPE,
    CONF_USERNAME,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.const import (
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERTOKEN,
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import generate_unique_id
from custom_components.lifesmart_iot.core.hub import LifeSmartStateManager

from ..utils.typed_factories import create_mock_oapi_client

GATEWAY = "GATEWAY_IDENTITY"
WEB_GATEWAY = f"{GATEWAY}_web"
PASSWORD = "local-secret-pass"
WEB_CLIENT = "custom_components.lifesmart_iot.core.client.local_web_client"

_real_sleep = asyncio.sleep
# FakeHub.post 的参数名 json 照客户端的调用方式，会遮住模块名
_dumps = json.dumps


def _frame(pkg_type: int, body: dict) -> bytes:
    """PDF p64：JL(2) + version(2) + pkg_type(2) + pkg_size(4) + JSON。"""
    payload = json.dumps(body).encode()
    return (
        b"JL"
        + (0).to_bytes(2, "big")
        + pkg_type.to_bytes(2, "big")
        + len(payload).to_bytes(4, "big")
        + payload
    )


# 认证应答类型 6（PDF p64-65）
AUTH_OK = _frame(6, {"code": 0, "message": "success", "id": 1})


def _event(**msg) -> bytes:
    """事件通知类型 9（PDF p68-69）。"""
    msg = {"agt": GATEWAY, "me": "0001", "devtype": "SL_OL", "ts": 1, **msg}
    return _frame(9, {"type": "io", "msg": msg, "id": 1})


def _plug(val: int = 1) -> dict:
    """EpGetAll 返回的一条设备记录（PDF p8、p15-16）。"""
    return {
        "agt": GATEWAY,
        "me": "0001",
        "devtype": "SL_OL",
        "fullCls": "SL_OL_V1",
        "ver": "0.0.0.1",
        "name": "Plug",
        "stat": 1,
        "data": {"O": {"type": 0x80 | val, "val": val}},
    }


class FakeHub:
    """替身网关：记录 HTTP 请求，按方法名应答；推送连接按队列给出。"""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.codes: dict[str, int] = {}
        self.messages: dict[str, object] = {
            "EpGetAll": [_plug()],
            "GetAllAIs": [
                {
                    "cls": "scene",
                    "agt": GATEWAY,
                    "id": "AI1535517960",
                    "name": "Scene Test",
                }
            ],
        }
        self.connections: list = []
        self.writers: list = []

    def post(self, url, *, json, **_kwargs):
        method = url.rsplit("api.", 1)[1]
        self.requests.append((url, json))
        reply = {
            "id": json["id"],
            "code": self.codes.get(method, 0),
            "message": self.messages.get(method, "success"),
        }

        @asynccontextmanager
        async def response():
            result = MagicMock()
            result.text = AsyncMock(return_value=_dumps(reply))
            yield result

        return response()

    def bodies(self, method: str) -> list[dict]:
        return [body for _, body in self.requests if body["method"] == method]

    def queue(self, *frames: bytes) -> asyncio.StreamReader:
        """备好下一条推送连接。"""
        reader = asyncio.StreamReader()
        for frame in frames:
            reader.feed_data(frame)
        writer = MagicMock()
        writer.drain = AsyncMock()
        self.connections.append((reader, writer))
        return reader

    async def open(self, _host, port):
        assert port == 8083  # 明文推送端口（PDF p60）
        if not self.connections:
            raise ConnectionRefusedError("connection refused")
        reader, writer = self.connections.pop(0)
        self.writers.append(writer)
        return reader, writer


@pytest.fixture
def fake():
    """替换 HTTP 会话与建连；重连退避与事件刷新的等待缩到 10 毫秒。"""

    async def short_sleep(delay, result=None):
        return await _real_sleep(min(delay, 0.01), result)

    hub = FakeHub()
    with (
        patch(f"{WEB_CLIENT}.async_get_clientsession", return_value=hub),
        patch("asyncio.open_connection", new=hub.open),
        patch(f"{WEB_CLIENT}.asyncio.sleep", side_effect=short_sleep),
    ):
        yield hub


@pytest.fixture
async def add_entry(hass: HomeAssistant, fake):
    """返回添加并加载 local_web 条目的函数；用例结束时卸载。"""
    entries = []

    async def add() -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_TYPE: "local_web",
                CONF_HOST: "web-hub",
                CONF_PORT: 8008,
                CONF_USERNAME: "admin",
                CONF_PASSWORD: PASSWORD,
            },
        )
        entry.add_to_hass(hass)
        entries.append(entry)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    yield add
    for entry in entries:
        if entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
            assert await hass.config_entries.async_unload(entry.entry_id)


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await _real_sleep(0.005)


def _switch(hass: HomeAssistant, agt: str) -> str | None:
    unique_id = generate_unique_id("SL_OL", agt, "0001", "O")
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, unique_id)


def _state(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).state


class TestPush:
    """推送字节到实体状态。"""

    async def test_split_and_corrupt_frames_reach_entity(
        self, hass: HomeAssistant, fake, add_entry
    ):
        """认证后，垃圾字节与坏帧之后的半包事件照样改变实体状态。"""
        reader = fake.queue(AUTH_OK)
        await add_entry()
        entity_id = _switch(hass, WEB_GATEWAY)
        assert _state(hass, entity_id) == STATE_ON

        event = _event(idx="O", type=128, val=0)
        bad = b"JL\x00\x00\x00\x09\x00\x00\x00\x03{{{"
        reader.feed_data(b"noise" + bad + event[:7])
        await _real_sleep(0.02)
        assert _state(hass, entity_id) == STATE_ON
        reader.feed_data(event[7:])
        await _until(lambda: _state(hass, entity_id) == STATE_OFF)

    async def test_enable_then_login(self, hass: HomeAssistant, fake, add_entry):
        """建连前先开启推送（PDF p60-63），认证用账号密码（PDF p64-65）。"""
        fake.queue(AUTH_OK)
        await add_entry()
        await _until(lambda: fake.writers and fake.writers[0].write.called)

        assert fake.bodies("EpConfigAgt")[0]["params"] == {"act": "notifyTcpCfg"}
        frame = fake.writers[0].write.call_args_list[0].args[0]
        assert frame[:6] == b"JL\x00\x00\x00\x05"
        body = json.loads(frame[10:])
        assert (body["req"], body["act"]) == ("Auth", "Login")
        assert body["args"] == {"uid": "admin", "pwd": PASSWORD}

    async def test_offline_event(self, hass: HomeAssistant, fake, add_entry):
        """idx 为 s、v 为 2 表示设备下线（PDF p69）。"""
        reader = fake.queue(AUTH_OK)
        await add_entry()
        entity_id = _switch(hass, WEB_GATEWAY)

        reader.feed_data(_event(idx="s", v=2))
        await _until(lambda: _state(hass, entity_id) == "unavailable")

    async def test_push_loss_keeps_available_and_resyncs(
        self, hass: HomeAssistant, fake, add_entry, caplog
    ):
        """推送断开而 HTTP 正常时实体仍可用、只告警一次；恢复后补一次全量。"""
        reader = fake.queue(AUTH_OK)
        await add_entry()
        entity_id = _switch(hass, WEB_GATEWAY)

        reader.feed_eof()
        await _until(lambda: len(fake.bodies("EpConfigAgt")) >= 4)
        assert _state(hass, entity_id) == STATE_ON
        warnings = [
            record
            for record in caplog.records
            if record.levelname == "WARNING"
            and record.name.startswith("custom_components.lifesmart_iot")
            and "推送中断" in record.getMessage()
        ]
        assert len(warnings) == 1
        tables = len(fake.bodies("EpGetAll"))

        fake.messages["EpGetAll"] = [_plug(0)]
        fake.queue(AUTH_OK)
        await _until(lambda: _state(hass, entity_id) == STATE_OFF)
        assert len(fake.bodies("EpGetAll")) == tables + 1
        assert PASSWORD not in caplog.text


class TestAuth:
    """凭据失败（错误码 10005，PDF p7）。"""

    async def test_setup_rejected(self, hass: HomeAssistant, fake, add_entry, caplog):
        fake.codes = {"EpGetAll": 10005, "EpConfigAgt": 10005}
        entry = await add_entry()

        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert entry.error_reason_translation_key == "local_login_rejected"
        assert PASSWORD not in caplog.text

    async def test_rejected_while_running_starts_reauth(
        self, hass: HomeAssistant, fake, add_entry
    ):
        reader = fake.queue(AUTH_OK)
        with patch.object(ConfigEntry, "async_start_reauth", autospec=True) as reauth:
            await add_entry()
            await _until(lambda: fake.writers)
            fake.codes = {"EpConfigAgt": 10005}
            reader.feed_eof()
            await _until(lambda: reauth.called)
            attempts = len(fake.bodies("EpConfigAgt"))
            await _real_sleep(0.05)

        assert len(fake.bodies("EpConfigAgt")) == attempts


class TestCommands:
    """实体动作与服务到 HTTP 请求体。"""

    async def test_switch_sends_epset(self, hass: HomeAssistant, fake, add_entry):
        """EpSet（PDF p19-20），请求格式见 p4-5。"""
        await add_entry()
        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": _switch(hass, WEB_GATEWAY)},
            blocking=True,
        )

        url, body = next(r for r in fake.requests if r[1]["method"] == "EpSet")
        assert url == "http://web-hub:8008/mgaweb/api.EpSet"
        assert body == {
            "user": "admin",
            "password": PASSWORD,
            "id": body["id"],
            "method": "EpSet",
            "params": {"me": "0001", "idx": "O", "type": 0x80, "val": 0},
        }

    async def test_multi_command_and_non_volatile(
        self, hass: HomeAssistant, fake, add_entry
    ):
        """EpsSet 的 args 是 JSON 字符串（PDF p22-23）；nonVolatile 见 p20。"""
        entry = await add_entry()
        client = entry.runtime_data.get_client()

        await client.async_send_multi_command(
            WEB_GATEWAY, "0001", [{"idx": "O", "type": 129, "val": 1}]
        )
        args = json.loads(fake.bodies("EpsSet")[-1]["params"]["args"])
        assert args == [
            {"agt": GATEWAY, "me": "0001", "idx": "O", "type": 129, "val": 1}
        ]

        await client.async_send_single_command(
            WEB_GATEWAY, "0001", "O", 129, 1, non_volatile=True
        )
        assert fake.bodies("EpSet")[-1]["params"]["nonVolatile"] == 1

    async def test_scene_entity(self, hass: HomeAssistant, fake, add_entry):
        """GetAllAIs 与 ControlAI（AIAPI PDF p17-18、p24-25）。"""
        await add_entry()
        entity_id = er.async_get(hass).async_get_entity_id(
            "scene", DOMAIN, f"{WEB_GATEWAY}_scene_AI1535517960"
        )
        await hass.services.async_call(
            "scene", "turn_on", {"entity_id": entity_id}, blocking=True
        )

        body = fake.bodies("ControlAI")[-1]
        assert body["params"]["id"] == "AI1535517960"
        assert json.loads(body["params"]["control"]) == {"command": "runOnce"}
        assert body["params"]["nonResp"] == 1  # 不等场景执行完（p24-25）

    async def test_ir_service(self, hass: HomeAssistant, fake, add_entry):
        """SendKeys（超级碗 PDF p6-7）；没有 SendACKeys，空调整套状态不支持。"""
        entry = await add_entry()
        await hass.services.async_call(
            DOMAIN,
            "send_ir_keys",
            {
                "config_entry_id": entry.entry_id,
                "agt": WEB_GATEWAY,
                "me": "0001",
                "category": "tv",
                "brand": "custom",
                "ai": "AI_IR_1",
                "keys": ["POWER"],
            },
            blocking=True,
        )
        assert fake.bodies("SendKeys")[-1]["params"] == {
            "me": "0001",
            "category": "tv",
            "ai": "AI_IR_1",
            "keys": '["POWER"]',
        }
        with pytest.raises(HomeAssistantError):
            await entry.runtime_data.get_client().async_ir_control("0001", {})

    async def test_foreign_gateway_and_error_code(
        self, hass: HomeAssistant, fake, add_entry
    ):
        """别的网关的命令不发出；设置失败 10009（PDF p7）向上报错。"""
        entry = await add_entry()
        count = len(fake.bodies("EpSet"))
        with pytest.raises(HomeAssistantError):
            await entry.runtime_data.get_client().async_send_single_command(
                "OTHER_web", "0001", "O", 129, 1
            )
        assert len(fake.bodies("EpSet")) == count

        fake.codes = {"EpSet": 10009}
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "switch",
                "turn_off",
                {"entity_id": _switch(hass, WEB_GATEWAY)},
                blocking=True,
            )


async def test_coexists_with_cloud_entry(hass: HomeAssistant, fake, add_entry):
    """网关标识逐字相同时，两个条目各有实体，本地推送只改本地实体。"""
    cloud_client = create_mock_oapi_client()
    cloud_client.async_get_all_devices.return_value = [_plug()]

    async def hang(_manager):
        await asyncio.Event().wait()

    cloud = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
            CONF_LIFESMART_APPKEY: "appkey",
            CONF_LIFESMART_APPTOKEN: "apptoken",
            CONF_LIFESMART_USERID: "userid",
            CONF_LIFESMART_USERTOKEN: "usertoken",
            CONF_LIFESMART_AUTH_METHOD: "token",
        },
    )
    cloud.add_to_hass(hass)
    reader = fake.queue(AUTH_OK)
    with (
        patch(
            "custom_components.lifesmart_iot.core.hub.LifeSmartOpenAPIClient",
            return_value=cloud_client,
        ),
        patch.object(LifeSmartStateManager, "_create_websocket", hang),
    ):
        assert await hass.config_entries.async_setup(cloud.entry_id)
        await hass.async_block_till_done()
        await add_entry()

        cloud_id, web_id = _switch(hass, GATEWAY), _switch(hass, WEB_GATEWAY)
        assert cloud_id and web_id and cloud_id != web_id

        reader.feed_data(_event(idx="O", type=128, val=0))
        await _until(lambda: _state(hass, web_id) == STATE_OFF)
        assert _state(hass, cloud_id) == STATE_ON
        assert await hass.config_entries.async_unload(cloud.entry_id)
