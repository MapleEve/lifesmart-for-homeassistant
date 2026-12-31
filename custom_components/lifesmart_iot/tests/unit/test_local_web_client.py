"""LifeSmart 本地 Web 客户端模块测试。"""

import logging

from custom_components.lifesmart_iot.core.client import local_web_client
from custom_components.lifesmart_iot.core.client.jl_codec import (
    MAX_PAYLOAD,
    PKG_NOTIFY,
    JLDecoder,
    encode_frame,
)


def _header(pkg_type: int, size: int, version: int = 0) -> bytes:
    """本地 web 服务接口 PDF p64 的 10 字节帧头（大端为假设）。"""
    return (
        b"JL"
        + version.to_bytes(2, "big")
        + pkg_type.to_bytes(2, "big")
        + size.to_bytes(4, "big")
    )


class TestLocalWebClientModule:
    """本地 Web 客户端模块测试用例。"""

    def test_module_imports(self):
        """测试模块是否可以成功导入。"""
        assert local_web_client is not None

    def test_logger_creation(self):
        """测试日志记录器是否正确创建。"""
        assert local_web_client._LOGGER is not None
        assert isinstance(local_web_client._LOGGER, logging.Logger)
        assert (
            local_web_client._LOGGER.name
            == "custom_components.lifesmart_iot.core.client.local_web_client"
        )

    def test_module_docstring(self):
        """测试模块是否有适当的文档。"""
        assert local_web_client.__doc__ is not None
        assert "LifeSmart 本地 Web API 模块" in local_web_client.__doc__

    def test_no_compatibility_stub_client(self):
        """生产模块不保留本地 Web 兼容性客户端存根。"""
        assert not hasattr(local_web_client, "LifeSmartWebClient")


class TestJLCodec:
    """JL 帧编解码（本地 web 服务接口 PDF p64）。"""

    def test_encode(self):
        assert encode_frame(PKG_NOTIFY, {"a": 1}) == _header(9, 7) + b'{"a":1}'

    def test_half_and_sticky_packets(self):
        """逐字节到达与两帧粘在一起都能切开。"""
        frame = encode_frame(PKG_NOTIFY, {"name": "插座"})
        decoder = JLDecoder()
        frames = []
        for byte in frame:
            frames += decoder.feed(bytes([byte]))
        assert frames == [(9, {"name": "插座"})]
        assert len(decoder.feed(frame + frame)) == 2

    def test_bad_frames_resync(self):
        """版本不对、长度超限、正文不是 JSON 对象都只丢坏帧。"""
        good = encode_frame(PKG_NOTIFY, {"a": 1})
        for bad in (
            _header(9, 2, version=1) + b"{}",
            _header(9, MAX_PAYLOAD + 1),
            _header(9, 3) + b"{{{",
            _header(9, 2) + b"[]",
        ):
            decoder = JLDecoder()
            assert decoder.feed(b"xx" + bad + good) == [(9, {"a": 1})]
            assert decoder.bad_frames == 1

    def test_truncated_frame_does_not_swallow_next(self):
        """长度比实际长的坏帧不按声明长度跳过后面的好帧。"""
        good = encode_frame(PKG_NOTIFY, {"a": 1})
        decoder = JLDecoder()
        assert decoder.feed(_header(9, 4) + b"{" + good) == [(9, {"a": 1})]
