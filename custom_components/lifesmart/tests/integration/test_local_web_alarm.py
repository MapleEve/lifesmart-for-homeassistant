"""安防防区：从接口应答与推送事件到实体状态，从警报面板动作到请求体。

页码出处：DEFED 分册；主文档《智慧中心本地 web 服务接口》另行注明。标识为合成值。
"""

import pytest
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntityFeature,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.lifesmart.core.const import DOMAIN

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
    """网关拒绝布防时报错，状态不变（错误码见主文档 p7）。"""
    fake.messages["DfGetAreas"] = [_area()]
    await add_entry()
    fake.codes["DfSwitchAreaMode"] = 10013

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "alarm_arm_away", _panel(hass))

    assert err.value.translation_key == "api_error"
    assert "10013" in err.value.translation_placeholders["error"]
    assert _state(hass, _panel(hass)) == "disarmed"
    assert PASSWORD not in caplog.text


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
