"""Guard production imports and package contents against the legacy resolver chain."""

import ast
import importlib
import importlib.abc
import importlib.util
import sys
import types
from pathlib import Path

import pytest


LIFESMART_PACKAGE = "custom_components.lifesmart_iot"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]

BANNED_IMPORT_PREFIXES = (
    "custom_components.lifesmart_iot.core.resolver.device_resolver",
    "custom_components.lifesmart_iot.core.resolver.static_compatible_resolver",
    "custom_components.lifesmart_iot.core.config.device_spec_registry",
    "custom_components.lifesmart_iot.core.strategies",
    "custom_components.lifesmart_iot.core.data.processors.device_classifier",
    "custom_components.lifesmart_iot.core.data.processors.dynamic_runtime_manager",
    "custom_components.lifesmart_iot.core.entity",
    "custom_components.lifesmart_iot.core.error_handling",
    "custom_components.lifesmart_iot.core.config.mapping",
    "custom_components.lifesmart_iot.core.config.bitmask_platform_configs",
    "custom_components.lifesmart_iot.core.config.bitmask_platform_mapping_registry",
    "custom_components.lifesmart_iot.core.config.lock_event_config",
    "custom_components.lifesmart_iot.core.data.processors.data_processors",
    "custom_components.lifesmart_iot.core.data.validators",
    "custom_components.lifesmart_iot.core.resolver.types",
    "custom_components.lifesmart_iot.core.config.third_party_mapping",
    "custom_components.lifesmart_iot.core.network_quality_detector",
    "custom_components.lifesmart_iot.core.concurrency_manager",
)

REMOVED_PRODUCTION_PATHS = (
    Path("core/resolver/device_resolver.py"),
    Path("core/resolver/static_compatible_resolver.py"),
    Path("core/config/device_spec_registry.py"),
    Path("core/strategies"),
    Path("core/data/processors/device_classifier.py"),
    Path("core/data/processors/dynamic_runtime_manager.py"),
    Path("core/entity.py"),
    Path("core/error_handling.py"),
    Path("core/config/mapping.py"),
    Path("core/config/bitmask_platform_configs.py"),
    Path("core/config/bitmask_platform_mapping_registry.py"),
    Path("core/config/lock_event_config.py"),
    Path("core/data/processors/data_processors.py"),
    Path("core/data/validators.py"),
    Path("core/resolver/types.py"),
    Path("core/config/third_party_mapping.py"),
    Path("core/network_quality_detector.py"),
    Path("core/concurrency_manager.py"),
)

REMOVED_PRODUCTION_MODULES = (
    "custom_components.lifesmart_iot.core.resolver.device_resolver",
    "custom_components.lifesmart_iot.core.resolver.static_compatible_resolver",
    "custom_components.lifesmart_iot.core.config.device_spec_registry",
    "custom_components.lifesmart_iot.core.strategies",
    "custom_components.lifesmart_iot.core.strategies.strategy_factory",
    "custom_components.lifesmart_iot.core.data.processors.device_classifier",
    "custom_components.lifesmart_iot.core.data.processors.dynamic_runtime_manager",
    "custom_components.lifesmart_iot.core.entity",
    "custom_components.lifesmart_iot.core.error_handling",
    "custom_components.lifesmart_iot.core.config.mapping",
    "custom_components.lifesmart_iot.core.config.bitmask_platform_configs",
    "custom_components.lifesmart_iot.core.config.bitmask_platform_mapping_registry",
    "custom_components.lifesmart_iot.core.config.lock_event_config",
    "custom_components.lifesmart_iot.core.data.processors.data_processors",
    "custom_components.lifesmart_iot.core.data.validators",
    "custom_components.lifesmart_iot.core.resolver.types",
    "custom_components.lifesmart_iot.core.config.third_party_mapping",
    "custom_components.lifesmart_iot.core.network_quality_detector",
    "custom_components.lifesmart_iot.core.concurrency_manager",
)

EXCLUDED_DIR_PARTS = {"tests", "tmp"}
CONFIG_ROOT = PACKAGE_ROOT / "core/config"
DEVICE_SPECS_PATH = CONFIG_ROOT / "device_specs.py"
SPECS_ROOT = CONFIG_ROOT / "specs"
SPECS_PACKAGE = f"{LIFESMART_PACKAGE}.core.config.specs"
SPEC_DATA_ALLOWED_IMPORTS = ("typing", "__future__")
PURE_CONFIG_PACKAGE = "lifesmart_pure_config"


class _HomeAssistantImportBlocker(importlib.abc.MetaPathFinder):
    """Fail the test if a pure data-layer import reaches Home Assistant."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "homeassistant" or fullname.startswith("homeassistant."):
            raise AssertionError(
                f"device_specs imported Home Assistant module {fullname}"
            )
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
    base_parts = current_parts[:-level]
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
    existing_paths = [
        path for path in REMOVED_PRODUCTION_PATHS if (PACKAGE_ROOT / path).exists()
    ]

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
    from custom_components.lifesmart_iot.core.client_base import LifeSmartClientBase

    forbidden_helpers = {
        "turn_on_light_switch_async",
        "turn_off_light_switch_async",
        "press_switch_async",
    }

    assert forbidden_helpers.isdisjoint(vars(LifeSmartClientBase))


def test_const_has_no_removed_ineffective_option_keys():
    """core.const must not re-export removed ineffective AI/WS option constants."""
    from custom_components.lifesmart_iot.core import const

    removed_option_constants = {
        "CONF_AI_INCLUDE_AGTS",
        "CONF_AI_INCLUDE_ITEMS",
        "CONF_WS_NETWORK_MODE",
        "CONF_WS_HEARTBEAT_INTERVAL",
        "CONF_WS_MAX_RECONNECT_ATTEMPTS",
    }

    assert removed_option_constants.isdisjoint(vars(const))


def test_device_specs_has_no_homeassistant_or_ha_facing_const_imports():
    """The bottom-layer device spec data must not import HA APIs or core.const."""
    tree = ast.parse(DEVICE_SPECS_PATH.read_text(encoding="utf-8"))
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "homeassistant" or alias.name.startswith(
                    "homeassistant."
                ):
                    violations.append(f"{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "homeassistant" or module.startswith("homeassistant."):
                violations.append(f"{node.lineno}: from {module} import ...")
            if node.level == 2 and module == "const":
                violations.append(f"{node.lineno}: from ..const import ...")

    assert violations == []


def _is_allowed_spec_data_import(module: str, level: int) -> bool:
    """Absolute imports may reach only the stdlib allow-list; the specs subtree
    must be reached relatively, because an absolute path runs the integration
    package ``__init__`` and with it Home Assistant."""
    if level == 0:
        return module in SPEC_DATA_ALLOWED_IMPORTS
    return module == SPECS_PACKAGE or module.startswith(f"{SPECS_PACKAGE}.")


def _spec_data_import_violations(
    source: str, current_module: str, origin: str
) -> list[str]:
    tree = ast.parse(source, filename=origin)
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports = [(alias.name, 0) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imports = [
                (
                    _resolve_import_from_module(
                        current_module, node.module, node.level
                    ),
                    node.level,
                )
            ]
        else:
            continue
        violations.extend(
            f"{origin}:{node.lineno}: {module}"
            for module, level in imports
            if not _is_allowed_spec_data_import(module, level)
        )

    return violations


def _find_spec_data_import_violations(path: Path) -> list[str]:
    return _spec_data_import_violations(
        path.read_text(encoding="utf-8"), _module_name_for_file(path), str(path)
    )


def test_spec_data_imports_only_typing_and_specs_package():
    """device_specs.py and specs/ may import only typing, __future__ and specs/.

    Static check: an absolute import of the integration package may already be
    cached in the test session, so the runtime blocker below cannot catch it.
    """
    paths = [DEVICE_SPECS_PATH, *sorted(SPECS_ROOT.rglob("*.py"))]
    violations = [
        violation
        for path in paths
        for violation in _find_spec_data_import_violations(path)
    ]

    assert violations == []


@pytest.mark.parametrize(
    ("source", "reported_module"),
    [
        (
            f"from {SPECS_PACKAGE}.command_types import CMD_TYPE_ON",
            f"{SPECS_PACKAGE}.command_types",
        ),
        (f"import {SPECS_PACKAGE}", SPECS_PACKAGE),
        ("from ..const import CMD_TYPE_ON", f"{LIFESMART_PACKAGE}.core.config.const"),
    ],
)
def test_spec_data_import_check_rejects_absolute_specs_and_outside_relative_imports(
    source: str, reported_module: str
):
    """The static check must reject an absolute path into specs/, not only
    imports that resolve outside the specs subtree."""
    violations = _spec_data_import_violations(
        source, f"{SPECS_PACKAGE}.outlets", "<probe>"
    )

    assert violations == [f"<probe>:1: {reported_module}"]


@pytest.fixture
def pure_config_package(monkeypatch):
    """Synthetic parent package over core/config that never runs the integration
    package ``__init__`` and blocks every Home Assistant import."""
    monkeypatch.setattr(
        sys, "meta_path", [_HomeAssistantImportBlocker(), *sys.meta_path]
    )
    package = types.ModuleType(PURE_CONFIG_PACKAGE)
    package.__path__ = [str(CONFIG_ROOT)]
    monkeypatch.setitem(sys.modules, PURE_CONFIG_PACKAGE, package)

    yield PURE_CONFIG_PACKAGE

    for name in [
        name for name in sys.modules if name.startswith(f"{PURE_CONFIG_PACKAGE}.")
    ]:
        del sys.modules[name]


def test_device_specs_loads_as_pure_python_data_without_homeassistant(
    pure_config_package,
):
    """device_specs.py and specs/ must be executable without Home Assistant."""
    spec = importlib.util.spec_from_file_location(
        f"{pure_config_package}.device_specs",
        DEVICE_SPECS_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    specs_package = sys.modules[f"{pure_config_package}.specs"]
    assert Path(specs_package.__file__).parent == SPECS_ROOT
    assert set(specs_package.CATEGORY_DEVICES) <= set(module.DEVICE_SPECS_DATA)

    assert module.TOTAL_DEVICES == 125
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
