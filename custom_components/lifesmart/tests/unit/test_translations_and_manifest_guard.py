"""Permanent HassFest translation, services.yaml, and metadata guards."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
from typing import Any

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - stdlib-only fallback
    yaml = None

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PACKAGE_ROOT.parents[1]
TRANSLATIONS_DIR = PACKAGE_ROOT / "translations"
EN_TRANSLATION_PATH = TRANSLATIONS_DIR / "en.json"
ZH_HANS_TRANSLATION_PATH = TRANSLATIONS_DIR / "zh-Hans.json"
MANIFEST_PATH = PACKAGE_ROOT / "manifest.json"
HACS_PATH = REPO_ROOT / "hacs.json"
SERVICES_YAML_PATH = PACKAGE_ROOT / "services.yaml"

# Valid top-level keys accepted by Home Assistant HassFest translation schema.
ALLOWED_HA_TRANSLATION_TOP_KEYS = frozenset(
    {
        "title",
        "config",
        "config_subentries",
        "options",
        "device_automation",
        "state",
        "entity",
        "entity_component",
        "services",
        "system_health",
        "application_credentials",
        "issues",
        "selector",
        "exceptions",
        "common",
        "device",
        "conversation",
    }
)
EXPECTED_TRANSLATION_TOP_KEYS = frozenset(
    {
        "title",
        "config",
        "options",
        "services",
        "selector",
        "entity",
        "exceptions",
    }
)
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_HASSFEST_KEY_RE = re.compile(r"^[a-z0-9]([a-z0-9-_]*[a-z0-9])?$")
_HASSFEST_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_BRACE_TOKEN_RE = re.compile(r"\{([^{}]*)\}")


def load_json_no_duplicates(raw_text: str, label: str = "<json>") -> Any:
    """Parse JSON text while rejecting duplicate object keys at any depth."""
    duplicates: list[str] = []

    def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                duplicates.append(key)
            result[key] = value
        return result

    parsed = json.loads(raw_text, object_pairs_hook=_reject_duplicates)
    if duplicates:
        raise AssertionError(
            f"Duplicate JSON key(s) in {label}: {sorted(set(duplicates))}"
        )
    return parsed


def load_yaml_no_duplicates(raw_text: str, label: str = "<yaml>") -> Any:
    """Parse YAML text while rejecting duplicate mapping keys at any depth."""
    if yaml is not None:

        class _UniqueKeySafeLoader(yaml.SafeLoader):
            pass

        def _construct_mapping(
            loader: yaml.SafeLoader,
            node: yaml.MappingNode,
            deep: bool = False,
        ) -> dict[Any, Any]:
            mapping: dict[Any, Any] = {}
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node, deep=deep)
                if key in mapping:
                    raise AssertionError(
                        f"Duplicate YAML key {key!r} in {label} "
                        f"(line {key_node.start_mark.line + 1})"
                    )
                mapping[key] = loader.construct_object(value_node, deep=deep)
            return mapping

        _UniqueKeySafeLoader.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
            _construct_mapping,
        )
        return yaml.load(raw_text, Loader=_UniqueKeySafeLoader)

    ruby_script = r"""
require "yaml"
require "json"
raw = STDIN.read
doc = YAML.parse(raw)
dups = []
walk = lambda do |node, path|
  if node.is_a?(Psych::Nodes::Mapping)
    seen = {}
    node.children.each_slice(2) do |k, v|
      key = k.value
      dups << (path.empty? ? key : "#{path}.#{key}") if seen[key]
      seen[key] = true
      walk.call(v, path.empty? ? key : "#{path}.#{key}")
    end
  elsif node.is_a?(Psych::Nodes::Sequence)
    node.children.each_with_index { |c, i| walk.call(c, "#{path}[#{i}]") }
  end
end
walk.call(doc.root, "") if doc && doc.root
data = YAML.safe_load(raw)
puts JSON.generate({ "dups" => dups, "data" => data })
"""
    proc = subprocess.run(
        ["ruby", "-e", ruby_script],
        input=raw_text,
        text=True,
        capture_output=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    if payload["dups"]:
        raise AssertionError(
            f"Duplicate YAML key(s) in {label}: {payload['dups']}"
        )
    return payload["data"]


def flatten_translation_leaves(
    node: dict[str, Any], prefix: str = ""
) -> dict[str, Any]:
    """Flatten nested translation dicts to dotted leaf keys."""
    leaves: dict[str, Any] = {}
    for key, value in node.items():
        dotted = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            leaves.update(flatten_translation_leaves(value, dotted))
        else:
            leaves[dotted] = value
    return leaves


def check_translation_top_keys(data: dict[str, Any], label: str) -> None:
    """Assert top-level translation keys conform to HA HassFest schema."""
    keys = set(data.keys())
    if "error" in keys:
        raise AssertionError(
            f"Illegal top-level 'error' key found in {label}"
        )
    illegal = sorted(keys - ALLOWED_HA_TRANSLATION_TOP_KEYS)
    if illegal:
        raise AssertionError(
            f"Illegal HassFest top-level key(s) in {label}: {illegal}"
        )


def test_json_metadata_and_translations_have_no_duplicate_keys() -> None:
    """en.json, zh-Hans.json, manifest.json, and hacs.json have zero duplicate keys."""
    for path in (
        EN_TRANSLATION_PATH,
        ZH_HANS_TRANSLATION_PATH,
        MANIFEST_PATH,
        HACS_PATH,
    ):
        parsed = load_json_no_duplicates(
            path.read_text(encoding="utf-8"), str(path.name)
        )
        assert isinstance(parsed, dict), path.name

    manifest = load_json_no_duplicates(
        MANIFEST_PATH.read_text(encoding="utf-8"), "manifest.json"
    )
    assert manifest["domain"] == "lifesmart"
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "hub"
    for required in (
        "name",
        "codeowners",
        "documentation",
        "issue_tracker",
        "iot_class",
        "version",
        "requirements",
        "dependencies",
    ):
        assert required in manifest, f"manifest.json missing {required}"

    hacs = load_json_no_duplicates(
        HACS_PATH.read_text(encoding="utf-8"), "hacs.json"
    )
    assert hacs["name"]
    assert hacs["content_in_root"] is False

    # Negative check: helper must reject both top-level and nested duplicates.
    for bad_json in ('{"a": 1, "a": 2}', '{"x": {"k": 1, "k": 2}}'):
        try:
            load_json_no_duplicates(bad_json, "synthetic.json")
        except AssertionError as err:
            assert "Duplicate JSON key" in str(err)
        else:
            raise AssertionError("Expected duplicate JSON keys to be rejected")


def test_translations_top_level_keys_valid_and_aligned() -> None:
    """en.json and zh-Hans.json share valid HassFest top-level keys (no 'error')."""
    en = load_json_no_duplicates(
        EN_TRANSLATION_PATH.read_text(encoding="utf-8"), "en.json"
    )
    zh = load_json_no_duplicates(
        ZH_HANS_TRANSLATION_PATH.read_text(encoding="utf-8"), "zh-Hans.json"
    )

    check_translation_top_keys(en, "en.json")
    check_translation_top_keys(zh, "zh-Hans.json")

    assert set(en.keys()) == set(zh.keys()) == EXPECTED_TRANSLATION_TOP_KEYS
    assert isinstance(en["title"], str) and en["title"].strip()
    assert isinstance(zh["title"], str) and zh["title"].strip()

    # Negative check: top-level "error" must fail loudly.
    try:
        check_translation_top_keys({"title": "x", "error": {}}, "synthetic.json")
    except AssertionError as err:
        assert "error" in str(err)
    else:
        raise AssertionError("Expected top-level 'error' key to be rejected")


def test_translations_full_flat_keys_and_placeholders_aligned() -> None:
    """en.json and zh-Hans.json are 100% aligned on every leaf key and placeholder."""
    en = load_json_no_duplicates(
        EN_TRANSLATION_PATH.read_text(encoding="utf-8"), "en.json"
    )
    zh = load_json_no_duplicates(
        ZH_HANS_TRANSLATION_PATH.read_text(encoding="utf-8"), "zh-Hans.json"
    )

    en_flat = flatten_translation_leaves(en)
    zh_flat = flatten_translation_leaves(zh)

    only_en = sorted(set(en_flat) - set(zh_flat))
    only_zh = sorted(set(zh_flat) - set(en_flat))
    assert only_en == [], f"Keys only in en.json: {only_en}"
    assert only_zh == [], f"Keys only in zh-Hans.json: {only_zh}"

    for key in sorted(en_flat):
        en_val = en_flat[key]
        zh_val = zh_flat[key]
        assert isinstance(en_val, str) and en_val.strip(), f"en.json empty: {key}"
        assert isinstance(zh_val, str) and zh_val.strip(), f"zh-Hans.json empty: {key}"
        assert sorted(_PLACEHOLDER_RE.findall(en_val)) == sorted(
            _PLACEHOLDER_RE.findall(zh_val)
        ), f"Placeholder mismatch at {key}"


def test_services_yaml_valid_no_response_and_synced_with_translations() -> None:
    """services.yaml has trailing newline, zero duplicates/response, and full sync."""
    raw_yaml = SERVICES_YAML_PATH.read_text(encoding="utf-8")
    assert raw_yaml.endswith("\n"), "services.yaml must end with a trailing newline"

    yaml_services = load_yaml_no_duplicates(raw_yaml, "services.yaml")
    assert isinstance(yaml_services, dict)
    assert len(yaml_services) == 60

    en_services = load_json_no_duplicates(
        EN_TRANSLATION_PATH.read_text(encoding="utf-8"), "en.json"
    )["services"]
    zh_services = load_json_no_duplicates(
        ZH_HANS_TRANSLATION_PATH.read_text(encoding="utf-8"), "zh-Hans.json"
    )["services"]

    assert set(yaml_services) == set(en_services) == set(zh_services)

    for service_name, cfg in yaml_services.items():
        assert isinstance(cfg, dict), service_name
        assert "response" not in cfg, (
            f"services.yaml must not declare top-level 'response' on {service_name}"
        )
        yaml_fields = set((cfg.get("fields") or {}).keys())
        en_fields = set((en_services[service_name].get("fields") or {}).keys())
        zh_fields = set((zh_services[service_name].get("fields") or {}).keys())
        assert yaml_fields == en_fields == zh_fields, (
            f"Field mismatch for {service_name}: "
            f"yaml={sorted(yaml_fields)} en={sorted(en_fields)} zh={sorted(zh_fields)}"
        )

    # Negative check: YAML duplicate key detector must catch duplicates.
    try:
        load_yaml_no_duplicates("svc:\n  a: 1\n  a: 2\n", "synthetic.yaml")
    except AssertionError as err:
        assert "Duplicate YAML key" in str(err)
    else:
        raise AssertionError("Expected duplicate YAML keys to be rejected")


def check_hassfest_keys_and_braces(data: Any, label: str) -> None:
    """Assert every key and brace placeholder conforms to HassFest rules."""

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(key, str) or not _HASSFEST_KEY_RE.match(key):
                    raise AssertionError(
                        f"Invalid HassFest translation key {key!r} at {label}:{path}"
                    )
                child = f"{path}.{key}" if path else key
                _walk(value, child)
        elif isinstance(node, str) and ("{" in node or "}" in node):
            tokens = _BRACE_TOKEN_RE.findall(node)
            bad = [tok for tok in tokens if not _HASSFEST_IDENT_RE.match(tok)]
            if bad or "{{" in node or "}}" in node or not tokens:
                raise AssertionError(
                    f"Invalid HassFest placeholder brace(s) at {label}:{path}: {node!r}"
                )

    _walk(data, "")


def test_translations_keys_and_placeholders_hassfest_valid() -> None:
    """All keys and {placeholders} in en.json and zh-Hans.json satisfy HassFest."""
    en = load_json_no_duplicates(
        EN_TRANSLATION_PATH.read_text(encoding="utf-8"), "en.json"
    )
    zh = load_json_no_duplicates(
        ZH_HANS_TRANSLATION_PATH.read_text(encoding="utf-8"), "zh-Hans.json"
    )

    check_hassfest_keys_and_braces(en, "en.json")
    check_hassfest_keys_and_braces(zh, "zh-Hans.json")

    for bad_data in (
        {"services": {"a": {"fields": {"keyDetail": {"name": "x"}}}}},
        {"services": {"a": {"description": 'bad {"cls": "ZG"}'}}},
        {"services": {"a": {"description": 'bad {"a": {"b": 1}}'}}},
    ):
        try:
            check_hassfest_keys_and_braces(bad_data, "synthetic.json")
        except AssertionError:
            pass
        else:
            raise AssertionError(f"Expected HassFest guard to reject {bad_data!r}")


if __name__ == "__main__":
    test_json_metadata_and_translations_have_no_duplicate_keys()
    test_translations_top_level_keys_valid_and_aligned()
    test_translations_full_flat_keys_and_placeholders_aligned()
    test_translations_keys_and_placeholders_hassfest_valid()
    test_services_yaml_valid_no_response_and_synced_with_translations()
    print("ALL_TRANSLATION_AND_MANIFEST_GUARDS_PASSED")
