"""本地 web 状态推送的 JL 帧编解码。

帧是 10 字节帧头加 UTF-8 的 JSON 正文（本地 web 服务接口 PDF p64）：
``"JL"``(2) + version(2，默认 0) + pkg_type(2) + pkg_size(4，无符号)。

假设（待真机确认）：帧头里的整数是大端（网络字节序），文档没有写字节序。
"""

from __future__ import annotations

import json
import struct
from typing import Any

# 报文类型（PDF p64）
PKG_AUTH = 5
PKG_AUTH_REPLY = 6
PKG_NOTIFY = 9
PKG_HEARTBEAT = 11

_MAGIC = b"JL"
_VERSION = 0
_HEADER = struct.Struct(">2sHHI")
# 事件与应答都很小；超过这个长度的按坏帧处理，不为它攒数据
MAX_PAYLOAD = 256 * 1024


def encode_frame(pkg_type: int, body: dict[str, Any]) -> bytes:
    """把正文封成一帧。"""
    payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    return _HEADER.pack(_MAGIC, _VERSION, pkg_type, len(payload)) + payload


class JLDecoder:
    """从字节流里切出帧；一个连接用一个实例。

    坏帧（版本号不对、长度超限、正文不是 JSON 对象）只丢掉它的起始标识，从下一个
    ``JL`` 重新同步，不按它声明的长度跳过，免得连后面的好帧一起丢掉。长度字段损坏
    但没超限时这里分不出来，由连接方按“迟迟收不到完整帧”重连。
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        # 累计丢弃过的坏帧数
        self.bad_frames = 0

    def feed(self, data: bytes) -> list[tuple[int, dict[str, Any]]]:
        """喂入收到的数据，返回其中已经完整的帧：[(pkg_type, 正文)]。"""
        self._buffer += data
        frames = []
        while True:
            start = self._buffer.find(_MAGIC)
            if start < 0:
                # 标识可能正好被拆在两次读取之间
                keep = 1 if self._buffer.endswith(_MAGIC[:1]) else 0
                del self._buffer[: len(self._buffer) - keep]
                return frames
            del self._buffer[:start]
            if len(self._buffer) < _HEADER.size:
                return frames
            _, version, pkg_type, size = _HEADER.unpack_from(self._buffer)
            if version != _VERSION or size > MAX_PAYLOAD:
                self._drop_magic()
                continue
            end = _HEADER.size + size
            if len(self._buffer) < end:
                return frames
            try:
                body = json.loads(self._buffer[_HEADER.size : end].decode())
            except (ValueError, RecursionError):
                body = None
            if not isinstance(body, dict):
                self._drop_magic()
                continue
            del self._buffer[:end]
            frames.append((pkg_type, body))

    def _drop_magic(self) -> None:
        self.bad_frames += 1
        del self._buffer[: len(_MAGIC)]
