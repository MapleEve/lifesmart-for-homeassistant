"""按规格章节拆分的设备规格。

``SECTIONS`` 按规格章节顺序列出已拆出的章节模块，每个模块导出 ``DEVICES``；
``SECTION_DEVICES`` 按同一顺序合并各章节的 ``DEVICES``，由 ``device_specs``
汇总入口使用。
"""

from typing import Any, Final

from . import (
    section_2_1_1,
    section_2_1_2,
    section_2_2_1,
    section_2_2_2,
    section_2_2_3,
    section_2_2_4,
    section_2_2_5,
    section_2_2_6,
    section_2_2_7,
    section_2_2_8,
    section_2_2_11,
    section_2_2_12,
    section_2_2_14,
    section_2_3_1,
    section_2_3_2,
    section_2_3_3,
    section_2_4_1,
    section_2_4_2,
    section_2_4_3,
    section_2_4_4,
    section_2_4_5,
    section_2_5,
    section_2_6_1,
    section_2_6_2,
    section_2_6_3,
    section_2_6_4,
    section_2_6_5,
    section_2_6_6,
)

SECTIONS: Final = (
    section_2_1_1,
    section_2_1_2,
    section_2_2_1,
    section_2_2_2,
    section_2_2_3,
    section_2_2_4,
    section_2_2_5,
    section_2_2_6,
    section_2_2_7,
    section_2_2_8,
    section_2_2_11,
    section_2_2_12,
    section_2_2_14,
    section_2_3_1,
    section_2_3_2,
    section_2_3_3,
    section_2_4_1,
    section_2_4_2,
    section_2_4_3,
    section_2_4_4,
    section_2_4_5,
    section_2_5,
    section_2_6_1,
    section_2_6_2,
    section_2_6_3,
    section_2_6_4,
    section_2_6_5,
    section_2_6_6,
)
SECTION_DEVICES: Final[dict[str, dict[str, Any]]] = {
    devtype: spec for section in SECTIONS for devtype, spec in section.DEVICES.items()
}
