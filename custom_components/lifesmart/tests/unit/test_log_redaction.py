"""日志自动脱敏测试：凭据不进日志，实际发出的请求仍带原始凭据。

全部凭据都是虚构值。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import queue
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from homeassistant.components.system_log import LogErrorHandler
from homeassistant.util.logging import HomeAssistantQueueHandler
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core import log_redaction
from custom_components.lifesmart.core.client.local_tcp_client import LifeSmartTCPClient
from custom_components.lifesmart.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart.core.client.protocol import LifeSmartProtocol
from custom_components.lifesmart.core.concurrency_manager import ConcurrencyManager
from custom_components.lifesmart.core.const import DOMAIN
from custom_components.lifesmart.core.exceptions import LifeSmartAPIError
from custom_components.lifesmart.core.hub import LifeSmartStateManager
from custom_components.lifesmart.core.log_redaction import (
    REDACTED,
    VENDOR_DEFAULT_PASSWORD,
    get_logger,
    redact_text,
    redact_value,
)

PACKAGE_LOGGER = "custom_components.lifesmart"

PASSWORD = "FAKE-Pa55,w0rd"
USERTOKEN = "FAKE-usertoken-0001"
NEW_USERTOKEN = "FAKE-usertoken-0002"
APPTOKEN = "FAKE-apptoken-0003"
STEP1_TOKEN = "FAKE-steptoken-0004"
USERID = "FAKE-user-0005"
APPKEY = "FAKE-appkey-0006"
SECRETS = (PASSWORD, USERTOKEN, NEW_USERTOKEN, APPTOKEN, STEP1_TOKEN)

CREDENTIAL_KEYS = (
    "usertoken",
    "apptoken",
    "token",
    "sign",
    "password",
    "userpassword",
    "pwd",
    "userpwd",
    "userpwdRaw",
)
# 对排障有用、必须原样写出的键；后半部分是仅“包含”或“以…结尾”于凭据名的键
PLAIN_KEYS = (
    "userid",
    "uid",
    "username",
    "email",
    "phone",
    "deviceid",
    "uuid",
    "lsid",
    "me",
    "agt",
    "serial",
    "mac",
    "ip",
    "defPwd",
    "passwordN",
    "passwordAdminN",
    "appkey",
    "user_token",
    "x-token",
    "passwd",
    "signature",
    "密码",
    "令牌",
    "签名",
)


def _assert_clean(text: str, *extra: str) -> None:
    """断言文本不含任何测试凭据。"""
    leaked = [secret for secret in (*SECRETS, *extra) if secret in text]
    assert not leaked, f"日志泄露凭据: {leaked}\n{text}"


@pytest.fixture
def client(hass):
    """带虚构凭据的真实云端客户端。"""
    return LifeSmartOpenAPIClient(
        hass, "cn2", APPKEY, APPTOKEN, USERTOKEN, USERID, PASSWORD
    )


@pytest.fixture
def debug_log(caplog):
    """打开集成的 debug 日志。"""
    caplog.set_level(logging.DEBUG, logger=PACKAGE_LOGGER)
    caplog.clear()
    return caplog


def _capture_posts(client, *responses):
    """只替换最底层的 HTTP 发送，返回记录请求的 mock。"""
    return patch.object(
        client,
        "_post_async",
        new=AsyncMock(side_effect=[json.dumps(item) for item in responses]),
    )


# ==================== 真实客户端方法 ====================


async def test_login_logs_are_redacted_and_requests_unchanged(client, debug_log):
    """登录两步的请求与响应都脱敏，发出的请求与解析结果不变。"""
    step1 = {
        "code": "success",
        "userid": USERID,
        "token": STEP1_TOKEN,
        "rgn": "cn2",
    }
    step2 = {
        "code": "success",
        "userid": USERID,
        "usertoken": NEW_USERTOKEN,
        "rgn": "cn2",
        "expiredtime": 9999999999,
    }
    with _capture_posts(client, step1, step2) as post:
        result = await client.login_async()

    bodies = [json.loads(call.args[1]) for call in post.await_args_list]
    assert bodies == [
        {"uid": USERID, "pwd": PASSWORD, "appkey": APPKEY},
        {
            "userid": USERID,
            "token": STEP1_TOKEN,
            "appkey": APPKEY,
            "rgn": "cn2",
        },
    ]
    assert result == step2
    assert client._usertoken == NEW_USERTOKEN

    _assert_clean(debug_log.text)
    for prefix in (
        "登录请求 (步骤1)",
        "登录响应 (步骤1)",
        "认证请求 (步骤2)",
        "认证响应 (步骤2)",
    ):
        assert prefix in debug_log.text
    # 排障信息保留
    assert f"'uid': '{USERID}'" in debug_log.text
    assert f"'userid': '{USERID}'" in debug_log.text
    assert APPKEY in debug_log.text
    assert "'expiredtime': 9999999999" in debug_log.text


async def test_refresh_logs_are_redacted_and_request_unchanged(client, debug_log):
    """刷新令牌的签名串、签名、请求与响应都脱敏。"""
    response = {"code": 0, "usertoken": NEW_USERTOKEN, "expiredtime": 9999999999}
    with _capture_posts(client, response) as post:
        assert await client.async_refresh_token() == response

    body = json.loads(post.await_args.args[1])
    expected_sign = client._get_signature(
        f"appkey={APPKEY}&time={body['time']}&userid={USERID}"
        f"&apptoken={APPTOKEN}&usertoken={USERTOKEN}"
    )
    assert body["sign"] == expected_sign
    assert body["userid"] == USERID
    assert client._usertoken == NEW_USERTOKEN

    _assert_clean(debug_log.text, expected_sign)
    assert f"生成刷新令牌签名 (sign): {REDACTED}" in debug_log.text
    assert f"appkey={APPKEY}&time={body['time']}" in debug_log.text


async def test_generic_api_logs_are_redacted_and_request_unchanged(client, debug_log):
    """通用请求的签名串与请求体脱敏，设备参数保留。"""
    response = {"code": 0, "message": [{"me": "dev1", "devtype": "SL_OL"}]}
    with _capture_posts(client, response) as post:
        await client.get_epget_async("agt1", "dev1")

    body = json.loads(post.await_args.args[1])
    system = body["system"]
    expected_sign = client._get_signature(
        f"method:EpGet,agt:agt1,me:dev1,time:{system['time']},userid:{USERID},"
        f"usertoken:{USERTOKEN},appkey:{APPKEY},apptoken:{APPTOKEN}"
    )
    assert system["sign"] == expected_sign
    assert system["userid"] == USERID
    assert body["params"] == {"agt": "agt1", "me": "dev1"}

    _assert_clean(debug_log.text, expected_sign)
    assert "method:EpGet,agt:agt1,me:dev1" in debug_log.text
    assert "{'me': 'dev1', 'devtype': 'SL_OL'}" in debug_log.text


async def test_generic_api_error_message_is_redacted(client, debug_log):
    """f-string 拼入的服务器原始消息也脱敏。"""
    response = {"code": 1, "message": {"usertoken": USERTOKEN, "detail": "keep-me"}}
    with _capture_posts(client, response):
        with pytest.raises(LifeSmartAPIError):
            await client._async_call_api("EpGet")

    assert "API 调用 'EpGet' 失败" in debug_log.text
    assert "keep-me" in debug_log.text
    _assert_clean(debug_log.text)


class _FakeWebSocket:
    """记录发送内容并返回固定认证响应的 WebSocket。"""

    def __init__(self, response: dict) -> None:
        self.sent: list[str] = []
        self._response = SimpleNamespace(
            type=aiohttp.WSMsgType.TEXT, data=json.dumps(response)
        )

    async def send_str(self, payload: str) -> None:
        self.sent.append(payload)

    async def receive(self, timeout=None):
        return self._response


async def test_websocket_auth_logs_are_redacted_and_payload_unchanged(
    hass, client, debug_log
):
    """WebSocket 认证载荷（JSON 字符串）与响应脱敏，发出的载荷不变。"""
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={})
    entry.add_to_hass(hass)
    manager = LifeSmartStateManager(
        hass=hass,
        config_entry=entry,
        client=client,
        ws_url="wss://example.invalid/ws",
        refresh_callback=AsyncMock(),
        push_callback=AsyncMock(),
        concurrency_manager=ConcurrencyManager(),
    )
    manager._ws = _FakeWebSocket(
        {"code": 0, "message": "success", "usertoken": USERTOKEN}
    )

    await manager._perform_auth()

    (payload,) = manager._ws.sent
    system = json.loads(payload)["system"]
    expected_sign = client._get_signature(
        f"method:WbAuth,time:{system['time']},userid:{USERID},"
        f"usertoken:{USERTOKEN},appkey:{APPKEY},apptoken:{APPTOKEN}"
    )
    assert system["sign"] == expected_sign
    assert system["userid"] == USERID

    _assert_clean(debug_log.text, expected_sign)
    assert '"method": "WbAuth"' in debug_log.text
    assert "收到 WebSocket 认证响应" in debug_log.text


async def test_local_login_does_not_log_password(debug_log):
    """本地 8888 登录：密码只出现在发出的数据包里。"""
    reader = MagicMock()
    reader.read = AsyncMock(
        return_value=LifeSmartProtocol().encode([{"_sel": 1}, {"ret": [0]}])
    )
    writer = MagicMock()
    writer.drain = AsyncMock()
    writer.wait_closed = AsyncMock()
    client = LifeSmartTCPClient("192.0.2.1", 8888, "admin", PASSWORD)
    with patch.object(
        asyncio, "open_connection", AsyncMock(return_value=(reader, writer))
    ):
        assert await client.check_login()

    assert PASSWORD.encode() in writer.write.call_args.args[0]
    assert "Sending login packet to 192.0.2.1:8888" in debug_log.text
    _assert_clean(debug_log.text)


# ==================== 与 Home Assistant 日志链路配合 ====================


def _raise_with_secret() -> None:
    try:
        raise KeyError(str({"pwd": PASSWORD}))
    except KeyError as err:
        raise RuntimeError(f"usertoken:{USERTOKEN},step:2") from err


async def test_queue_handler_and_system_log_receive_redacted_record(hass, debug_log):
    """HA 的日志队列与 system_log 拿到脱敏后的消息与回溯，来源定位不受影响。"""
    records: queue.SimpleQueue = queue.SimpleQueue()
    queue_handler = HomeAssistantQueueHandler(records)
    system_log = LogErrorHandler(hass, 50, False, re.compile(r"(homeassistant/.*)"))
    logger = get_logger(f"{PACKAGE_LOGGER}.redaction_probe")
    logger.addHandler(queue_handler)
    logger.addHandler(system_log)
    try:
        try:
            _raise_with_secret()
        except RuntimeError as err:
            logger.exception("失败 %s: %s", {"token": STEP1_TOKEN}, err)
    finally:
        logger.removeHandler(queue_handler)
        logger.removeHandler(system_log)

    queued = records.get_nowait().getMessage()
    assert "Traceback" in queued
    assert "step:2" in queued
    _assert_clean(queued)

    (entry,) = system_log.records.to_list()
    assert entry["message"] == [
        f"失败 {{'token': '{REDACTED}'}}: usertoken:{REDACTED},step:2"
    ]
    assert "RuntimeError" in entry["exception"]
    assert entry["source"][0].endswith("test_log_redaction.py")
    _assert_clean(str(entry))
    _assert_clean(debug_log.text)


# ==================== 过滤器语义 ====================


@pytest.fixture
def probe(debug_log):
    """返回探针 logger 与取最后一条消息的函数。"""
    return (
        get_logger(f"{PACKAGE_LOGGER}.redaction_probe"),
        lambda: debug_log.records[-1].getMessage(),
    )


def test_structured_args_are_redacted_on_a_copy(probe):
    """嵌套结构递归脱敏，调用方对象原样保留；单 dict 参数同样处理。"""
    logger, last = probe
    body = {
        "pwd": PASSWORD,
        "code": 0,
        "nested": [{"usertoken": USERTOKEN}, ("x", {"SIGN": "abc123"})],
        "empty": {"usertoken": "", "token": None},
    }
    snapshot = copy.deepcopy(body)
    nested = body["nested"]

    logger.debug("请求 -> %s", body)

    assert last() == "请求 -> " + str(
        {
            "pwd": REDACTED,
            "code": 0,
            "nested": [{"usertoken": REDACTED}, ("x", {"SIGN": REDACTED})],
            "empty": {"usertoken": "", "token": None},
        }
    )
    assert body == snapshot
    assert body["nested"] is nested

    logger.debug("%(pwd)s/%(code)s", body)
    assert last() == f"{REDACTED}/0"
    logger.debug(body)
    _assert_clean(last())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # JSON：普通、截断、嵌套转义、值为对象
        (
            json.dumps({"pwd": 'FAKE"q\\', "id": 1}),
            json.dumps({"pwd": REDACTED, "id": 1}),
        ),
        ('{"id": 1, "usertoken": "FAKE-tru', f'{{"id": 1, "usertoken": "{REDACTED}'),
        (
            json.dumps({"args": json.dumps({"pwd": 'FAKE"q', "k": 2}), "id": 1}),
            json.dumps({"args": json.dumps({"pwd": REDACTED, "k": 2}), "id": 1}),
        ),
        ('{"token": {"v": "}FAKE"}, "id": 1}', f'{{"token": {REDACTED}, "id": 1}}'),
        # 签名原始串
        (
            "method:X,usertoken:FAKE1,appkey:K,apptoken:FAKE2",
            f"method:X,usertoken:{REDACTED},appkey:K,apptoken:{REDACTED}",
        ),
        ("a=1&apptoken=FAKE&b=2", f"a=1&apptoken={REDACTED}&b=2"),
        # 自由文本；无引号密码可含空格与逗号
        ("password: FAKE one, two", f"password: {REDACTED}"),
        ("usertoken -> FAKE", f"usertoken -> {REDACTED}"),
        # 原生 bytes / bytearray 字面量含 ,5: 或 = 时不得提前截断
        (
            "{'command_data': b'),5:7391', 'code': 0}",
            f"{{'command_data': b'{REDACTED}', 'code': 0}}",
        ),
        (
            'pin: B"a=1,5:7391", code: 0',
            f'pin: B"{REDACTED}", code: 0',
        ),
        (
            "command_data=b'a=1,5:7391'&code=0",
            f"command_data=b'{REDACTED}'&code=0",
        ),
        (
            "{'command_data': bytearray(b'),5:7391'), 'code': 0}",
            f"{{'command_data': {REDACTED}, 'code': 0}}",
        ),
        (
            "pin=bytearray(b'a=1,5:7391')&code=0",
            f"pin={REDACTED}&code=0",
        ),
        (
            '{"command_data": bytearray(b"a=1,5:7391"), "code": 0}',
            f'{{"command_data": {REDACTED}, "code": 0}}',
        ),
        (
            "command_data: bytearray(b'),5:7391",
            f"command_data: {REDACTED}",
        ),
    ],
)
def test_text_forms_are_redacted(text, expected):
    """JSON 字符串、签名原始串与自由文本；重复脱敏结果不变。"""
    assert redact_text(text) == expected
    assert redact_text(expected) == expected


@pytest.mark.parametrize(
    "text",
    [
        "签名原始串: method:EpGet,time:1,appkey:K",
        "令牌过期时间已设置为: 2030-01-01 00:00:00",
        "获取令牌刷新锁: token_refresh_1",
        "url='https://api.example.invalid/app/auth.refreshtoken', status=401",
        "{'auth_method': 'password', 'device_id': 'd1', 'design': 1}",
        "{'usertoken': None, 'token': '', 'code': 0}",
    ],
)
def test_non_credential_text_is_unchanged(text):
    """非凭据内容与空凭据原样保留。"""
    assert redact_text(text) == text


def _text_forms(key: str, value: str) -> tuple[str, ...]:
    """同一键值对在日志文本中的几种写法。"""
    data = {key: value, "code": 0}
    return (
        str(data),
        json.dumps(data, ensure_ascii=False),
        json.dumps({"args": json.dumps(data, ensure_ascii=False)}, ensure_ascii=False),
        f"code:0,{key}:{value},step:1",
        f"code=0&{key}={value}&step=1",
        f"{key}: {value}",
    )


@pytest.mark.parametrize("key", CREDENTIAL_KEYS)
def test_credential_keys_are_redacted(key):
    """凭据键忽略大小写，结构化与文本形态都脱敏。"""
    for name in (key, key.upper()):
        assert redact_value({name: "FAKE-1"}) == {name: REDACTED}
        assert [redact_text(text) for text in _text_forms(name, "FAKE-1")] == [
            *_text_forms(name, REDACTED)
        ]


@pytest.mark.parametrize("key", PLAIN_KEYS)
def test_other_keys_are_unchanged(key):
    """不在凭据列表中的键原样写出，结构化数据返回原对象。"""
    data = {key: "FAKE-1"}
    assert redact_value(data) is data
    for text in _text_forms(key, "FAKE-1"):
        assert redact_text(text) == text


@pytest.mark.parametrize("key", CREDENTIAL_KEYS)
def test_vendor_default_password_is_kept(key):
    """值恰为厂商缺省密码时保留；只是包含或大小写不同时仍脱敏。"""
    data = {key: VENDOR_DEFAULT_PASSWORD}
    assert redact_value(data) is data
    for text in _text_forms(key, VENDOR_DEFAULT_PASSWORD):
        assert redact_text(text) == text

    for value in ("admin1", "xadmin", "Admin"):
        assert redact_value({key: value}) == {key: REDACTED}
        assert [redact_text(text) for text in _text_forms(key, value)] == [
            *_text_forms(key, REDACTED)
        ]


def test_device_search_response_is_unchanged(probe):
    """形如云平台服务接口 PDF 第 80 页 EpSearchIDev 返回的设备信息原样写出。"""
    logger, last = probe
    response = {
        "id": 974,
        "code": 0,
        "message": [
            {
                "uuid": "00000000-fake-0000-0000-000000000001",
                "devid": "00000000-fake-0000-0000-000000000001",
                "devType": "iControl:iCamera2",
                "name": "iCamera2",
                "host": "192.0.2.222",
                "port": 443,
                "ttl": 0,
                "auth": "Basic",
                "defUser": "administrator",
                "defPwd": "FAKE-default",
                "exinfo": '<?xml version="1.0" encoding="UTF-8" ?>'
                '<DeviceInfo version="1.0"><deviceName>iCamera2FAKE</deviceName>'
                "<deviceID>00000000-fake-0000-0000-000000000001</deviceID>"
                "<serialNumber>FAKE00000001</serialNumber>"
                "<macAddress>00:00:5e:00:53:01</macAddress></DeviceInfo>",
                "dhcp": True,
            }
        ],
    }

    logger.debug("响应 <- %s", response)
    assert last() == f"响应 <- {response}"
    payload = json.dumps(response)
    logger.debug("响应 <- %s", payload)
    assert last() == f"响应 <- {payload}"


def test_disabled_level_does_no_redaction_work(debug_log):
    """级别未开启时脱敏代码不运行，参数也不被格式化。"""
    logger = get_logger(f"{PACKAGE_LOGGER}.redaction_probe")
    arg = MagicMock()
    arg.__str__.return_value = "x"
    debug_log.set_level(logging.INFO, logger=logger.name)
    with (
        patch.object(log_redaction, "redact_value") as value,
        patch.object(log_redaction, "redact_text") as text,
    ):
        logger.debug("值 %s", arg)
    value.assert_not_called()
    text.assert_not_called()
    arg.__str__.assert_not_called()


def test_redaction_failure_drops_original_and_does_not_raise(probe, debug_log):
    """脱敏出错时丢弃原文与回溯，业务代码不受影响。"""
    logger, last = probe
    with patch.object(log_redaction, "redact_text", side_effect=ValueError(PASSWORD)):
        try:
            raise RuntimeError(PASSWORD)
        except RuntimeError:
            logger.exception("登录 %s", {"pwd": PASSWORD})

    assert last() == "日志脱敏失败，原文已省略: ValueError"
    assert debug_log.records[-1].exc_info is None
    _assert_clean(debug_log.text)
