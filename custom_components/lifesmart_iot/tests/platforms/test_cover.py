"""LifeSmart cover 平台测试：描述构造、状态推断、命令下发与错误映射。

设备依据规格书 v2.32：SL_DOOYA（第 27 页）、SL_ETDOOR（第 69 页）、
SL_SW_WIN、SL_CN_IF（第 25-26 页）。
"""

import copy
from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
    CoverDeviceClass,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.lifesmart_iot.cover as cover_module
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
    DOMAIN,
    MANUFACTURER,
)
from custom_components.lifesmart_iot.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.cover import (
    LifeSmartCover,
    LifeSmartCoverEntityDescription,
    build_cover_description,
)
from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_hub_id,
    get_loaded_entry_id,
    patched_hub_setup,
)
from ..utils.typed_factories import create_gen2_devices, create_mock_config_data

_ENTRY_ID = "cover_a36_entry"
_MOVING_OPENING = 50 | 0x80


# ==================== 测试辅助 ====================


def _client(return_code: int = 0) -> MagicMock:
    """各下发方法返回 return_code 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=return_code)
    return client


def _dooya(data: dict | None = None) -> dict:
    """SL_DOOYA 工厂设备；P1 为状态、P2 为控制。"""
    device = create_gen2_devices(["SL_DOOYA"])[0]
    if data is not None:
        device["data"] = data
    return device


def _sw_win(data: dict | None = None) -> dict:
    """SL_SW_WIN 工厂设备；data 为 None 时不带任何 cover IO 数据。"""
    device = create_gen2_devices(["SL_SW_WIN"])[0]
    device["data"] = {} if data is None else data
    return device


def _etdoor(data: dict | None = None) -> dict:
    """SL_ETDOOR 工厂设备；P1 灯光、P2 车库门状态、P3 车库门控制。"""
    device = create_gen2_devices(["SL_ETDOOR"])[0]
    if data is not None:
        device["data"] = data
    return device


def _cn_if(data: dict | None = None) -> dict:
    """SL_CN_IF 不在工厂里，直接构造。"""
    return {
        "agt": get_hub_id(0),
        "me": "cn_if_a36",
        "devtype": "SL_CN_IF",
        "name": "Flow Curtain",
        "data": data or {},
        "stat": 1,
        "ver": "0.0.0.7",
    }


def _description_for(device: dict, sub_key: str) -> LifeSmartCoverEntityDescription:
    """用真实解析器的设备配置构造描述。"""
    config = get_device_resolver().resolve_device_config(device).device_config
    return build_cover_description(
        sub_key,
        config.platforms["cover"],
        (config.source_mapping or {}).get("cover_features"),
    )


def _unit_cover(
    device: dict, sub_key: str, client: MagicMock | None = None
) -> LifeSmartCover:
    """不经 hass 直接构造实体，写状态改为 MagicMock。"""
    client = client or _client()
    hub = SimpleNamespace(
        get_client=lambda: client,
        gateway_device_id=lambda agt: None,
        get_device=lambda agt, me: device,
    )
    cover = LifeSmartCover(
        SimpleNamespace(runtime_data=hub),
        device,
        device["devtype"],
        _description_for(device, sub_key),
    )
    cover.async_write_ha_state = MagicMock()
    return cover


def _entity_id(hass: HomeAssistant, device: dict, key: str) -> str | None:
    """按 unique_id 取 cover 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        COVER_DOMAIN,
        DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], key),
    )


async def _register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _loaded_entry(hass, devices, client=None, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=create_mock_config_data(), entry_id=_ENTRY_ID
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client or _client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart_iot.core.hub.LifeSmartHub.async_setup",
                        new=_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


async def _refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, refresh_signal(get_loaded_entry_id(hass)))
    await hass.async_block_till_done()


async def _push(hass: HomeAssistant, device: dict, io_key: str, payload: dict) -> None:
    """向某个 IO 的单实体信号推送一条数据。"""
    unique_id = generate_unique_id(
        device["devtype"], device["agt"], device["me"], io_key
    )
    async_dispatcher_send(
        hass, push_signal(get_loaded_entry_id(hass), unique_id), payload
    )
    await hass.async_block_till_done()


async def _call(hass: HomeAssistant, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


# ==================== 描述构造 ====================


class TestBuildCoverDescription:
    """build_cover_description 的校验与取值规则（不需要 hass）。"""

    def test_dooya_positional_description(self):
        """规格书第 27 页：P1 状态、P2 控制；全部 cover IO 都在描述里。"""
        description = _description_for(_dooya(), "P1")

        assert isinstance(description, LifeSmartCoverEntityDescription)
        assert description.key == "P1"
        assert set(description.ios) == {"P1", "P2"}
        assert description.device_class == CoverDeviceClass.CURTAIN
        assert description.position_feedback is True
        assert description.optimistic_mode is False
        assert description.status_io == "P1"
        assert description.open_io == "P2"
        assert description.close_io == "P2"
        assert description.stop_io == "P2"
        assert description.set_position_io == "P2"
        commands = description.ios["P2"].commands
        assert (commands["open"].cmd_type, commands["open"].val) == (
            CMD_TYPE_SET_VAL,
            100,
        )
        assert (commands["close"].cmd_type, commands["close"].val) == (
            CMD_TYPE_SET_VAL,
            0,
        )
        assert (commands["stop"].cmd_type, commands["stop"].val) == (
            CMD_TYPE_SET_CONFIG,
            128,
        )
        assert commands["set_position"].val is None

    def test_etdoor_is_garage_with_position_feedback(self):
        """规格书第 69 页：P2 车库门状态带开合百分比，P3 控制，设备类为 garage。"""
        description = _description_for(_etdoor(), "P2")
        assert description.device_class == CoverDeviceClass.GARAGE
        assert description.position_feedback is True
        assert set(description.ios) == {"P2", "P3"}
        assert description.status_io == "P2"
        assert (
            description.open_io,
            description.close_io,
            description.stop_io,
            description.set_position_io,
        ) == ("P3", "P3", "P3", "P3")

    def test_cn_if_open_command_is_declared_on_p1(self):
        """规格书第 25-26 页：P1 开、P2 停、P3 关，开命令名为 open。"""
        description = _description_for(_cn_if(), "P1")

        assert description.position_feedback is False
        assert description.optimistic_mode is True
        assert (description.open_io, description.stop_io, description.close_io) == (
            "P1",
            "P2",
            "P3",
        )
        assert description.set_position_io is None
        assert description.status_io is None

    def test_ios_mapping_is_read_only(self):
        description = _description_for(_dooya(), "P1")

        with pytest.raises(TypeError):
            description.ios["P3"] = description.ios["P1"]

    def test_control_mapping_is_preferred_over_first_declaration(self):
        platform_ios = {
            "A": {
                "processor_type": "type_bit_0_switch",
                "commands": {"open": {"type": CMD_TYPE_ON, "val": 1}},
            },
            "B": {
                "processor_type": "type_bit_0_switch",
                "commands": {"open": {"type": CMD_TYPE_ON, "val": 1}},
            },
        }

        assert build_cover_description("A", platform_ios).open_io == "A"
        features = {"control_mapping": {"open": "B"}}
        mapped = build_cover_description("A", platform_ios, features)
        assert mapped.open_io == "B"

    def test_status_io_falls_back_to_sub_key(self):
        platform_ios = {
            "S": {"processor_type": "direct_value"},
            "C": {
                "processor_type": "direct_value",
                "commands": {"set_position": {"type": CMD_TYPE_SET_VAL}},
            },
        }

        description = build_cover_description(
            "C", platform_ios, {"position_feedback": True}
        )

        assert description.status_io == "C"
        assert description.set_position_io == "C"

    def test_declared_status_io_must_be_a_cover_io(self):
        platform_ios = {
            "S": {"processor_type": "direct_value"},
            "C": {"processor_type": "direct_value"},
        }
        features = {"position_feedback": True, "status_io": "S"}

        assert build_cover_description("C", platform_ios, features).status_io == "S"
        with pytest.raises(ValueError, match="P9"):
            build_cover_description("C", platform_ios, {"status_io": "P9"})

    @pytest.mark.parametrize(
        ("sub_key", "platform_ios", "message"),
        [
            ("P1", {}, "Missing cover IO configs"),
            ("P9", {"P1": {"processor_type": "direct_value"}}, "P9"),
            ("P1", {"P1": {}}, "Missing processor_type"),
            (
                "P1",
                {
                    "P1": {"processor_type": "direct_value"},
                    "P2": {"description": "no processor"},
                },
                "P2",
            ),
        ],
        ids=["empty", "unknown_sub_key", "missing_processor", "other_io_missing"],
    )
    def test_invalid_configs_raise_value_error(self, sub_key, platform_ios, message):
        with pytest.raises(ValueError, match=message):
            build_cover_description(sub_key, platform_ios)

    def test_invalid_device_class_raises_value_error(self):
        platform_ios = {"P1": {"processor_type": "direct_value", "device_class": "x"}}

        with pytest.raises(ValueError):
            build_cover_description("P1", platform_ios)


# ==================== 状态推断（直接构造实体） ====================


class TestCoverStateInference:
    """位置反馈与无位置反馈设备的状态推断，不需要 hass。"""

    @pytest.mark.parametrize(
        ("raw", "position", "opening", "closing", "closed"),
        [
            ({"type": CMD_TYPE_OFF, "val": 100}, 100, False, False, False),
            ({"type": CMD_TYPE_OFF, "val": 0}, 0, False, False, True),
            ({"type": CMD_TYPE_ON, "val": _MOVING_OPENING}, 50, True, False, False),
            ({"type": CMD_TYPE_ON, "val": 50}, 50, False, True, False),
            ({"type": CMD_TYPE_OFF, "val": 101}, None, False, False, None),
            ({"type": CMD_TYPE_OFF, "val": 0x7F}, None, False, False, None),
        ],
        ids=["open", "closed", "opening", "closing", "over_100", "max_7bit"],
    )
    def test_dooya_status_decoding(self, raw, position, opening, closing, closed):
        """规格书第 27 页：位置大于 100 无效；val 最高位为 1 表示正在开。"""
        cover = _unit_cover(_dooya({"P1": raw}), "P1")

        assert cover.current_cover_position == position
        assert cover.is_opening is opening
        assert cover.is_closing is closing
        assert cover.is_closed is closed

    def test_positional_missing_status_io_is_unknown(self):
        cover = _unit_cover(_dooya({"P2": {"type": CMD_TYPE_OFF, "val": 0}}), "P1")

        assert cover.current_cover_position is None
        assert cover.is_opening is False
        assert cover.is_closing is False
        assert cover.is_closed is None

    def test_refresh_drops_absent_io_data(self):
        device = _dooya({"P1": {"type": CMD_TYPE_OFF, "val": 100}})
        cover = _unit_cover(device, "P1")
        assert cover.current_cover_position == 100

        cover._update_from_device({"data": {}})

        assert cover.current_cover_position is None
        assert cover.is_closed is None

    def test_etdoor_status_and_garage_class(self):
        """规格书第 69 页：val&0x7F 为开合百分比，大于 100 无效。"""
        device = _etdoor({"P2": {"type": CMD_TYPE_ON, "val": _MOVING_OPENING}})
        cover = _unit_cover(device, "P2")

        assert cover.device_class == CoverDeviceClass.GARAGE
        assert cover.current_cover_position == 50
        assert cover.is_opening is True

        cover._update_from_push("P2", {"type": CMD_TYPE_OFF, "val": 120})
        assert cover.current_cover_position is None
        assert cover.is_closed is None

    def test_non_positional_without_io_data_is_unknown(self):
        cover = _unit_cover(_sw_win(), "OP")

        assert cover.is_opening is False
        assert cover.is_closing is False
        assert cover.is_closed is None
        assert cover.current_cover_position is None

    def test_non_positional_idle_follows_last_direction(self):
        cover = _unit_cover(_sw_win(), "OP")
        idle = {"type": CMD_TYPE_OFF, "val": 0}
        running = {"type": CMD_TYPE_ON, "val": 1}

        cover._update_from_push("OP", idle)
        cover._update_from_push("CL", idle)
        assert cover.is_closed is None

        cover._update_from_push("OP", running)
        assert (cover.is_opening, cover.is_closed) == (True, False)
        cover._update_from_push("OP", idle)
        assert (cover.is_opening, cover.is_closing, cover.is_closed) == (
            False,
            False,
            False,
        )

        cover._update_from_push("CL", running)
        assert (cover.is_closing, cover.is_closed) == (True, False)
        cover._update_from_push("CL", idle)
        assert cover.is_closed is True

    @pytest.mark.parametrize(
        ("factory", "open_io", "close_io", "stop_io"),
        [(_sw_win, "OP", "CL", "ST"), (_cn_if, "P1", "P3", "P2")],
        ids=["SL_SW_WIN", "SL_CN_IF"],
    )
    def test_stop_push_wins_by_arrival_order(self, factory, open_io, close_io, stop_io):
        """规格书第 25-26 页：停止口 type%2==1 表示停止当前动作。

        三个口都不清零时，以最后到达的推送为准：停止口一直是奇数也不影响下次运行，
        打开口一直是奇数也不影响下次关闭。
        """
        cover = _unit_cover(factory(), open_io)
        active = {"type": CMD_TYPE_ON, "val": 1}

        for io_key, opening, closing, closed in (
            (open_io, True, False, False),
            (stop_io, False, False, False),
            (open_io, True, False, False),
            (stop_io, False, False, False),
            (close_io, False, True, False),
            (stop_io, False, False, True),
        ):
            cover._update_from_push(io_key, active)
            assert (cover.is_opening, cover.is_closing, cover.is_closed) == (
                opening,
                closing,
                closed,
            ), io_key

        # 停止口回到偶数不改变已停止的状态
        cover._update_from_push(stop_io, {"type": CMD_TYPE_OFF, "val": 0})
        assert (cover.is_opening, cover.is_closing) == (False, False)

    def test_refresh_keeps_stop_and_catches_missed_events(self):
        """整表刷新：数据没有变化时保持已停止；断线期间漏掉的停止、再次打开由刷新补上。"""

        def table(**valts):
            return {
                "data": {
                    io_key: {"type": CMD_TYPE_ON, "val": 1, "valts": time}
                    for io_key, time in valts.items()
                }
            }

        cover = _unit_cover(_sw_win(), "OP")
        cover._update_from_device(table(OP=1000))
        assert cover.is_opening is True

        cover._update_from_device(table(OP=1000, ST=2000))
        assert (cover.is_opening, cover.is_closed) == (False, False)
        cover._update_from_device(table(OP=1000, ST=2000))
        assert (cover.is_opening, cover.is_closed) == (False, False)

        cover._update_from_device(table(OP=3000, ST=2000))
        assert cover.is_opening is True

    @pytest.mark.parametrize(
        ("op_valts", "st_valts", "opening"),
        [(1000, 2000, False), (2000, 1000, True), (None, None, True)],
        ids=["stopped_later", "opened_later", "no_valts"],
    )
    def test_initial_load_orders_active_ios_by_valts(self, op_valts, st_valts, opening):
        """装载时打开口、停止口都是奇数：按 valts 判断先后，没有 valts 时按正在运行。"""
        data = {
            "OP": {"type": CMD_TYPE_ON, "val": 1},
            "ST": {"type": CMD_TYPE_ON, "val": 1},
        }
        if op_valts is not None:
            data["OP"]["valts"] = op_valts
            data["ST"]["valts"] = st_valts

        cover = _unit_cover(_sw_win(data), "OP")

        assert cover.is_opening is opening
        # 停止后按最后一次运行方向（打开）判断
        assert cover.is_closed is False


# ==================== 命令（直接构造实体） ====================


class TestCoverCommands:
    """命令按描述里的 IO 下发，成功后才更新状态，不需要 hass。"""

    @pytest.mark.asyncio
    async def test_dooya_commands_use_declared_io(self):
        device = _dooya({"P1": {"type": CMD_TYPE_OFF, "val": 100}})
        client = _client()
        cover = _unit_cover(device, "P1", client)
        agt, me = device["agt"], device["me"]

        await cover.async_open_cover()
        client.async_send_single_command.assert_awaited_with(
            agt, me, "P2", CMD_TYPE_SET_VAL, 100
        )
        assert (cover.is_opening, cover.is_closing, cover.is_closed) == (
            True,
            False,
            False,
        )

        await cover.async_close_cover()
        client.async_send_single_command.assert_awaited_with(
            agt, me, "P2", CMD_TYPE_SET_VAL, 0
        )
        assert (cover.is_opening, cover.is_closing) == (False, True)

        await cover.async_stop_cover()
        client.async_send_single_command.assert_awaited_with(
            agt, me, "P2", CMD_TYPE_SET_CONFIG, 128
        )
        assert (cover.is_opening, cover.is_closing) == (False, False)
        assert cover.async_write_ha_state.call_count == 3

    @pytest.mark.asyncio
    async def test_set_position_sends_runtime_value_and_direction(self):
        device = _dooya({"P1": {"type": CMD_TYPE_OFF, "val": 100}})
        client = _client()
        cover = _unit_cover(device, "P1", client)

        await cover.async_set_cover_position(**{ATTR_POSITION: 60})

        client.async_send_single_command.assert_awaited_once_with(
            device["agt"], device["me"], "P2", CMD_TYPE_SET_VAL, 60
        )
        assert (cover.is_opening, cover.is_closing, cover.is_closed) == (
            False,
            True,
            False,
        )

        await cover.async_set_cover_position(**{ATTR_POSITION: 100})
        assert (cover.is_opening, cover.is_closing) == (False, False)

    @pytest.mark.asyncio
    async def test_set_position_zero_is_sent_not_dropped(self):
        device = _dooya({"P1": {"type": CMD_TYPE_OFF, "val": 40}})
        client = _client()
        cover = _unit_cover(device, "P1", client)

        await cover.async_set_cover_position(**{ATTR_POSITION: 0})

        client.async_send_single_command.assert_awaited_once_with(
            device["agt"], device["me"], "P2", CMD_TYPE_SET_VAL, 0
        )

    @pytest.mark.asyncio
    async def test_etdoor_commands_use_p3(self):
        device = _etdoor({"P2": {"type": CMD_TYPE_OFF, "val": 0}})
        client = _client()
        cover = _unit_cover(device, "P2", client)

        await cover.async_open_cover()
        client.async_send_single_command.assert_awaited_with(
            device["agt"], device["me"], "P3", CMD_TYPE_SET_VAL, 100
        )
        await cover.async_set_cover_position(**{ATTR_POSITION: 30})
        client.async_send_single_command.assert_awaited_with(
            device["agt"], device["me"], "P3", CMD_TYPE_SET_VAL, 30
        )

    @pytest.mark.asyncio
    async def test_cn_if_commands_use_p1_p3_p2(self):
        device = _cn_if()
        client = _client()
        cover = _unit_cover(device, "P1", client)
        agt, me = device["agt"], device["me"]

        await cover.async_open_cover()
        client.async_send_single_command.assert_awaited_with(
            agt, me, "P1", CMD_TYPE_ON, 1
        )
        await cover.async_close_cover()
        client.async_send_single_command.assert_awaited_with(
            agt, me, "P3", CMD_TYPE_ON, 1
        )
        await cover.async_stop_cover()
        client.async_send_single_command.assert_awaited_with(
            agt, me, "P2", CMD_TYPE_ON, 1
        )
        assert cover.supported_features == (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        )

    @pytest.mark.asyncio
    async def test_non_positional_stop_restores_last_direction(self):
        cover = _unit_cover(_sw_win(), "OP")

        await cover.async_close_cover()
        await cover.async_stop_cover()
        assert cover.is_closed is True

        await cover.async_open_cover()
        await cover.async_stop_cover()
        assert cover.is_closed is False

    @pytest.mark.asyncio
    async def test_stop_command_is_not_undone_by_stale_open_io(self):
        """从 HA 停止后，打开口仍是奇数；停止口推送和整表刷新都不能变回正在打开。"""
        active = {"type": CMD_TYPE_ON, "val": 1}
        cover = _unit_cover(_sw_win({"OP": active}), "OP")
        assert cover.is_opening is True

        await cover.async_stop_cover()
        cover._update_from_device({"data": {"OP": active}})
        assert (cover.is_opening, cover.is_closed) == (False, False)
        cover._update_from_push("ST", active)
        assert (cover.is_opening, cover.is_closed) == (False, False)

        cover._update_from_push("OP", active)
        assert cover.is_opening is True

    @pytest.mark.asyncio
    async def test_failed_command_leaves_state_unchanged(self):
        device = _dooya({"P1": {"type": CMD_TYPE_OFF, "val": 100}})
        cover = _unit_cover(device, "P1", _client(return_code=5))

        for action in (
            cover.async_open_cover,
            cover.async_close_cover,
            cover.async_stop_cover,
        ):
            with pytest.raises(HomeAssistantError):
                await action()
        with pytest.raises(HomeAssistantError):
            await cover.async_set_cover_position(**{ATTR_POSITION: 10})

        assert (cover.is_opening, cover.is_closing, cover.is_closed) == (
            False,
            False,
            False,
        )
        cover.async_write_ha_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_action_without_io_raises_validation_error(self):
        platform_ios = {
            "P1": {
                "processor_type": "type_bit_0_switch",
                "commands": {"open": {"type": CMD_TYPE_ON, "val": 1}},
            }
        }
        device = _cn_if({"P1": {"type": CMD_TYPE_OFF, "val": 0}})
        client = _client()
        hub = SimpleNamespace(
            get_client=lambda: client,
            gateway_device_id=lambda agt: None,
        )
        cover = LifeSmartCover(
            SimpleNamespace(runtime_data=hub),
            device,
            "SL_CN_IF",
            build_cover_description("P1", platform_ios),
        )

        assert cover.supported_features == CoverEntityFeature.OPEN
        for action in (cover.async_close_cover, cover.async_stop_cover):
            with pytest.raises(ServiceValidationError) as exc_info:
                await action()
            assert exc_info.value.translation_key == "command_not_supported"
        with pytest.raises(ServiceValidationError):
            await cover.async_set_cover_position(**{ATTR_POSITION: 10})
        client.async_send_single_command.assert_not_awaited()


# ==================== 真实 setup 的集成合同 ====================


class TestCoverIntegrationContracts:
    """cover 平台经真实 async_setup_entry 加载后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_entities_are_created_per_cover_subdevice(self, hass: HomeAssistant):
        """每台设备只有一个实体：DOOYA 的 P1、ETDOOR 的 P2（规格书第 27、69 页的状态口，
        也是 main 的标识），SW_WIN 的开启口 OP。"""
        devices = [_dooya(), _etdoor(), _sw_win()]

        async with _loaded_entry(hass, devices):
            ids = {
                (device["devtype"], key): _entity_id(hass, device, key)
                for device, keys in (
                    (devices[0], ("P1", "P2")),
                    (devices[1], ("P2", "P3")),
                    (devices[2], ("OP", "CL", "ST")),
                )
                for key in keys
            }

        created = {k for k, entity_id in ids.items() if entity_id is not None}
        assert created == {
            ("SL_DOOYA", "P1"),
            ("SL_ETDOOR", "P2"),
            ("SL_SW_WIN", "OP"),
        }

    @pytest.mark.asyncio
    async def test_device_registry_entry_fields(self, hass: HomeAssistant):
        """N5：设备注册表条目的厂商、三元组标识符、上级网关与固件版本。"""
        with_ver = _dooya()
        no_ver = _dooya()
        no_ver.update({"me": "dooya_nover", "name": "No Ver Curtain"})
        no_ver.pop("ver", None)

        async with _loaded_entry(
            hass, [with_ver, no_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(with_ver["agt"])
            assert gateway_id is not None

            for device, sw_version in ((with_ver, with_ver["ver"]), (no_ver, None)):
                identifiers = {(DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == MANUFACTURER == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_naming_features_and_assumed_state(self, hass: HomeAssistant):
        """T1：PARALLEL_UPDATES 为 0；名称取 IO 名称或键；功能位只含已声明的命令。"""
        assert cover_module.PARALLEL_UPDATES == 0
        named = _dooya({"P1": {"type": CMD_TYPE_OFF, "val": 100, "name": "Living"}})
        named.update({"me": "dooya_named", "name": "Named Curtain"})
        plain = _dooya()
        win = _sw_win()
        positional = (
            CoverEntityFeature.OPEN
            | CoverEntityFeature.CLOSE
            | CoverEntityFeature.STOP
            | CoverEntityFeature.SET_POSITION
        )
        non_positional = (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        )

        async with _loaded_entry(hass, [named, plain, win]):
            registry = er.async_get(hass)
            expected = (
                (named, "P1", "Living", positional, False),
                (plain, "P1", "P1", positional, False),
                (win, "OP", "OP", non_positional, True),
            )
            for device, key, name, features, assumed in expected:
                entity_id = _entity_id(hass, device, key)
                entry = registry.async_get(entity_id)
                assert entry.has_entity_name is True
                assert entry.original_name == name
                assert entry.supported_features == features
                entity = hass.data["entity_components"][COVER_DOMAIN].get_entity(
                    entity_id
                )
                assert entity.has_entity_name is True
                assert entity.assumed_state is assumed
                state = hass.states.get(entity_id)
                assert state.attributes.get(ATTR_ASSUMED_STATE, False) is assumed

    @pytest.mark.asyncio
    async def test_dooya_state_from_factory_data_and_pushes(self, hass: HomeAssistant):
        device = _dooya()

        async with _loaded_entry(hass, [device]):
            entity_id = _entity_id(hass, device, "P1")
            state = hass.states.get(entity_id)
            assert state.state == CoverState.OPEN
            assert state.attributes[ATTR_CURRENT_POSITION] == 100
            assert state.attributes["device_class"] == CoverDeviceClass.CURTAIN

            await _push(hass, device, "P1", {"type": CMD_TYPE_OFF, "val": 0})
            assert hass.states.get(entity_id).state == CoverState.CLOSED

            await _push(hass, device, "P1", {"type": CMD_TYPE_ON, "val": 50})
            assert hass.states.get(entity_id).state == CoverState.CLOSING

            opening = {"type": CMD_TYPE_ON, "val": _MOVING_OPENING}
            await _push(hass, device, "P1", opening)
            assert hass.states.get(entity_id).state == CoverState.OPENING

            await _push(hass, device, "P1", {"type": CMD_TYPE_OFF, "val": 110})
            state = hass.states.get(entity_id)
            assert state.state == STATE_UNKNOWN
            assert ATTR_CURRENT_POSITION not in state.attributes

    @pytest.mark.asyncio
    async def test_etdoor_entity_is_garage_and_follows_p2(self, hass: HomeAssistant):
        """规格书第 69 页：实体是 garage，状态来自 P2。"""
        device = _etdoor()

        async with _loaded_entry(hass, [device]):
            entity_id = _entity_id(hass, device, "P2")
            state = hass.states.get(entity_id)
            assert state.state == CoverState.CLOSED
            assert state.attributes[ATTR_CURRENT_POSITION] == 0
            assert state.attributes["device_class"] == CoverDeviceClass.GARAGE

            await _push(hass, device, "P2", {"type": CMD_TYPE_OFF, "val": 100})
            state = hass.states.get(entity_id)
            assert state.state == CoverState.OPEN
            assert state.attributes[ATTR_CURRENT_POSITION] == 100

            await _push(hass, device, "P2", {"type": CMD_TYPE_OFF, "val": 110})
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_sw_win_state_follows_op_and_cl_pushes(self, hass: HomeAssistant):
        device = _sw_win()

        async with _loaded_entry(hass, [device]):
            entity_id = _entity_id(hass, device, "OP")
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            await _push(hass, device, "OP", {"type": CMD_TYPE_ON, "val": 1})
            assert hass.states.get(entity_id).state == CoverState.OPENING
            await _push(hass, device, "OP", {"type": CMD_TYPE_OFF, "val": 0})
            assert hass.states.get(entity_id).state == CoverState.OPEN

            await _push(hass, device, "CL", {"type": CMD_TYPE_ON, "val": 1})
            assert hass.states.get(entity_id).state == CoverState.CLOSING
            await _push(hass, device, "CL", {"type": CMD_TYPE_OFF, "val": 0})
            assert hass.states.get(entity_id).state == CoverState.CLOSED

            # 规格书第 25 页：墙上按停止只上报 ST 时也按已停止处理
            for io_key, expected in (
                ("OP", CoverState.OPENING),
                ("ST", CoverState.OPEN),
                ("OP", CoverState.OPENING),
            ):
                await _push(hass, device, io_key, {"type": CMD_TYPE_ON, "val": 1})
                assert hass.states.get(entity_id).state == expected

    @pytest.mark.asyncio
    async def test_services_send_real_client_arguments(self, hass: HomeAssistant):
        dooya = _dooya()
        garage = _etdoor()
        win = _sw_win()
        client = _client()

        async with _loaded_entry(hass, [dooya, garage, win], client):
            p1 = _entity_id(hass, dooya, "P1")
            door = _entity_id(hass, garage, "P2")
            cases = (
                (p1, SERVICE_OPEN_COVER, {}, (dooya, "P2", CMD_TYPE_SET_VAL, 100)),
                (p1, SERVICE_CLOSE_COVER, {}, (dooya, "P2", CMD_TYPE_SET_VAL, 0)),
                (p1, SERVICE_STOP_COVER, {}, (dooya, "P2", CMD_TYPE_SET_CONFIG, 128)),
                (
                    p1,
                    SERVICE_SET_COVER_POSITION,
                    {ATTR_POSITION: 60},
                    (dooya, "P2", CMD_TYPE_SET_VAL, 60),
                ),
                # 规格书第 69 页：车库门命令发往 P3
                (door, SERVICE_OPEN_COVER, {}, (garage, "P3", 0xCF, 100)),
                (door, SERVICE_CLOSE_COVER, {}, (garage, "P3", 0xCF, 0)),
                (door, SERVICE_STOP_COVER, {}, (garage, "P3", 0xCE, 0x80)),
                (
                    door,
                    SERVICE_SET_COVER_POSITION,
                    {ATTR_POSITION: 40},
                    (garage, "P3", 0xCF, 40),
                ),
                (
                    _entity_id(hass, win, "OP"),
                    SERVICE_OPEN_COVER,
                    {},
                    (win, "OP", CMD_TYPE_ON, 1),
                ),
                (
                    _entity_id(hass, win, "OP"),
                    SERVICE_CLOSE_COVER,
                    {},
                    (win, "CL", CMD_TYPE_ON, 1),
                ),
                (
                    _entity_id(hass, win, "OP"),
                    SERVICE_STOP_COVER,
                    {},
                    (win, "ST", CMD_TYPE_ON, 1),
                ),
            )
            for entity_id, service, data, (device, io_key, cmd_type, val) in cases:
                client.async_send_single_command.reset_mock()
                await _call(hass, service, entity_id, **data)
                client.async_send_single_command.assert_awaited_once_with(
                    device["agt"], device["me"], io_key, cmd_type, val
                )

            await _call(hass, SERVICE_OPEN_COVER, p1)
            assert hass.states.get(p1).state == CoverState.OPENING
            await _call(hass, SERVICE_SET_COVER_POSITION, p1, **{ATTR_POSITION: 60})
            assert hass.states.get(p1).state == CoverState.CLOSING

    @pytest.mark.parametrize(
        ("error", "translation_key", "reauth", "placeholders"),
        [
            (5, "command_failed", False, {"code": "5"}),
            (LifeSmartAuthError("expired", 10005), "auth_error", True, None),
            (LifeSmartAPIError("boom", 10008), "api_error", False, None),
            (ConnectionResetError("lost"), "communication_error", False, None),
        ],
        ids=["command_failed", "auth_error", "api_error", "communication_error"],
    )
    @pytest.mark.asyncio
    async def test_command_error_mapping(
        self, hass: HomeAssistant, error, translation_key, reauth, placeholders
    ):
        """T2：命令错误按类型映射；失败时状态不变，仅凭据错误发起 reauth。"""
        device = _dooya()
        client = _client()
        if isinstance(error, int):
            client.async_send_single_command.return_value = error
        else:
            client.async_send_single_command.side_effect = error

        async with _loaded_entry(hass, [device], client) as (entry, _):
            entity_id = _entity_id(hass, device, "P1")
            before = hass.states.get(entity_id)
            assert before.state == CoverState.OPEN

            with pytest.raises(HomeAssistantError) as exc_info:
                await _call(hass, SERVICE_CLOSE_COVER, entity_id)

            assert exc_info.value.translation_domain == DOMAIN
            assert exc_info.value.translation_key == translation_key
            if placeholders is not None:
                assert exc_info.value.translation_placeholders == placeholders
            await hass.async_block_till_done()
            flows = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
            assert len(flows) == (1 if reauth else 0)
            after = hass.states.get(entity_id)
            assert after.state == before.state == CoverState.OPEN
            assert after.attributes[ATTR_CURRENT_POSITION] == 100

    @pytest.mark.asyncio
    async def test_missing_device_stays_unavailable_after_push(
        self, hass: HomeAssistant
    ):
        """T3：设备缺失致不可用；该 IO 的推送不让实体恢复可用；回到设备表后实体可用并带上新状态。"""
        device = _dooya()

        async with _loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _entity_id(hass, device, "P1")
            table = current_table(hass)
            get_devices.return_value = []
            await _refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            await _push(hass, device, "P1", {"type": CMD_TYPE_OFF, "val": 0})
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
            await async_return_to_table(hass, table)
            assert hass.states.get(entity_id).state == CoverState.CLOSED

    @pytest.mark.asyncio
    async def test_missing_io_is_unknown_and_stays_available(
        self, hass: HomeAssistant
    ):
        """T3：设备数据里没有状态 IO 时实体照常创建，状态未知而非不可用。"""
        device = _dooya({"P2": {"type": CMD_TYPE_OFF, "val": 0}})

        async with _loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _entity_id(hass, device, "P1")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

            with_io = copy.deepcopy(device)
            with_io["data"]["P1"] = {"type": CMD_TYPE_OFF, "val": 100}
            get_devices.return_value = [with_io]
            await _refresh(hass)
            assert hass.states.get(entity_id).state == CoverState.OPEN

            get_devices.return_value = [device]
            await _refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN
