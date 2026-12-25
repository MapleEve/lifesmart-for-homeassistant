"""
LifeSmart Data Processing Layer - 数据处理层
由 @MapleEve 初始创建和维护

此层负责处理从客户端获取的原始数据，包括：
- 数据转换：IEEE754、类型转换等
- 数据处理器：业务逻辑处理器
"""

from .conversion import get_io_friendly_val
from .processors import process_io_data, get_processor_registry

__all__ = [
    "get_io_friendly_val",
    "process_io_data",
    "get_processor_registry",
]
