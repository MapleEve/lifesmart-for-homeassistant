"""LifeSmart 本地 TCP 客户端实现。由 @MapleEve 初始创建和维护

此模块包含 LifeSmartTCPClient 类，负责通过 TCP Socket 与 LifeSmart 中枢
进行通信。它使用 protocol.py 中的工具来构建和解析数据包，并实现了与云端客户端
对齐的异步控制接口。

8888 是厂商的非开放接口，没有官方文档；帧的形状以抓包为准：
- 应答的头带请求的 sn，推送的头是 from/to/noti，没有 sn；
- 登录回包给出 base（<网关标识>）与 agt（<网关标识>/me），设备记录的 agtid 是 all
  或 <网关标识>；
- 推送路径是 <网关标识>/me/ep/<设备>/m/<IO>，同一帧同时带 _schg、_sadd、_sdel；
  参考仓库 iKaew/hass-lifesmart-addon（01f6cf1）还记录了 hub/me/ep/… 的写法，hub 不是
  网关标识，指当前登录的网关；
- 命令被接受时是否一定有应答、应答多快，都没有样本，以下等待应答的做法是推断。
"""

import asyncio
import itertools
import re
from dataclasses import dataclass
from typing import Callable, Any

from homeassistant.exceptions import HomeAssistantError

from .protocol import CorruptFrameError, LifeSmartPacketFactory, LifeSmartProtocol
from ..client_base import LifeSmartClientBase
from ..const import DOMAIN, TCP_CONNECT_TIMEOUT, TCP_READ_TIMEOUT, TCP_DEFAULT_TIMEOUT
from ..data.conversion import normalize_device_names
from ..exceptions import LifeSmartAPIError, LifeSmartCredentialError
from ..log_redaction import get_logger
from ..platform.platform_detection import safe_get

_LOGGER = get_logger(__name__)

# _schg 推送路径: {agt}/me/ep/{devid}/m/{idx}
# 兼容旧格式（省略 me 段）: {agt}/ep/{devid}/m/{idx}
_SCHG_PATH_RE = re.compile(r"(?P<agt>.+)/ep/(?P<devid>[^/]+)/m/(?P<idx>[^/]+)")

# 推送路径里指代当前登录网关的相对写法，没有给出网关标识
_RELATIVE_GATEWAY = "hub"
# 命令的 agt 用这些写法时（已经过 gateway_id 统一）也指当前登录的网关
_LOCAL_TARGETS = frozenset({"", "all", _RELATIVE_GATEWAY})

# 变化里带这些字段才是取值变化；网关也会推送只带 ts 的心跳
_VALUE_KEYS = frozenset({"val", "type", "v"})

# 控制包头部的 sn 字段：enum 2 + 整数 10（protocol.py 对所有控制包都写 10）
_SN_FIELD = bytes.fromhex("13020414")
_HEADER_SEARCH_END = 40
_DEVICE_TABLE_SN = 10  # 取设备表请求的 sn
# 单字节 ZigZag 能表示的正整数到 63；1 是登录包、10 是取设备表请求在用的 sn
_COMMAND_SNS = range(11, 64)

_LOGIN, _LOADING, _LOADED = "login", "loading", "loaded"


@dataclass(frozen=True)
class _PendingCommand:
    """一条已发出的命令。

    answer 的结果是拒绝原因，没有拒绝时为 None；不再等待时为取消状态。
    """

    answer: asyncio.Future[str | None]
    ios: frozenset[tuple[str, str]]  # 命令写入的 IO：（设备号, IO）
    sent_at: float


def gateway_id(agt: str) -> str:
    """把网关标识统一成设备记录 agtid 的写法。

    登录回包的 agt 与推送路径是 ``<标识>/me``，agtid 与 base 是 ``<标识>``。
    """
    return agt.removesuffix("/me").rsplit("/", 1)[-1]


def _with_sn(packet: bytes, sn: int) -> bytes | None:
    """把控制包头部的 sn 换成给定值；包里没有可替换的 sn（压缩包）时返回 None。"""
    at = packet.find(_SN_FIELD, 0, _HEADER_SEARCH_END)
    if at < 0:
        return None
    value_at = at + len(_SN_FIELD) - 1
    return packet[:value_at] + bytes([sn << 1]) + packet[value_at + 1 :]


def _rejection(body: dict[str, Any]) -> str | None:
    """应答表示拒绝时返回原因，否则返回 None。

    网关拒绝命令时回 ``ret {1: False}`` 或 ``err``。
    """
    if (err := body.get("err")) is not None:
        return str(err)
    ret = body.get("ret")
    if ret is False or safe_get(ret, 1) is False:
        return f"ret={ret}"
    return None


def _login_error(body: dict[str, Any]) -> str | None:
    """登录回包表示被拒时返回原因，否则返回 None。"""
    error = _rejection(body)
    if error is None and body.get("ret") is None:
        return "未知登录错误"
    return error


class LifeSmartTCPClient(LifeSmartClientBase):
    """LifeSmart 本地客户端，负责与中枢进行 TCP 通信。"""

    IDLE_TIMEOUT = 65.0
    # 空闲时发出心跳后，这段时间内没有收到任何数据就判定断线
    HEARTBEAT_TIMEOUT = TCP_READ_TIMEOUT
    # 等待命令应答的时限；成功的命令是否一定有应答没有样本，超时只表示没有收到拒绝。
    # 这是同一条连接上连续没有应答时的合计时限，不是每条命令各等这么久
    COMMAND_TIMEOUT = 2.0

    def __init__(self, host, port, username, password, config_agt=None) -> None:
        self.host, self.port, self.username, self.password, self.config_agt = (
            host,
            port,
            username,
            password,
            config_agt,
        )
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self._proto = LifeSmartProtocol()
        self._factory: LifeSmartPacketFactory = LifeSmartPacketFactory("", "")
        self.disconnected = False
        self.device_ready = asyncio.Event()
        self.devices, self.node, self.node_agt = {}, "", ""
        self._connect_task = None

        # 当前连接所处阶段；没有连接时为 None
        self._stage: str | None = None
        # 首次加载有了结果（取到设备表，或失败并记下原因）
        self._load_settled = asyncio.Event()
        self._load_error: LifeSmartAPIError | None = None
        # 登录回包给出的本网关标识（base 与 agt 两种写法都统一后存入）
        self._own_gateways: set[str] = set()
        # 其他网关同步过来的设备：{网关标识: {设备号: 设备}}
        self._foreign_devices: dict[str, dict[str, dict[str, Any]]] = {}
        # 设备表里出现过的其他网关标识，每个只提示一次
        self._reported_gateways: set[str] = set()
        # 已提示过的、不认识的命令目标网关写法
        self._reported_targets: set[str] = set()
        # 主动请求的设备表还没有结果；这期间又要求取表时记下，有结果后再取一次
        self._table_requested = False
        self._table_outdated = False
        # 已发出的命令，按 sn 存；不再等待的也留着，迟到的拒绝仍能认出来
        self._commands: dict[int, _PendingCommand] = {}
        self._command_sns = itertools.cycle(_COMMAND_SNS)
        # 等满时限也没有应答的命令种类：True 是写 IO，False 是场景、红外等其他命令
        self._silent_kinds: set[bool] = set()
        # 上次及时收到命令应答以来，已经花在等待应答上的时间；并行的等待只算一份
        self._unanswered_wait = 0.0
        self._waiting_commands = 0
        self._wait_deadline = 0.0

    @property
    def is_connected(self) -> bool:
        """
        如果读写器都存在且写入器未关闭，则返回 True。
        """
        return (
            self.writer is not None
            and self.reader is not None
            and not self.writer.is_closing()
        )

    def disconnect(self):
        """断开与本地客户端的连接。"""
        _LOGGER.info("请求断开本地客户端连接。")
        self.disconnected = True
        # 只取消任务，让任务自己的 finally 块来处理关闭
        if self._connect_task and not self._connect_task.done():
            self._connect_task.cancel()

    async def check_login(self):
        """检查登录凭据是否有效。"""
        self.reader, self.writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=TCP_CONNECT_TIMEOUT
        )
        try:
            pkt = LifeSmartPacketFactory("", "").build_login_packet(
                self.username, self.password
            )
            _LOGGER.debug(
                "Sending login packet to %s:%s with username '%s'.",
                self.host,
                self.port,
                self.username,
            )
            self.writer.write(pkt)
            await self.writer.drain()
            response = b""
            answered = False
            while not answered and not self.disconnected:
                # 在读取操作上增加超时，防止无限期等待
                buf = await asyncio.wait_for(
                    self.reader.read(4096), timeout=TCP_READ_TIMEOUT
                )
                if not buf:
                    # 如果读取到空字节，说明对端关闭了连接
                    raise asyncio.TimeoutError(
                        "Connection closed by peer during login."
                    )
                response += buf
                while response and not answered:
                    try:
                        _, decoded = self._proto.decode(response)
                    except EOFError:
                        break  # 数据包尚不完整，继续读取
                    except CorruptFrameError as e:
                        response = self._drop_corrupt_frame(e)
                        continue
                    if decoded and (error := _login_error(decoded[1])) is not None:
                        _LOGGER.error("本地登录失败 -> %s", error)
                        raise asyncio.InvalidStateError(
                            "Login failed with error response."
                        )
                    answered = True  # 成功解码并验证
            return True
        finally:
            if self.writer:
                self.writer.close()
                try:
                    await self.writer.wait_closed()
                except (ConnectionResetError, BrokenPipeError):
                    # 这是一个预期的异常，如果连接已经被重置，可以忽略
                    pass
                except Exception:
                    # 忽略其他连接关闭异常，确保清理过程不会失败
                    pass

    async def get_all_device_async(self, timeout=TCP_DEFAULT_TIMEOUT):
        """获取所有设备数据，带超时控制"""
        try:
            await asyncio.wait_for(self.device_ready.wait(), timeout=timeout)
            return list(self.devices.values()) if self.devices else []
        except asyncio.TimeoutError:
            _LOGGER.error("等待本地设备就绪超时 (timeout=%ds)", timeout)
            return False

    def foreign_devices(self, gateway: str) -> dict[str, dict[str, Any]]:
        """本机设备表里属于指定网关的设备：{设备号: 设备}。"""
        return self._foreign_devices.get(gateway, {})

    async def async_connect(self, callback: None | Callable):
        """主连接循环，负责登录、获取设备和监听状态更新。

        回调收到的消息：
        - ``{"type": "io", "msg": …}``：一个 IO 的取值变化；
        - ``{"type": "refresh", "devices": […]}``：首次加载之后又取到设备表；
        - ``{"type": "disconnected"}``：已取到设备表的连接断开，接下来自动重连；
        - ``{"type": "login_rejected"}``：重连时登录被拒，不再重连；
        - ``{"reload": True}``：网关上有设备增删。
        """

        self._connect_task = asyncio.current_task()
        while not self.disconnected:
            self.reader, self.writer = None, None
            reason = "连接被网关关闭"
            try:
                _LOGGER.info("正在尝试建立本地连接到 %s:%s...", self.host, self.port)
                self.reader, self.writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=TCP_CONNECT_TIMEOUT,
                )
                _LOGGER.info("本地连接已建立。")
                self._stage = _LOGIN
                pkt = LifeSmartPacketFactory("", "").build_login_packet(
                    self.username, self.password
                )
                self.writer.write(pkt)
                await self.writer.drain()
                response = b""
                heartbeat_sent = False
                load_deadline = 0.0  # 进入 loading 阶段时设置
                while not self.disconnected:
                    # 为读取操作增加超时，防止无限期阻塞
                    timeout = self.IDLE_TIMEOUT
                    if self._stage == _LOADING:
                        # 推送会不断到达，加载阶段用总时限，不能被每次读取刷新
                        timeout = max(
                            0.0, load_deadline - asyncio.get_running_loop().time()
                        )
                    elif heartbeat_sent:
                        timeout = self.HEARTBEAT_TIMEOUT
                    try:
                        buf = await asyncio.wait_for(
                            self.reader.read(4096), timeout=timeout
                        )
                    except asyncio.TimeoutError:
                        if self._stage != _LOADED:
                            # 如果在 login 或 loading 阶段超时，说明确实有问题
                            _LOGGER.error(
                                "在 '%s' 阶段等待响应超时，将进行重连。", self._stage
                            )
                            reason = f"在 {self._stage} 阶段等待网关响应超时"
                            break
                        if heartbeat_sent:
                            # 网关断电或拔网线时没有断开报文，只能靠心跳没有回应发现
                            _LOGGER.warning(
                                "心跳发出 %s 秒内没有收到任何数据，判定连接已断开，"
                                "将进行重连。",
                                self.HEARTBEAT_TIMEOUT,
                            )
                            break
                        _LOGGER.debug("连接空闲超时，发送心跳包以维持连接...")
                        try:
                            # 取设备表是只读请求，网关一定会回包，用来判断连接是否还在
                            pkt = self._factory.build_get_config_packet(self.node)
                            self.writer.write(pkt)
                            await self.writer.drain()
                            heartbeat_sent = True
                            continue  # 发送心跳后，继续下一次 read 等待
                        except Exception as e:
                            _LOGGER.warning("发送心跳包失败，连接可能已断开: %s", e)
                            break  # 心跳失败，则重连

                    if not buf:
                        _LOGGER.warning(
                            "Socket 连接被对方关闭 (在 '%s' 阶段)，将进行重连。",
                            self._stage,
                        )
                        break
                    heartbeat_sent = False
                    response += buf
                    while response and not self.disconnected:
                        try:
                            response, decoded = self._proto.decode(response)
                            stage = self._stage
                            await self._process_frame(decoded, callback)
                            if stage == _LOGIN and self._stage == _LOADING:
                                load_deadline = (
                                    asyncio.get_running_loop().time()
                                    + self.IDLE_TIMEOUT
                                )
                        except EOFError:
                            _LOGGER.debug(
                                "捕获到 EOFError，数据包不完整，等待更多数据..."
                            )
                            break  # 跳出内层 while response 循环，去外层循环读取更多数据
                        except CorruptFrameError as e:
                            response = self._drop_corrupt_frame(e)
                            # 丢掉的可能是设备表回包，不再等它
                            await self._finish_table_request()
                        except OSError:
                            raise  # 连接已不可用，由外层重连
                        except Exception as e:
                            _LOGGER.error(
                                "处理数据时发生意外错误: %s", e, exc_info=True
                            )
                            response = b""  # 清空缓冲区以避免死循环
                            # 丢掉的数据里可能有设备表回包，不再等它
                            await self._finish_table_request()
                            break

            except (
                ConnectionResetError,
                asyncio.TimeoutError,
                ConnectionRefusedError,
                OSError,
            ) as e:
                _LOGGER.warning(
                    "本地连接失败: %s: %s，将稍后重试。", e.__class__.__name__, str(e)
                )
                reason = str(e) or type(e).__name__
            except asyncio.CancelledError:
                _LOGGER.info("本地连接任务已被取消。")
                self.disconnected = True
                break
            except Exception as e:
                _LOGGER.error("本地连接主循环发生未知异常: %s", e, exc_info=True)
                reason = str(e) or type(e).__name__
            finally:
                was_loaded = self._stage == _LOADED
                self._end_session()
                if self.writer:
                    try:
                        self.writer.close()
                        await self.writer.wait_closed()
                    except (ConnectionResetError, BrokenPipeError):
                        pass
                    except Exception as e:
                        _LOGGER.warning("关闭 writer 时发生未知错误: %s", e)
                    self.writer = None
                if not self.disconnected:
                    if not self.device_ready.is_set():
                        # 首次加载失败：把原因交给等待设备表的一方，由 HA 决定何时重试
                        self._load_error = LifeSmartAPIError(reason)
                        self._load_settled.set()
                    if was_loaded:
                        await self._notify(callback, {"type": "disconnected"})
                    await asyncio.sleep(5.0)

    @staticmethod
    def _drop_corrupt_frame(error: CorruptFrameError) -> bytes:
        """丢弃一个已收全但损坏的帧，返回其后还要处理的数据。"""
        _LOGGER.warning("网关发来的一帧内容损坏，已丢弃: %s", error)
        return error.remaining

    def _end_session(self) -> None:
        """连接结束：清掉只对这条连接有效的状态，未得到应答的命令按结果未知处理。"""
        self._stage = None
        self._table_requested = self._table_outdated = False
        self._silent_kinds.clear()
        self._reset_answer_wait()
        waiting = [c.answer for c in self._commands.values() if not c.answer.done()]
        if waiting:
            _LOGGER.warning("连接中断，%d 条命令没有得到应答，结果未知。", len(waiting))
        for answer in waiting:
            answer.cancel()
        self._commands.clear()

    @staticmethod
    async def _notify(callback: None | Callable, message: dict[str, Any]) -> None:
        if callback and callable(callback):
            await callback(message)

    async def _process_frame(self, decoded: Any, callback: None | Callable) -> None:
        """按所处阶段处理一帧。"""
        body = safe_get(decoded, 1)
        if not isinstance(body, dict):
            _LOGGER.debug("忽略没有内容的帧")
            return

        if self._stage == _LOGIN:
            await self._process_login(body, callback)
            return

        eps = safe_get(body, "ret", 1, "eps")
        if isinstance(eps, dict):
            await self._process_device_table(eps, callback)
        elif self._stage == _LOADING:
            # 登录后网关可能先发推送或不含设备表的回包，只有设备表回包才算
            # 加载完成（空表 {} 仍是有效回包）
            _LOGGER.debug("加载阶段跳过不含设备表的帧，继续等待")
            if body.get("_sadd") or body.get("_sdel"):
                # 接下来到的设备表可能是增删之前的内容，到了之后再取一次
                self._table_outdated = True
        elif "ret" in body or "err" in body:
            await self._process_response(safe_get(decoded, 0, "sn"), body)
        else:
            await self._process_push(body, callback)

    async def _process_login(
        self, body: dict[str, Any], callback: None | Callable
    ) -> None:
        """登录回包：成功后请求设备表；被拒时停止重连并上报。"""
        if "ret" not in body and "err" not in body:
            _LOGGER.debug("登录阶段跳过不是登录回包的帧，继续等待")
            return
        if (error := _login_error(body)) is not None:
            _LOGGER.error("本地登录失败 -> %s", error)
            self.disconnected = True
            self._load_error = LifeSmartCredentialError(error)
            self._load_settled.set()
            if self.device_ready.is_set():
                await self._notify(callback, {"type": "login_rejected"})
            return

        node_info = safe_get(body, "ret", 4)
        if not node_info:
            raise ConnectionError("登录响应缺少 node 信息")
        self.node = safe_get(node_info, "base", 1, default="")
        self.node_agt = safe_get(node_info, "agt", 1, default="")
        self._own_gateways = {
            gateway_id(value) for value in (self.node, self.node_agt) if value
        }
        _LOGGER.info("本地登录成功，Node: %s, Agt: %s", self.node, self.node_agt)
        self._factory.node = self.node
        self._factory.node_agt = self.node_agt
        self._stage = _LOADING
        self.writer.write(self._factory.build_get_config_packet(self.node))
        await self.writer.drain()

    async def _process_device_table(
        self, eps: dict[str, Any], callback: None | Callable
    ) -> None:
        """用设备表回包整表替换设备；首次加载之后再取到的设备表回调 refresh。

        心跳与主动请求的回包也走这里：两者的 sn 相同，分不出是哪一个的回包，
        内容都是网关当前的全量。
        """
        first_of_session = self._stage == _LOADING
        self._load_devices(eps)
        log = _LOGGER.info if first_of_session else _LOGGER.debug
        log("成功加载 %d 个本地设备。", len(self.devices))
        self._stage = _LOADED
        self._load_error = None
        reloaded = self.device_ready.is_set()
        self.device_ready.set()
        self._load_settled.set()
        if reloaded:
            await self._notify(
                callback, {"type": "refresh", "devices": list(self.devices.values())}
            )
        await self._finish_table_request()

    def _load_devices(self, eps: dict[str, Any]) -> None:
        """解析设备表，把其他网关同步过来的设备分出去，不当作本机设备。"""
        devices: dict[str, dict[str, Any]] = {}
        foreign: dict[str, dict[str, dict[str, Any]]] = {}
        for devid, dev in eps.items():
            cls_value = safe_get(dev, "cls", default="")
            devtype = (
                cls_value[:-3]
                if len(cls_value) >= 3 and cls_value[-3:-1] == "_V"
                else cls_value
            )
            dev = normalize_device_names(
                {**dev, "name": dev.get("name") or f"Unnamed {devtype}"}
            )
            dev_meta = {
                "me": devid,
                "devtype": devtype,
                "agt": self.node_agt,
                "data": safe_get(dev, "_chd", "m", "_chd", default={}),
            }
            dev_meta.update(dev)
            dev_meta.pop("_chd", None)
            owner = dev.get("agtid")
            # all 或本网关标识是本机设备；没有 agtid 时没有属于别人的依据，仍算本机
            if isinstance(owner, str) and owner not in ("", "all"):
                owner = gateway_id(owner)
                if not self._is_own(owner):
                    foreign.setdefault(owner, {})[devid] = dev_meta
                    continue
            devices[devid] = dev_meta
        self.devices = devices
        self._foreign_devices = foreign

        if unreported := sorted(foreign.keys() - self._reported_gateways):
            self._reported_gateways.update(unreported)
            _LOGGER.warning(
                "网关 %s 的设备表里有其他网关的设备，已忽略。要使用它们，请把下列网关"
                "单独添加为本地连接（已添加的不用处理）: %s",
                self.node_agt,
                ", ".join(f"{gw}（{len(foreign[gw])} 台）" for gw in unreported),
            )

    def _is_own(self, gateway: str) -> bool:
        """统一写法后的网关标识是否是当前连接的网关。"""
        return not self._own_gateways or gateway in self._own_gateways

    async def _process_push(
        self, body: dict[str, Any], callback: None | Callable
    ) -> None:
        """推送：同一帧里的取值变化与设备增删都要处理。"""
        changes = body.get("_schg")
        if isinstance(changes, dict) and changes:
            _LOGGER.debug("收到本地状态更新 (_schg) <- : %s", changes)
            for path, change in changes.items():
                await self._process_change(path, safe_get(change, "chg"), callback)

        # 增删内容的形状没有样本，不解析，只作为重新取设备表的信号
        added, removed = body.get("_sadd"), body.get("_sdel")
        if added or removed:
            _LOGGER.info(
                "检测到设备增删，将重新获取设备表。新增: %s，删除: %s", added, removed
            )
            await self._notify(callback, {"reload": True})

    async def _process_change(
        self, path: Any, change: Any, callback: None | Callable
    ) -> None:
        """一个 IO 的变化：写入缓存；取值有变化时回调。"""
        match = _SCHG_PATH_RE.fullmatch(path) if isinstance(path, str) else None
        if match is None or not isinstance(change, dict):
            return
        gateway = gateway_id(match["agt"])
        if gateway != _RELATIVE_GATEWAY and not self._is_own(gateway):
            _LOGGER.debug("推送属于其他网关，忽略: %s", path)
            return
        if (device := self.devices.get(match["devid"])) is None:
            return
        io = device.setdefault("data", {}).setdefault(match["idx"], {})
        io.update(change)
        if not _VALUE_KEYS & change.keys():
            return
        # 构造一个与云端推送格式完全一致的字典，以便 data_update_handler 可以统一处理
        await self._notify(
            callback,
            {
                "type": "io",
                "msg": {
                    "me": match["devid"],
                    "idx": match["idx"],
                    "agt": self.node_agt,
                    "devtype": device["devtype"],
                    **io,
                },
            },
        )
        # 实体已收到网关给出的新状态，不再等这个 IO 的命令应答：等到时限才返回的话，
        # 实体写入的目标状态会盖掉这期间的后续推送
        for command in self._commands.values():
            if (match["devid"], match["idx"]) in command.ios:
                command.answer.cancel()

    async def _process_response(self, sn: Any, body: dict[str, Any]) -> None:
        """命令应答：按头部的 sn 交给发出它的命令。"""
        command = self._commands.pop(sn, None) if isinstance(sn, int) else None
        if command is None:
            _LOGGER.debug("应答对应不到已发出的命令，忽略: sn=%s, %s", sn, body)
            if sn == _DEVICE_TABLE_SN:
                # 取设备表被拒，或回包里没有设备表
                await self._finish_table_request()
            return
        _LOGGER.debug("收到命令应答: sn=%s, %s", sn, body)
        waited = asyncio.get_running_loop().time() - command.sent_at
        if waited <= self.COMMAND_TIMEOUT:
            # 超过时限才到的应答不算：恢复等待也等不到，只会让后面的命令逐条变慢
            self._silent_kinds.discard(bool(command.ios))
            self._reset_answer_wait()
        error = _rejection(body)
        if not command.answer.done():
            command.answer.set_result(error)
        elif error is not None:
            # 调用方已按“已发送”返回，取设备表让实体回到网关的实际状态
            _LOGGER.warning("网关在命令返回之后拒绝了命令: %s", error)
            await self.async_request_devices()

    async def async_request_devices(self) -> None:
        """请求网关重发设备表；回包由读循环处理，更新后回调 refresh。

        上一次请求还没有结果时不重复发送，等它有了结果再取一次：那次的回包可能是
        这次变化之前的内容。
        """
        if self._stage != _LOADED:
            return
        if self._table_requested:
            self._table_outdated = True
            return
        self._table_requested = True
        await self._send_packet(self._factory.build_get_config_packet(self.node))

    async def _finish_table_request(self) -> None:
        """设备表请求有了结果（取到、被拒或无法解析）；其间又要求过取表时再取一次。"""
        if self._stage != _LOADED:
            return  # 还没有取到这条连接的设备表，增删的记录留到取到之后处理
        again = self._table_outdated
        self._table_requested = self._table_outdated = False
        if again:
            await self.async_request_devices()

    def _check_target(self, agt: str, me: str | None = None) -> None:
        """目标确定属于其他网关时抛错，不发送任何包。

        设备号只在一台网关内唯一，发出去会失败或控制到本机的同号设备。能确定的只有两种：
        agt 是设备表里出现过的其他网关，或设备是从其他网关同步来的。早先的版本不看 agt，
        不认识的写法照旧发给当前网关，只提示改正。比较前去掉多余的斜杠和空格。
        """
        gateway = gateway_id("/".join(filter(None, map(str.strip, agt.split("/")))))
        is_own = gateway in _LOCAL_TARGETS or self._is_own(gateway)
        if (not is_own and gateway in self._reported_gateways) or (
            me is not None
            and me not in self.devices
            and any(me in devices for devices in self._foreign_devices.values())
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="foreign_hub_device",
                translation_placeholders={"agt": agt},
            )
        if not is_own and agt not in self._reported_targets:
            self._reported_targets.add(agt)
            _LOGGER.warning(
                "命令里的网关标识 %s 不是当前连接的网关，仍按当前网关发送。"
                "建议在自动化或脚本里把 agt 改成 %s。",
                agt,
                self.node_agt,
            )

    def _free_sn(self) -> int | None:
        """取下一个没有命令在等应答的 sn；全部占用时返回 None。"""
        for sn in itertools.islice(self._command_sns, len(_COMMAND_SNS)):
            command = self._commands.get(sn)
            if command is None or command.answer.done():
                return sn
        return None

    async def _send_command(
        self, packet: bytes, ios: frozenset[tuple[str, str]] = frozenset()
    ) -> int:
        """发送控制包，并在时限内等网关的应答；ios 是命令写入的（设备号, IO）。

        对应依据：抓包中只改请求头的 sn（10→37），回包头的 sn 随之改变，所以给每条
        命令换一个 sn，再按 sn 认应答。回 ret False 或 err 时抛错；其他应答表示没有
        拒绝。时限内没有应答、应答之前先收到这些 IO 的取值推送、连接中断或无法给出
        独占的 sn 时结果未知，同样返回 0，此时 0 只表示已发送。

        等待时限由连续没有应答的命令合用（COMMAND_TIMEOUT）：用完之后只发送不等待，
        在时限内收到任何一条命令的应答后恢复。写 IO 与其他命令（场景、红外等）中有一种
        等满时限也没有应答时，这一种要等它自己有及时的应答才恢复。这样不应答的网关不会
        让一串命令逐条变慢；同一种命令时有应答时没有的，每次有应答后仍可能再等一次。
        """
        sn = self._free_sn() if self._stage == _LOADED else None
        tagged = None if sn is None else _with_sn(packet, sn)
        if tagged is None:
            return await self._send_packet(packet)

        loop = asyncio.get_running_loop()
        answer = loop.create_future()
        command = self._commands[sn] = _PendingCommand(answer, ios, loop.time())
        try:
            if (result := await self._send_packet(tagged)) != 0:
                self._commands.pop(sn, None)
                return result
            await self._wait_for_answer(command)
        finally:
            answer.cancel()  # 已有应答时不起作用；不再等待就让出 sn
        if answer.cancelled():
            _LOGGER.debug("命令已发送，返回前没有收到应答: sn=%s", sn)
            return 0
        if (error := answer.result()) is not None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_rejected",
                translation_placeholders={"error": error},
            )
        return 0

    async def _wait_for_answer(self, command: _PendingCommand) -> None:
        """等应答，最多等到剩余的合计时限；同时在等的命令共用一个截止时间。"""
        writes_io = bool(command.ios)
        if writes_io in self._silent_kinds:
            return
        loop = asyncio.get_running_loop()
        if not self._waiting_commands:
            self._wait_deadline = (
                loop.time() + self.COMMAND_TIMEOUT - self._unanswered_wait
            )
        timeout = self._wait_deadline - loop.time()
        if timeout <= 0:
            return
        self._waiting_commands += 1
        try:
            await asyncio.wait({command.answer}, timeout=timeout)
            if not command.answer.done():
                self._silent_kinds.add(writes_io)
        finally:
            self._waiting_commands -= 1
            if not self._waiting_commands:
                left = self._wait_deadline - loop.time()
                self._unanswered_wait = self.COMMAND_TIMEOUT - left

    def _reset_answer_wait(self) -> None:
        """重新给足等待应答的时限：及时收到了命令应答，或连接已结束。"""
        self._unanswered_wait = 0.0
        self._wait_deadline = asyncio.get_running_loop().time() + self.COMMAND_TIMEOUT

    async def _send_packet(self, packet: bytes):
        if self.writer and not self.writer.is_closing():
            self.writer.write(packet)
            await self.writer.drain()
            return 0
        _LOGGER.error("本地客户端未连接，无法发送指令。")
        return -1

    # ====================================================================
    # 基类抽象方法的实现
    # ====================================================================
    async def _async_get_all_devices(
        self, timeout=TCP_DEFAULT_TIMEOUT
    ) -> list[dict[str, Any]]:
        """
        [本地实现] 等待本地连接成功并加载完所有设备。

        此方法不直接发送请求，而是等待后台的 `async_connect` 任务取到设备表。

        Raises:
            LifeSmartCredentialError: 登录被网关拒绝
            LifeSmartAPIError: 首次加载失败或超时，消息为原因
        """
        _LOGGER.debug("等待本地设备列表就绪 (超时: %ds)...", timeout)
        try:
            await asyncio.wait_for(self._load_settled.wait(), timeout=timeout)
        except asyncio.TimeoutError as err:
            raise LifeSmartAPIError(f"等待设备表超时（{timeout} 秒）") from err
        if self._load_error is not None:
            raise self._load_error
        return list(self.devices.values())

    async def _async_send_single_command(
        self,
        agt: str,
        me: str,
        idx: str,
        command_type: int,
        val: Any,
        *,
        non_volatile: bool = False,
    ) -> int:
        """
        [本地实现] 发送单个IO口命令。
        此方法通过调用包工厂构建二进制包，并发送到TCP Socket。
        本地 TCP 协议没有掉电保存参数，non_volatile 为真时不构造也不发送任何包。
        """
        if non_volatile:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="non_volatile_unsupported",
            )
        self._check_target(agt, me)
        pkt = self._factory.build_epset_packet(me, idx, command_type, val)
        return await self._send_command(pkt, frozenset({(me, idx)}))

    async def _async_send_multi_command(
        self, agt: str, me: str, io_list: list[dict]
    ) -> int:
        """
        [本地实现] 同时发送多个IO口的命令。
        此方法通过调用包工厂构建二进制包，并发送到TCP Socket。
        """
        self._check_target(agt, me)
        pkt = self._factory.build_multi_epset_packet(me, io_list)
        return await self._send_command(
            pkt, frozenset((me, io.get("idx")) for io in io_list)
        )

    async def _async_set_scene(self, agt: str, scene_id: str) -> int:
        """
        [本地实现] 激活一个本地场景。
        本地协议中场景通过RunA方式执行，类似红外控制的方式。
        """
        self._check_target(agt)
        _LOGGER.info("通过RunA方式执行本地场景: %s", scene_id)
        try:
            # 使用RunA方式执行场景，类似红外码执行的方式
            result = await self.set_scene_async(scene_id)
        except HomeAssistantError:
            raise  # 网关拒绝了命令，原因已带翻译
        except Exception as e:
            _LOGGER.error("本地场景执行失败: %s", e)
            raise HomeAssistantError(f"Local scene execution failed: {e}") from e
        if result != 0:
            raise HomeAssistantError(
                f"Local scene execution failed: return code {result}"
            )
        return result

    async def async_get_scene_id(self, agt: str, scene_name: str) -> str:
        """[本地实现] 本地协议查不到场景列表，名称照旧直接当 ID 发送。"""
        return scene_name

    async def async_resolve_scene_id(self, agt: str, scene: str) -> str:
        """[本地实现] 本地协议查不到场景列表，id 照旧直接发送。"""
        return scene

    async def _async_send_ir_key(
        self,
        agt: str,
        me: str,
        category: str,
        brand: str,
        keys: str | list[str],
        ai: str = "",
        idx: str = "",
    ) -> int:
        """
        [本地实现] 发送一个本地红外按键命令。
        此方法通过调用包工厂构建红外控制包，并发送到TCP Socket。

        注意：本地TCP协议主要支持ai参数（已学习的虚拟遥控器），
        对idx参数的支持可能有限，取决于设备固件版本。
        """
        if not self._factory:
            _LOGGER.error("本地客户端工厂未初始化，无法发送红外指令。")
            return -1

        # 检查参数有效性
        if not ai and not idx:
            _LOGGER.error("ai和idx参数必须提供其中一个")
            raise ValueError("ai和idx参数必须提供其中一个")

        self._check_target(agt, me)

        # 本地协议中红外按键通过红外控制场景实现
        ir_options = {"category": category, "brand": brand, "keys": keys}

        # 优先使用ai参数，如果没有则使用idx
        if ai:
            ir_options["ai"] = ai
        elif idx:
            ir_options["idx"] = idx
            _LOGGER.warning("本地TCP协议对idx参数支持有限，建议使用ai参数")

        pkt = self._factory.build_ir_control_packet(me, ir_options)
        return await self._send_command(pkt)

    async def _async_add_scene(self, agt: str, scene_name: str, actions: str) -> int:
        """
        [本地实现] 创建新场景/触发器。
        此方法通过调用 add_scene_async 来实现基类的抽象方法。
        """
        return await self.add_scene_async(scene_name, actions)

    async def _async_delete_scene(self, agt: str, scene_name: str) -> int:
        """
        [本地实现] 删除场景/触发器。
        此方法通过调用 delete_scene_async 来实现基类的抽象方法。
        """
        return await self.delete_scene_async(scene_name)

    async def _async_get_scene_list(self, agt: str) -> list[dict[str, Any]]:
        """
        [本地实现] 获取场景列表。
        本地协议不支持场景列表查询，设备将被标记为不可用。
        """
        from homeassistant.exceptions import PlatformNotReady

        _LOGGER.error("本地协议不支持场景列表查询功能")
        raise PlatformNotReady("Local protocol does not support scene list queries")

    async def _async_get_room_list(self, agt: str) -> list[dict[str, Any]]:
        """
        [本地实现] 获取房间列表。
        本地协议不支持房间列表查询，设备将被标记为不可用。
        """
        from homeassistant.exceptions import PlatformNotReady

        _LOGGER.error("本地协议不支持房间列表查询功能")
        raise PlatformNotReady("Local protocol does not support room list queries")

    async def _async_get_hub_list(self) -> list[dict[str, Any]]:
        """
        [本地实现] 获取中枢列表。
        注意：本地连接只能访问当前连接的中枢。
        """
        if self.node_agt:
            return [{"agt": self.node_agt, "name": f"Local Hub {self.node_agt}"}]
        return []

    async def _async_change_device_icon(self, device_id: str, icon: str) -> int:
        """
        [本地实现] 修改设备图标。
        此方法通过调用 change_icon_async 来实现基类的抽象方法。
        """
        return await self.change_icon_async(device_id, icon)

    async def _async_set_device_eeprom(
        self, device_id: str, key: str, value: Any
    ) -> int:
        """
        [本地实现] 设置设备EEPROM。
        此方法通过调用 set_eeprom_async 来实现基类的抽象方法。
        """
        return await self.set_eeprom_async(device_id, key, value)

    async def _async_add_device_timer(
        self, device_id: str, cron_info: str, key: str
    ) -> int:
        """
        [本地实现] 为设备添加定时器。
        此方法通过调用 add_timer_async 来实现基类的抽象方法。
        """
        return await self.add_timer_async(device_id, cron_info, key)

    async def _async_ir_control(self, device_id: str, options: dict) -> int:
        """
        [本地实现] 通过场景控制红外设备。
        此方法通过调用 ir_control_async 来实现基类的抽象方法。
        """
        self._check_target(options.get("agt", self.node_agt), device_id)
        return await self.ir_control_async(device_id, options)

    async def _async_send_ir_code(self, device_id: str, ir_data: list | bytes) -> int:
        """
        [本地实现] 发送原始红外码。
        此方法通过调用 send_ir_code_async 来实现基类的抽象方法。
        """
        return await self.send_ir_code_async(device_id, ir_data)

    async def _async_ir_raw_control(self, device_id: str, raw_data: str) -> int:
        """
        [本地实现] 发送原始红外控制数据。
        此方法通过调用 ir_raw_control_async 来实现基类的抽象方法。
        """
        return await self.ir_raw_control_async(device_id, raw_data)

    async def _async_get_ir_remote_list(self, agt: str) -> dict[str, Any]:
        """
        [本地实现] 获取红外遥控器列表。
        本地协议不支持红外遥控器列表查询，相关实体将被标记为不可用。
        """
        from homeassistant.exceptions import PlatformNotReady

        _LOGGER.error("本地协议不支持红外遥控器列表查询功能")
        raise PlatformNotReady("Local protocol does not support IR remote list queries")

    # ====================================================================
    # 设备直接控制的辅助方法
    #
    # 高层 cover/climate 等设备控制方法现已移至 `client_base.py` 中，
    # 并由该类继承；light/switch/button 写路径由各平台通过 Gen2
    # command metadata 派发。
    # ====================================================================

    async def change_icon_async(self, devid: str, icon: str) -> int:
        """修改设备图标。"""
        pkt = self._factory.build_change_icon_packet(devid, icon)
        return await self._send_command(pkt)

    async def add_scene_async(self, scene_name: str, cmdlist: str) -> int:
        """添加一个场景。"""
        pkt = self._factory.build_add_scene_packet(scene_name, cmdlist)
        return await self._send_command(pkt)

    async def delete_scene_async(self, scene_name: str) -> int:
        """删除一个场景。"""
        pkt = self._factory.build_delete_scene_packet(scene_name)
        return await self._send_command(pkt)

    async def ir_control_async(self, devid: str, opt: dict) -> int:
        """通过运行AI场景来控制红外设备。"""
        pkt = self._factory.build_ir_control_packet(devid, opt)
        return await self._send_command(pkt)

    async def set_scene_async(self, scene_id: str) -> int:
        """通过RunA方式执行本地场景。"""
        pkt = self._factory.build_set_scene_packet(scene_id)
        return await self._send_command(pkt)

    async def send_ir_code_async(self, devid: str, data: list | bytes) -> int:
        """发送原始红外码。"""
        pkt = self._factory.build_send_code_packet(devid, data)
        return await self._send_command(pkt)

    async def ir_raw_control_async(self, devid: str, datas: str) -> int:
        """发送原始红外控制数据。"""
        pkt = self._factory.build_ir_raw_control_packet(devid, datas)
        return await self._send_command(pkt)

    async def set_eeprom_async(self, devid: str, key: str, val: Any) -> int:
        """设置设备的EEPROM。"""
        pkt = self._factory.build_set_eeprom_packet(devid, key, val)
        return await self._send_command(pkt)

    async def add_timer_async(self, devid: str, croninfo: str, key: str) -> int:
        """为设备添加一个定时器。"""
        pkt = self._factory.build_add_timer_packet(devid, croninfo, key)
        return await self._send_command(pkt)
