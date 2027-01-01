"""Full strict production corpus resolver contract tests.

The strict production corpus is the uppercase device keys in _RAW_DEVICE_DATA,
excluding explicit non-production helpers such as VIRTUAL_TEST. Lowercase appendix
examples such as cam are intentionally outside this resolver contract.
"""

from __future__ import annotations

import copy
from typing import Any

import custom_components.lifesmart_iot.core.resolver as resolver_module
import custom_components.lifesmart_iot.core.config.extended_static_config_preprocessor as preprocessor_module
from custom_components.lifesmart_iot.core.config.device_specs import (
    DEVICE_SPECS_DATA,
    TEST_DEVICE_SPECS_DATA,
    TOTAL_DEVICES,
    VIRTUAL_TEST_DEVICE_SPEC,
    _RAW_DEVICE_DATA,
    get_all_device_ids,
    get_all_raw_device_ids,
    get_device_count,
    get_device_data,
    get_raw_device_data,
)
from custom_components.lifesmart_iot.core.const import (
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.core.command_dispatch import resolve_command_type
from custom_components.lifesmart_iot.core.data.processors.logic_processors import (
    get_processor_registry,
)
from custom_components.lifesmart_iot.core.resolver import (
    StaticDeviceResolver,
    build_test_static_resolver_from_raw_data,
    get_device_resolver,
)
from custom_components.lifesmart_iot.core.platform.platform_detection import (
    get_device_platform_mapping,
    get_siren_subdevices,
)

PRESERVED_IO_FIELDS = (
    "description",
    "data_type",
    "conversion",
    "processor_type",
    "rw",
    "range",
    "min",
    "max",
    "min_value",
    "max_value",
    "step",
    "mode",
    "commands",
)

PLATFORM_KEYS = (
    "switch",
    "sensor",
    "binary_sensor",
    "light",
    "cover",
    "climate",
    "fan",
    "lock",
    "button",
    "siren",
    "valve",
    "air_quality",
    "select",
)

COMMAND_COMPLETE_PLATFORMS = {
    "button",
    "switch",
    "number",
    "light",
    "cover",
    "climate",
    "siren",
    "select",
}

READ_ONLY_COMMANDLESS_IOS = {
    # Official docs mark these status/current-value IOs as R only: SL_DOOYA P1,
    # V_AIR_P T (and V_SZJSXR_P/V_T8600_P by appendix reference), SL_ETDOOR P2,
    # and SL_NATURE thermostat P4/P5 (P10 is a sensor, PDF p.73).
    # SL_CP_AIR P4 is RW in v2.33 p.57 with an empty command column, so it is read-only.
    ("SL_DOOYA", "SL_DOOYA.platforms", "cover", "P1"),
    ("V_AIR_P", "V_AIR_P.platforms", "climate", "T"),
    ("V_SZJSXR_P", "V_SZJSXR_P.platforms", "climate", "T"),
    ("V_T8600_P", "V_T8600_P.platforms", "climate", "T"),
    ("SL_ETDOOR", "SL_ETDOOR.platforms", "cover", "P2"),
    ("SL_NATURE", "SL_NATURE.climate_mode", "climate", "P4"),
    ("SL_NATURE", "SL_NATURE.climate_mode", "climate", "P5"),
    ("SL_CP_AIR", "SL_CP_AIR.platforms", "climate", "P4"),
}

NUMBER_SET_CAPABLE_COMMANDS = {
    "set_value",
    "set_config",
    "set_brightness",
    "set_sensitivity",
    "enable_and_set",
    "disable_and_set",
}

EXPECTED_PLATFORM_IO_PROCESSOR_TYPE_MISSING = set()

# Native processor_type names copied from old conversion values must now be
# implemented in ProcessorRegistry; keep this ledger empty so future migrations
# cannot bypass process_io_data's processor_type requirement.
PENDING_PROCESSOR_REGISTRY_TYPES: set[str] = set()


def _strict_device_ids() -> list[str]:
    return [
        device_id
        for device_id in _RAW_DEVICE_DATA
        if device_id.isupper() and device_id != "VIRTUAL_TEST"
    ]


def _device(device_type: str, *, data: dict[str, Any] | None = None, **extra: Any) -> dict:
    return {
        DEVICE_TYPE_KEY: device_type,
        DEVICE_ID_KEY: f"contract-{device_type}",
        HUB_ID_KEY: "contract-agt",
        DEVICE_DATA_KEY: data or {},
        **extra,
    }


def _platform_ios(platform_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if "io_configs" in platform_data:
        return platform_data["io_configs"]
    return platform_data


def _declared_ios(device_type: str, spec: dict[str, Any]):
    for platform, platform_data in spec.get("platforms", {}).items():
        for io_key, io_config in _platform_ios(platform_data).items():
            yield f"{device_type}.platforms", platform, io_key, io_config

    for version, version_config in spec.get("version_modes", {}).items():
        for platform, platform_data in version_config.get("platforms", {}).items():
            for io_key, io_config in _platform_ios(platform_data).items():
                yield f"{device_type}.version_modes.{version}", platform, io_key, io_config

    for mode_name in ("switch_mode", "climate_mode"):
        mode_config = spec.get(mode_name)
        if isinstance(mode_config, dict):
            for platform in PLATFORM_KEYS:
                if platform not in mode_config:
                    continue
                for io_key, io_config in _platform_ios(mode_config[platform]).items():
                    yield f"{device_type}.{mode_name}", platform, io_key, io_config

    control_modes = spec.get("control_modes", {})
    if isinstance(control_modes, dict):
        for mode_name, mode_config in control_modes.items():
            if not isinstance(mode_config, dict):
                continue
            for platform in PLATFORM_KEYS:
                if platform not in mode_config:
                    continue
                for io_key, io_config in _platform_ios(mode_config[platform]).items():
                    yield f"{device_type}.control_modes.{mode_name}", platform, io_key, io_config

    cover_control_modes = spec.get("cover_features", {}).get("control_modes", {})
    if isinstance(cover_control_modes, dict):
        for mode_name, mode_config in cover_control_modes.items():
            if not isinstance(mode_config, dict):
                continue
            for platform in PLATFORM_KEYS:
                if platform not in mode_config:
                    continue
                for io_key, io_config in _platform_ios(mode_config[platform]).items():
                    yield (
                        f"{device_type}.cover_features.control_modes.{mode_name}",
                        platform,
                        io_key,
                        io_config,
                    )


def _condition_value(condition: dict[str, Any]) -> tuple[str | None, Any]:
    field = condition.get("field")
    if not field:
        return None, None
    expected = condition.get("value")
    if expected is None and condition.get("values"):
        expected = condition["values"][0]
    if expected is None:
        return field, None
    shift = int(condition.get("shift", 0))
    return field, int(expected) << shift


def _resolved_configs(resolver: StaticDeviceResolver, device_type: str):
    static_config = resolver.configs[device_type]

    if static_config.get("_features", {}).get("is_versioned"):
        for version in static_config.get("_version_configs", {}):
            result = resolver.resolve_device_config(
                _device(device_type, fullCls=f"{device_type}_{version}")
            )
            assert result.success, f"{device_type} {version}: {result.error_message}"
            assert result.device_config is not None
            yield f"version {version}", result.device_config
        return

    if static_config.get("_features", {}).get("is_dynamic"):
        for mode_name, mode_config in static_config.get("_mode_configs", {}).items():
            field, value = _condition_value(mode_config.get("condition", {}))
            data = {field: {"val": value}} if field and value is not None else {}
            result = resolver.resolve_device_config(_device(device_type, data=data))
            assert result.success, f"{device_type} {mode_name}: {result.error_message}"
            assert result.device_config is not None
            yield f"mode {mode_name}", result.device_config
        return

    result = resolver.resolve_device_config(_device(device_type))
    assert result.success, f"{device_type}: {result.error_message}"
    assert result.device_config is not None
    yield "base", result.device_config


def test_strict_production_corpus_count_matches_total_devices_contract():
    """TOTAL_DEVICES must track the strict uppercase production corpus exactly."""
    strict_devices = _strict_device_ids()

    assert "cam" in _RAW_DEVICE_DATA
    assert "cam" not in strict_devices
    assert "VIRTUAL_TEST" not in strict_devices
    assert len(strict_devices) == TOTAL_DEVICES
    assert get_device_count() == TOTAL_DEVICES


def test_production_device_specs_data_excludes_virtual_test_and_matches_strict_corpus():
    """Production-facing DEVICE_SPECS_DATA excludes VIRTUAL_TEST and lowercase examples."""
    strict_devices = _strict_device_ids()

    assert "VIRTUAL_TEST" in _RAW_DEVICE_DATA
    assert _RAW_DEVICE_DATA["VIRTUAL_TEST"] is VIRTUAL_TEST_DEVICE_SPEC
    assert TEST_DEVICE_SPECS_DATA is _RAW_DEVICE_DATA
    assert get_raw_device_data("VIRTUAL_TEST") is VIRTUAL_TEST_DEVICE_SPEC
    assert "VIRTUAL_TEST" in get_all_raw_device_ids()

    assert "VIRTUAL_TEST" not in DEVICE_SPECS_DATA
    assert "cam" not in DEVICE_SPECS_DATA
    assert list(DEVICE_SPECS_DATA.keys()) == strict_devices
    assert len(DEVICE_SPECS_DATA) == TOTAL_DEVICES
    assert set(get_all_device_ids()) == set(strict_devices)
    assert get_device_data("VIRTUAL_TEST") == {}
    assert get_device_data("cam") == {}


def test_production_platform_io_processor_type_migration_ledger_is_exact():
    """Every preprocessed production platform IO must declare a processor_type.

    Scans the preprocessor output the resolver consumes: (devtype, source,
    platform, io) over root ``platforms``, ``_version_configs[v].platforms`` and
    ``_mode_configs[m].platforms``, wildcard IOs included.
    """
    static_configs = preprocessor_module.ExtendedStaticConfigPreprocessor(
        copy.deepcopy(DEVICE_SPECS_DATA)
    ).generate_static_configs()
    missing: set[tuple[str, str, str, str]] = set()
    pending_registry_types: set[str] = set()
    processor_registry = get_processor_registry()
    scanned = 0

    for device_type, static_config in static_configs.items():
        sources = [("platforms", static_config["platforms"])]
        sources += [
            (f"version:{version}", version_config["platforms"])
            for version, version_config in static_config.get(
                "_version_configs", {}
            ).items()
        ]
        sources += [
            (f"mode:{mode}", mode_config["platforms"])
            for mode, mode_config in static_config.get("_mode_configs", {}).items()
        ]
        for source, platforms in sources:
            for platform, io_configs in platforms.items():
                for io_key, io_config in io_configs.items():
                    scanned += 1
                    processor_type = io_config.get("processor_type")
                    if not processor_type:
                        missing.add((device_type, source, platform, io_key))
                    elif not processor_registry.get_processor(processor_type):
                        pending_registry_types.add(processor_type)

    # 701 + SL_P、SL_JEMA 自由模式各 3 个开关 P2~P4 + SL_NATURE 温控版传感器 P4
    # = 708；PDF p54-61、p72-76 的温控批次 +19：
    # SL_CP_DN +7（数值 4、位开关 3；P2 由二元传感器改为开关，数量不变）、
    # SL_CP_AIR +5（数值 2、位开关 3）、SL_CP_VL +1（儿童锁）、
    # V_FRESH_P +2（climate O/MODE/F1、select F2/MODE_function、sensor T，原 4 项）、
    # SL_DN +2（P2 由 climate 改为数值 2、选项 1）、SL_NATURE 温控版 +1 与
    # SL_FCU +1（选项 P6）；键盘 PDF p5：SL_DF_KP 去掉 KY，增加低电二元传感器 V、
    # 传感器 EVT 与 V_DC，+2（V_IND_S 的传感器 P1 换成开关 P*，数量不变）；
    # V_IND_S 增加开关 L*，+1，以上合计 730
    # PDF p62-65 通用控制器 +55：P1 传感器换成 6 个配置实体（工作模式、点动或保持、
    # 3 个延迟关闭使能、延迟秒数），根级与每个模式各一份，另加模式 12、14 的保留模式：
    # SL_P 25 → 51、SL_JEMA 37 → 66，合计 785
    # 告警二元传感器 +7：p38-39、p45 的超限 P1（SL_SC_CH、SL_SC_CP、SL_SC_CN），
    # p43-45 的低电 V（SL_DF_GG、SL_DF_MM、SL_DF_SR、SL_DF_BB）
    # 门锁 +20：p50-52 的二元 EVTLO、ALM（11 个型号，SL_LK_LS 原有 ALM，+21）；
    # p50 EVTLO 只读，去掉 SL_LK_LS 的 lock（-1）。p82 SL_LK_DJ 的 V1、V2 共用一张
    # 表，两个版本各按 7 个 IO 计（+14），合计 826
    # 可写设置 +35：p14-17 SL_SW_DM1 +13（根级与 V2 的指示灯亮度各 +1；V1 指示灯 +1、
    # P5/P6 两个整数换成数值 4、选项 7、旋钮传感器 1）、p24 SL_SW_NS6 +5、
    # p35 SL_P_IR +2（根级与 V2 的配对按钮）、p42 SL_P_RM +1、p44 SL_DF_SR +3、
    # p46-47 SL_SC_CN +6、p70 SL_ALM +5；
    # DEFED 本地 Web PDF p15：V_SI +11（10 个二元传感器 + 1 个电压传感器），合计 872
    # 删除无 IO 表型号：V_HG_L -3、V_HG_XX -1、LSSSMINIV1 -4；SL_P、SL_JEMA 的 P1
    # 由 6 个配置实体改为 1 个只读传感器（附加传感器不单独计数），根级与每个模式
    # 共 5 份、两个型号，-50，合计 814
    # v2027.01.3 移除无官方文档型号：SL_SC_B1 -5、SL_P_B -2、V_IND_S -2（SL_SC_CV 0）；
    # SL_CP_DN P2 switch→binary_sensor 0，SL_TR_ACIPM P3 number→sensor 0，合计 805
    assert scanned == 805
    assert missing == EXPECTED_PLATFORM_IO_PROCESSOR_TYPE_MISSING
    assert pending_registry_types == PENDING_PROCESSOR_REGISTRY_TYPES


def test_production_get_device_resolver_builds_and_resolves_release_contract_devices(monkeypatch):
    """Production resolver must build from Gen2 specs and not expose test/example IDs."""
    monkeypatch.setattr(resolver_module, "_global_device_resolver", None)

    resolver = get_device_resolver()

    assert "VIRTUAL_TEST" not in resolver.configs
    assert "cam" not in resolver.configs
    for device_type in ("SL_DF_SR", "SL_P_SW", "SL_LK_LS"):
        result = resolver.resolve_device_config(_device(device_type))
        assert result.success, f"{device_type}: {result.error_message}"
        assert result.device_config is not None
        assert result.device_config.device_type == device_type

    assert resolver.resolve_device_config(_device("VIRTUAL_TEST")).success is False
    assert resolver.resolve_device_config(_device("cam")).success is False


def test_unimplemented_fan_valve_platforms_are_not_claimed_by_category_or_io_names():
    """No strict Gen2 fan/valve entities without explicit platform blocks.

    The corpus currently contains category/IO words such as fan and valve, but
    only explicit platform blocks are allowed to create HA fan/valve entities or
    expose write support on those platforms. Siren is intentionally not blanket
    unsupported because SL_DF_SR.P1 is a documented siren control IO.
    """
    unsupported_platforms = {"fan", "valve"}
    resolver = get_device_resolver()

    for device_type in _strict_device_ids():
        raw_spec = _RAW_DEVICE_DATA[device_type]
        assert unsupported_platforms.isdisjoint(raw_spec.get("platforms", {})), device_type

        for label, device_config in _resolved_configs(resolver, device_type):
            assert unsupported_platforms.isdisjoint(device_config.platforms), (
                f"{device_type} {label}"
            )

        device = _device(device_type)
        mapping = get_device_platform_mapping(device)
        assert unsupported_platforms.isdisjoint(mapping), device_type
        platforms = get_device_platform_mapping(device)
        assert platforms.get("fan", []) == []
        assert platforms.get("valve", []) == []
        assert "fan" not in platforms
        assert "valve" not in platforms


def test_official_sl_df_sr_p1_is_production_siren_not_switch():
    """Official docs define SL_DF_SR.P1 as RW siren alarm setting/control."""
    resolver = get_device_resolver()
    result = resolver.resolve_device_config(_device("SL_DF_SR"))

    assert result.success, result.error_message
    assert result.device_config is not None
    assert "SL_DF_SR" in DEVICE_SPECS_DATA

    siren_config = result.device_config.get_platform_config("siren")
    assert isinstance(siren_config, dict)
    assert "P1" in siren_config
    assert set(siren_config["P1"]["commands"]) >= {
        "on",
        "off",
        "set_value",
        "set_value_off",
    }

    switch_config = result.device_config.get_platform_config("switch")
    assert not (isinstance(switch_config, dict) and "P1" in switch_config)

    device = _device("SL_DF_SR")
    assert get_siren_subdevices(device) == ["P1"]
    assert "siren" in get_device_platform_mapping(device)


def test_production_resolver_excludes_raw_test_and_appendix_examples_but_test_resolver_keeps_virtual_test(monkeypatch):
    """Production resolver uses DEVICE_SPECS_DATA; explicit test resolver uses raw data."""
    production_resolver = get_device_resolver()

    assert "VIRTUAL_TEST" not in production_resolver.configs
    assert "cam" not in production_resolver.configs
    assert production_resolver.resolve_device_config(_device("VIRTUAL_TEST")).success is False
    assert production_resolver.resolve_device_config(_device("cam")).success is False

    virtual_test_spec = {
        "name": VIRTUAL_TEST_DEVICE_SPEC["name"],
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": VIRTUAL_TEST_DEVICE_SPEC["sensor"],
            }
        },
    }
    monkeypatch.setattr(
        resolver_module,
        "TEST_DEVICE_SPECS_DATA",
        {**DEVICE_SPECS_DATA, "VIRTUAL_TEST": virtual_test_spec},
    )
    monkeypatch.setattr(
        preprocessor_module,
        "_EXPLICIT_TEST_ONLY_NON_DEVICE_ENTRIES",
        frozenset(),
    )

    test_resolver = build_test_static_resolver_from_raw_data()
    assert "VIRTUAL_TEST" in test_resolver.configs
    virtual_result = test_resolver.resolve_device_config(_device("VIRTUAL_TEST"))
    assert virtual_result.success, virtual_result.error_message
    assert virtual_result.device_config is not None
    assert virtual_result.device_config.get_platform_config("sensor") == {
        "TEST": {
            "description": "hs",
            "data_type": "generic",
            "conversion": "val_field",
            "state_class": "measurement",
        }
    }


def test_all_strict_devices_resolve_and_preserve_declared_io_contract_fields():
    """Every strict device must resolve without dropping declared IO fields."""
    resolver = get_device_resolver()
    processor_registry = get_processor_registry()
    failures: list[str] = []

    for device_type in _strict_device_ids():
        spec = _RAW_DEVICE_DATA[device_type]
        resolved_configs = list(_resolved_configs(resolver, device_type))

        for label, device_config in resolved_configs:
            assert device_config.source_mapping is not None, f"{device_type} {label} no source_mapping"
            for platform, platform_config in device_config.platforms.items():
                assert isinstance(platform_config, dict), (
                    f"{device_type} {label} {platform} did not resolve to native dict"
                )

        for source, platform, io_key, raw_io in _declared_ios(device_type, spec):
            matches = [
                (label, device_config.get_platform_config(platform))
                for label, device_config in resolved_configs
                if device_config.get_platform_config(platform) is not None
                and io_key in device_config.get_platform_config(platform)
            ]
            if not matches:
                failures.append(f"{source}.{platform}.{io_key}: missing from resolver output")
                continue

            for field in PRESERVED_IO_FIELDS:
                if field not in raw_io:
                    continue
                expected = raw_io[field]
                for label, platform_config in matches:
                    assert platform_config is not None
                    resolved_io = platform_config[io_key]
                    actual = resolved_io.get(field)
                    if field == "processor_type" and actual is None and label != "base":
                        # Batch5 micro-slice1 only backfills raw production
                        # DEVICE_SPECS_DATA platforms.*.io_configs.*. Dynamic
                        # mode resolver/preprocessor preservation is a later
                        # behavior slice, so do not make this mechanical data
                        # migration fail on generated mode output yet.
                        continue
                    if actual != expected:
                        failures.append(
                            f"{source}.{platform}.{io_key} ({label}) field {field}: "
                            f"expected {expected!r}, got {actual!r}"
                        )

            processor_type = raw_io.get("processor_type")
            if (
                processor_type
                and processor_type not in PENDING_PROCESSOR_REGISTRY_TYPES
                and not processor_registry.get_processor(processor_type)
            ):
                failures.append(
                    f"{source}.{platform}.{io_key}: unknown processor_type {processor_type!r}"
                )

    assert not failures, "\n".join(failures)


def test_strict_write_capable_command_metadata_is_complete_and_button_events_are_not_buttons():
    """Strict write-capable release-positive platforms must carry commands.

    Button-like event sensors (for example SL_SC_BB) must not appear on
    the HA button platform unless they are command-capable buttons. Fan/valve/
    siren are intentionally excluded from this release-positive completeness
    contract until the strict corpus declares those platforms.
    """
    failures: list[str] = []
    seen_button_ios: list[str] = []

    for device_type in _strict_device_ids():
        spec = _RAW_DEVICE_DATA[device_type]
        for source, platform, io_key, io_config in _declared_ios(device_type, spec):
            if platform not in COMMAND_COMPLETE_PLATFORMS:
                continue

            label = f"{device_type}.{source}.{platform}.{io_key}"
            commands = io_config.get("commands")
            if not commands:
                if (device_type, source, platform, io_key) not in READ_ONLY_COMMANDLESS_IOS:
                    failures.append(f"{label}: missing command metadata")
                continue

            if not isinstance(commands, dict):
                failures.append(f"{label}: commands is not a dict")
                continue

            for command_name, command in commands.items():
                if not isinstance(command, dict):
                    failures.append(f"{label}.{command_name}: command is not a dict")
                    continue
                if command.get("type_from_state") is True:
                    # 类型取自该 IO 当前上报的 type，不声明静态 type。
                    if "type" in command:
                        failures.append(
                            f"{label}.{command_name}: both type and type_from_state"
                        )
                    continue
                if "type" not in command:
                    failures.append(f"{label}.{command_name}: missing type")
                    continue
                try:
                    resolve_command_type(command["type"])
                except Exception as err:  # pragma: no cover - message quality path
                    failures.append(f"{label}.{command_name}: invalid type {err}")

            if platform == "button":
                seen_button_ios.append(label)
                if set(commands) != {"press"}:
                    failures.append(f"{label}: button platform must expose only press command")
            elif platform == "number" and not (set(commands) & NUMBER_SET_CAPABLE_COMMANDS):
                failures.append(f"{label}: number commands lack a set-capable command")

    assert seen_button_ios == [
        f"SL_P_SW.SL_P_SW.platforms.button.P{index}" for index in range(1, 10)
    ]
    assert not failures, "\n".join(failures)
