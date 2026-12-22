"""集成日志的统一入口：写出前自动脱敏。

生产模块一律用 ``_LOGGER = get_logger(__name__)`` 取得 logger，不直接使用 logging；
``tests/unit/test_repo_invariants.py`` 静态检查这一点。

脱敏由挂在每个 logger 上的 Filter 完成。父 logger 的 Filter 不作用于子 logger 传播
上来的记录，所以必须逐个 logger 挂载。Filter 只在级别已开启、记录已生成后运行，
级别未开启时没有额外开销。

处理分两步，都不修改调用方传入的对象：

1. 结构化参数（dict、list、tuple）按键名递归替换，在副本上进行；
2. 参数代入后的整条消息、异常回溯与调用栈按文本扫描“键 + 分隔符 + 值”，覆盖 JSON
   字符串（含截断与嵌套转义）、签名原始串（key:value 或 key=value）与 f-string。

判断依据是键名或“密码/令牌/签名”标签。写日志时，敏感值必须写成“键名 + 冒号或等号 + 值”，
例如 ``_LOGGER.debug("usertoken: %s", value)``。以下写法识别不了，值会原样写出：

- 旁边没有任何名字的裸值；
- 键值对元组列表，如 ``[("usertoken", value)]``；
- 标签与分隔符之间还夹着其他字的中文写法，如 ``令牌已更新为: 值``；
- 键名与值之间没有分隔符，如 ``usertoken 值``。

不要用 ``getChild`` 建子 logger：子 logger 没有挂 Filter，写出的内容不会脱敏。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

# 与 homeassistant.components.diagnostics 的占位符一致
REDACTED = "**REDACTED**"

# 凭据：键名含其一
_CREDENTIAL_PARTS = ("password", "passwd", "pwd")
# 凭据：键名以其一结尾，如 usertoken、apptoken、user_token
_CREDENTIAL_SUFFIXES = ("token", "tokens", "_sign", "-sign", "_signature", "-signature")
# 凭据：键名或中文标签等于其一；sign 由凭据算出
_CREDENTIAL_NAMES = frozenset({"sign", "signature", "密码", "令牌", "签名"})

# 身份与网络标识：与 diagnostics.TO_REDACT 的非凭据项一致；uid 是登录请求中的 userid
_IDENTITY_NAMES = frozenset(
    {
        "userid",
        "uid",
        "username",
        "email",
        "phone",
        "deviceid",
        "serial",
        "mac",
        "ip",
    }
)

# 键名（或中文标签）、可选的收尾引号与括号、分隔符。量词用占有型，避免长文本回溯
_KEY_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]-)"
    r"(?P<key>[A-Za-z0-9_]++(?:-[A-Za-z0-9_]++)*+)|(?P<label>密码|令牌|签名))"
    r"[\\\"')\]]*+\s*+(?:->|<-|=>|[:=：])\s*+"
)
_OPEN_QUOTE_RE = re.compile(r"(\\*+)([\"'])")
_CLOSE_QUOTE_RES = {quote: re.compile(rf"(?<!\\)(\\*+){quote}") for quote in "\"'"}
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]")
_VALUE_FOLLOW_RE = re.compile(r"\s*+(?:[,}\])]|$)")
_BRACKET_OR_QUOTE_RE = re.compile(r"[\[{(]|[\]})]|(?<!\\)(\\*+)([\"'])")
_NULL_RE = re.compile(r"(?:None|null)(?=\s*+(?:[,}\])]|$))")
_IDENTITY_VALUE_RE = re.compile(r"[^\s,&;}\])\"'\\]*+")
# 无引号凭据的终点：换行，或下一个“,键:” / “&键=”
_NEXT_KEY_RE = re.compile(
    r"[\r\n]|[,&;]\s*+[\\\"'(\[{]*+[A-Za-z0-9_.-]++[\\\"')\]]*+\s*+[:=]"
)


def _is_credential(key: str) -> bool:
    """键名（小写）是否属于凭据。"""
    return (
        key in _CREDENTIAL_NAMES
        or key.endswith(_CREDENTIAL_SUFFIXES)
        or any(part in key for part in _CREDENTIAL_PARTS)
    )


def _is_sensitive_key(key: Any) -> bool:
    """结构化数据的键是否需要替换其值。"""
    if isinstance(key, bytes):
        key = key.decode("utf-8", "replace")
    if not isinstance(key, str):
        return False
    key = key.lower()
    return key in _IDENTITY_NAMES or _is_credential(key)


def _quoted_end(text: str, begin: int, quote: str, depth: int) -> int:
    """返回引号内值的终点；找不到收尾引号（如被截断）时为文本末尾。

    depth 是开头引号前的反斜杠数：JSON 每多嵌套一层，引号前的反斜杠数按 2n+1 增加。
    """
    for match in _CLOSE_QUOTE_RES[quote].finditer(text, begin):
        run = len(match[1])
        if run == depth:
            if _ASCII_WORD_RE.match(text, match.end()):
                continue
        elif run > depth and (run - depth) % (2 * (depth + 1)):
            continue  # 值内部被转义的引号
        elif not _VALUE_FOLLOW_RE.match(text, match.end()):
            continue  # 无法确定是否收尾，按值的一部分处理
        return match.end() - 1 - min(run, depth)
    return len(text)


def _bracketed_end(text: str, begin: int) -> int:
    """返回括号值（对象、数组、元组）的终点；不配对时为文本末尾。"""
    level, pos = 0, begin
    while match := _BRACKET_OR_QUOTE_RE.search(text, pos):
        pos = match.end()
        if match[2]:
            depth = len(match[1])
            pos = _quoted_end(text, pos, match[2], depth) + depth + 1
        elif match[0] in "[{(":
            level += 1
        else:
            level -= 1
            if level == 0:
                return pos
    return len(text)


def _value_span(text: str, pos: int, credential: bool) -> tuple[int, int]:
    """返回从 pos 开始的值的起止位置；空值与 None/null 返回空区间。

    无引号的凭据没有可靠的结束标记，宁可多遮：直到下一个键或行尾。
    """
    if _NULL_RE.match(text, pos):
        return pos, pos
    if match := _OPEN_QUOTE_RE.match(text, pos):
        return match.end(), _quoted_end(text, match.end(), match[2], len(match[1]))
    end = pos
    if text.startswith(("{", "[", "("), pos):
        end = _bracketed_end(text, pos)
        if _VALUE_FOLLOW_RE.match(text, end):
            return pos, end
    if not credential:
        return pos, _IDENTITY_VALUE_RE.match(text, end).end()
    match = _NEXT_KEY_RE.search(text, end)
    return pos, match.start() if match else len(text)


def redact_text(text: str) -> str:
    """把文本中敏感键的值替换为占位符；没有敏感键时原样返回。"""
    parts: list[str] = []
    copied = scan = 0
    while match := _KEY_RE.search(text, scan):
        scan = match.end()
        key = (match["key"] or match["label"]).lower()
        # 转义换行（字面 \n）紧贴键名时，n 会被并入键名
        if match.start() and text[match.start() - 1] == "\\" and key[0] in "nrt":
            names = (key, key[1:])
        else:
            names = (key,)
        credential = any(map(_is_credential, names))
        if not credential and _IDENTITY_NAMES.isdisjoint(names):
            continue
        start, end = _value_span(text, scan, credential)
        if text.startswith(REDACTED, start):
            scan = start + len(REDACTED)
        elif start < end:
            parts += (text[copied:start], REDACTED)
            copied = scan = end
    if not parts:
        return text
    return "".join((*parts, text[copied:]))


def redact_value(value: Any) -> Any:
    """返回脱敏后的值；有改动时返回副本，没有改动时返回原对象。

    其余类型原样返回，由 redact_text 在代入消息后按文本处理。
    """
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        items = [(key, item, _redact_item(key, item)) for key, item in value.items()]
        if all(new is old for _, old, new in items):
            return value
        return {key: new for key, _, new in items}
    if type(value) in (list, tuple):
        new_items = [redact_value(item) for item in value]
        if all(new is old for old, new in zip(value, new_items)):
            return value
        return type(value)(new_items)
    return value


def _redact_item(key: Any, item: Any) -> Any:
    """脱敏一个键值对的值；敏感键的空值保留，便于看出凭据缺失。"""
    if not _is_sensitive_key(key):
        return redact_value(item)
    if item is None or (isinstance(item, str) and not item):
        return item
    return REDACTED


class _RedactingFilter(logging.Filter):
    """在记录交给任何 handler 之前就地换成脱敏后的文本。"""

    _formatter = logging.Formatter()

    def filter(self, record: logging.LogRecord) -> bool:
        """脱敏一条记录；脱敏失败时丢弃原文，只留下错误类型，从不抛出异常。"""
        try:
            self._redact_record(record)
        except Exception as err:  # 任何失败都不得写出原文或中断业务
            record.msg = f"日志脱敏失败，原文已省略: {type(err).__name__}"
            record.args = None
            record.exc_info = record.exc_text = record.stack_info = None
        return True

    def _redact_record(self, record: logging.LogRecord) -> None:
        message = record.msg
        if not isinstance(message, str):
            message = str(redact_value(message))
        # 只有一个非空 dict 参数时，record.args 就是该 dict 本身
        if record.args:
            message = message % redact_value(record.args)
        message = redact_text(message)

        # 预先写好 exc_text，Formatter 与 system_log 会直接采用；exc_info 保留给
        # system_log 定位来源
        exc_text = record.exc_text
        if record.exc_info and not exc_text:
            exc_text = self._formatter.formatException(record.exc_info)
        if exc_text:
            exc_text = redact_text(exc_text)
        stack_info = record.stack_info
        if stack_info:
            stack_info = redact_text(stack_info)

        record.msg = message
        record.args = None
        record.exc_text = exc_text
        record.stack_info = stack_info


_REDACTING_FILTER = _RedactingFilter()


def get_logger(name: str) -> logging.Logger:
    """返回自动脱敏的 logger；生产模块取得 logger 的唯一入口。"""
    logger = logging.getLogger(name)
    logger.addFilter(_REDACTING_FILTER)
    return logger
