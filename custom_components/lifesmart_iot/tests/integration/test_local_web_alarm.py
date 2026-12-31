"""安防防区：从接口应答与推送事件到实体状态，从警报面板动作到请求体。

页码出处：DEFED 分册；主文档《智慧中心本地 web 服务接口》另行注明。标识为合成值。
"""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta

import pytest
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntityFeature,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.helpers import area_event_signal

from .test_local_web import (  # noqa: F401  fake、add_entry 是夹具
    AUTH_OK,
    GATEWAY,
    PASSWORD,
    WEB_GATEWAY,
    _event,
    _state,
    _switch,
    _until,
    add_entry,
    fake,
)

PANEL = "alarm_control_panel"


def _area(mode: str = "disarm", area_id: str = "area1", **extra) -> dict:
    """DfGetAreas 的一条防区（p18-19）。"""
    return {
        "agt": GATEWAY,
        "cgy": "area",
        "cls": "defed",
        "icon": "",
        "id": area_id,
        "ind": "",
        "list": [{"me": "84d2"}, {"me": "84d3", "idx": "A"}],
        "mode": mode,
        "name": "Entrance",
        "runlog": "",
        "sts": 1625038755,
        "ty": "sub",
        **extra,
    }


def _main_area(mode: str = "disarm") -> dict:
    """主防区没有成员时 list 是空对象（p18）。"""
    return _area(mode, "main", list={}, name="Default Area", ty="main")


def _elog(**elog) -> bytes:
    """安防事件（主文档 p68、p70-72）。"""
    return _event(idx="s", devtype="elog", elog={"info": "0", **elog})


def _panel(hass: HomeAssistant, area_id: str = "area1") -> str | None:
    unique_id = f"defed_area_{WEB_GATEWAY}_{area_id}"
    return er.async_get(hass).async_get_entity_id(PANEL, DOMAIN, unique_id)


def _attrs(hass: HomeAssistant, entity_id: str) -> dict:
    return hass.states.get(entity_id).attributes


async def _call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    await hass.services.async_call(
        PANEL, service, {"entity_id": entity_id}, blocking=True
    )


async def test_areas_become_entities(hass: HomeAssistant, fake, add_entry):
    """DfGetAreas 应答到实体状态与属性（p17-19）。"""
    fake.messages["DfGetAreas"] = [_main_area(), _area("arm")]
    await add_entry()

    assert fake.bodies("DfGetAreas")[0]["params"] == {"detailed": 1}
    assert _state(hass, _panel(hass, "main")) == "disarmed"
    assert _attrs(hass, _panel(hass, "main"))["devices"] == []
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "armed_away"
    attributes = _attrs(hass, entity_id)
    assert attributes["devices"] == ["84d2", "84d3/A"]
    assert attributes["code_arm_required"] is False
    assert attributes["code_format"] is None
    assert attributes["supported_features"] == (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.TRIGGER
    )
    device_id = er.async_get(hass).async_get(entity_id).device_id
    device = dr.async_get(hass).async_get(device_id)
    assert (DOMAIN, WEB_GATEWAY) in device.identifiers


@pytest.mark.parametrize(
    ("service", "mode", "state"),
    [
        ("alarm_disarm", "disarm", "disarmed"),
        ("alarm_arm_away", "arm", "armed_away"),
        ("alarm_arm_home", "home", "armed_home"),
        ("alarm_trigger", "alarm", "triggered"),
    ],
)
async def test_action_sends_switch_area_mode(
    hass: HomeAssistant, fake, add_entry, service, mode, state
):
    """DfSwitchAreaMode 的地址与参数（p24），成功后重取防区。"""
    fake.messages["DfGetAreas"] = [_area("home" if mode == "disarm" else "disarm")]
    await add_entry()
    fake.messages["DfGetAreas"] = [_area(mode)]

    await _call(hass, service, _panel(hass))

    url, body = next(
        r for r in fake.requests if r[1]["method"] == "DfSwitchAreaMode"
    )
    assert url == "http://web-hub:8008/mgaweb/api.DfSwitchAreaMode"
    assert body["params"] == {"ty": "sub", "id": "area1", "mode": mode}
    assert _state(hass, _panel(hass)) == state


async def test_rejected_command_keeps_state(
    hass: HomeAssistant, fake, add_entry, caplog
):
    """网关拒绝布防时报错，重取后保持真实状态（错误码见主文档 p7）。"""
    fake.messages["DfGetAreas"] = [_area()]
    await add_entry()
    before = len(fake.bodies("DfGetAreas"))
    fake.codes["DfSwitchAreaMode"] = 10013

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "alarm_arm_away", _panel(hass))

    assert err.value.translation_key == "api_error"
    assert "10013" in err.value.translation_placeholders["error"]
    assert len(fake.bodies("DfGetAreas")) == before + 1
    assert _state(hass, _panel(hass)) == "disarmed"
    assert PASSWORD not in caplog.text


async def _tick(hass: HomeAssistant, minutes: int = 1) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
    await hass.async_block_till_done(wait_background_tasks=False)


async def _poll(hass: HomeAssistant, fake, minutes: int = 1) -> None:
    """触发定时重取并等请求发出、处理完。"""
    count = len(fake.bodies("DfGetAreas"))
    await _tick(hass, minutes)
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)


def _sys(cls: str, area_id: str = "area1", info: str = "0") -> bytes:
    lc = f"{GATEWAY}/me/lc" + ("" if area_id == "main" else f"/sub/{area_id}")
    return _elog(cgy="sys", cls=cls, info=info, lvl=0, obj="7722454", lc=lc)


def _alm(area_id: str = "area1", me: str = "84d3", cls: str = "A") -> bytes:
    lc = f"{GATEWAY}/me/lc" + ("" if area_id == "main" else f"/sub/{area_id}")
    return _elog(cgy="alm", cls=cls, lvl=3, obj=f"{GATEWAY}/me/ep/{me}", lc=lc)


def _intercept_post(fake, method: str, on_call):
    """拦截指定方法的 HTTP 请求，可在应答前阻塞、推送事件或抛错。"""
    original = fake.post

    def post(url, *, json, **kwargs):
        if url.rsplit("api.", 1)[1] != method:
            return original(url, json=json, **kwargs)

        @asynccontextmanager
        async def response():
            await on_call(json)
            async with original(url, json=json, **kwargs) as resp:
                yield resp

        return response()

    fake.post = post


@contextmanager
def _watch_area_events(hass: HomeAssistant, entry_id: str):
    """监听已派发给防区平台的安防事件，用于在途请求阻塞时确认事件已处理。"""
    events: list[dict] = []

    @callback
    def on_event(data: dict) -> None:
        events.append(data)

    unsub = async_dispatcher_connect(hass, area_event_signal(entry_id), on_event)
    try:
        yield events
    finally:
        unsub()


@pytest.mark.parametrize("service", ["alarm_disarm", "alarm_arm_home"])
async def test_failed_refetch_after_command_is_unknown(
    hass: HomeAssistant, fake, add_entry, service
):
    """命令成功但紧接着取不到防区：立即未知，仍可下发命令。"""
    fake.messages["DfGetAreas"] = [_area("arm")]
    await add_entry()
    entity_id = _panel(hass)
    fake.codes["DfGetAreas"] = 10008

    await _call(hass, service, entity_id)

    assert _state(hass, entity_id) == "unknown"
    assert _attrs(hass, entity_id)["mode"] is None
    await _call(hass, service, entity_id)
    assert len(fake.bodies("DfSwitchAreaMode")) == 2

    fake.codes["DfGetAreas"] = 0
    await _poll(hass, fake)
    assert _state(hass, entity_id) == "armed_away"


async def test_gateway_loss_shows_unknown_until_recovered(
    hass: HomeAssistant, fake, add_entry, caplog
):
    """取表与 EpGetAll 都失败时靠定时重取：连续 2 次失败未知，1 次成功恢复。"""
    fake.messages["DfGetAreas"] = [_area("arm")]
    await add_entry()
    entity_id = _panel(hass)
    fake.codes["DfGetAreas"] = 10008
    fake.codes["EpGetAll"] = 10008

    await _poll(hass, fake, 1)
    assert _state(hass, entity_id) == "armed_away"
    await _poll(hass, fake, 2)
    assert _state(hass, entity_id) == "unknown"
    await _poll(hass, fake, 3)
    assert caplog.text.count("取安防防区失败") == 1

    fake.codes["DfGetAreas"] = 0
    await _poll(hass, fake, 4)
    assert _state(hass, entity_id) == "armed_away"


async def test_poll_stops_on_unload(hass: HomeAssistant, fake, add_entry):
    fake.messages["DfGetAreas"] = [_area()]
    entry = await add_entry()
    await _poll(hass, fake)

    assert await hass.config_entries.async_unload(entry.entry_id)
    count = len(fake.bodies("DfGetAreas"))
    await _tick(hass, 5)
    assert len(fake.bodies("DfGetAreas")) == count


async def test_no_poll_without_areas(hass: HomeAssistant, fake, add_entry):
    fake.messages["DfGetAreas"] = []
    await add_entry()
    count = len(fake.bodies("DfGetAreas"))
    await _tick(hass, 5)
    assert len(fake.bodies("DfGetAreas")) == count


@pytest.mark.parametrize("mode", ["arm", "home"])
async def test_alarm_latches_until_disarm(
    hass: HomeAssistant, fake, add_entry, mode
):
    """告警后 mode 不变仍是 triggered；布防时告警，之后取到 disarm 解除。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area(mode)]
    await add_entry()
    entity_id = _panel(hass)

    reader.feed_data(_alm())
    await _until(lambda: _state(hass, entity_id) == "triggered")
    await _poll(hass, fake)
    assert _state(hass, entity_id) == "triggered"
    assert _attrs(hass, entity_id)["alarm_device"] == "84d3"

    fake.messages["DfGetAreas"] = [_area()]
    await _poll(hass, fake, 2)
    assert _state(hass, entity_id) == "disarmed"
    assert "alarm_device" not in _attrs(hass, entity_id)


@pytest.mark.parametrize(
    ("reset", "state"),
    [
        ("disarm", "disarmed"),
        ("arm", "armed_away"),
        ("home", "armed_home"),
        ("alarm_disarm", "disarmed"),
        ("alarm_arm_away", "armed_away"),
    ],
)
async def test_always_alarm_device_while_disarmed(
    hass: HomeAssistant, fake, add_entry, reset, state
):
    """撤防下永远告警的设备：取到 disarm 不解除，事件或 HA 里的操作才解除。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area()]
    await add_entry()
    entity_id = _panel(hass)

    reader.feed_data(_alm())
    await _until(lambda: _state(hass, entity_id) == "triggered")
    await _poll(hass, fake)
    assert _state(hass, entity_id) == "triggered"
    assert _attrs(hass, entity_id)["alarm_device"] == "84d3"

    mode = {"armed_away": "arm", "armed_home": "home"}.get(state, "disarm")
    fake.messages["DfGetAreas"] = [_area(mode)]
    if reset.startswith("alarm_"):
        await _call(hass, reset, entity_id)
    else:
        reader.feed_data(_sys(reset))
    await _until(lambda: _state(hass, entity_id) == state)
    assert "alarm_device" not in _attrs(hass, entity_id)


@pytest.mark.parametrize(
    ("service", "mode"),
    [
        ("alarm_disarm", "disarm"),
        ("alarm_arm_away", "arm"),
        ("alarm_arm_home", "home"),
        ("alarm_trigger", "alarm"),
    ],
)
async def test_main_area_cascades(
    hass: HomeAssistant, fake, add_entry, service, mode
):
    """主防区请求体同 p24 范例；子防区面板随整表重取更新并解除锁存。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_main_area(), _area()]
    await add_entry()
    reader.feed_data(_alm())
    await _until(lambda: _state(hass, _panel(hass)) == "triggered")
    fake.messages["DfGetAreas"] = [_main_area(mode), _area(mode)]

    await _call(hass, service, _panel(hass, "main"))

    assert fake.bodies("DfSwitchAreaMode")[0]["params"] == {
        "ty": "main",
        "id": "main",
        "mode": mode,
        "includeSubs": 1,
    }
    expected = _state(hass, _panel(hass, "main"))
    if mode == "alarm":
        expected = "triggered"
    assert _state(hass, _panel(hass)) == expected


async def test_alarm_event_refetches(hass: HomeAssistant, fake, add_entry):
    """告警事件（主文档 p70）触发重取，撤防后清掉告警来源。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("arm")]
    await add_entry()
    entity_id = _panel(hass)
    lc = f"{GATEWAY}/me/lc/sub/area1"

    fake.messages["DfGetAreas"] = [_area("alarm")]
    reader.feed_data(
        _elog(cgy="alm", cls="A", lvl=3, obj=f"{GATEWAY}/me/ep/84d3", lc=lc)
    )
    await _until(lambda: _state(hass, entity_id) == "triggered")
    assert _attrs(hass, entity_id)["alarm_device"] == "84d3"
    assert _attrs(hass, entity_id)["alarm_io"] == "A"

    fake.messages["DfGetAreas"] = [_area()]
    reader.feed_data(_elog(cgy="sys", cls="disarm", lvl=0, obj="7722454", lc=lc))
    await _until(lambda: _state(hass, entity_id) == "disarmed")
    assert "alarm_device" not in _attrs(hass, entity_id)


async def test_push_loss_refetches_on_resync(hass: HomeAssistant, fake, add_entry):
    """推送断开时保留状态且可用，恢复后补取。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area()]
    await add_entry()
    entity_id = _panel(hass)

    reader.feed_eof()
    await _until(lambda: len(fake.bodies("EpConfigAgt")) >= 3)
    assert _state(hass, entity_id) == "disarmed"

    fake.messages["DfGetAreas"] = [_area("home")]
    fake.queue(AUTH_OK)
    await _until(lambda: _state(hass, entity_id) == "armed_home")


@pytest.mark.parametrize(
    ("message", "code"), [([], 0), ("success", 10010), ("success", 10008)]
)
async def test_no_areas_or_query_failure(
    hass: HomeAssistant, fake, add_entry, message, code
):
    """没有防区、网关不支持或查询失败：条目照常加载，不建警报实体。"""
    fake.messages["DfGetAreas"] = message
    fake.codes["DfGetAreas"] = code
    entry = await add_entry()

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.async_entity_ids(PANEL) == []
    assert _state(hass, _switch(hass, WEB_GATEWAY)) == "on"


@pytest.mark.parametrize(
    ("target", "alarm_area"),
    [("area1", "area1"), ("main", "area1"), ("main", "main")],
)
async def test_alarm_during_arm_command_stays_triggered(
    hass: HomeAssistant, fake, add_entry, target, alarm_area
):
    """布防（含主防区级联）请求途中到达告警：保持触发与告警来源。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_main_area(), _area()]
    await add_entry()
    target_id = _panel(hass, target)
    alarm_id = _panel(hass, alarm_area)

    async def on_switch(_body):
        reader.feed_data(_alm(alarm_area, me="84d3", cls="TR"))
        await _until(lambda: _state(hass, alarm_id) == "triggered")
        fake.messages["DfGetAreas"] = [_main_area("arm"), _area("arm")]

    _intercept_post(fake, "DfSwitchAreaMode", on_switch)
    await _call(hass, "alarm_arm_away", target_id)
    await _poll(hass, fake, 1)

    assert _state(hass, alarm_id) == "triggered"
    assert _attrs(hass, alarm_id)["alarm_device"] == "84d3"
    assert _attrs(hass, alarm_id)["alarm_io"] == "TR"
    if target != alarm_area:
        assert _state(hass, target_id) == "armed_away"


async def test_pre_command_latch_clears_but_in_flight_alarm_stays(
    hass: HomeAssistant, fake, add_entry
):
    """命令前已有锁存正常解除，同一次主防区命令途中新到的子防区告警保留。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [
        _main_area(),
        _area("disarm", "area1"),
        _area("disarm", "area2"),
    ]
    await add_entry()
    area1_id, area2_id = _panel(hass, "area1"), _panel(hass, "area2")

    reader.feed_data(_alm("area1", me="1111", cls="A"))
    await _until(lambda: _state(hass, area1_id) == "triggered")

    async def on_switch(_body):
        reader.feed_data(_alm("area2", me="2222", cls="M"))
        await _until(lambda: _state(hass, area2_id) == "triggered")
        fake.messages["DfGetAreas"] = [
            _main_area("arm"),
            _area("arm", "area1"),
            _area("arm", "area2"),
        ]

    _intercept_post(fake, "DfSwitchAreaMode", on_switch)
    await _call(hass, "alarm_arm_away", _panel(hass, "main"))

    assert _state(hass, _panel(hass, "main")) == "armed_away"
    assert _state(hass, area1_id) == "armed_away"
    assert "alarm_device" not in _attrs(hass, area1_id)
    assert _state(hass, area2_id) == "triggered"
    assert _attrs(hass, area2_id)["alarm_device"] == "2222"
    assert _attrs(hass, area2_id)["alarm_io"] == "M"


@pytest.mark.parametrize(
    ("initial_mode", "expected_state"),
    [("arm", "disarmed"), ("disarm", "triggered")],
)
async def test_alarm_during_disarm_armed_clears_but_disarmed_stays(
    hass: HomeAssistant, fake, add_entry, initial_mode, expected_state
):
    """撤防途中到达布防期迟到告警重取 disarm 后解除，撤防期永远告警不解除。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area(initial_mode)]
    await add_entry()
    entity_id = _panel(hass)

    async def on_switch(_body):
        reader.feed_data(_alm("area1", me="84d3", cls="A"))
        await _until(lambda: _state(hass, entity_id) == "triggered")
        fake.messages["DfGetAreas"] = [_area("disarm")]

    _intercept_post(fake, "DfSwitchAreaMode", on_switch)
    await _call(hass, "alarm_disarm", entity_id)
    await _poll(hass, fake, 1)

    assert _state(hass, entity_id) == expected_state
    if expected_state == "triggered":
        assert _attrs(hass, entity_id)["alarm_device"] == "84d3"
        assert _attrs(hass, entity_id)["alarm_io"] == "A"
    else:
        assert "alarm_device" not in _attrs(hass, entity_id)


@pytest.mark.parametrize("trigger", ["sys_event", "ha_command", "ha_main_command"])
async def test_always_alarm_in_disarm_refetch_window_stays_triggered(
    hass: HomeAssistant, fake, add_entry, trigger
):
    """撤防后、重取未返回前到达永远告警，随后重取到 disarm 仍保持触发。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_main_area("arm"), _area("arm")]
    await add_entry()
    area1_id = _panel(hass, "area1")

    fetch_started = asyncio.Event()
    release_fetch = asyncio.Event()

    async def on_fetch(_body):
        fetch_started.set()
        await release_fetch.wait()

    _intercept_post(fake, "DfGetAreas", on_fetch)
    before = len(fake.bodies("DfGetAreas"))
    cmd_task = None
    try:
        if trigger == "sys_event":
            reader.feed_data(_sys("disarm", "area1"))
        elif trigger == "ha_command":
            cmd_task = asyncio.create_task(_call(hass, "alarm_disarm", area1_id))
        else:
            cmd_task = asyncio.create_task(
                _call(hass, "alarm_disarm", _panel(hass, "main"))
            )
        await asyncio.wait_for(fetch_started.wait(), timeout=5)

        reader.feed_data(_alm("area1", me="84d3", cls="A"))
        await _until(lambda: _state(hass, area1_id) == "triggered")

        fake.messages["DfGetAreas"] = [_main_area("disarm"), _area("disarm")]
        release_fetch.set()
        if cmd_task is not None:
            await cmd_task
        await _until(lambda: len(fake.bodies("DfGetAreas")) >= before + 2)
    finally:
        release_fetch.set()

    await _poll(hass, fake, 1)
    assert _state(hass, area1_id) == "triggered"
    assert _attrs(hass, area1_id)["alarm_device"] == "84d3"
    assert _attrs(hass, area1_id)["alarm_io"] == "A"
    if trigger == "ha_main_command":
        assert _state(hass, _panel(hass, "main")) == "disarmed"


async def test_failed_sys_event_keeps_latch_sources_and_quiet_mode(
    hass: HomeAssistant, fake, add_entry
):
    """info=1 的失败撤防事件不解除锁存、不清来源、不改静默模式、不立即未知。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("arm", "area1"), _area("arm", "area2")]
    await add_entry()
    area1_id, area2_id = _panel(hass, "area1"), _panel(hass, "area2")

    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_alm("area1", me="84d3", cls="A"))
    await _until(lambda: _state(hass, area1_id) == "triggered")
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)

    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_sys("disarm", "area1", info="1"))
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)

    assert _state(hass, area1_id) == "triggered"
    assert _attrs(hass, area1_id)["alarm_device"] == "84d3"
    assert _attrs(hass, area1_id)["alarm_io"] == "A"

    fake.codes["DfGetAreas"] = 10008
    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_sys("disarm", "area2", info="1"))
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)
    assert _state(hass, area2_id) == "armed_away"

    fake.codes["DfGetAreas"] = 0
    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_alm("area2", me="9999", cls="M"))
    await _until(lambda: _state(hass, area2_id) == "triggered")
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)

    fake.messages["DfGetAreas"] = [_area("arm", "area1"), _area("disarm", "area2")]
    await _poll(hass, fake, 1)

    assert _state(hass, area2_id) == "disarmed"
    assert "alarm_device" not in _attrs(hass, area2_id)
    assert _state(hass, area1_id) == "triggered"
    assert _attrs(hass, area1_id)["alarm_device"] == "84d3"


@pytest.mark.parametrize(
    ("recovered", "expected"), [("disarm", "disarmed"), ("arm", "armed_away")]
)
async def test_polled_alarm_holds_while_stale_and_recovers(
    hass: HomeAssistant, fake, add_entry, recovered, expected
):
    """仅靠轮询读到的 mode=alarm 断网后保持触发，恢复读到其他模式后切换。"""
    fake.messages["DfGetAreas"] = [_area("alarm")]
    await add_entry()
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "triggered"

    fake.codes["DfGetAreas"] = 10008
    await _poll(hass, fake, 1)
    assert _state(hass, entity_id) == "triggered"
    await _poll(hass, fake, 2)
    assert _state(hass, entity_id) == "triggered"
    assert _attrs(hass, entity_id)["mode"] is None

    fake.codes["DfGetAreas"] = 0
    fake.messages["DfGetAreas"] = [_area(recovered)]
    await _poll(hass, fake, 3)
    assert _state(hass, entity_id) == expected
    assert _attrs(hass, entity_id)["mode"] == recovered


async def test_polled_alarm_disarm_with_failed_refetch_is_unknown(
    hass: HomeAssistant, fake, add_entry
):
    """轮询得到的 mode=alarm 在 HA 撤防成功但重取失败时显示未知。"""
    fake.messages["DfGetAreas"] = [_area("alarm")]
    await add_entry()
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "triggered"

    fake.codes["DfGetAreas"] = 10008
    await _call(hass, "alarm_disarm", entity_id)

    assert _state(hass, entity_id) == "unknown"
    assert _attrs(hass, entity_id)["mode"] is None


async def test_command_timeout_with_failed_refetch_is_unknown(
    hass: HomeAssistant, fake, add_entry
):
    """命令超时且紧接着重取失败：抛错并立即显示未知。"""
    fake.messages["DfGetAreas"] = [_area("arm")]
    await add_entry()
    entity_id = _panel(hass)

    async def on_timeout(_body):
        raise TimeoutError("timed out")

    _intercept_post(fake, "DfSwitchAreaMode", on_timeout)
    fake.codes["DfGetAreas"] = 10008

    with pytest.raises(HomeAssistantError):
        await _call(hass, "alarm_disarm", entity_id)

    assert _state(hass, entity_id) == "unknown"
    assert _attrs(hass, entity_id)["mode"] is None


async def test_command_timeout_updates_when_gateway_switched(
    hass: HomeAssistant, fake, add_entry
):
    """命令超时但网关实际已切换：抛错且面板重取后更新为新模式。"""
    fake.messages["DfGetAreas"] = [_area("disarm")]
    await add_entry()
    entity_id = _panel(hass)

    async def on_timeout(_body):
        fake.messages["DfGetAreas"] = [_area("arm")]
        raise TimeoutError("timed out")

    _intercept_post(fake, "DfSwitchAreaMode", on_timeout)

    with pytest.raises(HomeAssistantError):
        await _call(hass, "alarm_arm_away", entity_id)

    assert _state(hass, entity_id) == "armed_away"


async def test_external_sys_event_single_refetch_failure_is_unknown(
    hass: HomeAssistant, fake, add_entry
):
    """外部有效 sys 撤防后重取首次失败立即未知；平时单次失败保持，锁存优先。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("arm", "area1"), _area("arm", "area2")]
    await add_entry()
    area1_id, area2_id = _panel(hass, "area1"), _panel(hass, "area2")

    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_alm("area2", me="84d3"))
    await _until(lambda: _state(hass, area2_id) == "triggered")
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)

    fake.codes["DfGetAreas"] = 10008
    await _poll(hass, fake, 1)
    assert _state(hass, area1_id) == "armed_away"
    assert _state(hass, area2_id) == "triggered"

    fake.codes["DfGetAreas"] = 0
    await _poll(hass, fake, 2)
    assert _state(hass, area1_id) == "armed_away"

    fake.codes["DfGetAreas"] = 10008
    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_sys("disarm", "area1"))
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await _until(lambda: _state(hass, area1_id) == "unknown")
    assert _attrs(hass, area1_id)["mode"] is None
    assert _state(hass, area2_id) == "triggered"


async def test_in_flight_poll_after_external_disarm_keeps_always_alarm(
    hass: HomeAssistant, fake, add_entry
):
    """在途 60 秒轮询返回旧 arm 不倒灌静默模式，窗口内永远告警保持触发。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("arm")]
    entry = await add_entry()
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "armed_away"

    poll_started = asyncio.Event()
    release_poll = asyncio.Event()
    urgent_started = asyncio.Event()
    release_urgent = asyncio.Event()
    calls = 0

    async def on_fetch(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            poll_started.set()
            await release_poll.wait()
            fake.messages["DfGetAreas"] = [_area("arm")]
        elif calls == 2:
            urgent_started.set()
            await release_urgent.wait()
            fake.messages["DfGetAreas"] = [_area("disarm")]
        else:
            fake.messages["DfGetAreas"] = [_area("disarm")]

    _intercept_post(fake, "DfGetAreas", on_fetch)
    before = len(fake.bodies("DfGetAreas"))

    with _watch_area_events(hass, entry.entry_id) as events:
        try:
            await _tick(hass, 1)
            await asyncio.wait_for(poll_started.wait(), timeout=5)

            reader.feed_data(_sys("disarm", "area1"))
            await _until(lambda: len(events) == 1)

            release_poll.set()
            await asyncio.wait_for(urgent_started.wait(), timeout=5)

            reader.feed_data(_alm("area1", me="84d3", cls="A"))
            await _until(lambda: _state(hass, entity_id) == "triggered")
            await _until(lambda: len(events) == 2)

            release_urgent.set()
            await _until(lambda: len(fake.bodies("DfGetAreas")) >= before + 3)
        finally:
            release_poll.set()
            release_urgent.set()

    await _poll(hass, fake, 2)
    assert _state(hass, entity_id) == "triggered"
    assert _attrs(hass, entity_id)["alarm_device"] == "84d3"
    assert _attrs(hass, entity_id)["alarm_io"] == "A"


async def test_in_flight_alarm_poll_after_external_disarm_does_not_revive_hold(
    hass: HomeAssistant, fake, add_entry
):
    """仅轮询 mode=alarm 下外部 sys 撤防，在途旧 alarm 轮询不复活保持。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("alarm")]
    entry = await add_entry()
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "triggered"

    poll_started = asyncio.Event()
    release_poll = asyncio.Event()
    calls = 0

    async def on_fetch(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            poll_started.set()
            await release_poll.wait()
            fake.codes["DfGetAreas"] = 0
            fake.messages["DfGetAreas"] = [_area("alarm")]
        else:
            fake.codes["DfGetAreas"] = 10008

    _intercept_post(fake, "DfGetAreas", on_fetch)
    before = len(fake.bodies("DfGetAreas"))

    with _watch_area_events(hass, entry.entry_id) as events:
        try:
            await _tick(hass, 1)
            await asyncio.wait_for(poll_started.wait(), timeout=5)

            reader.feed_data(_sys("disarm", "area1"))
            await _until(lambda: len(events) == 1)

            release_poll.set()
            await _until(lambda: len(fake.bodies("DfGetAreas")) >= before + 2)
        finally:
            release_poll.set()

    await _until(lambda: _state(hass, entity_id) == "unknown")
    assert _attrs(hass, entity_id)["mode"] is None


async def test_stale_command_refetch_after_external_disarm_keeps_unknown(
    hass: HomeAssistant, fake, add_entry
):
    """HA 布防后在途重取晚于外部撤防失败返回，不把 unknown 翻回 armed_away。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("disarm")]
    entry = await add_entry()
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "disarmed"

    cmd_fetch_started = asyncio.Event()
    release_cmd_fetch = asyncio.Event()
    calls = 0

    async def on_fetch(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            cmd_fetch_started.set()
            await release_cmd_fetch.wait()
            fake.codes["DfGetAreas"] = 0
            fake.messages["DfGetAreas"] = [_area("arm")]
        else:
            fake.codes["DfGetAreas"] = 10008

    _intercept_post(fake, "DfGetAreas", on_fetch)
    cmd_task = None

    with _watch_area_events(hass, entry.entry_id) as events:
        try:
            cmd_task = asyncio.create_task(_call(hass, "alarm_arm_away", entity_id))
            await asyncio.wait_for(cmd_fetch_started.wait(), timeout=5)

            reader.feed_data(_sys("disarm", "area1"))
            await _until(lambda: len(events) == 1)
            await _until(lambda: _state(hass, entity_id) == "unknown")
            assert _attrs(hass, entity_id)["mode"] is None

            release_cmd_fetch.set()
            await cmd_task
        finally:
            release_cmd_fetch.set()
            if cmd_task is not None and not cmd_task.done():
                await asyncio.gather(cmd_task, return_exceptions=True)

    assert _state(hass, entity_id) == "unknown"
    assert _attrs(hass, entity_id)["mode"] is None


@pytest.mark.parametrize(
    ("mode", "expected"), [("disarm", "disarmed"), ("arm", "armed_away")]
)
async def test_removed_area_clears_latch_and_sources_on_reappear(
    hass: HomeAssistant, fake, add_entry, mode, expected
):
    """防区锁存告警后从 DfGetAreas 消失，同 Id 重现不残留幽灵 triggered 与来源。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area(mode)]
    await add_entry()
    entity_id = _panel(hass)

    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_alm("area1", me="84d3", cls="A"))
    await _until(lambda: _state(hass, entity_id) == "triggered")
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await hass.async_block_till_done(wait_background_tasks=False)
    assert _attrs(hass, entity_id)["alarm_device"] == "84d3"
    assert _attrs(hass, entity_id)["alarm_io"] == "A"

    fake.messages["DfGetAreas"] = []
    await _poll(hass, fake, 1)
    await _until(lambda: _state(hass, entity_id) == "unavailable")

    fake.messages["DfGetAreas"] = [_area(mode)]
    await _poll(hass, fake, 2)
    await _until(lambda: _state(hass, entity_id) != "unavailable")
    assert _state(hass, entity_id) == expected
    assert "alarm_device" not in _attrs(hass, entity_id)
    assert "alarm_io" not in _attrs(hass, entity_id)


async def test_removed_armed_area_reappears_disarmed_keeps_early_always_alarm(
    hass: HomeAssistant, fake, add_entry
):
    """防区原为 arm，消失后同 Id 以 disarm 恢复且首次轮询前触发永远告警保持触发。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("arm")]
    await add_entry()
    entity_id = _panel(hass)
    assert _state(hass, entity_id) == "armed_away"

    fake.messages["DfGetAreas"] = []
    await _poll(hass, fake, 1)
    await _until(lambda: _state(hass, entity_id) == "unavailable")

    fake.messages["DfGetAreas"] = [_area("disarm")]
    count = len(fake.bodies("DfGetAreas"))
    reader.feed_data(_alm("area1", me="84d3", cls="A"))
    await _until(lambda: len(fake.bodies("DfGetAreas")) > count)
    await _until(lambda: _state(hass, entity_id) != "unavailable")

    await _poll(hass, fake, 2)
    assert _state(hass, entity_id) == "triggered"
    assert _attrs(hass, entity_id)["alarm_device"] == "84d3"
    assert _attrs(hass, entity_id)["alarm_io"] == "A"


async def test_in_flight_empty_poll_keeps_new_area_early_alarm(
    hass: HomeAssistant, fake, add_entry
):
    """旧空表轮询在途期间新建防区提前收到告警，旧空表返回不误清锁存。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_area("disarm", "area1")]
    entry = await add_entry()

    poll_started = asyncio.Event()
    release_poll = asyncio.Event()
    calls = 0

    async def on_fetch(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            poll_started.set()
            await release_poll.wait()
            fake.messages["DfGetAreas"] = []
        else:
            fake.messages["DfGetAreas"] = [_area("disarm", "area2")]

    _intercept_post(fake, "DfGetAreas", on_fetch)
    before = len(fake.bodies("DfGetAreas"))

    with _watch_area_events(hass, entry.entry_id) as events:
        try:
            await _tick(hass, 1)
            await asyncio.wait_for(poll_started.wait(), timeout=5)

            reader.feed_data(_alm("area2", me="9999", cls="M"))
            await _until(lambda: len(events) == 1)

            release_poll.set()
            await _until(lambda: len(fake.bodies("DfGetAreas")) >= before + 2)
        finally:
            release_poll.set()

    await _until(lambda: _panel(hass, "area2") is not None)
    area2_id = _panel(hass, "area2")
    await _until(lambda: hass.states.get(area2_id) is not None)
    await _poll(hass, fake, 2)
    assert _state(hass, area2_id) == "triggered"
    assert _attrs(hass, area2_id)["alarm_device"] == "9999"
    assert _attrs(hass, area2_id)["alarm_io"] == "M"


async def test_main_cascade_does_not_revive_removed_sub_area_quiet_mode(
    hass: HomeAssistant, fake, add_entry
):
    """子防区已从 DfGetAreas 消失后，主防区布防级联不把旧子防区写回 _quiet_modes。"""
    reader = fake.queue(AUTH_OK)
    fake.messages["DfGetAreas"] = [_main_area("disarm"), _area("disarm", "area1")]
    entry = await add_entry()
    main_id = _panel(hass, "main")
    sub_id = _panel(hass, "area1")
    assert _state(hass, main_id) == "disarmed"
    assert _state(hass, sub_id) == "disarmed"

    fake.messages["DfGetAreas"] = [_main_area("disarm")]
    await _poll(hass, fake, 1)
    await _until(lambda: _state(hass, sub_id) == "unavailable")

    cmd_fetch_started = asyncio.Event()
    release_cmd_fetch = asyncio.Event()
    calls = 0

    async def on_fetch(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            cmd_fetch_started.set()
            await release_cmd_fetch.wait()
        fake.messages["DfGetAreas"] = [_main_area("arm"), _area("disarm", "area1")]

    _intercept_post(fake, "DfGetAreas", on_fetch)
    cmd_task = None

    with _watch_area_events(hass, entry.entry_id) as events:
        try:
            cmd_task = asyncio.create_task(_call(hass, "alarm_arm_away", main_id))
            await asyncio.wait_for(cmd_fetch_started.wait(), timeout=5)

            reader.feed_data(_alm("area1", me="84d3", cls="A"))
            await _until(lambda: len(events) == 1)

            release_cmd_fetch.set()
            await cmd_task
        finally:
            release_cmd_fetch.set()
            if cmd_task is not None and not cmd_task.done():
                await asyncio.gather(cmd_task, return_exceptions=True)

    await _poll(hass, fake, 2)
    assert _state(hass, main_id) == "armed_away"
    assert _state(hass, sub_id) == "triggered"
    assert _attrs(hass, sub_id)["alarm_device"] == "84d3"
    assert _attrs(hass, sub_id)["alarm_io"] == "A"
