"""
测试 entity.py 的新实体基类：订阅、可用性、命令下发与设备注册表信息。

实体经 MockEntityPlatform 真实加入平台，设备信息一律经设备注册表的 DeviceEntry 读取，
不对 lifesmart_device_info 的返回值做按 key 读写或 in 判断。
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockEntityPlatform,
)

from custom_components.lifesmart_iot.core.command_dispatch import resolve_command_type
from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    DOMAIN,
    MANUFACTURER,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.hub import LifeSmartHub
from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from custom_components.lifesmart_iot.entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)
from ..utils.helpers import attach_hub, create_mock_hub
from ..utils.typed_factories import create_gen2_devices, create_mock_config_data

HUB = "hub-1"
ME = "dev-1"
DEVTYPE = "SL_TEST"
ENTITY_DOMAIN = "sensor"


def _device(**data):
    """返回合成设备；data 给出 IO 数据，缺省为 P2、P3、P4 各有值。"""
    return {
        "agt": HUB,
        "me": ME,
        "devtype": DEVTYPE,
        "name": "Test Device",
        "ver": "1.0.0",
        "data": data or {"P2": {"val": 1}, "P3": {"val": 2}, "P4": {"val": 3}},
    }


def _description(key="P2", io_keys=("P2",), commands=None):
    """按给定 IO 键生成描述；commands 为 IO 键到命令名映射的字典。"""
    commands = commands or {}
    return LifeSmartEntityDescription(
        key=key,
        ios={
            io_key: LifeSmartIO(
                key=io_key,
                processor_type="direct_value",
                commands=commands.get(io_key, {}),
            )
            for io_key in io_keys
        },
    )


class _TestEntity(LifeSmartDeviceEntity):
    """记录各钩子调用的最小子类。"""

    def __init__(self, entry, device, description, model=DEVTYPE):
        self.pushes = []
        self.updates = []
        self.values = {}
        super().__init__(entry, device, model, description)

    def _update_from_device(self, device):
        self.updates.append(device)
        data = device.get("data", {})
        self.values = {
            io_key: self._io_value(io_key, data.get(io_key))
            for io_key in self.entity_description.ios
        }

    def _update_from_push(self, io_key, io):
        self.pushes.append((io_key, io))

    async def async_do(self, io_key, name, value=None):
        """下发命令成功后写状态（供 N10 验证失败时不写）。"""
        await self._async_send(io_key, name, value)
        self.async_write_ha_state()


@pytest.fixture
def client():
    """返回下发成功（返回码 0）的客户端替身。"""
    mock_client = MagicMock()
    mock_client.async_send_single_command = AsyncMock(return_value=0)
    return mock_client


@pytest.fixture
def entry(hass: HomeAssistant, client):
    """返回挂了 hub 替身的已加载 entry，hub 设备表含 _device()。"""
    hub = create_mock_hub([_device()], client)
    config_entry = MockConfigEntry(domain=DOMAIN, data=create_mock_config_data())
    return attach_hub(hass, hub, config_entry)


async def _add(hass: HomeAssistant, entry, *entities):
    """经真实实体平台加入实体（带 config entry，设备信息会写入注册表）。"""
    platform = MockEntityPlatform(hass, domain=ENTITY_DOMAIN, platform_name=DOMAIN)
    platform.config_entry = entry
    await platform.async_add_entities(list(entities))
    await hass.async_block_till_done()


def _push_signal(entry, io_key):
    """hub 推送分发使用的信号名（同一公式）。"""
    unique_id = generate_unique_id(DEVTYPE, HUB, ME, io_key)
    return push_signal(entry.entry_id, unique_id)


async def _send(hass: HomeAssistant, signal, *args):
    async_dispatcher_send(hass, signal, *args)
    await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_subscribes_every_io_and_refresh_and_unsubscribes_on_remove(
    hass: HomeAssistant, entry
):
    """N7：对描述的每个 IO 信号与全局刷新信号都已订阅；移除后全部退订。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2", "P3")))
    await _add(hass, entry, entity)
    assert len(entity.updates) == 1

    io = {"idx": "P2", "val": 1}
    await _send(hass, _push_signal(entry, "P2"), io)
    await _send(hass, _push_signal(entry, "P3"), {"idx": "P3", "val": 1})
    await _send(hass, refresh_signal(entry.entry_id))

    assert [io_key for io_key, _ in entity.pushes] == ["P2", "P3"]
    assert len(entity.updates) == 2

    await entity.async_remove()
    await _send(hass, _push_signal(entry, "P2"), io)
    await _send(hass, _push_signal(entry, "P3"), io)
    await _send(hass, refresh_signal(entry.entry_id))

    assert len(entity.pushes) == 2
    assert len(entity.updates) == 2


@pytest.mark.asyncio
async def test_push_does_not_restore_availability_of_missing_device(
    hass: HomeAssistant, entry
):
    """N8：刷新置不可用后，推送照常以该 io_key 调用钩子，但不恢复可用。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2",)))
    await _add(hass, entry, entity)
    entry.runtime_data.get_devices.return_value = []

    await _send(hass, refresh_signal(entry.entry_id))
    assert hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE

    io = {"idx": "P2", "val": 1}
    await _send(hass, _push_signal(entry, "P2"), io)

    assert entity.available is False
    assert entity.pushes == [("P2", io)]
    assert hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE


@pytest.mark.asyncio
async def test_availability_change_keeps_pushed_values(hass: HomeAssistant, entry):
    """只改可用性的信号（参数 False）不回读设备表。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2",)))
    await _add(hass, entry, entity)

    entry.runtime_data._offline_hubs.add(HUB)
    await _send(hass, refresh_signal(entry.entry_id), False)
    assert hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE

    entry.runtime_data._offline_hubs.clear()
    await _send(hass, refresh_signal(entry.entry_id), False)
    assert hass.states.get(entity.entity_id).state != STATE_UNAVAILABLE
    assert len(entity.updates) == 1


@pytest.mark.asyncio
async def test_unavailable_while_hub_cannot_get_data(hass: HomeAssistant, entry):
    """hub 取不到数据时不可用，期间的推送也不会让它恢复；hub 恢复后按设备表恢复。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2",)))
    await _add(hass, entry, entity)

    entry.runtime_data.available = False
    await _send(hass, refresh_signal(entry.entry_id))
    assert hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE
    await _send(hass, _push_signal(entry, "P2"), {"idx": "P2", "val": 1})
    assert hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE

    entry.runtime_data.available = True
    await _send(hass, refresh_signal(entry.entry_id))
    assert hass.states.get(entity.entity_id).state != STATE_UNAVAILABLE


@pytest.mark.asyncio
async def test_multi_io_push_routes_by_io_key_and_keeps_unique_id(
    hass: HomeAssistant, entry
):
    """N8b：多 IO 描述，P3 的推送信号以 io_key "P3" 调用钩子并写状态；unique_id 仍取 key。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2", "P3", "P4")))
    await _add(hass, entry, entity)
    io = {"idx": "P3", "val": 7}

    with patch.object(entity, "async_write_ha_state") as write_state:
        await _send(hass, _push_signal(entry, "P3"), io)

    assert entity.pushes == [("P3", io)]
    write_state.assert_called_once_with()
    assert entity.unique_id == generate_unique_id(DEVTYPE, HUB, ME, "P2")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "steps,expected_available,expected_p3",
    [
        pytest.param(("absent",), False, 2, id="device_missing"),
        pytest.param(("no_io",), True, None, id="io_missing"),
        pytest.param(("absent", "present"), True, 9, id="device_returns"),
    ],
)
async def test_refresh_availability_follows_device_table(
    hass: HomeAssistant, entry, steps, expected_available, expected_p3
):
    """N9：设备缺失不可用；设备在而 IO 缺失可用且值为 None；设备重现恢复可用。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2", "P3")))
    await _add(hass, entry, entity)
    tables = {
        "absent": [],
        "no_io": [_device(P2={"val": 5})],
        "present": [_device(P2={"val": 5}, P3={"val": 9})],
    }

    for step in steps:
        entry.runtime_data.get_devices.return_value = tables[step]
        await _send(hass, refresh_signal(entry.entry_id))

    assert entity.available is expected_available
    assert entity.values["P3"] == expected_p3
    assert entity._io_value("P3", None) is None


@pytest.fixture
async def two_entry_entities(hass: HomeAssistant, client):
    """两个 entry 各挂真实 hub、各加入一个实体，设备表里是同一台设备。

    两个实体的 unique_id 相同，所以放在不同的实体域，让注册表都接受。
    返回两组（hub, 实体）。
    """
    pairs = []
    for index, domain in enumerate(("sensor", "switch")):
        config_entry = MockConfigEntry(
            domain=DOMAIN,
            data=create_mock_config_data(),
            entry_id=f"two_entries_{index}",
        )
        config_entry.add_to_hass(hass)
        hub = LifeSmartHub(hass, config_entry)
        hub.client = client
        hub.devices = [_device()]
        attach_hub(hass, hub, config_entry)
        entity = _TestEntity(config_entry, _device(), _description("P2", ("P2",)))
        platform = MockEntityPlatform(hass, domain=domain, platform_name=DOMAIN)
        platform.config_entry = config_entry
        await platform.async_add_entities([entity])
        pairs.append((hub, entity))
    await hass.async_block_till_done()
    assert pairs[0][1].unique_id == pairs[1][1].unique_id
    assert all(hass.states.get(entity.entity_id) for _, entity in pairs)
    return pairs


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [0, 1], ids=["first_entry", "second_entry"])
async def test_push_reaches_only_entities_of_its_own_entry(
    hass: HomeAssistant, two_entry_entities, source
):
    """两个 entry 并存：一个 entry 收到推送，另一个 entry 的同名实体不更新。"""
    hub, entity = two_entry_entities[source]
    _, other = two_entry_entities[1 - source]
    msg = {"agt": HUB, "me": ME, "devtype": DEVTYPE, "idx": "P2", "val": 9}

    with patch.object(other, "async_write_ha_state") as other_write:
        await hub.data_update_handler({"msg": msg})
        await hass.async_block_till_done()

    assert entity.pushes == [("P2", msg)]
    assert other.pushes == []
    other_write.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [0, 1], ids=["first_entry", "second_entry"])
@pytest.mark.parametrize("trigger", ["periodic", "local_reconnect"])
async def test_refresh_reaches_only_entities_of_its_own_entry(
    hass: HomeAssistant, two_entry_entities, client, source, trigger
):
    """两个 entry 并存：一个 entry 定时刷新或本地重连，另一个 entry 的实体不更新。"""
    hub, entity = two_entry_entities[source]
    _, other = two_entry_entities[1 - source]
    assert (len(entity.updates), len(other.updates)) == (1, 1)
    devices = [_device(P2={"val": 9})]

    with patch.object(other, "async_write_ha_state") as other_write:
        if trigger == "periodic":
            client.async_get_all_devices = AsyncMock(return_value=devices)
            await hub._async_periodic_refresh()
        else:
            await hub._local_update_callback({"type": "refresh", "devices": devices})
        await hass.async_block_till_done()

    assert entity.updates[1:] == devices
    assert len(other.updates) == 1
    other_write.assert_not_called()


@pytest.mark.asyncio
async def test_send_nonzero_code_raises_command_failed_without_state_write(
    hass: HomeAssistant, entry, client
):
    """N10：返回码 5 → command_failed，调用方在下发之后的状态写入不执行。"""
    command = LifeSmartCommand(idx="P2", cmd_type=CMD_TYPE_ON, val=1)
    entity = _TestEntity(
        entry, _device(), _description("P2", ("P2",), {"P2": {"on": command}})
    )
    await _add(hass, entry, entity)
    client.async_send_single_command.return_value = 5

    with patch.object(entity, "async_write_ha_state") as write_state:
        with pytest.raises(HomeAssistantError) as exc_info:
            await entity.async_do("P2", "on")

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_failed"
    assert exc_info.value.translation_placeholders == {"code": "5"}
    client.async_send_single_command.assert_awaited_once_with(
        HUB, ME, "P2", CMD_TYPE_ON, 1
    )
    write_state.assert_not_called()


@pytest.mark.asyncio
async def test_send_unknown_command_raises_service_validation_error(
    hass: HomeAssistant, entry, client
):
    """N10b：描述中不存在的命令名 → command_not_supported，客户端未被调用。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2",)))
    await _add(hass, entry, entity)

    with pytest.raises(ServiceValidationError) as exc_info:
        await entity._async_send("P2", "missing")

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_not_supported"
    assert exc_info.value.translation_placeholders == {
        "entity_id": entity.entity_id,
        "command": "missing",
    }
    assert entity._supports("P2", "missing") is False
    client.async_send_single_command.assert_not_called()


@pytest.mark.asyncio
async def test_multi_io_set_config_from_production_resolver(
    hass: HomeAssistant, entry, client
):
    """N10c：SL_NATURE climate_mode 的 P6、P7、P9 都保留 set_config，按 IO 的 idx 下发。"""
    device = create_gen2_devices(["SL_NATURE"])[0]
    device["data"]["P5"] = {"val": 3}
    resolver = get_device_resolver()
    ios = {}
    for io_key in ("P6", "P7", "P9"):
        io_config = (resolver.get_platform_config(device, "climate") or {}).get(io_key)
        ios[io_key] = LifeSmartIO(
            key=io_key,
            processor_type=io_config["processor_type"],
            conversion=io_config.get("conversion"),
            commands={
                name: LifeSmartCommand(
                    idx=str(meta.get("idx", io_key)),
                    cmd_type=resolve_command_type(meta["type"]),
                    val=meta.get("val"),
                )
                for name, meta in io_config["commands"].items()
            },
        )
    description = LifeSmartEntityDescription(key="P7", ios=ios)
    entity = _TestEntity(entry, device, description, model="SL_NATURE")
    await _add(hass, entry, entity)

    assert all(entity._supports(io_key, "set_config") for io_key in ios)
    assert ios["P7"].commands["set_config"].cmd_type == CMD_TYPE_SET_CONFIG
    assert ios["P7"].commands["set_config"].val is None

    await entity._async_send("P7", "set_config", 4)

    client.async_send_single_command.assert_awaited_once_with(
        device["agt"], device["me"], "P7", CMD_TYPE_SET_CONFIG, 4
    )
    assert ios["P7"].commands["set_config"].idx == "P7"
    assert ios["P6"].commands["set_config"].idx == "P6"
    assert ios["P9"].commands["set_config"].idx == "P9"


@pytest.mark.asyncio
async def test_send_command_without_value_raises_service_validation_error(
    hass: HomeAssistant, entry, client
):
    """N10d：命令 val 为 None 且调用方未给运行时值 → command_not_supported，不下发。"""
    command = LifeSmartCommand(idx="P2", cmd_type=CMD_TYPE_SET_CONFIG, val=None)
    entity = _TestEntity(
        entry, _device(), _description("P2", ("P2",), {"P2": {"set_config": command}})
    )
    await _add(hass, entry, entity)

    with pytest.raises(ServiceValidationError) as exc_info:
        await entity._async_send("P2", "set_config")

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_not_supported"
    client.async_send_single_command.assert_not_called()

    await entity._async_send("P2", "set_config", 0)
    client.async_send_single_command.assert_awaited_once_with(
        HUB, ME, "P2", CMD_TYPE_SET_CONFIG, 0
    )


def test_command_defaults_and_type_from_state_flags():
    """LifeSmartCommand 的 type_from_state、non_volatile 缺省为 False，可声明无静态类型。"""
    plain = LifeSmartCommand(idx="P2", cmd_type=CMD_TYPE_ON, val=1)
    runtime_typed = LifeSmartCommand(
        idx="P5", cmd_type=None, val=None, type_from_state=True, non_volatile=True
    )

    assert plain.type_from_state is False
    assert plain.non_volatile is False
    assert runtime_typed.cmd_type is None
    assert runtime_typed.type_from_state is True
    assert runtime_typed.non_volatile is True


@pytest.mark.asyncio
async def test_send_uses_caller_cmd_type_for_type_from_state_command(
    hass: HomeAssistant, entry, client
):
    """type_from_state 命令没有静态类型，由调用方的 cmd_type 下发；非掉电保存仍是 5 参调用。"""
    command = LifeSmartCommand(idx="P5", cmd_type=None, val=None, type_from_state=True)
    entity = _TestEntity(
        entry, _device(), _description("P2", ("P2",), {"P2": {"set_config": command}})
    )
    await _add(hass, entry, entity)

    await entity._async_send("P2", "set_config", 12, cmd_type=129)

    client.async_send_single_command.assert_awaited_once_with(HUB, ME, "P5", 129, 12)


@pytest.mark.asyncio
async def test_send_forwards_non_volatile_only_when_command_requires_it(
    hass: HomeAssistant, entry, client
):
    """non_volatile 命令带 non_volatile=True 下发；普通命令保持 5 参调用。"""
    persistent = LifeSmartCommand(
        idx="P5",
        cmd_type=None,
        val=None,
        type_from_state=True,
        non_volatile=True,
    )
    plain = LifeSmartCommand(idx="P2", cmd_type=CMD_TYPE_ON, val=1)
    entity = _TestEntity(
        entry,
        _device(),
        _description("P2", ("P2",), {"P2": {"set_config": persistent, "on": plain}}),
    )
    await _add(hass, entry, entity)

    await entity._async_send("P2", "set_config", 12, cmd_type=129)
    await entity._async_send("P2", "on")

    assert client.async_send_single_command.await_args_list[0].args == (
        HUB,
        ME,
        "P5",
        129,
        12,
    )
    assert client.async_send_single_command.await_args_list[0].kwargs == {
        "non_volatile": True
    }
    assert client.async_send_single_command.await_args_list[1].args == (
        HUB,
        ME,
        "P2",
        CMD_TYPE_ON,
        1,
    )
    assert client.async_send_single_command.await_args_list[1].kwargs == {}


@pytest.mark.asyncio
async def test_send_cmd_type_overrides_static_command_type(
    hass: HomeAssistant, entry, client
):
    """调用方给出 cmd_type 时覆盖命令自带的 cmd_type。"""
    command = LifeSmartCommand(idx="P2", cmd_type=CMD_TYPE_ON, val=1)
    entity = _TestEntity(
        entry, _device(), _description("P2", ("P2",), {"P2": {"on": command}})
    )
    await _add(hass, entry, entity)

    await entity._async_send("P2", "on", cmd_type=CMD_TYPE_SET_CONFIG)

    client.async_send_single_command.assert_awaited_once_with(
        HUB, ME, "P2", CMD_TYPE_SET_CONFIG, 1
    )


@pytest.mark.asyncio
async def test_send_type_from_state_command_without_type_raises_not_supported(
    hass: HomeAssistant, entry, client
):
    """type_from_state 命令调用方未给 cmd_type（解析不出类型）→ command_not_supported，不下发。"""
    command = LifeSmartCommand(
        idx="P5", cmd_type=None, val=None, type_from_state=True, non_volatile=True
    )
    entity = _TestEntity(
        entry, _device(), _description("P2", ("P2",), {"P2": {"set_config": command}})
    )
    await _add(hass, entry, entity)

    with pytest.raises(ServiceValidationError) as exc_info:
        await entity._async_send("P2", "set_config", 12)

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "command_not_supported"
    client.async_send_single_command.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_name", [True, False], ids=["with_name", "without_name"])
async def test_device_registry_entry_fields(
    hass: HomeAssistant, entry, with_name
):
    """N11：设备注册表中的制造商、型号、上级网关、固件版本、标识符与名称。"""
    device = create_gen2_devices(["SL_OL"])[0]
    if not with_name:
        del device["name"]
        del device["ver"]
    registry = dr.async_get(hass)
    gateway = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, device["agt"])},
        name="Gateway",
    )
    entry.runtime_data.gateway_device_id.return_value = gateway.id
    entity = _TestEntity(
        entry, device, _description("O", ("O",)), model=device["devtype"]
    )

    await _add(hass, entry, entity)

    identifiers = {(DOMAIN, device["agt"], device["me"])}
    device_entry = registry.async_get_device(identifiers=identifiers)
    assert device_entry is not None
    assert device_entry.identifiers == identifiers
    assert device_entry.manufacturer == MANUFACTURER
    assert device_entry.model == "SL_OL"
    assert device_entry.via_device_id == gateway.id
    assert device_entry.sw_version == ("0.0.0.7" if with_name else None)
    assert device_entry.name == (
        "Smart Outlet" if with_name else f"Unnamed {device['devtype']}"
    )


@pytest.mark.asyncio
async def test_device_without_gateway_is_registered_without_parent(
    hass: HomeAssistant, entry, caplog
):
    """N11b：没有网关设备 ID 时实体仍加入，设备无上级网关，没有「Not adding entity」。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2",)))

    await _add(hass, entry, entity)

    entity_entry = er.async_get(hass).async_get_entity_id(
        ENTITY_DOMAIN, DOMAIN, entity.unique_id
    )
    assert entity_entry is not None
    registry_entry = er.async_get(hass).async_get(entity_entry)
    assert registry_entry.device_id is not None
    device_entry = dr.async_get(hass).async_get(registry_entry.device_id)
    assert device_entry.via_device_id is None
    assert "Not adding entity" not in caplog.text


@pytest.mark.asyncio
async def test_base_init_calls_super_init(hass: HomeAssistant, entry):
    """N41：LifeSmartEntity.__init__ 调用 super().__init__()，协作继承的混入类被初始化。"""

    class _Probe:
        def __init__(self) -> None:
            self.probed = True

    class _Mixed(LifeSmartEntity, _Probe):
        pass

    mixed = _Mixed(entry)

    assert mixed.probed is True
    assert mixed._hub is entry.runtime_data
    assert mixed._entry is entry


@pytest.mark.asyncio
async def test_entity_added_to_platform_uses_entity_name_and_push(
    hass: HomeAssistant, entry
):
    """N42：加入平台后 has_entity_name 为 True、should_poll 为 False。"""
    entity = _TestEntity(entry, _device(), _description("P2", ("P2",)))

    await _add(hass, entry, entity)

    assert entity.has_entity_name is True
    assert entity.should_poll is False
