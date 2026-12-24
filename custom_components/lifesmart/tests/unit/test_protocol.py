"""
LifeSmart 协议层测试套件。

此测试套件专门测试 protocol.py 中的协议处理功能，包括：
- 数据类型编码和解码（基础类型、复杂类型、特殊类型）
- 数据包处理（帧结构、压缩、多包处理）
- 协议工厂（指令包构建和验证）
- 错误处理和边界条件
- 协议鲁棒性和容错能力

测试使用结构化的类组织，每个类专注于特定的功能领域，
并包含详细的中文注释以确保可维护性。
"""

import gzip
import json
from datetime import datetime, timezone
from io import BytesIO

import pytest

from custom_components.lifesmart.core.client.protocol import (
    CorruptFrameError,
    LifeSmartProtocol,
    LifeSmartPacketFactory,
    LSEncoder,
)
from custom_components.lifesmart.tests.utils.constants import PROTOCOL_TEST_VALUES


# ==================== 测试数据和Fixtures ====================


@pytest.fixture
def protocol():
    """提供标准的协议实例。"""
    return LifeSmartProtocol()


@pytest.fixture
def packet_factory():
    """提供标准的数据包工厂实例。"""
    return LifeSmartPacketFactory(
        node_agt=PROTOCOL_TEST_VALUES["test_agt"],
        node=PROTOCOL_TEST_VALUES["test_node"],
    )


@pytest.fixture
def sample_data_types():
    """提供各种数据类型的测试样本。"""
    return {
        "boolean_true": True,
        "boolean_false": False,
        "null_value": None,
        "integer_zero": 0,
        "integer_positive": 12345,
        "integer_negative": -6789,
        "integer_max": 2147483647,
        "integer_min": -2147483648,
        "string_empty": "",
        "string_ascii": "hello world",
        "string_unicode": "你好世界",
        "string_emoji": "测试 ✨ 数据",
        "list_empty": [],
        "list_mixed": [1, True, "test", None, {"nested": "value"}],
        "dict_empty": {},
        "dict_simple": {"key": "value", "number": 42},
        "dict_complex": {"level1": {"level2": {"list": [1, 2, 3], "boolean": True}}},
        "special_null": "::NULL::",
    }


# ==================== 数据类型编解码测试类 ====================


class TestProtocolDataTypeEncoding:
    """测试所有支持的数据类型的编码和解码功能。"""

    @pytest.mark.parametrize(
        "test_name, test_value",
        [
            ("BooleanTrue", True),
            ("BooleanFalse", False),
            ("NullValue", None),
            ("IntegerZero", 0),
            ("IntegerPositive", 12345),
            ("IntegerNegative", -6789),
            ("IntegerMax", 2147483647),
            ("IntegerMin", -2147483648),
            ("StringEmpty", ""),
            ("StringASCII", "hello world"),
            ("StringUnicode", "你好世界"),
            ("StringEmoji", "测试 ✨ 数据"),
            ("ListEmpty", []),
            ("ListMixed", [1, True, "test", None]),
            ("DictEmpty", {}),
            ("DictSimple", {"key": "value", "number": 42}),
            ("SpecialNull", "::NULL::"),
        ],
    )
    def test_basic_data_type_roundtrip(
        self, protocol: LifeSmartProtocol, test_name: str, test_value
    ):
        """测试基础数据类型的编码解码往返。"""
        original_message = [{"test_data": test_value}]
        encoded_packet = protocol.encode(original_message)
        remaining_data, decoded_message = protocol.decode(encoded_packet)

        assert not remaining_data, "解码后不应有剩余数据"
        assert (
            decoded_message == original_message
        ), f"{test_name}类型的往返编解码应该保持数据一致"

    def test_complex_nested_structures(self, protocol: LifeSmartProtocol):
        """测试复杂嵌套结构的编解码。"""
        complex_data = [
            {
                "device_info": {
                    "id": PROTOCOL_TEST_VALUES["test_device_001"],
                    "type": "switch",
                    "properties": {
                        "channels": ["L1", "L2", "L3"],
                        "status": {"L1": True, "L2": False, "L3": None},
                        "metadata": {
                            "firmware": "1.2.3",
                            "capabilities": [1, 2, 4, 8],
                            "config": {"timeout": 30, "retry": 3},
                        },
                    },
                }
            }
        ]

        encoded_packet = protocol.encode(complex_data)
        _, decoded_data = protocol.decode(encoded_packet)

        assert decoded_data == complex_data, "复杂嵌套结构应该正确编解码"

    def test_large_data_structures(self, protocol: LifeSmartProtocol):
        """测试大数据结构的处理。"""
        large_list = [{"item": i, "data": "X" * 100} for i in range(100)]
        large_dict = {f"key_{i}": f"value_{i}" * 50 for i in range(50)}
        large_message = [{"large_list": large_list, "large_dict": large_dict}]

        encoded_packet = protocol.encode(large_message)
        _, decoded_message = protocol.decode(encoded_packet)

        assert decoded_message == large_message, "大数据结构应该正确处理"

    def test_unicode_edge_cases(self, protocol: LifeSmartProtocol):
        """测试Unicode字符的边界情况。"""
        unicode_test_cases = [
            "ASCII only",
            "中文字符",
            "🎉🔥✨🚀💡",  # 表情符号
            "Ñiño España",  # 带重音符号
            "Русский текст",  # 西里尔字母
            "العربية",  # 阿拉伯文
            "🏳️‍🌈👨‍👩‍👧‍👦",  # 复合表情符号
            "\x00\x01\x02",  # 控制字符
            "Line1\nLine2\tTabbed",  # 换行和制表符
        ]

        for i, unicode_text in enumerate(unicode_test_cases):
            test_message = [{"unicode_test": unicode_text, "index": i}]
            encoded_packet = protocol.encode(test_message)
            _, decoded_message = protocol.decode(encoded_packet)

            assert decoded_message == test_message, f"Unicode案例 {i} 应该正确处理"


class TestProtocolSpecialTypes:
    """测试协议中的特殊数据类型处理。"""

    def test_timestamp_type_encoding_decoding(self, protocol: LifeSmartProtocol):
        """0x06 时间值：类型码后紧跟单个 ZigZag varint，解码为 int。"""
        timestamp_value = PROTOCOL_TEST_VALUES["test_timestamp"]

        # 手动构建 0x06 数据：类型码 + 单个 ZigZag varint（正数的 ZigZag 即左移 1 位）
        encoded_bytes = b"\x06" + protocol._encode_varint(timestamp_value << 1)
        stream = BytesIO(encoded_bytes)
        data_type = stream.read(1)[0]
        decoded_timestamp = protocol._parse_value(stream, data_type)

        assert isinstance(decoded_timestamp, int), "0x06 应解码为 int"
        assert decoded_timestamp == timestamp_value, "时间戳值应该正确"
        assert stream.tell() == len(encoded_bytes), "0x06 只应消耗一个 varint"

        # 测试标准化后的编解码
        normalized_packet = protocol._normalize_structure(
            [{"timestamp": decoded_timestamp}]
        )
        encoded_packet = protocol.encode(normalized_packet)
        _, decoded_packet = protocol.decode(encoded_packet)

        assert decoded_packet == [
            {"timestamp": timestamp_value}
        ], "时间戳应该被正确标准化"

    def test_timestamp_real_bytes_decoding(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """真实帧中的 0x06 值按单个 ZigZag varint 解码，恰好消耗该 varint。"""
        raw = bytes.fromhex("a2dcb4d5b368")
        assert b"\x06" + raw in local_protocol_frames.single_field_response

        stream = BytesIO(raw)
        decoded = protocol._parse_value(stream, 0x06)

        # 旧读法先读 1 字节 index，同一字节串会得到 14012820782（1970 年）
        assert decoded == 1793641060113, "0x06 值应按单个 ZigZag varint 解码"
        assert stream.tell() == len(raw), "0x06 只应消耗一个 varint"

    def test_timestamp_negative_zigzag_decoding(self, protocol: LifeSmartProtocol):
        """0x06 的负值按 64 位 ZigZag 还原（编码器不输出 0x06 负值，手工构造字节）。"""
        value = -1793641060113
        raw = protocol._encode_varint((value << 1) ^ (value >> 63))
        assert raw == bytes.fromhex("a1dcb4d5b368")

        stream = BytesIO(raw)
        decoded = protocol._parse_value(stream, 0x06)

        assert decoded == value, "负值应按 ZigZag 还原"
        assert stream.tell() == len(raw), "0x06 只应消耗一个 varint"

    def test_enum_key_normalization(self, protocol: LifeSmartProtocol):
        """测试带enum前缀的键的标准化处理。"""
        # 测试带enum前缀的字典
        enum_dict = {
            "enum:device_type": "switch",
            "enum:status": "on",
            "normal_key": "value",
        }
        expected_normalized = {
            "device_type": "switch",
            "status": "on",
            "normal_key": "value",
        }

        original_message = [enum_dict]
        encoded_packet = protocol.encode(original_message)
        _, decoded_message = protocol.decode(encoded_packet)

        assert decoded_message == [expected_normalized], "enum前缀应该被正确移除"

        # 测试不含enum前缀的字典保持不变
        normal_dict = {"device_type": "light", "status": "off"}
        normal_message = [normal_dict]
        encoded_packet = protocol.encode(normal_message)
        _, decoded_message = protocol.decode(encoded_packet)

        assert decoded_message == normal_message, "不含enum前缀的字典应该保持不变"

    def test_enum_numeric_id_packing(self, protocol: LifeSmartProtocol):
        """数字 enum id（如 "enum:91"）必须打包为 0x13 + 单字节 int。

        get-config 使用 act="enum:91"，嵌套字段使用 "enum:98"/"enum:106" 等数字 id。
        这些 id 不在 REVERSE_KEY_MAPPING 中，若按字符串 "enum:91" 编码，
        本地网关会以 ENADF1 拒绝，本地模式无法完成设备加载。
        """
        assert protocol._pack_value("enum:91") == b"\x13\x5b"
        assert protocol._pack_value("enum:14") == b"\x13\x0e"
        assert protocol._pack_value("enum:0") == b"\x13\x00"
        assert protocol._pack_value("enum:255") == b"\x13\xff"

        # 命名 enum 仍走映射：'val' -> 41 (0x29)
        assert protocol._pack_value("enum:val") == b"\x13\x29"

        # 非数字、未映射的 enum 字符串按普通字符串编码
        assert protocol._pack_value("enum:notanumber") == b"\x11\x0fenum:notanumber"

    def test_get_config_packet_packs_numeric_enums(self):
        """get-config 包中的 act 与嵌套键必须以 0x13 数字 enum 编码，不出现字面量。"""
        packet = LifeSmartPacketFactory("agt", "node").build_get_config_packet("node")

        assert b"\x13\x5b" in packet, "act=enum:91 应编码为 0x13 0x5b"
        assert b"enum:" not in packet, "数字 enum id 不应按字符串编码"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (bytes.fromhex("4051f33333333333"), 71.8),
            (bytes.fromhex("c004000000000000"), -2.5),
            (bytes.fromhex("0000000000000000"), 0.0),
        ],
    )
    def test_float_type_decoding(
        self, protocol: LifeSmartProtocol, raw: bytes, expected: float
    ):
        """0x05 按大端 IEEE 754 64 位 double 解码，类型码后紧跟 8 字节。"""
        stream = BytesIO(b"\x05" + raw)
        data_type = stream.read(1)[0]
        decoded = protocol._parse_value(stream, data_type)

        assert isinstance(decoded, float), "0x05 应解码为 float"
        assert decoded == expected, "浮点值应按大端 double 解码"
        assert stream.tell() == 9, "0x05 只应消耗类型码之后的 8 字节"

    def test_float_value_in_packet(self, protocol: LifeSmartProtocol):
        """包内 0x05 浮点值解码后，后续字段仍按正确偏移解析。"""
        body = (
            b"\x02"  # 字典含 2 个键值对
            + b"\x13\x29"  # 键 enum:val
            + b"\x05"
            + bytes.fromhex("4051f33333333333")  # 71.8
            + b"\x13\x4e"  # 键 enum:type
            + b"\x04\x08"  # ZigZag varint 8 -> 4
        )
        packet = b"GL00\x00\x00" + len(body).to_bytes(4, "big") + body

        remaining, decoded = protocol.decode(packet)

        assert remaining == b"", "整包应被完整消费"
        assert decoded == [{"val": 71.8, "type": 4}], "浮点值及其后字段应正确解码"

    def test_special_null_handling(self, protocol: LifeSmartProtocol):
        """测试特殊NULL值的处理。"""
        test_cases = [
            {"null_field": None},
            {"special_null": "::NULL::"},
            {"mixed": [None, "::NULL::", "normal_value"]},
        ]

        for test_case in test_cases:
            original_message = [test_case]
            encoded_packet = protocol.encode(original_message)
            _, decoded_message = protocol.decode(encoded_packet)

            assert decoded_message == original_message, f"特殊NULL值处理: {test_case}"

    def test_ls_encoder_custom_types(self):
        """测试自定义JSON编码器对特殊类型的处理。"""
        encoder = LSEncoder()

        # 测试普通类型保持不变
        normal_data = {"string": "test", "number": 42, "boolean": True, "null": None}
        normal_json = encoder.encode(normal_data)
        decoded_normal = json.loads(normal_json)

        assert decoded_normal == normal_data, "普通数据类型应该保持不变"


# ==================== 数据包处理测试类 ====================


class TestProtocolPacketHandling:
    """测试数据包的帧结构、压缩和多包处理。"""

    def test_simple_packet_structure(self, protocol: LifeSmartProtocol):
        """测试简单数据包的结构和处理。"""
        test_message = [{"action": "test"}, {"data": {"value": 123}}]
        encoded_packet = protocol.encode(test_message)

        # 验证数据包头部
        assert encoded_packet.startswith(b"GL00"), "简单数据包应该以GL00头部开始"
        assert len(encoded_packet) > 8, "数据包应该包含头部和负载"

        # 验证解码
        remaining_data, decoded_message = protocol.decode(encoded_packet)
        assert not remaining_data, "解码后不应有剩余数据"
        assert decoded_message == test_message, "解码后的数据应该与原始数据一致"

    def test_compressed_packet_handling(self, protocol: LifeSmartProtocol):
        """测试压缩数据包的处理。"""
        # 创建一个足够大的数据包以触发压缩
        large_message = [{"large_data": "X" * 2048, "repeat": i} for i in range(10)]
        encoded_packet = protocol.encode(large_message)

        # 验证压缩数据包头部
        assert encoded_packet.startswith(b"ZZ00"), "大数据包应该以ZZ00头部开始（压缩）"

        # 验证解码
        remaining_data, decoded_message = protocol.decode(encoded_packet)
        assert not remaining_data, "压缩包解码后不应有剩余数据"
        assert decoded_message == large_message, "压缩包解码后的数据应该与原始数据一致"

    def test_multi_packet_stream_processing(self, protocol: LifeSmartProtocol):
        """测试多个数据包的流式处理。"""
        packet1 = [{"seq": 1, "data": "first"}]
        packet2 = [{"seq": 2, "data": "second"}]
        packet3 = [{"seq": 3, "data": "third"}]

        encoded1 = protocol.encode(packet1)
        encoded2 = protocol.encode(packet2)
        encoded3 = protocol.encode(packet3)

        # 合并多个数据包
        combined_stream = encoded1 + encoded2 + encoded3

        # 逐个解码
        remaining = combined_stream
        decoded_packets = []

        while remaining:
            remaining, packet = protocol.decode(remaining)
            decoded_packets.append(packet)

        assert len(decoded_packets) == 3, "应该解码出3个数据包"
        assert decoded_packets[0] == packet1, "第一个包应该正确"
        assert decoded_packets[1] == packet2, "第二个包应该正确"
        assert decoded_packets[2] == packet3, "第三个包应该正确"

    def test_compressed_packet_followed_by_other_packets(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """压缩帧与后续帧同批到达时，各帧都要解出。

        内层与后续帧是真实帧；ZZ00 外层没有抓到过样本，按编码器的包头格式手工构造。
        """
        table = local_protocol_frames.get_config_response
        compressed = (
            b"ZZ00\x00\x00" + len(table).to_bytes(4, "big") + gzip.compress(table)
        )
        push = local_protocol_frames.schg_push

        remaining, first = protocol.decode(compressed + push + compressed + push[:20])
        assert set(first[1]["ret"][1]["eps"]) == {"0021", "61a9", "0001"}

        remaining, second = protocol.decode(remaining)
        path = f"{local_protocol_frames.agt}/me/ep/61a9/m/BAT"
        assert second[1]["_schg"][path]["chg"] == {"ts": 1796268028869}

        remaining, third = protocol.decode(remaining)
        assert third == first
        assert remaining == push[:20], "没收全的后续帧应原样留给下次"

    @pytest.mark.parametrize("missing", [1, 8, 200], ids=["Tail", "Trailer", "Body"])
    def test_partial_compressed_packet_waits_for_more(
        self, protocol: LifeSmartProtocol, local_protocol_frames, missing: int
    ):
        """压缩帧没有收全时抛 EOFError，由调用方继续读取。"""
        table = local_protocol_frames.get_config_response
        compressed = (
            b"ZZ00\x00\x00" + len(table).to_bytes(4, "big") + gzip.compress(table)
        )

        with pytest.raises(EOFError):
            protocol.decode(compressed[:-missing])

    @pytest.mark.parametrize("fix_length", [False, True], ids=["Length", "Field"])
    def test_complete_compressed_packet_with_truncated_content(
        self, protocol: LifeSmartProtocol, local_protocol_frames, fix_length: bool
    ):
        """压缩帧已收全但内层残缺：抛 CorruptFrameError 并交出后续数据，不让调用方等待。

        内层由真实帧去掉末尾 5 字节得到：一种保留原长度，一种把长度改成自洽。
        """
        inner = local_protocol_frames.get_config_response[:-5]
        if fix_length:
            inner = inner[:6] + (len(inner) - 10).to_bytes(4, "big") + inner[10:]
        compressed = (
            b"ZZ00\x00\x00" + len(inner).to_bytes(4, "big") + gzip.compress(inner)
        )

        push = local_protocol_frames.schg_push
        for following in (b"", push, push[:20]):
            with pytest.raises(CorruptFrameError, match="压缩帧内容残缺") as exc_info:
                protocol.decode(compressed + following)
            assert exc_info.value.remaining == following

    @pytest.mark.parametrize(
        "frame", ["login_response", "get_config_response", "schg_push"]
    )
    def test_complete_packet_with_truncated_content(
        self, protocol: LifeSmartProtocol, local_protocol_frames, frame: str, caplog
    ):
        """长度已收全但内层残缺：抛 CorruptFrameError 并交出后续数据，不当作半包。

        残缺帧由真实帧去掉末尾 5 字节并把长度改成自洽得到，没有抓到过实例。
        """
        packet = getattr(local_protocol_frames, frame)[:-5]
        packet = packet[:6] + (len(packet) - 10).to_bytes(4, "big") + packet[10:]
        push = local_protocol_frames.schg_push

        for following in (b"", push, push[:20]):
            with pytest.raises(CorruptFrameError, match="帧内容残缺") as exc_info:
                protocol.decode(packet + following)
            assert exc_info.value.remaining == following
        assert not [
            record for record in caplog.records if record.levelname != "DEBUG"
        ], "解码层不记警告，由读取方每帧记一次"

        with pytest.raises(EOFError):
            protocol.decode(packet[:-1])

    def test_every_partial_real_packet_waits_for_more(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """真实帧在任何位置断开都是没收全，不能当作损坏。

        压缩级别 0 用存储块，内层帧头原样出现在压缩流里，也不能当成下一帧。
        """
        table = local_protocol_frames.r4_device_table
        compressed, stored = (
            b"ZZ00\x00\x00"
            + len(table).to_bytes(4, "big")
            + gzip.compress(table, compresslevel=level)
            for level in (9, 0)
        )
        assert table in stored
        assert protocol.decode(stored) == protocol.decode(table)
        for packet in (local_protocol_frames.schg_push, table, compressed, stored):
            for size in range(len(packet)):
                with pytest.raises(EOFError):
                    protocol.decode(packet[:size])

    def test_truncated_compressed_packet_ends_at_next_header(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """压缩帧在任何位置被截短、后面接着别的帧：立即丢弃它，不等压缩流结束。"""
        table = local_protocol_frames.get_config_response
        packet = b"ZZ00\x00\x00" + len(table).to_bytes(4, "big") + gzip.compress(table)
        for following in (local_protocol_frames.schg_push, packet):
            for size in range(1, len(packet)):
                with pytest.raises(CorruptFrameError) as exc_info:
                    protocol.decode(packet[:size] + following)
                assert exc_info.value.remaining == following, size

    @pytest.mark.parametrize("kind", ["deflate", "checksum", "header"])
    def test_resumes_at_next_header_when_end_is_unknown(
        self, protocol: LifeSmartProtocol, local_protocol_frames, kind: str
    ):
        """压缩流损坏或包头不认识时没有可靠的帧尾：从下一个帧头继续。"""
        table = local_protocol_frames.get_config_response
        packet = bytearray(
            b"ZZ00\x00\x00" + len(table).to_bytes(4, "big") + gzip.compress(table)
        )
        if kind == "deflate":
            packet[20] = 0xFF  # gzip 头之后的第一个字节：保留的块类型
        elif kind == "checksum":
            packet[-8] ^= 0xFF
        else:
            packet = packet[1:]
        push = local_protocol_frames.schg_push

        for following in (b"", push, push[:20], push[:3]):
            with pytest.raises(CorruptFrameError) as exc_info:
                protocol.decode(bytes(packet) + following)
            assert exc_info.value.remaining == following

    def test_partial_packet_handling(self, protocol: LifeSmartProtocol):
        """测试部分数据包的处理。"""
        test_message = [{"test": "partial_packet"}]
        encoded_packet = protocol.encode(test_message)

        # 只提供部分数据
        partial_data = encoded_packet[:8]  # 只有头部

        with pytest.raises(EOFError):
            protocol.decode(partial_data)

    @pytest.mark.parametrize(
        "packet_size",
        [1, 10, 100, 1000, 5000],
        ids=["Tiny", "Small", "Medium", "Large", "ExtraLarge"],
    )
    def test_various_packet_sizes(self, protocol: LifeSmartProtocol, packet_size: int):
        """测试不同大小数据包的处理。"""
        # 生成指定大小的测试数据
        test_data = [
            {"item": i, "payload": "X" * (packet_size // 10)}
            for i in range(packet_size // 100 + 1)
        ]

        encoded_packet = protocol.encode(test_data)
        remaining_data, decoded_data = protocol.decode(encoded_packet)

        assert not remaining_data, f"大小为{packet_size}的包解码后不应有剩余数据"
        assert decoded_data == test_data, f"大小为{packet_size}的包数据应该一致"


# ==================== 协议错误处理测试类 ====================


class TestProtocolErrorHandling:
    """测试协议对各种错误情况的处理能力。"""

    @pytest.mark.parametrize(
        "corrupted_data, expected_error",
        [
            (b"GL0", EOFError),  # 不完整的头部
            (b"GL00\x00\x00", EOFError),  # 头部完整但缺少长度信息
            (b"ZZ00\x00\x00", EOFError),  # 压缩包头部不完整
            (b"GL00\xff\xff\xff\xff", EOFError),  # 声明的长度过大
        ],
        ids=[
            "IncompleteHeader",
            "MissingLength",
            "IncompleteCompressed",
            "InvalidLength",
        ],
    )
    def test_corrupted_packet_handling(
        self, protocol: LifeSmartProtocol, corrupted_data: bytes, expected_error
    ):
        """测试损坏数据包的错误处理。"""
        with pytest.raises(expected_error):
            protocol.decode(corrupted_data)

    @pytest.mark.parametrize(
        "invalid_data",
        [
            b"INVALID_HEADER\x00\x00\x00\x10" + b"some_data",
            b"ZZ00\x00\x00\x00\x10" + b"not_gzipped_data",
            b"GL00\x00\x00\x00\x04" + b"\xff\xff\xff\xff",
        ],
        ids=["InvalidHeader", "BadCompression", "InvalidPayload"],
    )
    def test_invalid_data_handling(
        self, protocol: LifeSmartProtocol, invalid_data: bytes
    ):
        """测试无效数据的错误处理。"""
        with pytest.raises((ValueError, EOFError)):
            protocol.decode(invalid_data)

    def test_integer_overflow_handling(self, protocol: LifeSmartProtocol):
        """测试整数溢出的处理。"""
        # 测试正溢出
        with pytest.raises(ValueError, match="超出 32-bit 范围"):
            protocol._pack_value(4294967296)  # 2^32

        # 测试负溢出
        with pytest.raises(ValueError, match="超出 32-bit 范围"):
            protocol._pack_value(-2147483649)  # -(2^31 + 1)

    def test_unsupported_type_handling(self, protocol: LifeSmartProtocol, caplog):
        """测试不支持类型的处理。"""

        class UnsupportedType:
            pass

        # 应该记录警告但不崩溃
        test_message = [{"unsupported": UnsupportedType()}]
        encoded_packet = protocol.encode(test_message)

        assert "不支持的打包类型" in caplog.text, "应该记录不支持类型的警告"
        assert encoded_packet is not None, "即使有不支持的类型，编码也应该继续"

    def test_incomplete_string_data(self, protocol: LifeSmartProtocol):
        """测试字符串数据不完整的情况。"""
        # 模拟声明长度为10但实际数据不足的字符串
        incomplete_string_data = b"\x0a"  # 声明长度为10的varint

        with pytest.raises(EOFError, match="字符串数据不足"):
            protocol._parse_value(BytesIO(incomplete_string_data), 0x11)  # 字符串类型码

    def test_incomplete_float_data(self, protocol: LifeSmartProtocol):
        """测试浮点数数据不完整的情况。"""
        # 模拟Float数据不完整（需要8字节但只有4字节）
        incomplete_float_data = b"\x01\x11\x22\x33"

        with pytest.raises(EOFError, match="Float 数据不完整"):
            protocol._parse_value(BytesIO(incomplete_float_data), 0x05)  # 浮点数类型码

    def test_incomplete_timestamp_data(self, protocol: LifeSmartProtocol):
        """测试时间戳数据不完整的情况。"""
        # 模拟时间戳数据不完整：0x81 最高位为 1，表示 varint 还有后续字节
        incomplete_timestamp_data = b"\x81"

        with pytest.raises(EOFError):
            protocol._parse_value(
                BytesIO(incomplete_timestamp_data), 0x06
            )  # 时间戳类型码


# ==================== 数据包工厂测试类 ====================


class TestPacketFactoryConstruction:
    """测试数据包工厂的指令构建功能。"""

    def test_factory_initialization(self):
        """测试工厂的初始化。"""
        factory = LifeSmartPacketFactory(node_agt="test_agt", node="test_node")

        assert factory.node_agt == "test_agt", "节点AGT应该正确设置"
        assert factory.node == "test_node", "节点名称应该正确设置"

    @pytest.mark.parametrize(
        "method_name, args, expected_structure",
        [
            ("build_epset_packet", ("dev1", "L1", 0x81, 1), {"action": "EpSet"}),
            (
                "build_multi_epset_packet",
                ("dev1", [{"idx": "L1", "val": 1}]),
                {"action": "EpsSet"},
            ),
            ("build_get_config_packet", ("config_key",), {"action": "GetConfig"}),
            ("build_change_icon_packet", ("dev1", "icon1"), {"action": "ChangeIcon"}),
            (
                "build_add_scene_packet",
                ("scene1", "cmdlist"),
                {"action": "AddScene"},
            ),
            (
                "build_delete_scene_packet",
                ("scene1",),
                {"action": "DeleteScene"},
            ),
            (
                "build_ir_control_packet",
                ("ir_dev", {"keys": "power"}),
                {"action": "IrControl"},
            ),
            (
                "build_set_scene_packet",
                ("scene123",),
                {"action": "SetScene"},
            ),
            ("build_send_code_packet", ("ir_dev", [1, 2, 3]), {"action": "SendCode"}),
            (
                "build_ir_raw_control_packet",
                ("ir_dev", '{"data": "raw"}'),
                {"action": "IrRawControl"},
            ),
            (
                "build_set_eeprom_packet",
                ("dev1", "key1", "val1"),
                {"action": "SetEEPROM"},
            ),
            (
                "build_add_timer_packet",
                ("dev1", "0 8 * * *", "L1=ON"),
                {"action": "AddTimer"},
            ),
        ],
        ids=[
            "EpSet",
            "MultiEpSet",
            "GetConfig",
            "ChangeIcon",
            "AddScene",
            "DeleteScene",
            "IrControl",
            "SetScene",
            "SendCode",
            "IrRawControl",
            "SetEEPROM",
            "AddTimer",
        ],
    )
    def test_packet_factory_methods(
        self,
        packet_factory: LifeSmartPacketFactory,
        protocol: LifeSmartProtocol,
        method_name: str,
        args: tuple,
        expected_structure: dict,
    ):
        """测试数据包工厂的各种构建方法。"""
        method = getattr(packet_factory, method_name)
        packet = method(*args)

        # 验证包可以被正确解码
        _, decoded_data = protocol.decode(packet)

        assert isinstance(decoded_data, list), "解码结果应该是列表"
        assert len(decoded_data) == 2, "应该包含两个元素"
        assert isinstance(decoded_data[0], dict), "第一个元素应该是字典"
        assert isinstance(decoded_data[1], dict), "第二个元素应该是字典"

        # 验证基本结构
        assert "args" in decoded_data[1], "第二个元素应该包含args"

        # 验证特定字段（如果存在）
        for key, expected_value in expected_structure.items():
            if key in decoded_data[1]:
                assert (
                    decoded_data[1][key] == expected_value
                ), f"{method_name}的{key}字段应该正确"

    def test_multi_epset_packet_structure(
        self, packet_factory: LifeSmartPacketFactory, protocol: LifeSmartProtocol
    ):
        """测试多端点设置包的特殊结构。"""
        io_list = [
            {"idx": "RGBW", "val": 12345},
            {"idx": "DYN", "val": 0},
            {"idx": "TEMP", "val": 250},
        ]

        packet = packet_factory.build_multi_epset_packet("test_device", io_list)
        _, decoded_data = protocol.decode(packet)

        args = decoded_data[1]["args"]
        assert "val" in args, "args中应该包含val字段"

        val_list = args["val"]
        assert isinstance(val_list, list), "val应该是列表类型"
        assert len(val_list) == 3, "应该包含3个元素"

        # 验证结构转换（idx -> key）
        for i, expected_item in enumerate(io_list):
            actual_item = val_list[i]
            assert (
                actual_item["key"] == expected_item["idx"]
            ), f"第{i + 1}个元素的key应该正确"
            assert (
                actual_item["val"] == expected_item["val"]
            ), f"第{i + 1}个元素的val应该正确"

    def test_ir_control_packet_special_fields(
        self, packet_factory: LifeSmartPacketFactory, protocol: LifeSmartProtocol
    ):
        """测试红外控制包的特殊字段。"""
        ir_options = {"keys": "power", "delay": 300}
        packet = packet_factory.build_ir_control_packet("ir_device", ir_options)
        _, decoded_data = protocol.decode(packet)

        args = decoded_data[1]["args"]
        assert "id" in args, "应该包含id字段"
        assert args["id"] == "AI_IR_ir_device", "id应该按规则生成"
        assert args["opt"] == ir_options, "选项应该正确传递"

    def test_set_scene_packet_special_fields(
        self, packet_factory: LifeSmartPacketFactory, protocol: LifeSmartProtocol
    ):
        """测试场景运行包的特殊字段。"""
        scene_name = "scene123"
        packet = packet_factory.build_set_scene_packet(scene_name)
        _, decoded_data = protocol.decode(packet)

        args = decoded_data[1]["args"]
        assert "id" in args, "应该包含id字段"
        assert args["id"] == scene_name, "id应该等于场景名称"

        # 验证使用RunA动作
        assert decoded_data[1]["act"] == "RunA", "应该使用RunA动作"
        assert decoded_data[1]["node"].endswith("/ai"), "节点路径应该以/ai结尾"

    def test_raw_ir_control_packet_structure(
        self, packet_factory: LifeSmartPacketFactory, protocol: LifeSmartProtocol
    ):
        """测试红外原始控制包的结构。"""
        raw_data = '{"frequency": 38000, "data": [100, 200]}'
        packet = packet_factory.build_ir_raw_control_packet("ir_dev", raw_data)
        _, decoded_data = protocol.decode(packet)

        args = decoded_data[1]["args"]
        expected_fields = ["data", "devid", "key", "cmd"]

        for field in expected_fields:
            assert field in args, f"应该包含{field}字段"

        assert args["devid"] == "ir_dev", "devid字段应该正确"
        assert args["key"] == "193", "key字段应该正确"


# ==================== 协议性能和边界测试类 ====================


class TestProtocolPerformanceAndLimits:
    """测试协议的性能和边界条件。"""

    def test_large_dataset_handling(self, protocol: LifeSmartProtocol):
        """测试大数据集的处理性能。"""
        # 创建一个大型数据集
        large_dataset = []
        for i in range(1000):
            device_data = {
                f"device_{i}": {
                    "id": f"dev_{i:04d}",
                    "type": f"type_{i % 10}",
                    "channels": [f"ch_{j}" for j in range(i % 5 + 1)],
                    "data": "X" * (i % 100 + 1),
                    "metadata": {
                        "version": f"1.{i % 10}.{i % 100}",
                        "properties": [f"prop_{k}" for k in range(i % 3 + 1)],
                    },
                }
            }
            large_dataset.append(device_data)

        # 编码和解码应该在合理时间内完成
        encoded_packet = protocol.encode(large_dataset)
        assert len(encoded_packet) > 0, "大数据集应该能够编码"

        _, decoded_dataset = protocol.decode(encoded_packet)
        assert decoded_dataset == large_dataset, "大数据集解码应该正确"

    def test_deep_nesting_handling(self, protocol: LifeSmartProtocol):
        """测试深度嵌套结构的处理。"""
        # 创建深度嵌套的数据结构
        deep_nested = {"level_0": {}}
        current_level = deep_nested["level_0"]

        for i in range(1, 50):  # 50层深度
            current_level[f"level_{i}"] = {}
            current_level = current_level[f"level_{i}"]

        current_level["final_data"] = "reached_bottom"

        test_message = [deep_nested]
        encoded_packet = protocol.encode(test_message)
        _, decoded_message = protocol.decode(encoded_packet)

        assert decoded_message == test_message, "深度嵌套结构应该正确处理"

    def test_concurrent_encoding_decoding(self, protocol: LifeSmartProtocol):
        """测试并发编码解码的数据一致性。"""
        import threading
        import time

        results = []
        errors = []

        def encode_decode_worker(worker_id: int):
            try:
                test_data = [
                    {
                        "worker_id": worker_id,
                        "timestamp": int(time.time()),
                        "data": PROTOCOL_TEST_VALUES["worker_data_prefix"].format(
                            worker_id=worker_id
                        ),
                    }
                ]

                for _ in range(10):  # 每个worker执行10次
                    encoded = protocol.encode(test_data)
                    _, decoded = protocol.decode(encoded)

                    if decoded != test_data:
                        errors.append(f"Worker {worker_id}: 数据不一致")
                    else:
                        results.append(worker_id)
            except Exception as e:
                errors.append(f"Worker {worker_id}: {str(e)}")

        # 启动多个并发worker
        threads = []
        for i in range(5):
            thread = threading.Thread(target=encode_decode_worker, args=(i,))
            threads.append(thread)
            thread.start()

        # 等待所有线程完成
        for thread in threads:
            thread.join()

        assert len(errors) == 0, f"并发处理不应该产生错误: {errors}"
        assert len(results) == 50, "所有worker操作都应该成功"  # 5个worker × 10次操作

    @pytest.mark.parametrize(
        "string_length",
        [0, 1, 255, 256, 1023, 1024, 4095, 4096, 65535],
        ids=[
            "Empty",
            "Single",
            "Small255",
            "Medium256",
            "Medium1K",
            "Large1K",
            "Large4K",
            "ExtraLarge4K",
            "Max64K",
        ],
    )
    def test_string_length_boundaries(
        self, protocol: LifeSmartProtocol, string_length: int
    ):
        """测试不同长度字符串的边界条件。"""
        test_string = "A" * string_length
        test_message = [{"test_string": test_string, "length": string_length}]

        encoded_packet = protocol.encode(test_message)
        _, decoded_message = protocol.decode(encoded_packet)

        assert (
            decoded_message == test_message
        ), f"长度为{string_length}的字符串应该正确处理"

    def test_memory_usage_patterns(self, protocol: LifeSmartProtocol):
        """测试内存使用模式和垃圾回收。"""
        import gc

        # 创建大量临时对象
        for i in range(100):
            temp_data = [{"iteration": i, "data": [j for j in range(i % 50)]}]
            encoded = protocol.encode(temp_data)
            _, decoded = protocol.decode(encoded)

            # 验证数据正确性
            assert decoded == temp_data, f"迭代{i}的数据应该正确"

        # 强制垃圾回收
        gc.collect()

        # 验证协议对象仍然正常工作
        final_test = [{"final_test": True, "status": "ok"}]
        encoded_final = protocol.encode(final_test)
        _, decoded_final = protocol.decode(encoded_final)

        assert decoded_final == final_test, "垃圾回收后协议应该仍然正常工作"


# ==================== 真实帧解码测试类 ====================


class TestLocalProtocolRealFrames:
    """用已脱敏的真实网关帧验证解码结果（期望值即本解码器对这些帧的输出）。"""

    def test_decode_get_config_response(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """get-config 回包整帧解码：0x06 时间值为毫秒级 int，其余结构保持解码器现有形状。"""
        agt = local_protocol_frames.agt
        remaining, decoded = protocol.decode(local_protocol_frames.get_config_response)

        assert remaining == b"", "整帧应被完整消费"
        assert decoded[0] == {"sn": 10, "dict": 0}
        ret = decoded[1]["ret"]
        assert list(ret) == [1]
        node = ret[1]
        assert node["eps_i"] == {1: "0021", 2: "0001", 3: "61a9"}
        assert node["_m"] == {"id": f"{agt}/me/ep"}

        eps = node["eps"]
        assert set(eps) == {"0021", "61a9", "0001"}
        assert [eps[d]["name"] for d in ("0021", "61a9", "0001")] == [
            "0021",
            "家门",
            "IR",
        ]
        assert [eps[d]["cls"] for d in ("0021", "61a9", "0001")] == [
            "V_IND_S",
            "SL_LK_YL_V1",
            "SL_P_IR_V2",
        ]
        for devid in ("0021", "61a9", "0001"):
            assert eps[devid]["_chd"]["m"]["ioSpec"]["P"] == {1: 0, 2: "io", "slv": 1}

        # 0x06 时间值。旧读法（先读 1 字节 index）对同一帧给出的值：
        # 61a9 heart 14033315946、P1.valts 14012820782、HISLK.valts 14032871515
        assert eps["0021"]["_chd"]["s"]["heart"] == 1677653605716
        assert eps["61a9"]["_chd"]["s"]["heart"] == 1796264441148
        assert eps["0001"]["_chd"]["s"]["heart"] == 1796264091563

        io = eps["61a9"]["_chd"]["m"]["_chd"]
        assert io["HISLK"]["valts"] == 1796207553971
        assert io["HISLK"]["valtag"] == 1796207553
        assert io["HISLK"]["ts"] == 1796207553971
        assert io["EVTLO"]["valts"] == 1796207575599
        assert io["EVTLO"]["valtag"] == 1796207553
        assert io["EVTLO"]["ts"] == 1796207575599
        assert io["P1"]["valts"] == 1793641060113
        assert io["P1"]["ts"] == 1794484803470
        assert io["P2"]["valts"] == 1685966263067
        assert io["P2"]["ts"] == 1794484803470
        assert io["BAT"]["val"] == 45
        assert io["BAT"]["valts"] == 1795333242887
        assert io["BAT"]["ts"] == 1796264441148
        assert io["ALM"]["valts"] == 0
        assert io["ALM"]["ts"] == 0

    def test_decode_login_response(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """登录回包整帧解码。"""
        agt = local_protocol_frames.agt
        remaining, decoded = protocol.decode(local_protocol_frames.login_response)

        assert remaining == b""
        assert decoded == [
            {"_sel": 1, "sn": 1, "dict": 0},
            {
                "ret": {
                    1: "10001",
                    2: "0" * 32,
                    3: {"rgn": "", "nick": "admin"},
                    4: {
                        "base": {1: agt, 2: 0},
                        "agt": {1: f"{agt}/me", 2: 0},
                    },
                }
            },
        ]

    def test_decode_schg_push(self, protocol: LifeSmartProtocol, local_protocol_frames):
        """_schg 推送整帧解码，其中的 0x06 时间值为 int。"""
        agt = local_protocol_frames.agt
        remaining, decoded = protocol.decode(local_protocol_frames.schg_push)

        assert remaining == b""
        assert decoded == [
            {"from": "mga", "to": "*", "noti": "datachg"},
            {
                "label": "|||",
                "_schg": {
                    f"{agt}/me/ep/61a9/s": {
                        "del": {},
                        "chg": {"lastRSSI": 127, "heart": 1796268028869},
                    },
                    f"{agt}/me/ep/61a9/m/BAT": {
                        "del": {},
                        "chg": {"ts": 1796268028869},
                    },
                },
                "_sadd": {},
                "_sdel": {},
            },
        ]

    def test_decode_single_field_response(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """单字段回包整帧解码。"""
        remaining, decoded = protocol.decode(
            local_protocol_frames.single_field_response
        )

        assert remaining == b""
        assert decoded == [
            {"sn": 10, "dict": 0},
            {"ret": {1: {"valts": 1793641060113}}},
        ]

    def test_time_values_are_plausible_dates(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """时间值是毫秒时间戳，换算后与抓包当天（2026-12-03）相符。"""

        def date(value: int) -> str:
            return datetime.fromtimestamp(value / 1000, timezone.utc).strftime(
                "%Y-%m-%d %H:%M"
            )

        agt = local_protocol_frames.agt
        _, table = protocol.decode(local_protocol_frames.get_config_response)
        eps = table[1]["ret"][1]["eps"]
        _, push = protocol.decode(local_protocol_frames.schg_push)
        schg = push[1]["_schg"]

        assert date(eps["61a9"]["_chd"]["s"]["heart"]) == "2026-12-03 02:20"
        assert date(eps["0001"]["_chd"]["s"]["heart"]) == "2026-12-03 02:14"
        assert (
            date(schg[f"{agt}/me/ep/61a9/s"]["chg"]["heart"])
            == date(schg[f"{agt}/me/ep/61a9/m/BAT"]["chg"]["ts"])
            == "2026-12-03 03:20"
        )
        # HISLK 的 valtag 是同一时刻的秒数，与毫秒 ts 互相印证
        hislk = eps["61a9"]["_chd"]["m"]["_chd"]["HISLK"]
        assert hislk["ts"] // 1000 == hislk["valtag"]


# ==================== 大颜色值测试类 ====================

# 规格 PDF v2.32 第 83 页 3.2 动态颜色（DYN）定义中的值，期望字节按 ZigZag varint
# 手工换算：0x06 + varint(val * 2)
_LARGE_COLOR_BYTES = [
    pytest.param(0x8218CC80, "0680b2c6a110", id="青草"),
    pytest.param(0x9718CC80, "0680b2c6f112", id="蓝粉知己"),
    pytest.param(0xA918CC80, "0680b2c69115", id="炫红"),
]


class TestLargeColorValues:
    """大于 0x7FFFFFFF 的颜色与动态效果。

    读方向的依据是参考仓库的实机日志值；写方向没有样本，沿用读方向的写法是推断。
    """

    def test_reported_value_matches_spec_effect(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """实机上报值解出规格 p83 的“蓝粉知己”。"""
        stream = BytesIO(local_protocol_frames.large_color_value)
        value = protocol._parse_value(stream, stream.read(1)[0])

        assert value == 0x9718CC80
        assert not stream.read(), "应恰好读完整个值"

    def test_command_writes_same_bytes_as_reported(
        self, protocol: LifeSmartProtocol, local_protocol_frames
    ):
        """下发“蓝粉知己”时，val 的字节与网关上报的相同。"""
        agt = local_protocol_frames.agt
        factory = LifeSmartPacketFactory(f"{agt}/me", agt)
        val_field = b"\x13\x29" + local_protocol_frames.large_color_value

        single = factory.build_epset_packet("407c", "DYN", 0xFF, 0x9718CC80)
        multi = factory.build_multi_epset_packet(
            "407c",
            [
                {"idx": "RGBW", "type": 0xFF, "val": 0x01020304},
                {"idx": "DYN", "type": 0xFF, "val": 0x9718CC80},
            ],
        )

        assert single.count(val_field) == 1
        assert multi.count(val_field) == 1
        _, decoded = protocol.decode(single)
        assert decoded[1]["args"] == {
            "val": 0x9718CC80,
            "valtag": "m",
            "devid": "407c",
            "key": "DYN",
            "type": 0xFF,
        }

    @pytest.mark.parametrize(("value", "expected_hex"), _LARGE_COLOR_BYTES)
    def test_spec_effect_bytes(
        self, protocol: LifeSmartProtocol, value: int, expected_hex: str
    ):
        """规格 p83 的动态颜色按 0x06 正数写出。"""
        assert protocol._pack_value(value).hex() == expected_hex

    @pytest.mark.parametrize(
        ("value", "expected_hex"),
        [
            (0, "0400"),
            (1, "0402"),
            (-1, "0401"),
            (0x04810130, "04e0848848"),  # 规格 p83 量子灯“马戏团”
            (0x7FFFFFFF, "04feffffff0f"),
            (-0x80000000, "04ffffffff0f"),
            (0x80000000, "068080808010"),  # 白色通道为 128、其余为 0
            (0xFFFFFFFF, "06feffffff1f"),
        ],
    )
    def test_integer_type_boundary(
        self, protocol: LifeSmartProtocol, value: int, expected_hex: str
    ):
        """有符号 32 位以内仍用 0x04，字节不变；超出后才用 0x06。"""
        assert protocol._pack_value(value).hex() == expected_hex


# ==================== 出站字节金样测试类 ====================

# 以下金样由改动 KEY_MAPPING 之前的工厂生成（node_agt=f"{AGT}/me"，node=AGT），
# 键名修正只改写法、不改字节，逐包比对锁定出站字节。
_OUTBOUND_GOLDEN = [
    pytest.param(
        "build_epset_packet",
        ("61a9", "P1", 129, 1),
        (
            "474c303000000000005b0311045f73656c040213030313020414031304120513"
            "290402137911016d1316110436316139132f11025031134e048202130a111c4c"
            "534147545f544553545f504c414345484f4c4445522f6d652f65701309110672"
            "6653657441"
        ),
        id="build_epset_packet",
    ),
    pytest.param(
        "build_multi_epset_packet",
        (
            "0021",
            [
                {"idx": "L1", "type": 129, "val": 1},
                {"idx": "L2", "type": 128, "val": 0},
            ],
        ),
        (
            "474c30300000000000760311045f73656c040213030313020414031304120313"
            "29120204001203134e04820213290402132f11024c3104021203134e04800213"
            "290400132f11024c32137911016d1316110430303231130a111c4c534147545f"
            "544553545f504c414345484f4c4445522f6d652f657013091106726653657441"
        ),
        id="build_multi_epset_packet",
    ),
    pytest.param(
        "build_change_icon_packet",
        ("0021", "icon_test"),
        (
            "474c303000000000004e0311045f73656c040213030313020414031304120113"
            "59110969636f6e5f74657374130a11244c534147545f544553545f504c414345"
            "484f4c4445522f6d652f6d652f65702f303032311309135c"
        ),
        id="build_change_icon_packet",
    ),
    pytest.param(
        "build_add_scene_packet",
        ("scene_test", "cmdlist_test"),
        (
            "474c303000000000008b0311045f73656c040213030313020414031304120411"
            "07636d646c697374110c636d646c6973745f7465737411015f11077472696767"
            "657213101301130d110a7363656e655f74657374130a11354c534147545f5445"
            "53545f504c414345484f4c4445522f6d654c534147545f544553545f504c4143"
            "45484f4c4445522f6d652f61691309110441646441"
        ),
        id="build_add_scene_packet",
    ),
    pytest.param(
        "build_delete_scene_packet",
        ("scene_test",),
        (
            "474c303000000000006f0311045f73656c040213030313020414031304120211"
            "07636d646c6973741301130d110a7363656e655f74657374130a11354c534147"
            "545f544553545f504c414345484f4c4445522f6d654c534147545f544553545f"
            "504c414345484f4c4445522f6d652f61691309110444656c41"
        ),
        id="build_delete_scene_packet",
    ),
    pytest.param(
        "build_ir_control_packet",
        ("0001", {"keys": "power", "delay": 300}),
        (
            "474c30300000000000690311045f73656c040213030313020414031304120211"
            "036f7074120211046b6579731105706f776572110564656c617904d804130d11"
            "0a41495f49525f30303031130a111c4c534147545f544553545f504c41434548"
            "4f4c4445522f6d652f61691309110452756e41"
        ),
        id="build_ir_control_packet",
    ),
    pytest.param(
        "build_set_scene_packet",
        ("scene_test",),
        (
            "474c303000000000004b0311045f73656c040213030313020414031304120113"
            "0d110a7363656e655f74657374130a111c4c534147545f544553545f504c4143"
            "45484f4c4445522f6d652f61691309110452756e41"
        ),
        id="build_set_scene_packet",
    ),
    pytest.param(
        "build_send_code_packet",
        ("0001", [1, 2, 3]),
        (
            "474c30300000000000840311045f73656c040213030313020414031304120511"
            "076374726c636d64110873656e64636f6465137911016d1103636d6411046374"
            "726c13161104303030311105706172616d1202134e0402110464617461110543"
            "2a010203130a111c4c534147545f544553545f504c414345484f4c4445522f6d"
            "652f6570130911066570436d6441"
        ),
        id="build_send_code_packet",
    ),
    pytest.param(
        "build_ir_raw_control_packet",
        ("0001", '{"key": "power", "cnt": 1}'),
        (
            "474c30300000000000700311045f73656c040213030313020414031304120411"
            "04646174611202132f1105706f7765721103636e740402131611043030303113"
            "2f11033139331103636d640400130a111c4c534147545f544553545f504c4143"
            "45484f4c4445522f6d652f657013091109726653657456617241"
        ),
        id="build_ir_raw_control_packet",
    ),
    pytest.param(
        "build_set_eeprom_packet",
        ("61a9", "P1", 1),
        (
            "474c30300000000000610311045f73656c040213030313020414031304120513"
            "4e04fe03137911016d1316110436316139132f1102503113290402130a111c4c"
            "534147545f544553545f504c414345484f4c4445522f6d652f65701309110c72"
            "66536574454550726f6d41"
        ),
        id="build_set_eeprom_packet",
    ),
    pytest.param(
        "build_add_timer_packet",
        ("61a9", "8 * *", "P1"),
        (
            "474c30300000000000ae0311045f73656c040213030313020414031304120211"
            "07636d646c697374113a534348444546287b70617573653d66616c73653b7d2c"
            "27302038202a202a202a272c5345542c696f2c272f65702f36316139272c7b50"
            "317d293b130d110f7379735f7363685f363161395f434c130a11354c53414754"
            "5f544553545f504c414345484f4c4445522f6d654c534147545f544553545f50"
            "4c414345484f4c4445522f6d652f61691309110453657441"
        ),
        id="build_add_timer_packet",
    ),
    pytest.param(
        "build_login_packet",
        ("test_uid", "test_pwd"),
        (
            "474c30300000000000b50311045f73656c04021102736e040213030303130412"
            "061103636964112436443536383939422d383244412d343033442d383239312d"
            "3530423537454530354442411104637665721108312e302e3438703111037569"
            "641108746573745f75696411046e69636b110561646d696e1105636e616d6511"
            "094c696665536d61727411037077641108746573745f707764130a111941334d"
            "414141426141456b42527a51304d7a63304f412f6163130911054c6f67696e"
        ),
        id="build_login_packet",
    ),
    pytest.param(
        "build_login_as_camera_packet",
        ("test_uid", "test_pwd"),
        (
            "474c30300000000001200311045f73656c04021102736e040213030303130412"
            "061103636964112441393033303646392d424133422d343838412d393532452d"
            "32464646373932443835353311037569641108746573745f7569641103707764"
            "1108746573745f70776411047663686e040411086c73695f6175746812051104"
            "6c73696411166170707461626c653a2030783031313365393530383011066c73"
            "69645f7411164139494141454a444d7a51774d444a474d7a497951671102746b"
            "1120613538326364306232656131646635616438653137363734323164313135"
            "6233110361696404a29c01131504ac84c80f110663616d657261111b41394941"
            "41454a444d7a51774d444a474d7a497951673a30303031130a11066d73762f61"
            "63130911054c6f67696e"
        ),
        id="build_login_as_camera_packet",
    ),
    pytest.param(
        "build_login_by_token_packet",
        ("test_token",),
        (
            "474c303000000000007e0311045f73656c04021102736e040213030303130412"
            "051104637665721108312e302e323870341103756964110474657374135a1116"
            "41334d414141426141456b42527a51304d7a63304f4111037077641104746573"
            "741105746f6b656e110a746573745f746f6b656e130a11066d73762f73741309"
            "11064c6f67696e41"
        ),
        id="build_login_by_token_packet",
    ),
]

_GET_CONFIG_GOLDEN = (
    "474c30300000000000a302130303130204140313041203130e12011362121213"
    "5a03137203132a03130e120311016d040211017303136a040213590313270313"
    "380311015f11036570731106505f466c697003110570747a6d72031353031326"
    "0311076465765479706503132e03136c0311047266696303131003137103130c"
    "1201130d03136a0402130a111c4c534147545f544553545f504c414345484f4c"
    "4445522f6d652f65701309135b"
)


class TestOutboundPacketBytes:
    """锁定工厂构建的出站包字节。"""

    def test_get_config_matches_real_request_frame(self, local_protocol_frames):
        """get-config 请求与真实网关接受过的请求帧逐字节相同。"""
        agt = local_protocol_frames.agt
        packet = LifeSmartPacketFactory("", agt).build_get_config_packet(agt)

        assert packet == local_protocol_frames.get_config_request

    def test_get_config_matches_golden(self, local_protocol_frames):
        """get-config 请求与金样逐字节相同。"""
        agt = local_protocol_frames.agt
        factory = LifeSmartPacketFactory(f"{agt}/me", agt)

        assert factory.build_get_config_packet(agt) == bytes.fromhex(_GET_CONFIG_GOLDEN)

    @pytest.mark.parametrize(("method_name", "args", "golden_hex"), _OUTBOUND_GOLDEN)
    def test_factory_packet_matches_golden(
        self, local_protocol_frames, method_name: str, args: tuple, golden_hex: str
    ):
        """各工厂方法（含登录类 3 个包）的出站字节与金样逐字节相同。"""
        agt = local_protocol_frames.agt
        factory = LifeSmartPacketFactory(f"{agt}/me", agt)

        packet = getattr(factory, method_name)(*args)

        assert packet == bytes.fromhex(golden_hex)


class TestKeyMapping:
    """KEY_MAPPING 的不变量与键名编码。"""

    def test_key_mapping_values_unique(self):
        """名称互不相同，REVERSE_KEY_MAPPING 不依赖书写顺序。"""
        mapping = LifeSmartProtocol.KEY_MAPPING

        assert len(set(mapping.values())) == len(mapping)
        assert LifeSmartProtocol.REVERSE_KEY_MAPPING == {
            name: key for key, name in mapping.items()
        }

    def test_key_mapping_entries(self):
        """修正后的条目。"""
        mapping = LifeSmartProtocol.KEY_MAPPING

        assert mapping[2] == "sn"
        assert mapping[12] == "_m"
        assert mapping[13] == "id"
        assert mapping[14] == "_chd"
        assert mapping[121] == "valtag"
        assert mapping[122] == "valts"
        assert 7 not in mapping
        assert 106 not in mapping

    def test_key_names_pack_to_enum_ids(self, protocol: LifeSmartProtocol):
        """键名按 KEY_MAPPING 编成 0x13 + id；未登记的 106 以数字 enum 写出。"""
        assert protocol._pack_value("_chd", True) == b"\x13\x0e"
        assert protocol._pack_value("enum:106") == b"\x13\x6a"
        assert protocol._pack_value("id", True) == b"\x13\x0d"
        assert protocol._pack_value("_m", True) == b"\x13\x0c"
        assert protocol._pack_value("sn", True) == b"\x13\x02"
