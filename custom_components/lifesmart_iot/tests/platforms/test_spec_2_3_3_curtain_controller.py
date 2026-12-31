"""
规格基线 2.3.3 智界窗帘电机智控器逐 IO 测试（SL_P_V2）。

依据：规格基线 PDF v2.32 p27-28（2.3.3 表：P2 打开窗帘、P3 关闭窗帘、P4 停止、
P8 电压）、附录 3.1（p80 名称）、附录 3.5.1（p86-88 IO 实际值换算）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.5.1 换算）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B5 命名工厂（经 setup_integration_curtains_2_3 装载 5 个型号各一台，
  本文件取 SL_P_V2）；
- cover 实体只有一个，键为「打开窗帘」IO P2，描述含 P2、P3、P4 三个 IO；
  sensor 实体为 P8 电量；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.cover import (
    DOMAIN as COVER_DOMAIN,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_STOP_COVER,
    CoverDeviceClass,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.3.3 参数表 ===
# ============================================================================

DEVTYPE = "SL_P_V2"

# 附录 3.1 名称（p80）。〔附录〕
SPEC_NAME = "智界窗帘电机智控器"

# 打开窗帘、关闭窗帘、停止 IO；cover 实体以打开窗帘 IO 为键。〔基线〕p27-28 IO idx 列。
OPEN_IO, CLOSE_IO, STOP_IO = "P2", "P3", "P4"
COVER_IOS = (OPEN_IO, CLOSE_IO, STOP_IO)
BATTERY_IO = "P8"

# 规格基线下发命令字面值：打开/关闭/停止窗帘均为 type=0x81,val=1。〔基线〕p27-28
TYPE_ON = 0x81

# cover IO 上报：运行中 type%2==1，停止 type%2==0。〔基线〕p27-28
RUNNING = {"type": TYPE_ON, "val": 1}
IDLE = {"type": 0x80, "val": 0}

# 工厂电量 IO：val 为原始电压 3000，v 为剩余电量 85%。
FACTORY_BATTERY = 85


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_P_V2。"""
    matched = [device for device in devices if device["devtype"] == DEVTYPE]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], sub_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, sub_key)
    )
    assert entity_id is not None, f"{device['me']} 的 {domain}.{sub_key} 实体应已注册"
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


def _float_state(hass: HomeAssistant, entity_id: str) -> float:
    """取实体状态并转为浮点数（不应为不可用或未知）。"""
    state = _state(hass, entity_id)
    assert state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN), entity_id
    return float(state.state)


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    sub_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（core/hub.py 按 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, sub_key)),
        dict(io_data),
    )
    await hass.async_block_till_done()


async def _global_refresh_with_replaced_table(
    hass: HomeAssistant,
    entry: ConfigEntry,
    mutate: Callable[[list[dict[str, Any]]], None],
) -> None:
    """
    模拟 hub 整表替换后发全局刷新信号。

    hub 当前表换成新列表（深拷贝后由 mutate 修改），装载时交给 hub 的设备列表
    （夹具对象）保持不动。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


async def _refresh_with_table(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
) -> None:
    """把 hub 当前表整表换成 devices 并发全局刷新信号。"""
    get_attached_hub(entry).get_devices.return_value = devices
    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


def _set_io(sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices)["data"][sub_key] = dict(io_data)

    return _mutate


def _drop_ios(*sub_keys: str):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices)["data"]
        for sub_key in sub_keys:
            del data[sub_key]

    return _mutate


def _drop_device(devices: list[dict[str, Any]]) -> None:
    """mutate 函数：从新表中去掉目标设备。"""
    devices[:] = [device for device in devices if device["devtype"] != DEVTYPE]


def _assert_single_command(
    mock_client: AsyncMock, device: dict[str, Any], sub_key: str
) -> None:
    """断言恰好下发一条 (agt, me, sub_key, 0x81, 1) 命令，val 为 int。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], sub_key, TYPE_ON, 1
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"


async def _cover_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 cover 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def _device_entry(hass: HomeAssistant, device: dict[str, Any]) -> dr.DeviceEntry:
    """取设备注册表中 (lifesmart, agt, me) 对应的唯一设备条目。"""
    identifier = (DOMAIN, device["agt"], device["me"])
    matched = [
        entry
        for entry in dr.async_get(hass).devices.values()
        if identifier in entry.identifiers
    ]
    assert len(matched) == 1, f"{identifier} 应恰有一个设备条目"
    return matched[0]


def _registry_entities(
    hass: HomeAssistant, device: dict[str, Any]
) -> set[tuple[str, str]]:
    """取设备注册表条目下全部实体的 (domain, unique_id) 集合。"""
    device_id = _device_entry(hass, device).id
    return {
        (entry.domain, entry.unique_id)
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
    }


# ============================================================================
# === 设备层：实体集合、model 与名称 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainControllerDeviceLevel:
    """SL_P_V2 一台：cover P2 与 sensor P8 两个实体，设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """G1 实体注册表集合恰为 cover P2 与 sensor P8，P3、P4 并入 cover 实体、
        不单独成实体。〔基线〕p27-28 IO idx 列；cover 以打开窗帘 IO 为键〔配置〕。"""
        device = _find_device(mock_curtain_devices_2_3)

        assert _registry_entities(hass, device) == {
            (COVER_DOMAIN, _unique_id(device, OPEN_IO)),
            (SENSOR_DOMAIN, _unique_id(device, BATTERY_IO)),
        }

    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_P_V2。〔推论〕。"""
        device = _find_device(mock_curtain_devices_2_3)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


class TestCurtainControllerNames:
    """SL_P_V2：解析名称（不装载集成）。"""

    def test_g3_base_resolved_name(self, mock_curtain_devices_2_3: list):
        """G3 基础码解析名称等于附录 3.1 名称，model 为 SL_P_V2。〔附录〕p80。"""
        device = _find_device(mock_curtain_devices_2_3)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE


# ============================================================================
# === cover：P2 打开窗帘 / P3 关闭窗帘 / P4 停止 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainControllerCover:
    """cover 无位置反馈：运行中 type%2==1，下发均为 type=0x81,val=1。"""

    async def test_c1_capabilities(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """C1 属性：窗帘类、OPEN|CLOSE|STOP（无 SET_POSITION）、assumed_state。

        〔基线〕只有开、关、停三个下发；窗帘类与乐观状态〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        attributes = _state(hass, entity_id).attributes

        assert attributes.get("device_class") == CoverDeviceClass.CURTAIN
        assert attributes.get(ATTR_SUPPORTED_FEATURES) == (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        )
        assert attributes.get(ATTR_ASSUMED_STATE) is True

    async def test_c2_state_follows_pushes(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """C2 逐实体信号：初始全停且无运行记录 → unknown；P2 运行 → opening；
        P2 停止 → open；P3 运行 → closing；P3 停止 → closed。

        〔基线〕type%2==1 表示运行；停止后按最后一次运行方向判断〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        for io_key, io_data, expected_state in (
            (OPEN_IO, RUNNING, CoverState.OPENING),
            (OPEN_IO, IDLE, CoverState.OPEN),
            (CLOSE_IO, RUNNING, CoverState.CLOSING),
            (CLOSE_IO, IDLE, CoverState.CLOSED),
        ):
            await _push_entity_update(hass, device, io_key, io_data)
            assert _state(hass, entity_id).state == expected_state, (io_key, io_data)

    async def test_c2b_stop_io_push_stops_movement(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """C2b 只上报停止 IO P4，P2 仍为奇数：打开、停止、再打开依次推送，以最后到达的
        为准。〔基线〕p27 P4 type%2==1 表示停止当前动作。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)

        for io_key, expected_state in (
            (OPEN_IO, CoverState.OPENING),
            (STOP_IO, CoverState.OPEN),
            (OPEN_IO, CoverState.OPENING),
        ):
            await _push_entity_update(hass, device, io_key, RUNNING)
            assert _state(hass, entity_id).state == expected_state, io_key

    async def test_c3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """C3 全局刷新：hub 整表替换，P3 先运行 → closing，再停止 → closed。

        〔基线〕type%2；装载时交给 hub 的设备列表（夹具对象）不变（P3 仍为停止）：
        closing 只可能来自 hub 当前表。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(CLOSE_IO, RUNNING)
        )
        assert _state(hass, entity_id).state == CoverState.CLOSING
        assert device["data"][CLOSE_IO] == IDLE

        await _global_refresh_with_replaced_table(hass, entry, _set_io(CLOSE_IO, IDLE))
        assert _state(hass, entity_id).state == CoverState.CLOSED

    @pytest.mark.parametrize(
        ("service", "io_key", "expected_state"),
        [
            (SERVICE_OPEN_COVER, OPEN_IO, CoverState.OPENING),
            (SERVICE_CLOSE_COVER, CLOSE_IO, CoverState.CLOSING),
            (SERVICE_STOP_COVER, STOP_IO, STATE_UNKNOWN),
        ],
        ids=["open-P2", "close-P3", "stop-P4"],
    )
    async def test_c4_command_is_single_type_0x81(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        service: str,
        io_key: str,
        expected_state: str,
    ):
        """C4 开/关/停各恰下发一条 (idx, 0x81, 1)：P2、P3、P4；成功后乐观状态为
        opening/closing/unknown（停止时没有运行记录）。

        〔基线〕p27-28：执行打开/关闭/停止窗帘均下发 type=0x81,val=1。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        mock_client.async_send_single_command.reset_mock()

        await _cover_call(hass, service, entity_id)

        _assert_single_command(mock_client, device, io_key)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(
        "service",
        [SERVICE_OPEN_COVER, SERVICE_CLOSE_COVER, SERVICE_STOP_COVER],
        ids=["open", "close", "stop"],
    )
    async def test_c5_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        service: str,
    ):
        """C5 下发返回非 0：抛 command_failed，状态保持推送得到的 opening。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        await _push_entity_update(hass, device, OPEN_IO, RUNNING)
        assert _state(hass, entity_id).state == CoverState.OPENING
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _cover_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        assert _state(hass, entity_id).state == CoverState.OPENING


# ============================================================================
# === sensor：P8 电量 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainControllerBattery:
    """P8：val 为原始电压，v 为剩余电量百分比 [0,100]（由 val 换算）。"""

    async def test_b1_initial_value_and_attributes(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """B1 初始：工厂 {type 0, val 3000, v 85} → 85；单位 %、device_class battery、
        state_class measurement。〔基线〕v 为百分比；单位与设备类〔配置〕。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        assert _float_state(hass, entity_id) == FACTORY_BATTERY
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("v", [0, 85, 100], ids=["v-0", "v-85", "v-100"])
    async def test_b2_entity_update_prefers_v(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list, v: int
    ):
        """B2 逐实体信号：有 v 时取 v（0 与 100 端点也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)
        await _push_entity_update(
            hass, device, BATTERY_IO, {"type": 0, "val": 3000, "v": 50}
        )
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(
            hass, device, BATTERY_IO, {"type": 0, "val": 2500, "v": v}
        )

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0, "val": 90},
            {"type": 0x08, "val": 870},
            {"type": 0x1E, "val": 64},
            {"val": 3000},
        ],
        ids=["type-0", "type-0x08", "invalid-type", "no-type"],
    )
    async def test_b3_entity_update_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        io_data: dict[str, int],
    ):
        """B3 逐实体信号：没有 v 时电量未知，不把 val 当百分比。

        〔基线〕p28：val 是原始电压值，v 才是剩余电量百分比，PDF 没有给出换算公式。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        await _push_entity_update(hass, device, BATTERY_IO, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_b4_invalid_type_without_val_is_unknown(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """B4 缺 v、type=0x1E（异常数据）且没有 val：换算不出也无 val 可取 → unknown，
        实体保持可用。〔附录〕3.5.1：type=0x1E 为无效数据，用来表示异常。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        await _push_entity_update(hass, device, BATTERY_IO, {"type": 0x1E})

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_b5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """B5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → unknown。

        〔基线〕p28；装载时交给 hub 的设备列表（夹具对象）不变（仍为 v 85）。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(BATTERY_IO, {"type": 0, "val": 3000, "v": 42})
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(BATTERY_IO, {"type": 0, "val": 64})
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert device["data"][BATTERY_IO]["v"] == FACTORY_BATTERY


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestCurtainControllerAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → cover P2 与 sensor P8 都 unavailable；
        表恢复后全局刷新 → 回到工厂状态（cover unknown、电量 85）。
        〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_curtain_devices_2_3)
        cover_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        assert _state(hass, cover_id).state == STATE_UNAVAILABLE
        assert _state(hass, sensor_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        assert _state(hass, cover_id).state == STATE_UNKNOWN
        assert _float_state(hass, sensor_id) == FACTORY_BATTERY

    async def test_a2_missing_device_push_while_missing_of_cover(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A2 缺设备后 cover 的逐实体推送（P2 运行）不让它恢复可用；回到设备表后它可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, OPEN_IO, RUNNING)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, entity_id).state == CoverState.OPENING

    async def test_a2_missing_device_push_while_missing_of_sensor(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A2 缺设备后 sensor 的逐实体推送（P8 {v 33}）不让它恢复可用；回到设备表后它可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(
            hass, device, BATTERY_IO, {"type": 0, "val": 3000, "v": 33}
        )
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _float_state(hass, entity_id) == 33

    async def test_a3_missing_cover_ios_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A3 缺 cover IO：先推送 P2 运行 → opening；设备仍在表中但数据里没有
        P2、P3、P4 → unknown（不是 unavailable）；IO 重新出现后全局刷新 → open
        （最后一次运行方向为开）。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, COVER_DOMAIN, device, OPEN_IO)
        entry = setup_integration_curtains_2_3
        await _push_entity_update(hass, device, OPEN_IO, RUNNING)
        assert _state(hass, entity_id).state == CoverState.OPENING

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(*COVER_IOS))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        assert _state(hass, entity_id).state == CoverState.OPEN

    async def test_a3_missing_battery_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A3 缺 P8：设备仍在表中但数据里没有 P8 → unknown（不是 unavailable）；
        P8 重新出现后全局刷新 → 回到 85。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, BATTERY_IO)
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(hass, entry, _drop_ios(BATTERY_IO))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        assert _float_state(hass, entity_id) == FACTORY_BATTERY
