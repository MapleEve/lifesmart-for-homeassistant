"""设备规格型号识别（core/device_identity.py）与解析器兜底的单元测试。

依据：规格基线 PDF v2.32 p6（devtype 对应规格表，fullCls 是 devtype 加版本）、p82
（fullCls 可选）、p77-82 附录 3.1 的型号与版本；PM 2026-12-22：上报的型号不确定带不带
_Vn，全部型号都要兜底。
"""

import copy

import pytest

from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.device_identity import identify_spec_model
from custom_components.lifesmart_iot.core.resolver import get_device_resolver


@pytest.mark.parametrize(
    ("device", "expected"),
    [
        # 后缀分别位于各个字段，以及都没有
        pytest.param({"devtype": "SL_DOOYA_V2"}, ("SL_DOOYA", "V2"), id="devtype"),
        pytest.param(
            {"devtype": "SL_DOOYA", "fullCls": "SL_DOOYA_V2"},
            ("SL_DOOYA", "V2"),
            id="full-cls",
        ),
        pytest.param(
            {"devtype": "SL_SW_DM1", "cls": "SL_SW_DM1_V2"},
            ("SL_SW_DM1", "V2"),
            id="local-cls",
        ),
        pytest.param(
            {"devtype": "SL_LI_WW", "version": " v1 "},
            ("SL_LI_WW", "V1"),
            id="version-field",
        ),
        pytest.param(
            {"devtype": "SL_LI_WW", "fullCls": "SL_LI_WW", "cls": "SL_LI_WW"},
            ("SL_LI_WW", None),
            id="no-suffix",
        ),
        # 字段优先级：版本以 fullCls 为先
        pytest.param(
            {"devtype": "SL_LI_WW_V1", "fullCls": "SL_LI_WW_V2", "version": "V9"},
            ("SL_LI_WW", "V2"),
            id="full-cls-version-first",
        ),
        # devtype 对不上时用其余字段确定基础码
        pytest.param(
            {"devtype": "NO_SUCH", "fullCls": "SL_OL_V3"},
            ("SL_OL", "V3"),
            id="base-from-full-cls",
        ),
        pytest.param(
            {"devtype": "NO_SUCH", "cls": "SL_P_IR_V2"},
            ("SL_P_IR", "V2"),
            id="base-from-local-cls",
        ),
        # 带后缀的码本身有规格表时为独立型号，不再带版本（PDF p80、p77）
        pytest.param({"devtype": "SL_P_V2"}, ("SL_P_V2", None), id="own-spec-devtype"),
        pytest.param(
            {"devtype": "SL_P", "cls": "SL_P_V2"},
            ("SL_P_V2", None),
            id="own-spec-local-cls",
        ),
        pytest.param(
            {"devtype": "SL_SC_BB", "fullCls": "SL_SC_BB_V2"},
            ("SL_SC_BB_V2", None),
            id="own-spec-full-cls",
        ),
        pytest.param(
            {"devtype": "SL_SC_BB", "cls": "SL_SC_BB_V1"},
            ("SL_SC_BB", "V1"),
            id="sibling-of-own-spec",
        ),
        # 没见过的版本与两位版本号（8888 建表的去后缀表达式不处理两位版本）
        pytest.param({"devtype": "SL_P_V1"}, ("SL_P", "V1"), id="unseen-version"),
        pytest.param(
            {"devtype": "SL_DOOYA_V10", "cls": "SL_DOOYA_V10"},
            ("SL_DOOYA", "V10"),
            id="two-digit-version",
        ),
        # 型号里本来就有 V 的不误判
        pytest.param({"devtype": "LSSSMINIV1"}, None, id="unsupported-model"),
        pytest.param({"devtype": "V_IND_S"}, None, id="unsupported-v-prefix"),
        pytest.param({"devtype": "V_SI"}, ("V_SI", None), id="v-prefix"),
        # 前缀相同的型号互不匹配
        pytest.param(
            {"devtype": "SL_P", "fullCls": "SL_P_IR_V2"},
            ("SL_P", None),
            id="longer-model-is-not-a-version",
        ),
        # version 不是 Vn 时不算版本；ver 不参与识别（PDF p6）
        pytest.param(
            {"devtype": "SL_LI_WW", "version": "0.0.0.7", "ver": "V2"},
            ("SL_LI_WW", None),
            id="non-version-text",
        ),
        # 上报字段是外部数据，非字符串忽略
        pytest.param(
            {"devtype": "SL_OL", "fullCls": 2, "cls": None, "version": 1},
            ("SL_OL", None),
            id="non-string-fields",
        ),
        pytest.param({"devtype": 5, "fullCls": ["SL_OL"]}, None, id="only-non-string"),
        pytest.param({"devtype": "NO_SUCH_V1"}, None, id="unknown-model"),
        pytest.param({}, None, id="empty"),
    ],
)
def test_identify_spec_model(device, expected):
    """识别结果为（规格码, 版本），且不改写设备字典。"""
    before = copy.deepcopy(device)

    assert identify_spec_model(device, DEVICE_SPECS_DATA) == expected
    assert device == before


@pytest.mark.parametrize(
    ("device", "spec_code", "model", "table_version"),
    [
        pytest.param(
            {"devtype": "SL_LI_WW", "fullCls": "SL_LI_WW_V3"},
            "SL_LI_WW",
            "SL_LI_WW",
            None,
            id="li-ww-unseen-version",
        ),
        pytest.param(
            {"devtype": "SL_SW_DM1", "cls": "SL_SW_DM1_V2"},
            "SL_SW_DM1",
            "SL_SW_DM1_V2",
            "V2",
            id="dm1-v2-local",
        ),
        # PDF p14、p78：不带版本的 SL_SW_DM1 是动态调光开关，即 V1 表
        pytest.param(
            {"devtype": "SL_SW_DM1"},
            "SL_SW_DM1",
            "SL_SW_DM1",
            "V1",
            id="dm1-without-version",
        ),
        pytest.param(
            {"devtype": "SL_P", "cls": "SL_P_V2"},
            "SL_P_V2",
            "SL_P_V2",
            None,
            id="p-v2-local",
        ),
        pytest.param({"devtype": "SL_P_V1"}, "SL_P", "SL_P", None, id="p-v1-cloud"),
        pytest.param(
            {"devtype": "SL_SC_BB", "cls": "SL_SC_BB_V1"},
            "SL_SC_BB",
            "SL_SC_BB",
            None,
            id="sc-bb-v1-local",
        ),
        pytest.param(
            {"devtype": "SL_LK_YL", "cls": "SL_LK_YL_V1"},
            "SL_LK_YL",
            "SL_LK_YL",
            None,
            id="lk-yl-v1-local",
        ),
    ],
)
def test_resolver_uses_identified_spec(device, spec_code, model, table_version):
    """解析器按识别结果选 IO 表；table_version 为 None 时取根级表。"""
    resolver = get_device_resolver()
    device = {**device, "data": {}}
    before = copy.deepcopy(device)

    result = resolver.resolve_device_config(device)

    assert result.success, result.error_message
    config = result.device_config
    assert (config.device_type, config.model) == (spec_code, model)
    if not resolver.configs[spec_code]["_features"]["is_dynamic"]:
        static_config = resolver.configs[spec_code]
        table = (
            static_config
            if table_version is None
            else static_config["_version_configs"][table_version]
        )
        assert config.platforms == table["platforms"]
    assert device == before, "识别结果不得写回设备字典"
