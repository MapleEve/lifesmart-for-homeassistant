"""Tests for LifeSmart API error mapping semantics."""

from custom_components.lifesmart_iot.core.error_mapping import (
    ERROR_CODE_MAPPING,
    UNMAPPED_ERROR_ADVICE,
    _get_known_error_messages,
    get_error_advice,
)


def test_known_error_code_returns_explicit_mapping_category() -> None:
    """Known LifeSmart codes should keep their explicit mapped category."""
    desc, advice, category = get_error_advice(10002)

    assert desc == "AppKey不存在"
    assert advice == "请检查您的AppKey是否在集成配置中正确填写。"
    assert category == "config_issues"


def test_unmapped_api_range_error_is_explicitly_unmapped() -> None:
    """Unmapped codes in known ranges must not masquerade as known mappings."""
    desc, advice, category = get_error_advice(10021)

    assert desc == "未映射LifeSmart错误 10021（API请求或认证错误范围）"
    assert advice == UNMAPPED_ERROR_ADVICE
    assert category is None


def test_unmapped_unknown_range_error_is_explicitly_unmapped() -> None:
    """Codes outside known ranges should still be explicit unknown/unmapped."""
    desc, advice, category = get_error_advice(99999)

    assert desc == "未映射LifeSmart错误 99999（未知业务错误范围）"
    assert advice == UNMAPPED_ERROR_ADVICE
    assert category is None


def test_known_message_table_covers_all_mapped_codes() -> None:
    """Adding a mapping without a message should fail loudly, not degrade."""
    for error_code in ERROR_CODE_MAPPING:
        desc, advice = _get_known_error_messages(error_code)
        assert desc
        assert advice
