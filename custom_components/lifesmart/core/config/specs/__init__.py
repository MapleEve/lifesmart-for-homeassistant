"""按设备品类组织的规格数据（PDF v2.32）。

``CATEGORIES`` 列出全部 10 个设备品类模块，每个模块导出 ``DEVICES``；
``CATEGORY_DEVICES`` 合并全部品类的 ``DEVICES``（共 118 个型号），由
``device_specs`` 汇总入口使用。
"""

from typing import Any, Final

from . import (
    climate,
    controllers,
    covers,
    lights,
    locks,
    outlets,
    panels,
    remotes,
    sensors,
    switches,
)

CATEGORIES: Final = (
    outlets,
    switches,
    covers,
    lights,
    remotes,
    sensors,
    locks,
    climate,
    controllers,
    panels,
)
CATEGORY_DEVICES: Final[dict[str, dict[str, Any]]] = {
    devtype: spec
    for category in CATEGORIES
    for devtype, spec in category.DEVICES.items()
}
