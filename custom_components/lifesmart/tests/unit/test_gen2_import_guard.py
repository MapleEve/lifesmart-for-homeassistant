"""Guard production imports and package contents against the legacy resolver chain."""

import ast
import importlib
import importlib.abc
import importlib.util
import sys
from pathlib import Path

import pytest


LIFESMART_PACKAGE = "custom_components.lifesmart"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]

BANNED_IMPORT_PREFIXES = (
    "custom_components.lifesmart.core.resolver.device_resolver",
    "custom_components.lifesmart.core.resolver.static_compatible_resolver",
    "custom_components.lifesmart.core.config.device_spec_registry",
    "custom_components.lifesmart.core.strategies",
    "custom_components.lifesmart.core.data.processors.device_classifier",
    "custom_components.lifesmart.core.data.processors.dynamic_runtime_manager",
)

REMOVED_PRODUCTION_PATHS = (
    Path("core/resolver/device_resolver.py"),
    Path("core/resolver/static_compatible_resolver.py"),
    Path("core/config/device_spec_registry.py"),
    Path("core/strategies"),
    Path("core/data/processors/device_classifier.py"),
    Path("core/data/processors/dynamic_runtime_manager.py"),
)

REMOVED_PRODUCTION_MODULES = (
    "custom_components.lifesmart.core.resolver.device_resolver",
    "custom_components.lifesmart.core.resolver.static_compatible_resolver",
    "custom_components.lifesmart.core.config.device_spec_registry",
    "custom_components.lifesmart.core.strategies",
    "custom_components.lifesmart.core.strategies.strategy_factory",
    "custom_components.lifesmart.core.data.processors.device_classifier",
    "custom_components.lifesmart.core.data.processors.dynamic_runtime_manager",
)

EXCLUDED_DIR_PARTS = {"tests", "tmp"}
DEVICE_SPECS_PATH = PACKAGE_ROOT / "core/config/device_specs.py"


class _HomeAssistantImportBlocker(importlib.abc.MetaPathFinder):
    """Fail the test if a pure data-layer import reaches Home Assistant."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "homeassistant" or fullname.startswith("homeassistant."):
            raise AssertionError(f"device_specs imported Home Assistant module {fullname}")
        return None


def _module_name_for_file(path: Path) -> str:
    relative = path.relative_to(PACKAGE_ROOT).with_suffix("")
    return ".".join((LIFESMART_PACKAGE, *relative.parts))


def _resolve_import_from_module(
    current_module: str, module: str | None, level: int
) -> str:
    if level == 0:
        return module or ""

    current_parts = current_module.split(".")
    base_parts = current_parts[: -level]
    if module:
        base_parts.extend(module.split("."))
    return ".".join(base_parts)


def _is_banned_module(module: str) -> bool:
    return any(
        module == banned or module.startswith(f"{banned}.")
        for banned in BANNED_IMPORT_PREFIXES
    )


def _is_excluded_production_file(path: Path) -> bool:
    relative = path.relative_to(PACKAGE_ROOT)
    return bool(EXCLUDED_DIR_PARTS.intersection(relative.parts))


def _find_banned_imports(path: Path) -> list[str]:
    current_module = _module_name_for_file(path)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_banned_module(alias.name):
                    violations.append(f"{path}:{node.lineno}: import {alias.name}")

        elif isinstance(node, ast.ImportFrom):
            imported_module = _resolve_import_from_module(
                current_module, node.module, node.level
            )
            candidates = [imported_module]
            candidates.extend(f"{imported_module}.{alias.name}" for alias in node.names)
            banned_candidates = [
                candidate for candidate in candidates if _is_banned_module(candidate)
            ]
            if banned_candidates:
                violations.append(
                    f"{path}:{node.lineno}: from {'.' * node.level}"
                    f"{node.module or ''} import "
                    f"{', '.join(alias.name for alias in node.names)}"
                )

    return violations


def test_legacy_resolver_registry_strategy_paths_are_not_in_production_package():
    """Deleted legacy modules must not remain importable from production package paths."""
    existing_paths = [path for path in REMOVED_PRODUCTION_PATHS if (PACKAGE_ROOT / path).exists()]

    assert existing_paths == []


@pytest.mark.parametrize("module_name", REMOVED_PRODUCTION_MODULES)
def test_legacy_resolver_registry_strategy_modules_are_not_importable(module_name: str):
    """Production cannot import deleted legacy resolver/registry/strategy modules."""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module_name)


def test_production_imports_use_gen2_static_resolver_not_legacy_chain():
    """Production modules must enter resolver through package-level Gen2 static resolver."""
    violations: list[str] = []

    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if _is_excluded_production_file(path):
            continue
        violations.extend(_find_banned_imports(path))

    assert violations == []


def test_client_base_has_no_generic_light_switch_button_helpers():
    """Client base must not expose legacy hardcoded generic command helpers."""
    from custom_components.lifesmart.core.client_base import LifeSmartClientBase

    forbidden_helpers = {
        "turn_on_light_switch_async",
        "turn_off_light_switch_async",
        "press_switch_async",
    }

    assert forbidden_helpers.isdisjoint(vars(LifeSmartClientBase))


def test_device_specs_has_no_homeassistant_or_ha_facing_const_imports():
    """The bottom-layer device spec data must not import HA APIs or core.const."""
    tree = ast.parse(DEVICE_SPECS_PATH.read_text(encoding="utf-8"))
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "homeassistant" or alias.name.startswith("homeassistant."):
                    violations.append(f"{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "homeassistant" or module.startswith("homeassistant."):
                violations.append(f"{node.lineno}: from {module} import ...")
            if node.level == 2 and module == "const":
                violations.append(f"{node.lineno}: from ..const import ...")

    assert violations == []


def test_device_specs_loads_as_pure_python_data_without_homeassistant(monkeypatch):
    """device_specs.py must be executable without Home Assistant installed/importable."""
    blocker = _HomeAssistantImportBlocker()
    monkeypatch.setattr(sys, "meta_path", [blocker, *sys.meta_path])

    spec = importlib.util.spec_from_file_location(
        "lifesmart_pure_device_specs_for_test",
        DEVICE_SPECS_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.TOTAL_DEVICES == 126
    assert "VIRTUAL_TEST" not in module.DEVICE_SPECS_DATA
    assert "VIRTUAL_TEST" in module.TEST_DEVICE_SPECS_DATA
    assert module.VIRTUAL_TEST_DEVICE_SPEC is module._RAW_DEVICE_DATA["VIRTUAL_TEST"]
    assert module.TEST_DEVICE_SPECS_DATA is module._RAW_DEVICE_DATA
    assert len(module.DEVICE_SPECS_DATA) == module.TOTAL_DEVICES
    assert module.get_device_count() == module.TOTAL_DEVICES
    assert module.get_device_data("VIRTUAL_TEST") == {}
    assert module.get_raw_device_data("VIRTUAL_TEST") == module.VIRTUAL_TEST_DEVICE_SPEC
    assert module.LIFESMART_CP_AIR_HVAC_MODE_MAP == {
        0: "cool",
        1: "heat",
        2: "fan_only",
    }
    assert module.LIFESMART_CP_AIR_FAN_MAP == {
        "auto": 0,
        "low": 1,
        "medium": 2,
        "high": 3,
    }
