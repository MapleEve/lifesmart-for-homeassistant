"""
规格基线 2.4.3 调光调色控制器/白光智能灯泡逐 IO 测试（SL_LI_WW）。

依据：规格基线 PDF v2.32 p30（2.4.3 表）、附录 3.1（p80 名称与版本）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称与版本）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B6 命名工厂的深拷贝（经 setup_integration_light_versions_2_4_3 装载
  V1、V2 两台，两台 IO 完全相同，只有 fullCls 与 me 不同）；
- SL_LI_WW 只有一张 IO 表：缺 fullCls 或 fullCls 版本未声明时解析到基础规格（PM
  2026-12-22 对全部型号要求兜底，取代此前的严格报错）；
- 灯是整机灯（key 为空串，unique_id 不含 IO 后缀），P1 与 P2 两个 IO 的逐实体信号
  都会刷新它；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 亮度与色温的下发直调实体的 async_turn_on（HA 服务层会把亮度 0 转为关灯）。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT_LIST,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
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
# === 规格基线 2.4.3 参数表 ===
# ============================================================================

DEVTYPE = "SL_LI_WW"
VARIANTS = ["V1", "V2"]

# 附录 3.1（p80）：SL_LI_WW_V1 与 SL_LI_WW_V2 的名称。〔附录〕
SPEC_NAMES = {"V1": "智能灯泡(冷暖白)", "V2": "调光调色智控器(0-10V)"}

# 规格基线下发命令字面值。〔基线〕p30
TYPE_ON = 0x81  # 打开：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭：type=0x80,val=0
TYPE_SET_VAL = 0xCF  # 设置亮度或色温：type=0xcf,val=[0,255]

# 色温范围：P2 的 0 对应最暖 2700K，255 对应最冷 6500K。〔基线〕p30 0 暖光 255 冷光；
# 2700K~6500K 范围为〔配置〕。
MIN_KELVIN = 2700
MAX_KELVIN = 6500


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_variant(devices: list[dict[str, Any]], variant: str) -> dict[str, Any]:
    """按 fullCls 版本在设备列表中取出唯一一台设备。"""
    matched = [
        device for device in devices if device["fullCls"] == f"{DEVTYPE}_{variant}"
    ]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}_{variant}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(hass: HomeAssistant, device: dict[str, Any]) -> str:
    """经实体注册表按整机灯 unique_id（无 IO 后缀）取 light 的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        LIGHT_DOMAIN, DOMAIN, _unique_id(device, "")
    )
    assert entity_id is not None, f"{device['me']} 的 light 实体应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, entity_id: str) -> Any:
    """取已加载的 light 实体对象。"""
    entity = hass.data["entity_components"][LIGHT_DOMAIN].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


def _locate(
    hass: HomeAssistant, devices: list[dict[str, Any]], variant: str
) -> tuple[dict[str, Any], str]:
    """取某个版本的设备与它的整机灯 entity_id。"""
    device = _find_variant(devices, variant)
    return device, _entity_id(hass, device)


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    io_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（core/hub.py 按 IO 的 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, io_key)),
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


def _set_ios(variant: str, io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中某个版本的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_variant(devices, variant)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

    return _mutate


def _drop_ios(variant: str, io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉某个版本的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_variant(devices, variant)["data"]
        for io_key in io_keys:
            del data[io_key]

    return _mutate


def _drop_device(variant: str):
    """返回 mutate 函数：从新表中去掉某个版本的设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        gone = _find_variant(devices, variant)
        devices[:] = [device for device in devices if device is not gone]

    return _mutate


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    io_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条单命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int；
    多命令接口未被调用。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], io_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"
    mock_client.async_send_multi_command.assert_not_called()


def _assert_multi_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    brightness: int | None,
    temp: int | None,
) -> None:
    """断言恰好下发一次多命令 [(P1, 0xcf, 亮度), (P2, 0xcf, 色温)]，val 均为 int；
    值为 None 表示该 IO 不应出现在命令里；单命令接口未被调用。"""
    io_list = [
        {"idx": idx, "type": TYPE_SET_VAL, "val": val}
        for idx, val in (("P1", brightness), ("P2", temp))
        if val is not None
    ]
    mock_client.async_send_multi_command.assert_called_once_with(
        device["agt"], device["me"], io_list
    )
    for io in mock_client.async_send_multi_command.call_args.args[2]:
        assert type(io["val"]) is int, f"下发 val 应为 int，实际为 {type(io['val'])!r}"
    mock_client.async_send_single_command.assert_not_called()


async def _light_call(
    hass: HomeAssistant, service: str, entity_id: str, **service_data: Any
) -> None:
    """调用 light 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        LIGHT_DOMAIN,
        service,
        {ATTR_ENTITY_ID: entity_id, **service_data},
        blocking=True,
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
# === 版本：解析、实体集合与 model ===
# ============================================================================


class TestSmartBulbVersionNames:
    """SL_LI_WW 的 V1、V2 解析名称与基础规格兜底（不装载集成）。"""

    def test_v0_fixture_has_two_variants(
        self, mock_light_version_devices_2_4_3: list
    ):
        """V0 版本夹具恰为 2 台：fullCls 分别为 SL_LI_WW_V1、SL_LI_WW_V2，me 不同。"""
        devices = mock_light_version_devices_2_4_3

        assert len(devices) == 2
        assert [device["fullCls"] for device in devices] == [
            "SL_LI_WW_V1",
            "SL_LI_WW_V2",
        ]
        assert len({device["me"] for device in devices}) == 2

    @pytest.mark.parametrize("variant", VARIANTS)
    def test_v1_resolved_name_matches_appendix(
        self, mock_light_version_devices_2_4_3: list, variant: str
    ):
        """V1 解析后的 name 等于附录 3.1 对应版本名称，device_mode 与 fullCls 版本一
        致，model 为 SL_LI_WW_Vn。〔附录〕p80：V1 智能灯泡(冷暖白)、V2 调光调色智控器
        (0-10V)。"""
        device = _find_variant(mock_light_version_devices_2_4_3, variant)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[variant]
        assert result.device_config.device_mode == variant
        assert result.device_config.model == f"{DEVTYPE}_{variant}"

    def test_v2_missing_version_evidence_uses_base_spec(
        self, mock_light_version_devices_2_4_3: list
    ):
        """V2 缺 fullCls（也没有 version）：解析到基础规格，IO 表与 V1 相同。

        〔基线〕p30 只有一张 P1、P2 表；〔附录〕p80 名称；兜底依 PM 2026-12-22。
        """
        device = copy.deepcopy(_find_variant(mock_light_version_devices_2_4_3, "V1"))
        del device["fullCls"]

        assert DEVICE_SPECS_DATA[DEVTYPE]["version_required"] is False
        assert set(DEVICE_SPECS_DATA[DEVTYPE]["version_modes"]) == set(VARIANTS)
        self._assert_base_spec(device, mock_light_version_devices_2_4_3)

    def test_v3_undeclared_version_uses_base_spec(
        self, mock_light_version_devices_2_4_3: list
    ):
        """V3 未声明的 SL_LI_WW_V99：同样解析到基础规格，不虚构版本。

        〔基线〕p30 只有一张 P1、P2 表；兜底依 PM 2026-12-22。
        """
        device = copy.deepcopy(_find_variant(mock_light_version_devices_2_4_3, "V1"))
        device["fullCls"] = "SL_LI_WW_V99"

        self._assert_base_spec(device, mock_light_version_devices_2_4_3)

    @staticmethod
    def _assert_base_spec(device: dict[str, Any], devices: list) -> None:
        """设备解析到 SL_LI_WW 基础规格，IO 表与 V1 相同。"""
        resolver = get_device_resolver()

        result = resolver.resolve_device_config(device)

        assert result.success, result.error_message
        config = result.device_config
        assert config.device_type == DEVTYPE
        assert config.device_mode is None
        assert config.model == DEVTYPE
        assert config.name == DEVICE_SPECS_DATA[DEVTYPE]["name"]
        declared = resolver.resolve_device_config(_find_variant(devices, "V1"))
        assert config.platforms == declared.device_config.platforms


@pytest.mark.usefixtures("setup_integration_light_versions_2_4_3")
class TestSmartBulbVersionEntities:
    """V1、V2 两台同时装载：各自一个整机 light，设备注册表 model 随 fullCls。"""

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v4_variant_registers_single_light_with_model(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """V4 每个版本各注册一个整机 light（unique_id 不含 IO 后缀，P1、P2 不单独成
        实体），设备注册表 model 为 SL_LI_WW_Vn。

        〔基线〕P1 亮度与 P2 色温合为一盏灯；model 随 fullCls 解析〔推论〕。
        """
        device = _find_variant(mock_light_version_devices_2_4_3, variant)

        actual = _registry_entities(hass, device)

        assert actual == {(LIGHT_DOMAIN, _unique_id(device, ""))}
        assert _device_entry(hass, device).model == f"{DEVTYPE}_{variant}"

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v5_variant_turn_on_targets_own_device(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        mock_client: AsyncMock,
        variant: str,
    ):
        """V5 每个版本的开灯命令发往自己的 (agt, me)：单命令 (P1, 0x81, 1)。

        〔基线〕p30；两台共用 hub，下发目标由实体自己的设备决定〔推论〕。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)


    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v6_entity_description(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """V6 实体描述：key 空串、data_type dimmer_light、整机灯、主 IO P1、辅助 IO
        P2；P1 与 P2 的命令类型与固定值逐项等于规格字面值。

        〔基线〕p30：打开 0x81/1、关闭 0x80/0、设置亮度与设置色温均为 0xcf（val 为
        运行时值）；描述形态〔配置〕。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entity = _entity_object(hass, entity_id)
        description = entity.entity_description

        assert type(entity).__name__ == "LifeSmartDimmerLight"
        assert description.key == ""
        assert description.data_type == "dimmer_light"
        assert description.is_device_level is True
        assert description.primary_io == "P1"
        assert description.secondary_io == "P2"
        assert set(description.ios) == {"P1", "P2"}
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["P1"].commands.items()
        } == {
            "on": (TYPE_ON, 1),
            "off": (TYPE_OFF, 0),
            "set_brightness": (TYPE_SET_VAL, None),
        }
        assert {
            name: (command.cmd_type, command.val)
            for name, command in description.ios["P2"].commands.items()
        } == {"set_color_temp": (TYPE_SET_VAL, None)}
        assert device["fullCls"] == f"{DEVTYPE}_{variant}"


# ============================================================================
# === 状态解析 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_light_versions_2_4_3")
class TestSmartBulbState:
    """P1：type%2 判开关、val 为亮度 [0,255]；P2：val 为色温 [0,255]（0 暖 255 冷）。"""

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_s1_initial_state_and_capabilities(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """S1 初始：工厂 P1 {0x81, 128}、P2 {0, 128} → on、亮度 128、色温 4607K、
        color_mode color_temp；色模式只有 color_temp，色温范围 2700K~6500K，不支持
        效果。

        〔基线〕p30 范围 [0,255]；换算与范围〔推论〕；色模式〔配置〕。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        attributes = state.attributes
        assert attributes.get(ATTR_COLOR_MODE) == ColorMode.COLOR_TEMP
        assert attributes.get(ATTR_BRIGHTNESS) == 128
        assert attributes.get(ATTR_COLOR_TEMP_KELVIN) == 4607
        assert set(attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {
            ColorMode.COLOR_TEMP
        }
        assert not attributes.get(ATTR_SUPPORTED_FEATURES) & LightEntityFeature.EFFECT
        assert ATTR_EFFECT_LIST not in attributes
        entity = _entity_object(hass, entity_id)
        assert entity.min_color_temp_kelvin == MIN_KELVIN
        assert entity.max_color_temp_kelvin == MAX_KELVIN
        assert device["data"]["P2"]["val"] == 128

    @pytest.mark.parametrize(
        ("val", "expected_brightness"),
        [
            # 〔基线〕亮度范围 [0,255]，255 最亮，直接取原值
            (0, 0),
            (128, 128),
            (255, 255),
            # 〔推论〕区间外、非整数不夹取，亮度未知
            (256, None),
            (-1, None),
            ("bad", None),
            (12.5, None),
        ],
        ids=["zero", "128", "255", "above-255", "below-0", "string", "float"],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_s2_brightness_value(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
        val: Any,
        expected_brightness: int | None,
    ):
        """S2 逐实体信号 P1 {0x81, val}：on，亮度等于 val，区间外或非整数时亮度为
        None。"""
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)

        await _push_entity_update(hass, device, "P1", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness

    @pytest.mark.parametrize(
        ("val", "expected_kelvin"),
        [
            # 〔基线〕0 表示暖光，255 表示冷光；线性换算 2700K~6500K〔推论〕
            (0, 2700),
            (63, 3639),
            (64, 3654),
            (100, 4190),
            (127, 4593),
            (128, 4607),
            (200, 5680),
            (255, 6500),
            # 〔推论〕区间外、非整数不夹取，色温未知
            (256, None),
            (-1, None),
            ("bad", None),
            (12.5, None),
        ],
        ids=[
            "warm-0",
            "63",
            "64",
            "100",
            "127",
            "128",
            "200",
            "cold-255",
            "above-255",
            "below-0",
            "string",
            "float",
        ],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_s3_color_temp_scaling(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
        val: Any,
        expected_kelvin: int | None,
    ):
        """S3 逐实体信号 P2 {0, val}：色温按 [0,255] → 2700K~6500K 线性换算
        round(2700 + val/255*3800)，区间外或非整数时色温为 None；开关状态不受影响。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)

        await _push_entity_update(hass, device, "P2", {"type": 0, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == expected_kelvin

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            ({"type": 0x81, "val": 128}, STATE_ON),
            ({"type": 0x80, "val": 128}, STATE_OFF),
        ],
        ids=["odd-on", "even-off"],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_s4_type_parity_of_p1_decides_power(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """S4 逐实体信号 P1：按 type 奇偶判定开关，忽略 val。〔基线〕type%2。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        opposite_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(
            hass, device, "P1", {"type": opposite_type, "val": 128}
        )
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "P1", io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_s5_p2_type_does_not_decide_power(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """S5 P2 的 type 不参与开关判定：P1 为开时推送 P2 {0x80, 255} 仍为 on，只更新
        色温。〔基线〕P1 的 type%2 表示开关；P2 只有设置色温的命令。"""
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)

        await _push_entity_update(hass, device, "P2", {"type": TYPE_OFF, "val": 255})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == 6500

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_s6_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_light_versions_2_4_3: ConfigEntry,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """S6 全局刷新：hub 整表替换，先 P1 {0x81, 255}、P2 {0, 0} → on、亮度 255、
        色温 2700K；再 P1 {0x80, 0} → off。

        〔基线〕type%2、范围；装载时交给 hub 的设备列表（夹具对象）不变（P1 仍为
        128）：新状态只可能来自 hub 当前表。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entry = setup_integration_light_versions_2_4_3

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(
                variant,
                {"P1": {"type": 0x81, "val": 255}, "P2": {"type": 0, "val": 0}},
            ),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 255
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == 2700
        assert device["data"]["P1"]["val"] == 128

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(variant, {"P1": {"type": 0x80, "val": 0}})
        )
        assert _state(hass, entity_id).state == STATE_OFF


# ============================================================================
# === 下发命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_light_versions_2_4_3")
class TestSmartBulbCommands:
    """裸开与关灯发 P1 单命令；设亮度只发 P1，设色温只发 P2（type=0xcf）。"""

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_c1_turn_on_and_off_single_commands(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        mock_client: AsyncMock,
        variant: str,
    ):
        """C1 开灯 (P1, 0x81, 1)、关灯 (P1, 0x80, 0)：各恰一条单命令，不发 P2、
        不发多命令；状态随之切换，亮度与色温保持。

        〔基线〕p30 打开 type=0x81,val=1；关闭 type=0x80,val=0。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)

        await _light_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_OFF, 0)
        assert _state(hass, entity_id).state == STATE_OFF
        mock_client.async_send_single_command.reset_mock()

        await _light_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", TYPE_ON, 1)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == 4607

    @pytest.mark.parametrize(
        ("kwargs", "sent_brightness", "sent_temp", "expected_kelvin"),
        [
            # 亮度与色温都给：4000K → round(1300*255/3800)=87，回读 3996K〔推论〕
            ({"brightness": 200, "color_temp_kelvin": 4000}, 200, 87, 3996),
            # 只给亮度：只发 P1，色温不变〔基线〕p30
            ({"brightness": 64}, 64, None, 4607),
            # 只给色温：只发 P2，亮度不变；端点 2700K→0、6500K→255〔基线〕p30
            ({"color_temp_kelvin": 2700}, None, 0, 2700),
            ({"color_temp_kelvin": 6500}, None, 255, 6500),
            # 超出范围夹取到 2700K~6500K〔推论〕
            ({"color_temp_kelvin": 9999}, None, 255, 6500),
            ({"color_temp_kelvin": 1000}, None, 0, 2700),
            # 亮度 0 是合法的 [0,255] 取值；HA 服务层会转关灯，所以直调实体
            ({"brightness": 0}, 0, None, 4607),
        ],
        ids=[
            "both",
            "brightness-only",
            "warmest",
            "coldest",
            "above-max-clamped",
            "below-min-clamped",
            "brightness-zero",
        ],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_c2_turn_on_with_brightness_or_color_temp_multi_command(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        mock_client: AsyncMock,
        variant: str,
        kwargs: dict[str, Any],
        sent_brightness: int | None,
        sent_temp: int | None,
        expected_kelvin: int,
    ):
        """C2 灯开着时设亮度或色温：一次多命令，只含用户给出的项（P1、P2 均为
        0xcf），无单命令；没给的一项保持原值。

        〔基线〕p30 设置亮度、设置色温均为 type=0xcf,val=[0,255]；换算与夹取〔推论〕。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entity = _entity_object(hass, entity_id)

        await entity.async_turn_on(**kwargs)

        _assert_multi_command(mock_client, device, sent_brightness, sent_temp)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == (
            128 if sent_brightness is None else sent_brightness
        )
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == expected_kelvin

    @pytest.mark.parametrize(
        ("kwargs", "sent_brightness", "sent_temp"),
        [
            # 当前亮度未知：只给色温时不发 P1；4000K → 87〔基线〕p30
            ({"color_temp_kelvin": 4000}, None, 87),
            # 当前色温未知：只给亮度时不发 P2〔基线〕p30
            ({"brightness": 100}, 100, None),
        ],
        ids=["brightness-unknown", "color-temp-unknown"],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_c3_unknown_current_values_are_not_sent(
        self,
        hass: HomeAssistant,
        setup_integration_light_versions_2_4_3: ConfigEntry,
        mock_light_version_devices_2_4_3: list,
        mock_client: AsyncMock,
        variant: str,
        kwargs: dict[str, Any],
        sent_brightness: int | None,
        sent_temp: int | None,
    ):
        """C3 当前亮度与色温未知（P1 无 val、没有 P2）时，没给的一项不补默认值，也
        不下发。

        〔基线〕p30 设置亮度只对 P1 下发，设置色温只对 P2 下发，两条命令互相独立。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entity = _entity_object(hass, entity_id)
        entry = setup_integration_light_versions_2_4_3

        def _unknown(devices: list[dict[str, Any]]) -> None:
            data = _find_variant(devices, variant)["data"]
            data["P1"] = {"type": TYPE_ON}
            del data["P2"]

        await _global_refresh_with_replaced_table(hass, entry, _unknown)
        assert _state(hass, entity_id).attributes.get(ATTR_BRIGHTNESS) is None

        await entity.async_turn_on(**kwargs)

        _assert_multi_command(mock_client, device, sent_brightness, sent_temp)

    @pytest.mark.parametrize(
        "kwargs",
        [{"brightness": 200, "color_temp_kelvin": 4000}, {"brightness": 64}],
        ids=["both", "brightness-only"],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_c4_multi_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        mock_client: AsyncMock,
        variant: str,
        kwargs: dict[str, Any],
    ):
        """C4 多命令返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        _, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entity = _entity_object(hass, entity_id)
        before = _state(hass, entity_id)
        mock_client.async_send_multi_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await entity.async_turn_on(**kwargs)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)

    @pytest.mark.parametrize(
        "service", [SERVICE_TURN_ON, SERVICE_TURN_OFF], ids=["turn-on", "turn-off"]
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_c5_single_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_light_version_devices_2_4_3: list,
        mock_client: AsyncMock,
        variant: str,
        service: str,
    ):
        """C5 裸开、关灯的单命令返回非 0：抛 command_failed，状态与属性保持原值。
        〔配置〕命令成功之后才更新本地状态。"""
        _, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _light_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_light_versions_2_4_3")
class TestSmartBulbAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_light_versions_2_4_3: ConfigEntry,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """A1 缺设备：hub 整表替换去掉该版本设备 → 它 unavailable，另一个版本不受
        影响；表恢复后全局刷新 → 回到工厂状态（on、亮度 128）。
        〔配置〕设备缺失即不可用，刷新恢复。"""
        _, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        other = "V2" if variant == "V1" else "V1"
        _, other_id = _locate(hass, mock_light_version_devices_2_4_3, other)
        entry = setup_integration_light_versions_2_4_3

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(variant))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        assert _state(hass, other_id).state == STATE_ON

        await _refresh_with_table(hass, entry, mock_light_version_devices_2_4_3)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128

    @pytest.mark.parametrize(
        ("io_key", "io_data"),
        [
            ("P1", {"type": TYPE_OFF, "val": 30}),
            ("P2", {"type": 0, "val": 255}),
        ],
        ids=["p1-signal", "p2-signal"],
    )
    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_light_versions_2_4_3: ConfigEntry,
        mock_light_version_devices_2_4_3: list,
        variant: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """A2 缺设备后 P1 或 P2 任一 IO 的逐实体推送不让整机灯恢复可用；回到设备表后整机灯可用并按推送值
        更新：P1 {0x80, 30} → off；P2 {0, 255} → on、色温 6500K。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_light_versions_2_4_3, _drop_device(variant)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        state = _state(hass, entity_id)
        if io_key == "P1":
            assert state.state == STATE_OFF
        else:
            assert state.state == STATE_ON
            assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == 6500

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_a3_missing_p1_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_light_versions_2_4_3: ConfigEntry,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """A3 缺 P1：设备仍在表中但数据里没有 P1（开关与亮度来源）→ unknown（不是
        unavailable）；P1 重新出现后全局刷新 → 回到 on。
        〔配置〕IO 缺失值为未知，实体保持可用。"""
        _, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entry = setup_integration_light_versions_2_4_3

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(variant, ("P1",))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_light_version_devices_2_4_3)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_a4_missing_p2_keeps_power_and_drops_color_temp(
        self,
        hass: HomeAssistant,
        setup_integration_light_versions_2_4_3: ConfigEntry,
        mock_light_version_devices_2_4_3: list,
        variant: str,
    ):
        """A4 缺 P2：数据里没有 P2 → 仍按 P1 显示 on 与亮度 128，色温为 None，实体
        保持可用；P2 重新出现后全局刷新 → 色温恢复为 4607K。
        〔配置〕IO 缺失值为未知，实体保持可用。"""
        _, entity_id = _locate(hass, mock_light_version_devices_2_4_3, variant)
        entry = setup_integration_light_versions_2_4_3

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(variant, ("P2",))
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) is None

        await _refresh_with_table(hass, entry, mock_light_version_devices_2_4_3)
        restored = _state(hass, entity_id).attributes.get(ATTR_COLOR_TEMP_KELVIN)
        assert restored == 4607
