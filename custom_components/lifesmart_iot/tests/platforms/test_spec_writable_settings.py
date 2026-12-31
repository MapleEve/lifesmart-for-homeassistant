"""
可写设置逐项读写测试：指示灯、调光与联动、面板按键、夜灯、动态感应、警铃、噪音、
净化器模式、智能报警器。

依据：规格基线 PDF v2.32 p14-17（SL_SW_DM1）、p24（SL_SW_NS6）、p35（SL_LI_IR、
SL_P_IR）、p42（SL_P_RM）、p44（SL_DF_SR）、p46-47（SL_SC_CN）、p49
（OD_MFRESH_M8088）、p70（SL_ALM）、p80（超级碗 Mini 版名称）。

下发值一律按 PDF 的位定义手算，不引用本集成的配置。每条命令都从 HA 服务触发。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.siren import DOMAIN as SIREN_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.client.local_tcp_client import LifeSmartTCPClient
from custom_components.lifesmart_iot.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart_iot.core.client.protocol import LifeSmartPacketFactory
from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.helpers import generate_unique_id, push_signal

from ..conftest import _setup_integration_platform_generic
from ..utils.helpers import get_loaded_entry_id

# p15-16：P5 最大亮度 150、最小亮度 50；P6 锁定时间码 60
P5_VAL = (150 << 24) | (50 << 16)
P6_VAL = 60
# p14：开灯 50、关灯 25
INDICATOR_VAL = 12825
# p24：P1~P6 依次为 0、1、2、3、4、15
PANEL_VAL = 0x00F43210
# p42：灵敏度 4、锁定时间码 16
RADAR_VAL = (4 << 8) | 16
# p44：时长 10 秒、音量 200、音频 1
SIREN_VAL = (100 << 16) | (200 << 8) | 1
# p46：缺省 AA 20、BB 10、CC 6、DD 70
THRESHOLD_VAL = 336201286
# p47：时长 10 秒、音量 50、音频 1
NOISE_ALARM_VAL = (100 << 16) | (50 << 8) | 1
# p70：按时间 10 秒、音量级别 5、音频 3
ALARM_VAL = (10 << 16) | (0x50 << 8) | 3


def _device(devtype: str, data: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "agt": "hub_settings",
        "me": devtype.lower(),
        "devtype": devtype,
        "name": devtype,
        "data": data,
        "stat": 1,
        "ver": "0.0.0.7",
        **extra,
    }


def _devices() -> list[dict[str, Any]]:
    return [
        _device(
            "SL_SW_DM1",
            {
                "P1": {"type": 0x81, "val": 64},
                "P2": {"type": 0x81, "val": INDICATOR_VAL},
                "P5": {"type": 0xCE, "val": P5_VAL},
                "P6": {"type": 0xCE, "val": P6_VAL},
            },
            fullCls="SL_SW_DM1_V1",
        ),
        _device("SL_SW_NS6", {"P7": {"type": 0x80, "val": PANEL_VAL}}),
        _device("SL_LI_IR", {"P3": {"type": 0x80, "val": 127}}),
        _device("SL_P_RM", {"P2": {"type": 0x80, "val": RADAR_VAL}}),
        _device("SL_DF_SR", {"P1": {"type": 0x80, "val": SIREN_VAL}}),
        _device(
            "SL_SC_CN",
            {
                "P2": {"type": 0x80, "val": THRESHOLD_VAL},
                "P3": {"type": 0x80, "val": NOISE_ALARM_VAL},
            },
        ),
        _device("OD_MFRESH_M8088", {"RM": {"type": 0x80, "val": 0}}),
        _device(
            "SL_ALM",
            {
                "P1": {"type": 0x80, "val": ALARM_VAL},
                "P2": {"type": 0x81, "val": 0xF0},
            },
        ),
        # p35：922 射频版本才上报 P2
        _device("SL_P_IR", {"P2": {"type": 0x81, "val": 1}}, fullCls="SL_P_IR_V2"),
    ]


@pytest.fixture
def devices() -> list[dict[str, Any]]:
    return _devices()


@pytest.fixture
async def setup_settings(
    hass: HomeAssistant,
    mock_config_entry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    devices: list[dict[str, Any]],
):
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        devices,
        "writable_settings",
    ):
        yield result


def _by_type(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    return next(device for device in devices if device["devtype"] == devtype)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], key: str
) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        domain,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], key),
    )
    assert entity_id is not None, f"{device['devtype']} 的 {domain}.{key} 应已注册"
    return entity_id


async def _push(
    hass: HomeAssistant, device: dict[str, Any], io_key: str, io: dict[str, Any]
) -> None:
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(
        hass, push_signal(get_loaded_entry_id(hass), unique_id), dict(io)
    )
    await hass.async_block_till_done()


async def _set(hass: HomeAssistant, domain: str, entity_id: str, value: Any) -> None:
    service, field = (
        ("select_option", "option")
        if domain == SELECT_DOMAIN
        else ("set_value", "value")
    )
    await hass.services.async_call(
        domain,
        service,
        {ATTR_ENTITY_ID: entity_id, field: value},
        blocking=True,
    )


# (devtype, domain, 实体键, IO, 设置值, type, val, 掉电保存)
WRITE_CASES = [
    # p14、p23：type=223，bit8-15 开灯、bit0-7 关灯
    ("SL_SW_DM1", NUMBER_DOMAIN, "P2_on_brightness", "P2", 60, 223, 15385, False),
    ("SL_SW_DM1", NUMBER_DOMAIN, "P2_off_brightness", "P2", 30, 223, 12830, False),
    # p15、p17：type 取当前值，nonVolatile=1
    ("SL_SW_DM1", SELECT_DOMAIN, "P5_dimming_type", "P5", "hz_60", 0xCE, P5_VAL | 2, True),
    ("SL_SW_DM1", SELECT_DOMAIN, "P5_dimming_speed", "P5", "x1", 0xCE, P5_VAL | 0x0C, True),
    ("SL_SW_DM1", SELECT_DOMAIN, "P5_sensitivity", "P5", "low", 0xCE, P5_VAL | 0x30, True),
    ("SL_SW_DM1", SELECT_DOMAIN, "P5_keep_default_brightness", "P5", "enabled", 0xCE, P5_VAL | 0x100, True),
    ("SL_SW_DM1", NUMBER_DOMAIN, "P5_default_brightness", "P5", 64, 0xCE, P5_VAL | (64 << 8), True),
    ("SL_SW_DM1", NUMBER_DOMAIN, "P5_min_brightness", "P5", 60, 0xCE, (150 << 24) | (60 << 16), True),
    ("SL_SW_DM1", NUMBER_DOMAIN, "P5_max_brightness", "P5", 100, 0xCE, (100 << 24) | (50 << 16), True),
    # p16：秒数 = 码 * 4 + 2；bit24-26 联动
    ("SL_SW_DM1", NUMBER_DOMAIN, "P6_lock_time", "P6", 10, 0xCE, 2, True),
    ("SL_SW_DM1", SELECT_DOMAIN, "P6_motion_turns_on", "P6", "enabled", 0xCE, P6_VAL | (1 << 24), True),
    ("SL_SW_DM1", SELECT_DOMAIN, "P6_motion_end_turns_off", "P6", "enabled", 0xCE, P6_VAL | (1 << 25), True),
    ("SL_SW_DM1", SELECT_DOMAIN, "P6_motion_keeps_brightness", "P6", "enabled", 0xCE, P6_VAL | (1 << 26), True),
    # p24：type=0xff，其他五个按键不变
    ("SL_SW_NS6", SELECT_DOMAIN, "P7_key1", "P7", "relay_l2", 0xFF, 0x00F43212, True),
    ("SL_SW_NS6", SELECT_DOMAIN, "P7_key2", "P7", "auto_off_20s", 0xFF, 0x00F43240, True),
    ("SL_SW_NS6", SELECT_DOMAIN, "P7_key3", "P7", "no_auto_off", 0xFF, 0x00F43F10, True),
    ("SL_SW_NS6", SELECT_DOMAIN, "P7_key4", "P7", "auto_off_170s", 0xFF, 0x00F4E210, True),
    ("SL_SW_NS6", SELECT_DOMAIN, "P7_key5", "P7", "auto_off_5s", 0xFF, 0x00F03210, True),
    ("SL_SW_NS6", SELECT_DOMAIN, "P7_key6", "P7", "relay_l1", 0xFF, 0x00143210, True),
    # p35：五档 0、63、127、195、255
    ("SL_LI_IR", SELECT_DOMAIN, "P3", "P3", "off", 0xCF, 0, False),
    ("SL_LI_IR", SELECT_DOMAIN, "P3", "P3", "level_1", 0xCF, 63, False),
    ("SL_LI_IR", SELECT_DOMAIN, "P3", "P3", "level_3", 0xCF, 195, False),
    ("SL_LI_IR", SELECT_DOMAIN, "P3", "P3", "level_4", 0xCF, 255, False),
    # p42：锁定时间 = 码 * 4；灵敏度只写 bit8-15
    ("SL_P_RM", NUMBER_DOMAIN, "P2_lock_time", "P2", 32, 0xDF, 0x0408, False),
    ("SL_P_RM", NUMBER_DOMAIN, "P2_sensitivity", "P2", 10, 0xDF, 0x0A10, False),
    # p44：只改设置时 type 保持当前值
    ("SL_DF_SR", NUMBER_DOMAIN, "P1_duration", "P1", 5, 0x80, (50 << 16) | (200 << 8) | 1, False),
    ("SL_DF_SR", NUMBER_DOMAIN, "P1_volume", "P1", 255, 0x80, (100 << 16) | (255 << 8) | 1, False),
    ("SL_DF_SR", SELECT_DOMAIN, "P1_tone", "P1", "alarm", 0x80, (100 << 16) | (200 << 8) | 2, False),
    # p46：type=255；门限改 65 时其余三项不变
    ("SL_SC_CN", NUMBER_DOMAIN, "P2_threshold", "P2", 65, 0xFF, 336201281, False),
    ("SL_SC_CN", NUMBER_DOMAIN, "P2_over_count", "P2", 7, 0xFF, (20 << 24) | (10 << 16) | (7 << 8) | 70, False),
    ("SL_SC_CN", NUMBER_DOMAIN, "P2_sample_count", "P2", 12, 0xFF, (20 << 24) | (12 << 16) | (6 << 8) | 70, False),
    ("SL_SC_CN", NUMBER_DOMAIN, "P2_alarm_duration", "P2", 5, 0xFF, (10 << 24) | (10 << 16) | (6 << 8) | 70, False),
    # p47
    ("SL_SC_CN", NUMBER_DOMAIN, "P3_duration", "P3", 5, 0x80, (50 << 16) | (50 << 8) | 1, False),
    ("SL_SC_CN", NUMBER_DOMAIN, "P3_volume", "P3", 0, 0x80, (100 << 16) | 1, False),
    ("SL_SC_CN", SELECT_DOMAIN, "P3_tone", "P3", "test", 0x80, (100 << 16) | (50 << 8) | 0x7F, False),
    ("SL_SC_CN", SELECT_DOMAIN, "P3_tone", "P3", "custom", 0x80, (100 << 16) | (50 << 8) | 0xE0, False),
    # p49
    ("OD_MFRESH_M8088", SELECT_DOMAIN, "RM", "RM", "sleep", 0xCF, 5, False),
    ("OD_MFRESH_M8088", SELECT_DOMAIN, "RM", "RM", "fan_max", 0xCF, 4, False),
    # p70
    ("SL_ALM", SELECT_DOMAIN, "P1_duration_mode", "P1", "count", 0x80, ALARM_VAL | (1 << 31), False),
    ("SL_ALM", NUMBER_DOMAIN, "P1_duration", "P1", 20, 0x80, (20 << 16) | (0x50 << 8) | 3, False),
    ("SL_ALM", NUMBER_DOMAIN, "P1_volume", "P1", 7, 0x80, (10 << 16) | (0x70 << 8) | 3, False),
    ("SL_ALM", NUMBER_DOMAIN, "P1_tone", "P1", 9, 0x80, (10 << 16) | (0x50 << 8) | 9, False),
    ("SL_ALM", NUMBER_DOMAIN, "P2_volume", "P2", 5, 0x81, 0x50, False),
]
WRITE_IDS = [f"{case[0]}-{case[2]}-{case[4]}" for case in WRITE_CASES]
ENTITY_CASES = list(dict.fromkeys(case[:4] for case in WRITE_CASES))


@pytest.mark.usefixtures("setup_settings")
class TestSettingWrites:
    @pytest.mark.parametrize(
        ("devtype", "domain", "key", "io_key", "value", "cmd_type", "val", "keep"),
        WRITE_CASES,
        ids=WRITE_IDS,
    )
    async def test_write(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
        domain: str,
        key: str,
        io_key: str,
        value: Any,
        cmd_type: int,
        val: int,
        keep: bool,
    ):
        device = _by_type(devices, devtype)
        entity_id = _entity_id(hass, domain, device, key)
        mock_client.async_send_single_command.reset_mock()

        await _set(hass, domain, entity_id, value)

        kwargs = {"non_volatile": True} if keep else {}
        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], io_key, cmd_type, val, **kwargs
        )

    @pytest.mark.parametrize(
        ("devtype", "domain", "key", "io_key"),
        # 整值写入的两项不依赖当前 val
        [c for c in ENTITY_CASES if c[0] not in ("SL_LI_IR", "OD_MFRESH_M8088")],
    )
    async def test_unknown_current_value_is_refused(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
        domain: str,
        key: str,
        io_key: str,
    ):
        """当前值与 type 未知（无效数据 p86）时拒绝下发，给出已翻译的错误键。"""
        device = _by_type(devices, devtype)
        entity_id = _entity_id(hass, domain, device, key)
        value = next(c[4] for c in WRITE_CASES if c[:3] == (devtype, domain, key))
        await _push(hass, device, io_key, {"type": 0x1E, "val": "bad"})
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(ServiceValidationError) as exc_info:
            await _set(hass, domain, entity_id, value)

        assert exc_info.value.translation_key == "io_state_unknown"
        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize(
        "io",
        [{"val": "bad"}, {"val": None}, {"type": "x"}, {}, {"type": 0x1F, "val": 1}],
        ids=["string", "none", "bad-type", "empty", "invalid"],
    )
    @pytest.mark.parametrize(("devtype", "domain", "key", "io_key"), ENTITY_CASES)
    async def test_bad_push_does_not_raise(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        domain: str,
        key: str,
        io_key: str,
        io: dict[str, Any],
    ):
        device = _by_type(devices, devtype)
        entity_id = _entity_id(hass, domain, device, key)

        await _push(hass, device, io_key, io)

        assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(
        ("devtype", "domain", "key", "value"),
        [
            ("SL_SW_DM1", NUMBER_DOMAIN, "P2_on_brightness", 60),
            ("SL_SW_NS6", SELECT_DOMAIN, "P7_key1", "relay_l2"),
        ],
        ids=["number", "select"],
    )
    async def test_failed_command_keeps_state(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        devtype: str,
        domain: str,
        key: str,
        value: Any,
    ):
        """下发返回非 0 时抛错，实体状态不变。"""
        entity_id = _entity_id(hass, domain, _by_type(devices, devtype), key)
        before = hass.states.get(entity_id).state
        mock_client.async_send_single_command.reset_mock()
        mock_client.async_send_single_command.return_value = -1

        with pytest.raises(HomeAssistantError):
            await _set(hass, domain, entity_id, value)

        mock_client.async_send_single_command.assert_called_once()
        assert hass.states.get(entity_id).state == before

    async def test_settings_are_config_entities(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        for devtype, domain, key, _ in ENTITY_CASES:
            entity_id = _entity_id(hass, domain, _by_type(devices, devtype), key)
            entry = er.async_get(hass).async_get(entity_id)
            assert entry.entity_category == "config", entity_id

    @pytest.mark.parametrize(
        ("val", "option"),
        [
            (0, "off"),
            (1, "level_1"),
            (63, "level_1"),
            (64, "level_2"),
            (127, "level_2"),
            (128, "level_3"),
            (195, "level_3"),
            (196, "level_4"),
            (255, "level_4"),
        ],
    )
    async def test_nightlight_reading_is_binned(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        val: int,
        option: str,
    ):
        """p35：读到的值按区间归为五档。"""
        device = _by_type(devices, "SL_LI_IR")
        await _push(hass, device, "P3", {"type": 0x80, "val": val})

        entity_id = _entity_id(hass, SELECT_DOMAIN, device, "P3")
        assert hass.states.get(entity_id).state == option

    async def test_knob_enable_is_read_only(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """p15：bit6-7 旋钮使能，00 为使能；建议不改，所以只给诊断传感器。"""
        device = _by_type(devices, "SL_SW_DM1")
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P5")
        assert hass.states.get(entity_id).state == "enabled"

        await _push(hass, device, "P5", {"type": 0xCE, "val": P5_VAL | 0x40})

        assert hass.states.get(entity_id).state == "disabled"

    async def test_custom_tone_keeps_reported_code(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """p47：0x80-0xFF 都是自定义模式，重选自定义不改设备上的模版。"""
        device = _by_type(devices, "SL_SC_CN")
        await _push(hass, device, "P3", {"type": 0x80, "val": 0xA7})
        entity_id = _entity_id(hass, SELECT_DOMAIN, device, "P3_tone")
        assert hass.states.get(entity_id).state == "custom"
        mock_client.async_send_single_command.reset_mock()

        await _set(hass, SELECT_DOMAIN, entity_id, "custom")

        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P3", 0x80, 0xA7
        )

    async def test_openapi_payload_is_non_volatile(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        """p24：云端 EpSet 带 nonVolatile=1。"""
        device = _by_type(devices, "SL_SW_NS6")
        entity_id = _entity_id(hass, SELECT_DOMAIN, device, "P7_key1")
        entity = hass.data["entity_components"][SELECT_DOMAIN].get_entity(entity_id)
        api_client = LifeSmartOpenAPIClient(
            hass,
            "cn2",
            "test_appkey",
            "test_apptoken",
            "test_usertoken",
            "test_userid",
            "test_password",
        )
        api_client._async_call_api = AsyncMock(
            return_value={"code": 0, "message": "success"}
        )
        entity._client = api_client

        await _set(hass, SELECT_DOMAIN, entity_id, "relay_l2")

        method, params = api_client._async_call_api.await_args.args
        assert method == "EpSet"
        assert params["nonVolatile"] == 1
        assert params["val"] == 0x00F43212

    async def test_local_client_rejects_non_volatile_without_packet(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        device = _by_type(devices, "SL_SW_NS6")
        entity_id = _entity_id(hass, SELECT_DOMAIN, device, "P7_key1")
        entity = hass.data["entity_components"][SELECT_DOMAIN].get_entity(entity_id)
        tcp_client = LifeSmartTCPClient("127.0.0.1", 8888, "user", "password")
        tcp_client._factory = MagicMock(spec=LifeSmartPacketFactory)
        tcp_client._send_packet = AsyncMock(return_value=0)
        entity._client = tcp_client

        with pytest.raises(HomeAssistantError) as exc_info:
            await _set(hass, SELECT_DOMAIN, entity_id, "relay_l2")

        assert exc_info.value.translation_key == "non_volatile_unsupported"
        tcp_client._send_packet.assert_not_called()


async def _siren(hass: HomeAssistant, service: str, entity_id: str, **data: Any):
    await hass.services.async_call(
        SIREN_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


@pytest.mark.usefixtures("setup_settings")
class TestSirenParameters:
    """p44：带参数播放用 type=0xff；音量 136-255；时长单位 0.1 秒。"""

    @pytest.mark.parametrize(
        ("data", "val"),
        [
            (
                {"duration": 5, "volume_level": 1.0, "tone": "alarm"},
                (50 << 16) | (255 << 8) | 2,
            ),
            ({"volume_level": 0.0}, (100 << 16) | (136 << 8) | 1),
            ({"duration": 30}, (300 << 16) | (200 << 8) | 1),
            ({"tone": 0}, (100 << 16) | (200 << 8)),
        ],
        ids=["all", "volume-min", "duration", "tone-code"],
    )
    async def test_turn_on_with_parameters(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        data: dict[str, Any],
        val: int,
    ):
        device = _by_type(devices, "SL_DF_SR")
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _siren(hass, "turn_on", entity_id, **data)

        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P1", 0xFF, val
        )
        assert hass.states.get(entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("current", "data", "val"),
        [
            # 当前音量 135 听不到，只给时长时音量改用 255
            (
                (100 << 16) | (135 << 8) | 2,
                {"duration": 5},
                (50 << 16) | (255 << 8) | 2,
            ),
            # 音频 0 为无，只给音量时改用 2（告警）
            ((100 << 16) | (200 << 8), {"volume_level": 1.0}, (100 << 16) | 0xFF02),
            # 时长 0，只给音频时改用 60 秒
            ((200 << 8) | 1, {"tone": "alarm"}, (600 << 16) | (200 << 8) | 2),
            # 三项当前值都无声，只给一项时补齐另外两项
            (0, {"duration": 5}, (50 << 16) | (255 << 8) | 2),
            # 当前音量 136 可发声，沿用
            (
                (100 << 16) | (136 << 8) | 1,
                {"duration": 5},
                (50 << 16) | (136 << 8) | 1,
            ),
            # 超过位段上限的时长截到上限
            (SIREN_VAL, {"duration": 7000}, (0xFFFF << 16) | (200 << 8) | 1),
        ],
        ids=["volume", "tone", "duration", "all-silent", "audible-kept", "clamped"],
    )
    async def test_omitted_parameters_stay_audible(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        current: int,
        data: dict[str, Any],
        val: int,
    ):
        device = _by_type(devices, "SL_DF_SR")
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        await _push(hass, device, "P1", {"type": 0x80, "val": current})
        mock_client.async_send_single_command.reset_mock()

        await _siren(hass, "turn_on", entity_id, **data)

        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P1", 0xFF, val
        )

    @pytest.mark.parametrize(
        ("io", "data", "val"),
        [
            # 当前值 1：时长 0、音量 0、音频 1，只有音频可发声
            ({"val": 1}, {"duration": 5}, (50 << 16) | (255 << 8) | 1),
            ({"val": 1}, {"volume_level": 0.0}, (600 << 16) | (136 << 8) | 1),
            ({"val": 1}, {"tone": "alarm"}, (600 << 16) | (255 << 8) | 2),
            ({"val": 0}, {"duration": 5}, (50 << 16) | (255 << 8) | 2),
            ({"val": 0}, {"volume_level": 0.0}, (600 << 16) | (136 << 8) | 2),
            ({"val": 0}, {"tone": "info"}, (600 << 16) | (255 << 8) | 1),
            # 当前 val 未知
            ({}, {"duration": 5}, (50 << 16) | (255 << 8) | 2),
            ({}, {"volume_level": 0.0}, (600 << 16) | (136 << 8) | 2),
            ({}, {"tone": "info"}, (600 << 16) | (255 << 8) | 1),
            # type 无效（p86）时不沿用带来的 val
            (
                {"type": 0x1E, "val": SIREN_VAL},
                {"duration": 5},
                (50 << 16) | (255 << 8) | 2,
            ),
            (
                {"type": 0x1E, "val": SIREN_VAL},
                {"volume_level": 0.0},
                (600 << 16) | (136 << 8) | 2,
            ),
            (
                {"type": 0x1E, "val": SIREN_VAL},
                {"tone": "info"},
                (600 << 16) | (255 << 8) | 1,
            ),
            # 当前值可发声，没给的两项沿用
            ({"val": SIREN_VAL}, {"duration": 5}, (50 << 16) | (200 << 8) | 1),
            ({"val": SIREN_VAL}, {"volume_level": 0.0}, (100 << 16) | (136 << 8) | 1),
            ({"val": SIREN_VAL}, {"tone": "alarm"}, (100 << 16) | (200 << 8) | 2),
        ],
        ids=[
            f"{start}-{param}"
            for start in ("one", "zero", "unknown", "invalid", "audible")
            for param in ("duration", "volume", "tone")
        ],
    )
    async def test_single_parameter_from_each_starting_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
        io: dict[str, Any],
        data: dict[str, Any],
        val: int,
    ):
        device = _by_type(devices, "SL_DF_SR")
        entity_id = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        await _push(hass, device, "P1", {"type": 0x80, **io})
        mock_client.async_send_single_command.reset_mock()

        await _siren(hass, "turn_on", entity_id, **data)

        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P1", 0xFF, val
        )
        assert hass.states.get(entity_id).state == STATE_ON

    async def test_setting_after_stop_does_not_restart(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        """停止后、推送到达前改设置，type 用停止后的偶数值。"""
        device = _by_type(devices, "SL_DF_SR")
        siren = _entity_id(hass, SIREN_DOMAIN, device, "P1")
        volume = _entity_id(hass, NUMBER_DOMAIN, device, "P1_volume")
        await _push(hass, device, "P1", {"type": 0x81, "val": SIREN_VAL})
        await _siren(hass, "turn_off", siren)
        assert hass.states.get(siren).state == STATE_OFF
        mock_client.async_send_single_command.reset_mock()

        await _set(hass, NUMBER_DOMAIN, volume, 255)

        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P1", 0x80, (100 << 16) | (255 << 8) | 1
        )

    async def test_noise_switch_off_then_setting_does_not_restart(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        mock_client: AsyncMock,
    ):
        device = _by_type(devices, "SL_SC_CN")
        switch = _entity_id(hass, SWITCH_DOMAIN, device, "P3")
        volume = _entity_id(hass, NUMBER_DOMAIN, device, "P3_volume")
        await _push(hass, device, "P3", {"type": 0x81, "val": NOISE_ALARM_VAL})
        await hass.services.async_call(
            SWITCH_DOMAIN, "turn_off", {ATTR_ENTITY_ID: switch}, blocking=True
        )
        mock_client.async_send_single_command.reset_mock()

        await _set(hass, NUMBER_DOMAIN, volume, 0)

        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P3", 0x80, (100 << 16) | 1
        )


@pytest.mark.usefixtures("setup_settings")
class TestPairingButton:
    """p35：type 奇数按下、偶数松开；p80：带 V2 的是超级碗（Mini版）。"""

    async def test_reported_pairing_button(
        self, hass: HomeAssistant, devices: list[dict[str, Any]]
    ):
        device = _by_type(devices, "SL_P_IR")
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P2")
        assert hass.states.get(entity_id).state == STATE_ON
        assert er.async_get(hass).async_get(entity_id).entity_category == "diagnostic"

        await _push(hass, device, "P2", {"type": 0x80, "val": 0})
        assert hass.states.get(entity_id).state == STATE_OFF

        await _push(hass, device, "P2", {"val": 0})
        assert hass.states.get(entity_id).state == STATE_UNKNOWN


def test_every_setting_is_translated_in_both_languages():
    """本批新增的翻译键与选项在全部 7 语种都有条目。"""
    from custom_components.lifesmart_iot.core.resolver import get_device_resolver

    root = Path(__file__).parents[2] / "translations"
    files = sorted(root.glob("*.json"))
    assert len(files) == 7
    entities = [
        json.loads(path.read_text(encoding="utf-8"))["entity"] for path in files
    ]
    checked = 0
    for device in _devices():
        result = get_device_resolver().resolve_device_config(device)
        assert result.success, result.error_message
        for platform, configs in result.device_config.platforms.items():
            for config in configs.values():
                key = config.get("translation_key")
                if key is None:
                    continue
                states = {
                    *config.get("options", {}).values(),
                    *config.get("value_map", {}).values(),
                }
                for language in entities:
                    assert language[platform][key]["name"], key
                    assert states <= set(language[platform][key].get("state", {})), key
                checked += 1
    assert checked
