"""8888 条目经真实客户端装载后的可用性、命令结果、设备增删、登录被拒与多网关归属。

帧的形状（登录回包、设备表、推送与应答的头）同 tests/utils/local_protocol_frames.py
中的真实抓包；网关标识与设备为合成值。
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import (
    CONN_CLASS_LOCAL_PUSH,
    SOURCE_REAUTH,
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
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.client.protocol import LifeSmartProtocol
from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.helpers import generate_unique_id

GATEWAY_A = "GATEWAY_A_IDENTITY"
GATEWAY_B = "GATEWAY_B_IDENTITY"


def _frame(*parts) -> bytes:
    return LifeSmartProtocol().encode(list(parts))


def _login(gateway: str) -> bytes:
    """登录回包：base 为 <标识>，agt 为 <标识>/me。"""
    nodes = {"base": {1: gateway, 2: 0}, "agt": {1: f"{gateway}/me", 2: 0}}
    return _frame({"_sel": 1, "sn": 1, "dict": 0}, {"ret": {1: "10001", 4: nodes}})


LOGIN_REJECTED = _frame({"_sel": 1, "sn": 1, "dict": 0}, {"err": "ENOAUTH"})


def _plug(val: int = 1, agtid: str = "all") -> dict:
    """一台智慧插座（SL_OL），O 口开关状态为 val。"""
    io = {"O": {"type": 0x80 | val, "val": val}}
    return {
        "cls": "SL_OL_V1",
        "name": "Plug",
        "agtid": agtid,
        "_chd": {"m": {"_chd": io}},
    }


def _table(**devices) -> bytes:
    """设备表回包；关键字名去掉前导的 d 为设备号。"""
    eps = {key.removeprefix("d"): device for key, device in devices.items()}
    return _frame({"sn": 10, "dict": 0}, {"ret": {1: {"eps": eps}}})


def _push(changes: dict, **extra) -> bytes:
    body = {
        "_schg": {path: {"del": {}, "chg": chg} for path, chg in changes.items()},
        "_sadd": {},
        "_sdel": {},
        **extra,
    }
    return _frame({"from": "mga", "to": "*", "noti": "datachg"}, body)


class Gateways:
    """按地址排队的替身连接；队列用完后拒绝连接。"""

    def __init__(self) -> None:
        self._queues: dict[str, list] = {}

    def queue(self, host: str, *frames: bytes):
        """给该地址备好下一条连接，返回（reader, writer）。"""
        writer = MagicMock()
        writer.drain = AsyncMock()
        writer.wait_closed = AsyncMock()
        writer.is_closing = MagicMock(return_value=False)
        reader = asyncio.StreamReader()
        for frame in frames:
            reader.feed_data(frame)
        self._queues.setdefault(host, []).append((reader, writer))
        return reader, writer

    async def open(self, host, _port):
        if not self._queues.get(host):
            raise ConnectionRefusedError("connection refused")
        return self._queues[host].pop(0)


_real_sleep = asyncio.sleep


@pytest.fixture
def gateways():
    """替换建连；重连前的 5 秒等待换成 10 毫秒。"""

    async def short_sleep(delay, result=None):
        return await _real_sleep(min(delay, 0.01), result)

    fake = Gateways()
    with (
        patch("asyncio.open_connection", new=fake.open),
        patch(
            "custom_components.lifesmart_iot.core.client.local_tcp_client.asyncio.sleep",
            side_effect=short_sleep,
        ),
    ):
        yield fake


@pytest.fixture
async def add_entry(hass: HomeAssistant, gateways):
    """返回添加并加载 8888 条目的函数；用例结束时卸载全部条目。"""
    entries = []

    async def add(host: str) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=host,
            data={
                CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
                CONF_HOST: host,
                CONF_PORT: 8888,
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "admin",
            },
        )
        entry.add_to_hass(hass)
        entries.append(entry)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    yield add
    for entry in entries:
        # 重试中的条目也要卸载，取消 HA 的重试定时器
        if entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
            assert await hass.config_entries.async_unload(entry.entry_id)


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await _real_sleep(0.005)


def _entity_id(hass: HomeAssistant, gateway: str, me: str) -> str | None:
    unique_id = generate_unique_id("SL_OL", f"{gateway}/me", me, "O")
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, unique_id)


def _state(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).state


class TestConnection:
    """断线、重连与登录被拒。"""

    async def test_unavailable_until_device_table_returns(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """断线即不可用；重连登录成功仍不可用，取到设备表后按新状态恢复，不重载。"""
        reader, _ = gateways.queue("a", _login(GATEWAY_A), _table(d0001=_plug(1)))
        entry = await add_entry("a")
        entity_id = _entity_id(hass, GATEWAY_A, "0001")
        assert _state(hass, entity_id) == STATE_ON
        hub = entry.runtime_data

        reader2, writer2 = gateways.queue("a", _login(GATEWAY_A))
        reader.feed_eof()
        # 第二条连接已登录并请求了设备表
        await _until(lambda: writer2.write.call_count == 2)
        await hass.async_block_till_done()
        assert _state(hass, entity_id) == STATE_UNAVAILABLE

        reader2.feed_data(_table(d0001=_plug(0)))
        await _until(lambda: _state(hass, entity_id) == STATE_OFF)
        assert entry.runtime_data is hub

    async def test_rejected_while_running_starts_local_reauth(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """运行中登录被拒：不再重连，发起一次重新认证，表单是本地表单。"""
        reader, _ = gateways.queue("a", _login(GATEWAY_A), _table(d0001=_plug()))
        entry = await add_entry("a")
        gateways.queue("a", LOGIN_REJECTED)
        reader.feed_eof()

        await _until(lambda: any(entry.async_get_active_flows(hass, {SOURCE_REAUTH})))
        await hass.async_block_till_done()
        (flow,) = entry.async_get_active_flows(hass, {SOURCE_REAUTH})
        assert flow["step_id"] == "local"
        assert entry.runtime_data._local_task.done()
        entity_id = _entity_id(hass, GATEWAY_A, "0001")
        assert _state(hass, entity_id) == STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        "frames, state, key, error",
        [
            (
                None,
                ConfigEntryState.SETUP_RETRY,
                "local_cannot_connect",
                "connection refused",
            ),
            (
                (LOGIN_REJECTED,),
                ConfigEntryState.SETUP_ERROR,
                "local_login_rejected",
                "ENOAUTH",
            ),
            (
                (_login(GATEWAY_A), _table(d0001=_plug(agtid=GATEWAY_B))),
                ConfigEntryState.SETUP_RETRY,
                "local_no_devices",
                None,
            ),
        ],
        ids=["refused", "rejected", "only_foreign_devices"],
    )
    async def test_setup_failure_shows_reason(
        self, hass: HomeAssistant, gateways, add_entry, frames, state, key, error
    ):
        """加载失败：条目上有带翻译的原因；只有登录被拒才发起重新认证。"""
        if frames:
            gateways.queue("a", *frames)
        entry = await add_entry("a")

        assert entry.state is state
        assert entry.error_reason_translation_key == key
        placeholders = entry.error_reason_translation_placeholders
        assert placeholders["host"] == "a"
        assert placeholders.get("error") == error
        assert entry.reason
        flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
        assert [flow["step_id"] for flow in flows] == (
            ["local"] if key == "local_login_rejected" else []
        )


class TestCommandsAndDeviceSet:
    """命令被拒与设备增删。"""

    async def test_rejected_command_keeps_state(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """网关回 ret {1: False}：服务调用报错，开关状态不变。"""
        reader, writer = gateways.queue("a", _login(GATEWAY_A), _table(d0001=_plug(1)))
        await add_entry("a")
        entity_id = _entity_id(hass, GATEWAY_A, "0001")
        sent = writer.write.call_count

        call = asyncio.create_task(
            hass.services.async_call(
                "switch", "turn_off", {"entity_id": entity_id}, blocking=True
            )
        )
        await _until(lambda: writer.write.call_count == sent + 1)
        header, _body = LifeSmartProtocol().decode(writer.write.call_args.args[0])[1]
        reader.feed_data(_frame({"sn": header["sn"], "dict": 0}, {"ret": {1: False}}))
        with pytest.raises(HomeAssistantError) as exc_info:
            await call

        assert exc_info.value.translation_key == "command_rejected"
        assert _state(hass, entity_id) == STATE_ON

    @pytest.mark.parametrize(
        "agt, warned",
        [("all", False), ("hub/me", False), (GATEWAY_A, False), ("old-hub", True)],
    )
    async def test_services_accept_old_gateway_spellings(
        self, hass: HomeAssistant, gateways, add_entry, caplog, agt, warned
    ):
        """早先的版本不看 agt：这些写法的服务调用照常发给当前网关，不认识的提示一次。"""
        # 点动开关用九路开关控制器（SL_P_SW）的 P1 口，插座不支持点动
        relay = {**_plug(), "cls": "SL_P_SW"}
        relay["_chd"] = {"m": {"_chd": {"P1": {"type": 0x81, "val": 1}}}}
        _, writer = gateways.queue(
            "a", _login(GATEWAY_A), _table(d0001=_plug(1), d0002=relay)
        )
        entry = await add_entry("a")
        relay_id = er.async_get(hass).async_get_entity_id(
            "switch",
            DOMAIN,
            generate_unique_id("SL_P_SW", f"{GATEWAY_A}/me", "0002", "P1"),
        )
        entry.runtime_data.client.COMMAND_TIMEOUT = 0.01
        sent = writer.write.call_count
        target = {"config_entry_id": entry.entry_id, "agt": agt}
        remote = {**target, "me": "0001", "category": "ac", "brand": "1", "ai": "AI_1"}
        climate = {"power": 1, "mode": 1, "temp": 25, "wind": 0, "swing": 0}

        for service, data in (
            ("send_ir_keys", {**remote, "keys": "POWER"}),
            ("send_ackeys", {**remote, **climate, "key": "power"}),
            ("trigger_scene", {**target, "id": "scene1"}),
            ("press_switch", {"entity_id": relay_id}),
        ):
            await hass.services.async_call(DOMAIN, service, data, blocking=True)

        assert writer.write.call_count == sent + 4
        assert caplog.text.count("建议在自动化") == warned

    async def test_removed_device_becomes_unavailable(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """同一帧带状态变化与删除：状态先更新，再取设备表；删除的设备不可用，不重载。"""
        reader, writer = gateways.queue(
            "a", _login(GATEWAY_A), _table(d0001=_plug(0), d0002=_plug(1))
        )
        entry = await add_entry("a")
        hub = entry.runtime_data
        kept, removed = (_entity_id(hass, GATEWAY_A, me) for me in ("0001", "0002"))
        sent = writer.write.call_count

        reader.feed_data(
            _push(
                {f"{GATEWAY_A}/me/ep/0001/m/O": {"type": 0x81, "val": 1}},
                _sdel={"0002": {}},
            )
        )
        await _until(lambda: writer.write.call_count == sent + 1)
        await hass.async_block_till_done()
        assert _state(hass, kept) == STATE_ON
        reader.feed_data(_table(d0001=_plug(1)))
        await _until(lambda: _state(hass, removed) == STATE_UNAVAILABLE)
        assert _state(hass, kept) == STATE_ON
        assert entry.runtime_data is hub

    async def test_added_device_gets_entities(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """新增设备：重新取设备表后重载条目一次，新设备有实体。"""
        reader, writer = gateways.queue("a", _login(GATEWAY_A), _table(d0001=_plug()))
        entry = await add_entry("a")
        table = _table(d0001=_plug(), d0002=_plug())
        gateways.queue("a", _login(GATEWAY_A), table)
        sent = writer.write.call_count

        reader.feed_data(_push({}, _sadd={"0002": {}}))
        await _until(lambda: writer.write.call_count == sent + 1)
        assert _entity_id(hass, GATEWAY_A, "0002") is None
        reader.feed_data(table)
        await _until(lambda: _entity_id(hass, GATEWAY_A, "0002") is not None)
        await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert _state(hass, _entity_id(hass, GATEWAY_A, "0002")) == STATE_ON


class TestSyncedDevices:
    """两台网关互相同步设备。"""

    @staticmethod
    def _register_old(hass, entry, gateway, me, **kwargs):
        """登记早先版本建在 entry 下的设备与开关实体，返回（设备, 实体）。"""
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{gateway}/me", me)},
            name="Plug",
        )
        entity = er.async_get(hass).async_get_or_create(
            "switch",
            DOMAIN,
            generate_unique_id("SL_OL", f"{gateway}/me", me, "O"),
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=f"old_{me}",
            **kwargs,
        )
        return device, entity

    @staticmethod
    def _queue_a(gateways):
        """网关 A：0001 是自己的，0002、0003 从 B 同步来。"""
        synced = _plug(agtid=GATEWAY_B)
        return gateways.queue(
            "a",
            _login(GATEWAY_A),
            _table(d0001=_plug(), d0002=synced, d0003=synced),
        )

    async def test_same_device_id_on_two_gateways(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """设备号相同的两台网关：各自只建本机设备，推送只更新自己的实体。"""
        reader, _ = self._queue_a(gateways)
        gateways.queue("b", _login(GATEWAY_B), _table(d0001=_plug(), d0002=_plug()))
        entry_a, entry_b = await add_entry("a"), await add_entry("b")
        assert [d["me"] for d in entry_a.runtime_data.devices] == ["0001"]
        assert [d["me"] for d in entry_b.runtime_data.devices] == ["0001", "0002"]
        assert _entity_id(hass, GATEWAY_A, "0002") is None

        own, other = (_entity_id(hass, gw, "0001") for gw in (GATEWAY_A, GATEWAY_B))
        off = {"type": 0x80, "val": 0}
        reader.feed_data(_push({f"{GATEWAY_B}/me/ep/0001/m/O": off}))
        reader.feed_data(_push({f"node/{GATEWAY_B}/ep/0001/m/O": off}))
        reader.feed_data(_push({f"{GATEWAY_A}/me/ep/0001/m/O": {"val": 1}}))
        await _real_sleep(0.05)
        await hass.async_block_till_done()
        assert _state(hass, own) == _state(hass, other) == STATE_ON

        reader.feed_data(_push({f"{GATEWAY_A}/me/ep/0001/m/O": off}))
        await _until(lambda: _state(hass, own) == STATE_OFF)
        assert _state(hass, other) == STATE_ON

    async def test_old_entities_move_to_owner(
        self, hass: HomeAssistant, gateways, add_entry
    ):
        """添加所属网关时迁移：实体 ID、自定义名称、停用状态与设备 ID 都保留。"""
        self._queue_a(gateways)
        entry_a = await add_entry("a")
        device, entity = self._register_old(hass, entry_a, GATEWAY_A, "0002")
        _, disabled = self._register_old(
            hass,
            entry_a,
            GATEWAY_A,
            "0003",
            disabled_by=er.RegistryEntryDisabler.USER,
        )
        entities = er.async_get(hass)
        entities.async_update_entity(entity.entity_id, name="客厅插座")
        dr.async_get(hass).async_update_device(device.id, name_by_user="客厅")

        table = _table(d0002=_plug(0), d0003=_plug())
        gateways.queue("b", _login(GATEWAY_B), table)
        entry_b = await add_entry("b")

        for old, me in ((entity, "0002"), (disabled, "0003")):
            assert _entity_id(hass, GATEWAY_B, me) == old.entity_id
            assert _entity_id(hass, GATEWAY_A, me) is None
        moved = entities.async_get(entity.entity_id)
        assert moved.config_entry_id == entry_b.entry_id
        assert moved.device_id == device.id
        assert moved.name == "客厅插座"
        assert _state(hass, moved.entity_id) == STATE_OFF
        assert (
            entities.async_get(disabled.entity_id).disabled_by
            is er.RegistryEntryDisabler.USER
        )
        moved_device = dr.async_get(hass).async_get(device.id)
        assert moved_device.identifiers == {(DOMAIN, f"{GATEWAY_B}/me", "0002")}
        assert moved_device.name_by_user == "客厅"

    async def test_entity_of_existing_owner_is_not_replaced(
        self, hass: HomeAssistant, gateways, add_entry, caplog
    ):
        """所属网关的条目已有对应实体：不迁移、不删除，原实体留在原条目下。"""
        self._queue_a(gateways)
        entry_a = await add_entry("a")
        _, old = self._register_old(hass, entry_a, GATEWAY_A, "0002")
        table = _table(d0002=_plug())
        gateways.queue("b", _login(GATEWAY_B), table)
        entry_b = MockConfigEntry(
            domain=DOMAIN,
            data={**entry_a.data, CONF_HOST: "b"},
        )
        entry_b.add_to_hass(hass)
        _, native = self._register_old(hass, entry_b, GATEWAY_B, "0002")

        assert await hass.config_entries.async_setup(entry_b.entry_id)
        await hass.async_block_till_done()

        entities = er.async_get(hass)
        assert entities.async_get(old.entity_id).config_entry_id == entry_a.entry_id
        assert _entity_id(hass, GATEWAY_B, "0002") == native.entity_id
        assert "没有自动迁移" in caplog.text
        assert await hass.config_entries.async_unload(entry_b.entry_id)

    async def test_unloaded_source_is_reported_once(
        self, hass: HomeAssistant, gateways, add_entry, caplog
    ):
        """来源条目没有加载：不迁移、不删除，首次加载所属网关时提示；重载不再提示。"""
        entry_a = await add_entry("a")
        assert entry_a.state is ConfigEntryState.SETUP_RETRY
        _, old = self._register_old(hass, entry_a, GATEWAY_A, "0002")
        # 同号、型号不同的设备不提示
        self._register_old(hass, entry_a, GATEWAY_A, "0003")
        other_model = {**_plug(), "cls": "SL_SW_ND1_V1"}
        table = _table(d0002=_plug(), d0003=other_model, d0004=_plug())
        gateways.queue("b", _login(GATEWAY_B), table)
        entry_b = await add_entry("b")

        entities = er.async_get(hass)
        assert entities.async_get(old.entity_id).config_entry_id == entry_a.entry_id
        assert _entity_id(hass, GATEWAY_B, "0002") is not None
        hint = "本地条目 a 当前没有加载，其中有与本网关同号同型号的设备 0002。"
        assert caplog.text.count(hint) == 1

        gateways.queue("b", _login(GATEWAY_B), table)
        assert await hass.config_entries.async_reload(entry_b.entry_id)
        await hass.async_block_till_done()
        assert caplog.text.count("当前没有加载") == 1

    async def test_entry_in_use_is_not_told_to_be_deleted(
        self, hass: HomeAssistant, gateways, add_entry, caplog
    ):
        """在用的条目新增设备，另一个未加载条目有同号设备：不提示删除重加。"""
        entry_a = await add_entry("a")
        self._register_old(hass, entry_a, GATEWAY_A, "0002")
        gateways.queue("b", _login(GATEWAY_B), _table(d0001=_plug()))
        entry_b = await add_entry("b")
        assert "当前没有加载" not in caplog.text

        table = _table(d0001=_plug(), d0002=_plug())
        gateways.queue("b", _login(GATEWAY_B), table)
        assert await hass.config_entries.async_reload(entry_b.entry_id)
        await hass.async_block_till_done()
        assert _entity_id(hass, GATEWAY_B, "0002") is not None
        assert "当前没有加载" not in caplog.text

    async def test_two_wrong_entries_are_ambiguous(
        self, hass: HomeAssistant, gateways, add_entry, caplog
    ):
        """两个条目都建过同一台设备：分不出该留哪个，都保留。"""
        self._queue_a(gateways)
        entry_a = await add_entry("a")
        gateways.queue(
            "c",
            _login("GATEWAY_C_IDENTITY"),
            _table(d0009=_plug(), d0002=_plug(agtid=GATEWAY_B)),
        )
        entry_c = await add_entry("c")
        old = [
            self._register_old(hass, entry_a, GATEWAY_A, "0002")[1],
            self._register_old(hass, entry_c, "GATEWAY_C_IDENTITY", "0002")[1],
        ]
        table = _table(d0002=_plug())
        gateways.queue("b", _login(GATEWAY_B), table)
        await add_entry("b")

        entities = er.async_get(hass)
        assert [entities.async_get(e.entity_id).config_entry_id for e in old] == [
            entry_a.entry_id,
            entry_c.entry_id,
        ]
        assert _entity_id(hass, GATEWAY_B, "0002") is not None
        assert "没有自动迁移" in caplog.text
