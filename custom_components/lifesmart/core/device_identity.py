"""设备规格型号识别：由设备上报字段得到规格码与版本，三条通道共用，不做网络请求。

实体标识用的 devtype 不在这里改写：unique_id 与推送匹配始终使用设备字典里的
devtype；规格码只供解析器选 IO 表。

依据规格 PDF p.6、p.82：devtype 对应规格表，fullCls 是 devtype 加版本且是可选的；
``ver`` 只用来判别控制器接入的第三方设备，这里不读。
"""

from collections.abc import Collection, Mapping
import re
from typing import Any

from .const import DEVICE_FULLCLS_KEY, DEVICE_TYPE_KEY

# 8888 设备条目里的原始型号字段；本地客户端建表时原样保留
_LOCAL_CLS_KEY = "cls"
_VERSION_KEY = "version"
_BASE_FIELDS = (DEVICE_TYPE_KEY, DEVICE_FULLCLS_KEY, _LOCAL_CLS_KEY)
_VERSION_FIELDS = (DEVICE_FULLCLS_KEY, _LOCAL_CLS_KEY, DEVICE_TYPE_KEY)
_SUFFIX_RE = re.compile(r"_V\d+$", re.IGNORECASE)
_VERSION_RE = re.compile(r"V\d+", re.IGNORECASE)


def identify_spec_model(
    device: Mapping[str, Any], known_codes: Collection[str]
) -> tuple[str, str | None] | None:
    """返回（规格码, 版本）；没有任何字段对应已知规格时返回 None。

    1. 依次取 devtype、fullCls、cls，第一个本身或去掉 _Vn 后是已知规格码的为基础码；
    2. 版本取 fullCls、cls、devtype 中「基础码_Vn」的 Vn，都没有时取 version 字段；
    3. 「基础码_Vn」本身是已知规格码时为独立型号（规格 PDF p.80 SL_P_V2、p.77
       SL_SC_BB_V2），优先于基础码，不再带版本。
    """
    base = next(
        (
            code
            for key in _BASE_FIELDS
            if (code := _known_base(device.get(key), known_codes)) is not None
        ),
        None,
    )
    if base is None:
        return None
    version = _find_version(device, base)
    if version is not None and f"{base}_{version}" in known_codes:
        return f"{base}_{version}", None
    return base, version


def _known_base(value: Any, known_codes: Collection[str]) -> str | None:
    """上报值对应的已知规格码；去掉 _Vn 后的基础码优先。"""
    if not isinstance(value, str):
        return None
    stripped = _SUFFIX_RE.sub("", value)
    if stripped in known_codes:
        return stripped
    return value if value in known_codes else None


def _find_version(device: Mapping[str, Any], base: str) -> str | None:
    """上报字段中该基础码的版本（大写 Vn）；都没有时返回 None。"""
    pattern = re.compile(rf"{re.escape(base)}_(V\d+)(?!\d)", re.IGNORECASE)
    for key in _VERSION_FIELDS:
        value = device.get(key)
        if isinstance(value, str) and (match := pattern.search(value)):
            return match.group(1).upper()
    value = device.get(_VERSION_KEY)
    if isinstance(value, str) and _VERSION_RE.fullmatch(value.strip()):
        return value.strip().upper()
    return None
