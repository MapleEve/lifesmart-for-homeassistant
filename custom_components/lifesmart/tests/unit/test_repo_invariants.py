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
        "select",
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

# Pre-existing raw gaps: 33 IOs missing processor_type on HEAD 1790f5a. A3a-0 filled
# or deleted 24, B11-1 fixed the 6 SL_P and SL_JEMA entries, and B12-1 added
# processor_type to the 3 SL_NATURE switch_mode switch IOs, so every ratchet entry is
# closed. Never add new entries.
KNOWN_MISSING_PROCESSOR_TYPE_RATCHET: frozenset[tuple[str, str, str, str]] = frozenset()

# Pre-existing invalid command types on HEAD 1790f5a: 26 entries across
# _UNSPLIT_DEVICES platform IOs and SL_FCU bitmask_config bit definitions. A3-6 fixed
# the 5 SL_FCU climate command types, B7-1 fixed SL_SC_CH P2 set_sensitivity (0x8D),
# and B12-1 removed the 20 unverified SL_FCU P6 bitmask_config "CMD_TYPE_SET_CFG_FCU"
# entries per PDF v2.32 p.75, so every ratchet entry is closed. Never add new entries.
KNOWN_INVALID_COMMAND_TYPES_RATCHET: frozenset[tuple[str, str, str, Any]] = frozenset()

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
    "CONF_AI_INCLUDE_AGTS": "removed ineffective option key (G2 entry-config-17)",
    "CONF_AI_INCLUDE_ITEMS": "removed ineffective option key (G2 entry-config-17)",
    "CONF_WS_NETWORK_MODE": "removed ineffective option key (G2 entry-config-17)",
    "CONF_WS_HEARTBEAT_INTERVAL": "removed ineffective option key (G2 entry-config-17)",
    "CONF_WS_MAX_RECONNECT_ATTEMPTS": (
        "removed ineffective option key (G2 entry-config-17)"
    ),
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
        if not isinstance(cmd_cfg, dict):
            continue
        for key in ("type", "fallback_type"):
            if key not in cmd_cfg:
                continue
            cmd_type = cmd_cfg[key]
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


LOG_REDACTION_MODULE = "core/log_redaction.py"


def _find_unredacted_logger_violations(source: str, label: str) -> list[str]:
    """Find loggers that bypass core/log_redaction.py get_logger()."""
    tree = ast.parse(source, filename=label)
    hint = "(use get_logger(__name__) from core/log_redaction.py)"
    violations: list[str] = []

    def _add(node: ast.AST, what: str) -> None:
        violations.append(f"{label}:{node.lineno}: {what} {hint}")

    def _is_logger_name(name: str) -> bool:
        return name.lower().endswith("logger")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "logging":
                    _add(node, f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 0 and module.split(".")[0] == "logging":
                _add(node, f"from {module} import ...")
                continue
            for alias in node.names:
                bound = alias.asname or alias.name
                if "get_logger" in (alias.name, bound):
                    if (
                        module.split(".")[-1] != "log_redaction"
                        or alias.name != "get_logger"
                    ):
                        _add(node, f"get_logger imported from {module or '.'}")
                elif alias.name == "logging" or _is_logger_name(bound):
                    _add(node, f"from {module or '.'} import {alias.name}")
        elif isinstance(node, ast.Attribute) and node.attr in ("getLogger", "getChild"):
            _add(node, f".{node.attr}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == "get_logger":
                _add(node, "local get_logger definition")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [
                target.id if isinstance(target, ast.Name) else target.attr
                for target in targets
                if isinstance(target, (ast.Name, ast.Attribute))
            ]
            is_get_logger = (
                isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "get_logger"
            )
            if any(map(_is_logger_name, names)) and not is_get_logger:
                _add(node, f"{', '.join(names)} not created by get_logger()")
            elif "get_logger" in names:
                _add(node, "get_logger rebound")
    return violations


def check_all_loggers_use_redaction(package_root: Path = PACKAGE_ROOT) -> None:
    """Assert every production logger is created by the redacting entry point."""
    violations: list[str] = []
    logger_modules = 0
    for path in sorted(package_root.rglob("*.py")):
        relative = path.relative_to(package_root)
        if (
            EXCLUDED_DIR_PARTS.intersection(relative.parts)
            or relative.as_posix() == LOG_REDACTION_MODULE
        ):
            continue
        source = path.read_text(encoding="utf-8")
        logger_modules += "get_logger(__name__)" in source
        violations.extend(_find_unredacted_logger_violations(source, str(relative)))
    if violations:
        raise AssertionError(
            "Production logger(s) bypass log redaction:\n" + "\n".join(violations)
        )
    assert logger_modules, "No production module uses get_logger(__name__)"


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
    mutated["SL_FCU"]["bitmask_config"] = {
        "P6": {
            "bit_definitions": {
                0: {"commands": {"on": {"type": "CMD_TYPE_BAD"}}},
            }
        }
    }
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


def test_command_type_check_rejects_invalid_fallback_type() -> None:
    """Negative test: a non-const fallback_type fails RED."""
    mutated = copy.deepcopy(_load_unmutated_device_specs())
    mutated["V_AIR_P"]["platforms"]["climate"]["io_configs"]["MODE"]["commands"][
        "set_mode"
    ]["fallback_type"] = 0x99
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


def test_all_production_loggers_use_redaction() -> None:
    """AST guard: production loggers all come from core/log_redaction.py."""
    check_all_loggers_use_redaction()


@pytest.mark.parametrize(
    "snippet",
    [
        "import logging\n",
        "import logging as log\n",
        "import logging.handlers\n",
        "from logging import getLogger\n",
        "from homeassistant.util import logging\n",
        "x = something.getLogger('a')\n",
        "x = _LOGGER.getChild('a')\n",
        "from homeassistant.components.sensor import _LOGGER\n",
        "from .other import get_logger\n",
        "from .core.log_redaction import redact_text as get_logger\n",
        "def get_logger(name):\n    return name\n",
        "get_logger = str\n",
        "_LOGGER = make('a')\n",
        "self.logger: Any = make('a')\n",
    ],
)
def test_logger_guard_rejects_violations(snippet: str) -> None:
    """Negative test: loggers bypassing the redacting entry point fail RED."""
    assert _find_unredacted_logger_violations(snippet, "synthetic.py")


def test_logger_guard_accepts_redacting_entry_point() -> None:
    """The documented pattern passes the guard."""
    snippet = (
        "from .core.log_redaction import get_logger\n"
        "_LOGGER = get_logger(__name__)\n"
    )
    assert _find_unredacted_logger_violations(snippet, "synthetic.py") == []
