"""Repository-wide ratchet and AST guards against recurring Gen2 regressions."""

from __future__ import annotations

import ast
import copy
import functools
import os
import pickle
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from custom_components.lifesmart.core import const
from custom_components.lifesmart.core.data.processors import get_processor_registry

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
EXCLUDED_DIR_PARTS = {"tests", "tmp"}

PLATFORM_KEYS = frozenset(
    {
        "air_quality",
        "binary_sensor",
        "button",
        "camera",
        "climate",
        "cover",
        "event",
        "fan",
        "light",
        "lock",
        "number",
        "remote",
        "scene",
        "sensor",
        "siren",
        "switch",
        "valve",
    }
)
LIGHT_PROCESSOR_KEYS = (
    "switch_processor",
    "brightness_processor",
    "color_processor",
    "temp_processor",
)
VALID_CMD_TYPES = frozenset(
    value for name, value in vars(const).items() if name.startswith("CMD_TYPE_")
)

# Pre-existing raw gaps: the 9 switch IOs filled by
# extended_static_config_preprocessor.py (A3a-0 filled or deleted the other 24 of
# the 33 on HEAD 1790f5a). Tighten whenever a chapter batch fixes entries; never add
# new entries.
KNOWN_MISSING_PROCESSOR_TYPE_RATCHET: frozenset[tuple[str, str, str, str]] = frozenset(
    {
        ("SL_JEMA", "cover_features.control_modes.switch_mode", "switch", "P2"),
        ("SL_JEMA", "cover_features.control_modes.switch_mode", "switch", "P3"),
        ("SL_JEMA", "cover_features.control_modes.switch_mode", "switch", "P4"),
        ("SL_NATURE", "switch_mode", "switch", "P1"),
        ("SL_NATURE", "switch_mode", "switch", "P2"),
        ("SL_NATURE", "switch_mode", "switch", "P3"),
        ("SL_P", "cover_features.control_modes.switch_mode", "switch", "P2"),
        ("SL_P", "cover_features.control_modes.switch_mode", "switch", "P3"),
        ("SL_P", "cover_features.control_modes.switch_mode", "switch", "P4"),
    }
)

# Pre-existing invalid command types on HEAD 1790f5a: _UNSPLIT_DEVICES platform
# IOs plus SL_FCU bitmask_config bit definitions (26 entries). Remove entries as
# their chapter batches fix them; never add new entries.
KNOWN_INVALID_COMMAND_TYPES_RATCHET: frozenset[tuple[str, str, str, Any]] = (
    frozenset(
        {
            ("SL_SC_CH", "platforms.number.io_configs.P2", "set_sensitivity", 0x8D),
            ("SL_FCU", "platforms.climate.io_configs.P1", "off", "CMD_TYPE_OFF"),
            ("SL_FCU", "platforms.climate.io_configs.P1", "on", "CMD_TYPE_ON"),
            (
                "SL_FCU",
                "platforms.climate.io_configs.P7",
                "set_config",
                "CMD_TYPE_SET_VAL",
            ),
            (
                "SL_FCU",
                "platforms.climate.io_configs.P8",
                "set_temperature",
                "CMD_TYPE_SET_TEMP_FCU",
            ),
            (
                "SL_FCU",
                "platforms.climate.io_configs.P9",
                "set_config",
                "CMD_TYPE_SET_CONFIG",
            ),
        }
        | {
            (
                "SL_FCU",
                f"bitmask_config.P6.bit_definitions.{bit}",
                cmd_name,
                "CMD_TYPE_SET_CFG_FCU",
            )
            for bit in range(10)
            for cmd_name in ("on", "off")
        }
    )
)

DELETED_LEGACY_SYMBOLS: dict[str, str] = {
    "UPDATE_LISTENER": (
        "config_entry.add_update_listener + async_on_unload (A2a 7866be4)"
    ),
    "LIFESMART_STATE_MANAGER": (
        "hub.state_manager on config_entry.runtime_data (A2a 7866be4)"
    ),
    "LifeSmartServiceManager": "async_setup_services in services.py (A2b 7c5c5ca)",
    "safe_device_update": "direct boundary normalization in hub.py (A2c-2 1790f5a)",
    "problematic_devices": "removed fault-recovery state (A2c-2 1790f5a)",
    "get_network_stats": "removed hub helper (A2c-2 1790f5a)",
    "_startup_time": "removed hub state (A2c-2 1790f5a)",
}


@functools.lru_cache(maxsize=1)
def _load_unmutated_device_specs() -> dict[str, Any]:
    """Load pristine DEVICE_SPECS_DATA isolated from in-process mutations."""
    repo_root = str(PACKAGE_ROOT.parents[1])
    env = {**os.environ, "PYTHONPATH": repo_root}
    code = (
        "import pickle, sys; "
        "from custom_components.lifesmart.core.config.device_specs "
        "import DEVICE_SPECS_DATA; "
        "sys.stdout.buffer.write(pickle.dumps(DEVICE_SPECS_DATA))"
    )
    raw = subprocess.check_output([sys.executable, "-c", code], cwd=repo_root, env=env)
    return pickle.loads(raw)


def _iter_spec_ios(specs_data: dict[str, Any]):
    """Yield (devtype, path, platform, io_key, io_cfg) across spec structures."""

    def _from_platforms(devtype: str, path: str, platforms: Any):
        if not isinstance(platforms, dict):
            return
        for platform, platform_cfg in platforms.items():
            if not isinstance(platform_cfg, dict):
                continue
            io_configs = platform_cfg.get("io_configs")
            if isinstance(io_configs, dict):
                for io_key, io_cfg in io_configs.items():
                    if isinstance(io_cfg, dict):
                        yield (devtype, path, platform, io_key, io_cfg)

    def _from_mode(devtype: str, path: str, mode_cfg: Any):
        if not isinstance(mode_cfg, dict):
            return
        for key, value in mode_cfg.items():
            if key not in PLATFORM_KEYS or not isinstance(value, dict):
                continue
            io_configs = value.get("io_configs")
            entries = io_configs if isinstance(io_configs, dict) else value
            for io_key, io_cfg in entries.items():
                if isinstance(io_cfg, dict):
                    yield (devtype, path, key, io_key, io_cfg)

    for devtype, spec in specs_data.items():
        if not isinstance(spec, dict):
            continue
        yield from _from_platforms(devtype, "platforms", spec.get("platforms"))
        version_modes = spec.get("version_modes")
        if isinstance(version_modes, dict):
            for version, version_cfg in version_modes.items():
                if isinstance(version_cfg, dict):
                    yield from _from_platforms(
                        devtype,
                        f"version_modes.{version}",
                        version_cfg.get("platforms"),
                    )
        for mode_key in ("switch_mode", "climate_mode"):
            if mode_key in spec:
                yield from _from_mode(devtype, mode_key, spec[mode_key])
        cover_features = spec.get("cover_features")
        if isinstance(cover_features, dict):
            control_modes = cover_features.get("control_modes")
            if isinstance(control_modes, dict):
                for mode_name, mode_cfg in control_modes.items():
                    yield from _from_mode(
                        devtype,
                        f"cover_features.control_modes.{mode_name}",
                        mode_cfg,
                    )


def _iter_all_spec_commands(specs_data: dict[str, Any]):
    """Yield (devtype, dotted_path, cmd_name, cmd_cfg) for every nested commands."""

    def _walk(devtype: str, path: str, node: Any):
        if isinstance(node, dict):
            for key, value in node.items():
                child_path = f"{path}.{key}" if path else str(key)
                if key == "commands" and isinstance(value, dict):
                    for cmd_name, cmd_cfg in value.items():
                        yield (devtype, path, cmd_name, cmd_cfg)
                else:
                    yield from _walk(devtype, child_path, value)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                child_path = f"{path}.{index}" if path else str(index)
                yield from _walk(devtype, child_path, item)

    for devtype, spec in specs_data.items():
        yield from _walk(devtype, "", spec)


def check_all_spec_processor_types(
    specs_data: dict[str, Any],
    ratchet: frozenset[
        tuple[str, str, str, str]
    ] = KNOWN_MISSING_PROCESSOR_TYPE_RATCHET,
) -> None:
    """Assert no new missing or unregistered processor_type exists in any spec."""
    registry = get_processor_registry()
    missing: set[tuple[str, str, str, str]] = set()
    unknown: list[tuple[str, str, str, str, str, Any]] = []

    for devtype, path, platform, io_key, io_cfg in _iter_spec_ios(specs_data):
        if platform == "light":
            has_any = "processor_type" in io_cfg or any(
                key in io_cfg for key in LIGHT_PROCESSOR_KEYS
            )
            if not has_any:
                missing.add((devtype, path, platform, io_key))
            for key in ("processor_type", *LIGHT_PROCESSOR_KEYS):
                value = io_cfg.get(key)
                if value is not None and registry.get_processor(value) is None:
                    unknown.append((devtype, path, platform, io_key, key, value))
        else:
            processor_type = io_cfg.get("processor_type")
            if not processor_type:
                missing.add((devtype, path, platform, io_key))
            elif registry.get_processor(processor_type) is None:
                unknown.append(
                    (devtype, path, platform, io_key, "processor_type", processor_type)
                )

    if unknown:
        raise AssertionError(
            "Unregistered processor_type found in device_specs "
            "(register or fix in custom_components/lifesmart/core/data/processors/ "
            f"per ADR-0001): {unknown}"
        )
    new_missing = sorted(missing - ratchet)
    if new_missing:
        raise AssertionError(
            "New IO(s) missing processor_type (fill per spec baseline PDF and "
            "custom_components/lifesmart/core/data/processors/ per ADR-0001): "
            f"{new_missing}"
        )
    fixed = sorted(ratchet - missing)
    if fixed:
        raise AssertionError(
            "Known missing processor_type entry was fixed; tighten "
            "KNOWN_MISSING_PROCESSOR_TYPE_RATCHET in "
            f"{__file__}: remove {fixed}"
        )


def check_all_spec_command_types(
    specs_data: dict[str, Any],
    ratchet: frozenset[
        tuple[str, str, str, Any]
    ] = KNOWN_INVALID_COMMAND_TYPES_RATCHET,
) -> None:
    """Assert every command type in all specs is an int CMD_TYPE_* constant."""
    invalid: set[tuple[str, str, str, Any]] = set()
    for devtype, path, cmd_name, cmd_cfg in _iter_all_spec_commands(specs_data):
        if not isinstance(cmd_cfg, dict) or "type" not in cmd_cfg:
            continue
        cmd_type = cmd_cfg["type"]
        if type(cmd_type) is not int or cmd_type not in VALID_CMD_TYPES:
            invalid.add((devtype, path, cmd_name, cmd_type))

    new_invalid = sorted(invalid - ratchet, key=str)
    if new_invalid:
        raise AssertionError(
            "Invalid command type(s) found; use an int CMD_TYPE_* constant from "
            f"custom_components/lifesmart/core/const.py: {new_invalid}"
        )
    fixed = sorted(ratchet - invalid, key=str)
    if fixed:
        raise AssertionError(
            "Known invalid command type was fixed; tighten "
            "KNOWN_INVALID_COMMAND_TYPES_RATCHET in "
            f"{__file__}: remove {fixed}"
        )


def _is_hass_expr(node: ast.AST) -> bool:
    return (isinstance(node, ast.Name) and node.id == "hass") or (
        isinstance(node, ast.Attribute) and node.attr == "hass"
    )


def _find_legacy_symbol_violations(source: str, label: str) -> list[str]:
    tree = ast.parse(source, filename=label)
    violations: list[str] = []

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "data"
            and _is_hass_expr(node.value)
        ) or (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and _is_hass_expr(node.args[0])
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == "data"
        ):
            violations.append(
                f"{label}:{node.lineno}: hass.data "
                "(use config_entry.runtime_data per A2a 7866be4)"
            )
        elif isinstance(node, ast.Name) and node.id in DELETED_LEGACY_SYMBOLS:
            violations.append(
                f"{label}:{node.lineno}: {node.id} "
                f"(deleted; use {DELETED_LEGACY_SYMBOLS[node.id]})"
            )
        elif isinstance(node, ast.Attribute) and node.attr in DELETED_LEGACY_SYMBOLS:
            violations.append(
                f"{label}:{node.lineno}: .{node.attr} "
                f"(deleted; use {DELETED_LEGACY_SYMBOLS[node.attr]})"
            )
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in DELETED_LEGACY_SYMBOLS:
                    violations.append(
                        f"{label}:{node.lineno}: from ... import {alias.name} "
                        f"(deleted; use {DELETED_LEGACY_SYMBOLS[alias.name]})"
                    )
    return violations


def check_no_resurrected_legacy_symbols(package_root: Path = PACKAGE_ROOT) -> None:
    """Assert production code does not reintroduce deleted legacy symbols."""
    violations: list[str] = []
    for path in sorted(package_root.rglob("*.py")):
        relative = path.relative_to(package_root)
        if EXCLUDED_DIR_PARTS.intersection(relative.parts):
            continue
        violations.extend(
            _find_legacy_symbol_violations(
                path.read_text(encoding="utf-8"), str(relative)
            )
        )
    if violations:
        raise AssertionError(
            "Resurrected deleted legacy symbol(s) in production code:\n"
            + "\n".join(violations)
        )


def test_all_spec_processor_types_match_ratchet() -> None:
    """Full-tree processor_type ratchet across all 126 devices."""
    check_all_spec_processor_types(_load_unmutated_device_specs())


def test_processor_type_check_rejects_missing_in_version_modes() -> None:
    """Negative test: non-light IO without processor_type in version_modes fails."""
    mutated = copy.deepcopy(_load_unmutated_device_specs())
    mutated["SL_SW_DM1"]["version_modes"]["V1"]["platforms"]["sensor"]["io_configs"][
        "P99"
    ] = {"data_type": "test"}
    with pytest.raises(AssertionError, match="missing processor_type"):
        check_all_spec_processor_types(mutated)


def test_processor_type_check_rejects_missing_in_mode_block() -> None:
    """Negative test: injecting an IO without processor_type in switch_mode fails."""
    mutated = copy.deepcopy(_load_unmutated_device_specs())
    mutated["SL_NATURE"]["switch_mode"]["sensor"]["P99"] = {"data_type": "test"}
    with pytest.raises(AssertionError, match="missing processor_type"):
        check_all_spec_processor_types(mutated)


def test_all_spec_command_types_match_ratchet() -> None:
    """Full-repo CMD_TYPE_* ratchet across all 126 devices."""
    check_all_spec_command_types(_load_unmutated_device_specs())


def test_command_type_check_rejects_invalid_in_bitmask_config() -> None:
    """Negative test: invalid type in nested bitmask_config commands fails RED."""
    mutated = copy.deepcopy(_load_unmutated_device_specs())
    bit_definitions = mutated["SL_FCU"]["bitmask_config"]["P6"]["bit_definitions"]
    bit_definitions[0]["commands"]["on"]["type"] = "CMD_TYPE_BAD"
    with pytest.raises(AssertionError, match="Invalid command type"):
        check_all_spec_command_types(mutated)


@pytest.mark.parametrize("bad_type", [0x99, "CMD_TYPE_ON"])
def test_command_type_check_rejects_invalid_type(bad_type: Any) -> None:
    """Negative test: non-const or string command type fails RED."""
    mutated = copy.deepcopy(_load_unmutated_device_specs())
    mutated["SL_OL"]["platforms"]["switch"]["io_configs"]["O"]["commands"]["on"][
        "type"
    ] = bad_type
    with pytest.raises(AssertionError, match="Invalid command type"):
        check_all_spec_command_types(mutated)


def test_no_resurrected_legacy_symbols_in_production() -> None:
    """AST guard across production Python files."""
    check_no_resurrected_legacy_symbols()


@pytest.mark.parametrize(
    ("snippet", "expected"),
    [
        ("x = hass.data['lifesmart']\n", "hass.data"),
        ("x = self.hass.data['lifesmart']\n", "hass.data"),
        ("x = getattr(self.hass, 'data')\n", "hass.data"),
        ("mgr = LifeSmartServiceManager()\n", "LifeSmartServiceManager"),
    ],
)
def test_legacy_symbol_guard_rejects_violations(snippet: str, expected: str) -> None:
    """Negative test: synthetic snippets with deleted symbols fail RED."""
    violations = _find_legacy_symbol_violations(snippet, "synthetic.py")
    assert violations
    assert expected in violations[0]
